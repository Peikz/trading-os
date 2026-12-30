"""Shared job runner for the scheduled slots (SPEC §3).

Fetches the universe once, runs every built scan for the slot, sends one ntfy message and
writes Parquet + xlsx to the private data repo. Prints counts and status only: the code
repo's Actions logs are public.
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import requests

from trading_os import (
    breadth,
    cats,
    charts,
    clock,
    context,
    enrich,
    epstudy,
    gainers_mark,
    heat,
    history,
    ibd,
    industries,
    metrics,
    notify,
    outcomes,
    report,
    sizing,
    stats,
    store,
    tv,
    universe,
    watchlists,
    zweig,
)
from trading_os.config import INTRADAY_SLOTS, load_config
from trading_os.history_metrics import LOOKBACK_SESSIONS
from trading_os.logsafe import run_guarded, status
from trading_os.retry import once_more
from trading_os.scans import run_scans

TV_RETRY_WAIT_S = 30
# The pushes since 27 Oct 2026 (Emil): pre-market (EP-PM only), morning, midday (only when
# there is something new) and after hours (EP-AH, the close's setups and the market line).
# The close and the weekly runs scan and save without a push of their own.
SILENT_SLOTS = ("eod",)  # the weekly pushes again since 9 Nov 2026 (Emil)
QUIET_WHEN_EMPTY = ("mid",)
NTFY_RETRY_WAIT_S = 10


class PushFailed(RuntimeError):
    """No channel delivered the push (ntfy unreachable, Telegram failed or not set up); the
    run's data was still saved."""


def parse_args(description: str, argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=os.environ.get("DATA_DIR"),
        help="checkout of trading-os-data (or env DATA_DIR)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="skip the time guard; output goes to data/manual/ and never counts as the session run",
    )
    parser.add_argument("--no-push", action="store_true", help="don't send the ntfy message")
    parser.add_argument(
        "--early",
        action="store_true",
        help="the early pre-market push: 11:00-12:30 Copenhagen time, saved under data/manual/",
    )
    args = parser.parse_args(argv)
    if args.data_dir is None:
        parser.error("--data-dir or DATA_DIR is required")
    return args


EARLY_WINDOW_CPH = (dt.time(11, 0), dt.time(12, 30))


def early_window(schedule, now: dt.datetime) -> bool:
    """The early pre-market push's window (Emil, 26 Oct 2026): 11:00-12:30 in Copenhagen on a
    US trading day (US pre-market from 04:00 New York; the market opens at 09:30)."""
    cph = now.astimezone(ZoneInfo("Europe/Copenhagen"))
    start, end = EARLY_WINDOW_CPH
    day = clock.ny_time(schedule, now).date()
    return start <= cph.time() <= end and clock.is_session(schedule, day)


def run_kind() -> str:
    """scheduled: started by GitHub's cron or by the cron-job.org timer (the workflow's
    `timer` input sets RUN_TRIGGER); manual: started by hand."""
    timed = os.environ.get("RUN_TRIGGER") == "timer"
    return "scheduled" if timed or os.environ.get("GITHUB_EVENT_NAME") == "schedule" else "manual"


def run(slot: str, label: str, args: argparse.Namespace) -> int:
    from trading_os import timer

    cfg = load_config()
    now = dt.datetime.now(dt.UTC)
    if not args.force and timer.skip(slot, label):
        return 0

    early = getattr(args, "early", False)
    if early:
        if not early_window(cfg.schedule, now):
            status(f"{label}: outside the early window (11:00-12:30 Copenhagen), nothing to do")
            return 0
        args.force = True  # saved apart, so the 07:17 run still counts as the session's
    if not args.force and not clock.in_window(cfg.schedule, slot, now):
        status(f"{label}: outside its New York window or day, nothing to do")
        return 0
    session = clock.session_date(cfg.schedule, slot, now)
    if not args.force and store.already_done(args.data_dir, session, slot):
        status(f"{label}: {session} already done, nothing to do")
        return 0

    topic = os.environ.get("NTFY_TOPIC", "")
    if not args.no_push and not topic:
        raise RuntimeError("NTFY_TOPIC is not set (use --no-push for local runs)")

    ctx = store.RunContext(
        session=session,
        slot=slot,
        run_ts=now,
        run_kind=run_kind(),
        forced=args.force,
        early=early,
    )
    status(f"{label}: session {session}, run_kind {ctx.run_kind}, forced {ctx.forced}")

    raw = once_more(
        lambda: tv.fetch_universe(cfg.universe, with_history=slot == "weekly"),
        label="TradingView",
        wait_s=TV_RETRY_WAIT_S,
    )
    status(f"TradingView: {len(raw)} rows")
    df = metrics.add_phase1_metrics(raw, cfg.proxies)
    if slot == "weekly":
        df = metrics.add_growth_metrics(df)
    if slot in ("eod", "weekly"):
        df, covered = enrich.attach_history(df, args.data_dir, cfg, session)
        df = metrics.prefer_history(df)
        exact = int((df["rvol_basis"] == "history_50d_excl_today").sum())
        status(f"History: {covered} of {LOOKBACK_SESSIONS} sessions; exact RVOL on {exact} rows")
    previous = clock.previous_session(cfg.schedule, session)
    df["earnings_flag"] = metrics.earnings_flag(df["earnings_date_last"], session, previous)
    if slot == "ah":  # after hours: a release today, the evening the move happens
        df["earnings_flag"] = metrics.earnings_today(
            df["earnings_date_last"], df["earnings_date_next"], session
        )
    uni = universe.build_universe(df, cfg.universe, slot)
    status(f"Universe: {len(uni)} logged tier, {(uni['tier'] == 'alert').sum()} alert tier")
    uni, ranked_industries = _with_market_facts(uni, cfg, session)
    uni = _with_volume_build(uni, args.data_dir, cfg, session, slot, df)
    uni = _with_funds(uni, args.data_dir, session)
    if slot == "eod" and (cfg.scans["luk_flush"].enabled or cfg.scans["luk_pullback"].enabled):
        uni = _with_luk(uni, args.data_dir, cfg, session)
    if slot == "eod" and (cfg.scans["vcp"].enabled or cfg.scans["minervini_tt"].enabled):
        uni = _with_minervini(uni, args.data_dir, cfg, session)
    if slot == "eod" and cfg.scans["ma_surf"].enabled:
        uni = _with_surf(uni, args.data_dir, cfg, session)
    if slot == "eod" and cfg.scans["ep9m_avwap"].enabled:
        uni = _with_avwap(uni, args.data_dir, cfg, session)
    if slot == "eod" and cfg.scans["exhaustion_gap"].enabled:
        uni = _with_exhaustion_gap(uni, args.data_dir, cfg, session)

    state = watchlists.current(watchlists.load_events(args.data_dir))
    for name in watchlists.LISTS:
        uni[f"on_{name}"] = uni["ticker"].isin(watchlists.active(state, name))
    if slot in INTRADAY_SLOTS and cfg.scans["pivot_watch"].enabled:
        uni = _with_breakout_levels(uni, args.data_dir, cfg, state, session)
    results = run_scans(uni, cfg, slot)
    if slot == "weekly":
        results = _with_cats(results, args.data_dir, cfg, session)
    extras, header, push_head = _breadth_and_light(args.data_dir, cfg, session, slot, uni)
    if slot == "pm":  # the pre-market push is EP-PM only; the market line is in the report
        push_head = []
    if slot in ("eod", "weekly") and not ranked_industries.empty:
        extras["industries"] = ranked_industries
    if slot == "eod":
        sector_table = _sectors()
        if not sector_table.empty:
            extras["sectors"] = sector_table
    if slot == "weekly":
        header = [*header, *industries.lines(ranked_industries, cfg.context["industry_top_n"])]
    if slot in ("pm", "eod"):
        header = [*header, *_position_lines(args.data_dir, cfg, session, slot, uni)]
    if slot == "eod":
        health_line = _job_health(cfg)
        header = [*header, *health_line]
        # the push names a job problem only (Emil, 23 Oct 2026: market head, then the stocks)
        push_head = [*push_head, *(x for x in health_line if not x.startswith("🩺 All"))]
    if slot in ("pm", "eod"):
        events = watchlists.update(
            state,
            results,
            session,
            slot,
            lambda day: len(clock.sessions_after(cfg.schedule, day, 10_000, session)),
            cfg.watchlists,
        )
        if not events.empty:
            extras["watchlists"] = events
        status(f"Watchlists: {len(events)} events")
    results = _with_sizing(results, args.data_dir, cfg)
    results = _with_gainers_mark(results, args.data_dir, cfg, session, slot, df)
    results = _with_grades(results, args.data_dir, cfg, session, slot, extras, df)
    results = gainers_mark.with_notes(results)
    results = _with_short_interest(results, args.data_dir, cfg, session)
    results = _with_float(results)
    results = _with_sales_note(results)
    results = _with_second_opinion(results, args.data_dir, cfg, session, slot, df, extras)
    results = _with_zweig(results, args.data_dir, session, slot, extras)
    results = _with_heat_tags(results, args.data_dir, session)
    ibd_info = _ibd_state(args.data_dir, session, slot, extras)
    results = _with_ibd(results, ibd_info)
    if slot == "ah":  # the market line moved here from the close (Emil, 27 Oct 2026)
        push_head = [*_close_market_head(args.data_dir, session, ibd_info), *push_head]
        push_head += [x for x in _job_health(cfg) if not x.startswith("🩺 All")]
    if slot == "am":
        push_head = [*push_head, *_planned_today(args.data_dir, cfg, session)]
    if slot in ("pm", "eod"):  # the report only: the push stays market head + stocks
        header = [*header, *ibd.line(ibd_info)]
    if slot == "am":
        results = _flagged_last_evening(results, args.data_dir, cfg, session)
    press_line = _press_line(args.data_dir, cfg, session)
    push_head, header = [*push_head, *press_line], [*header, *press_line]
    selected = notify.select_for_push(results, cfg, slot)
    carried = _from_last_close(args.data_dir, cfg, session, uni, slot) if slot == "ah" else {}
    if carried:
        selected.update(notify.select_for_push(carried, cfg, slot))
    if slot == "mid":
        selected = _not_pushed_earlier(selected, args.data_dir, session, "am")
    # A close run that comes after the after-hours push (its 17:00 retry) sends the close's
    # part of that push itself, so the setups are never lost.
    late_close = slot == "eod" and store.already_done(args.data_dir, session, "ah")
    if late_close:
        selected = notify.select_for_push(results, cfg, "ah")
    # Last close's hits go into the message and report only; this run saves its own.
    shown, selected = _with_context({**results, **carried}, selected, cfg, session)
    results = {name: shown[name] for name in results}
    pushed: dict[str, set[str]] = {}
    push_error: requests.RequestException | None = None
    if args.no_push:
        status("Push: skipped (--no-push)")
    elif slot in SILENT_SLOTS and not late_close:
        status("Push: none for this run (saved for the dashboard)")
    elif slot in QUIET_WHEN_EMPTY and not any(len(h) for h in selected.values()):
        status("Push: nothing new, none sent")
    else:
        report_path = store.run_outputs(args.data_dir, ctx)["report"]
        # A tap opens the run's report on GitHub (Emil, 29 Oct 2026: it works with the laptop
        # off); the dashboard link (`notify.dashboard_url`) waits for an always-on server.
        link = notify.report_url(cfg, report_path.relative_to(args.data_dir).as_posix())
        message = notify.build_message(ctx, shown, selected, cfg, push_head, click=link)
        try:
            once_more(
                lambda: notify.send(cfg.notify["server"], topic, message),
                label="ntfy",
                wait_s=NTFY_RETRY_WAIT_S,
            )
            size = notify.payload_size(message.title, message.body, message.click)
            status(f"Push: sent ({size} of {notify.PAYLOAD_LIMIT} bytes as relayed)")
        except requests.RequestException as exc:
            push_error = exc
            status(f"Push: FAILED ({type(exc).__name__}), saving data anyway")
        # The second channel (Emil, 14 Dec 2026), on its own: it never stops ntfy or fails
        # the run, and a push Telegram delivered counts as sent even when ntfy was down.
        if notify.push_telegram(message):
            push_error = None
        if push_error is None:
            pushed = {name: set(hits["ticker"]) for name, hits in selected.items()}

    candidates = store.build_candidates(results, ctx, pushed)
    snapshot = None if slot in INTRADAY_SLOTS else uni
    store.write_run(args.data_dir, ctx, snapshot, candidates, extras)
    if slot == "eod":
        _update_press(args.data_dir, cfg, session)
    for name, hits in results.items():
        alert = int((hits["tier"] == "alert").sum()) if len(hits) else 0
        status(f"{notify.SCAN_LABELS.get(name, name)}: {len(hits)} hits ({alert} alert), saved")
    outputs = store.run_outputs(args.data_dir, ctx)
    drawn = {}
    if slot in ("eod", "pm", *INTRADAY_SLOTS) and any(len(h) for h in selected.values()):
        drawn = _charts(outputs["charts"], args.data_dir, cfg, session, slot, selected, df)
    _report(ctx, cfg, shown, selected, header, drawn, outputs["report"])
    if slot == "weekly":
        _stats(args.data_dir, cfg, session, outputs["stats"])
    if slot == "eod" and not ctx.forced:
        _epstudy(cfg, candidates)
    if push_error is not None:
        raise PushFailed("no channel delivered (ntfy after one retry); data saved") from push_error
    status(f"{label}: done")
    return 0


def _with_market_facts(uni: pd.DataFrame, cfg, session) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Per-stock facts for the alert lines: RS percentile, industry rank, sessions to the next
    earnings. Auxiliary: a problem here leaves them blank and never fails the run."""
    try:
        out = uni.copy()
        windows = [int(d) for d in cfg.proxies["returns"]]
        out["rs_pct"] = metrics.rs_percentile(out, windows)
        next_day = metrics.ny_dates(out["earnings_date_next"])
        out["earnings_in_sessions"] = clock.sessions_until(cfg.schedule, session, next_day)
        out["earnings_soon"] = out["earnings_in_sessions"] <= cfg.context["earnings_soon_sessions"]
        table = industries.rank(out, cfg)
        out = industries.add_rank(out, table)
        status(f"Industries: {len(table)} ranked")
        return out, table
    except Exception as exc:  # noqa: BLE001 - facts only; scans and alerts don't need them
        status(f"Industries: FAILED ({type(exc).__name__}), facts without ranks")
        return uni, pd.DataFrame(columns=industries.COLUMNS)


def _press_line(data_dir: Path, cfg, session) -> list[str]:
    """The push / report line while pressing is on (`press`). Auxiliary: a problem shows none."""
    from trading_os import press

    if not cfg.grading["enabled"] or not cfg.grading["press"]["enabled"]:
        return []
    try:
        return press.line(press.load(data_dir, session))
    except Exception as exc:  # noqa: BLE001 - a line in the push; the run goes on
        status(f"Pressing: line FAILED ({type(exc).__name__})")
        return []


def _update_press(data_dir: Path, cfg, session) -> None:
    """After the close is saved: replay the live A+/A signals once and save what the next runs
    read: the pressing state and the plans still open (`second_signal`). Counts only in the
    log (the states themselves are results)."""
    from trading_os import press, second_signal

    grading = cfg.grading
    on_press, second = grading["press"]["enabled"], grading["second_signal"]
    if not grading["enabled"] or not (on_press or second["enabled"]):
        return
    grades = set(grading["press"]["grades"]) | set(second["grades"])
    try:
        replay = press.live_results(data_dir, cfg, session, grades)
    except Exception as exc:  # noqa: BLE001 - sizing stays as it was
        status(f"Pressing: update FAILED ({type(exc).__name__}), last state kept")
        return
    if on_press:
        try:
            st = press.update(data_dir, cfg, session, results=replay)
            status(f"Pressing: state saved ({st['closed']} closed signals)")
        except Exception as exc:  # noqa: BLE001 - sizing stays as it was
            status(f"Pressing: update FAILED ({type(exc).__name__}), last state kept")
    if second["enabled"]:
        try:
            n = second_signal.update(data_dir, session, replay[0], set(second["grades"]))
            status(f"Second signal: {n} open plans saved")
        except Exception as exc:  # noqa: BLE001 - the tag then reads the last saved plans
            status(f"Second signal: update FAILED ({type(exc).__name__}), last plans kept")


def _with_volume_build(uni: pd.DataFrame, data_dir: Path, cfg, session, slot, df) -> pd.DataFrame:
    """`vol_build` on every stock: 5-day volume before the session over the 50 before, and at
    EOD the same up to this close for the watchlist (`volume_build`). Facts, not rules: a
    problem leaves the columns out."""
    from trading_os import volume_build

    try:
        today = enrich.todays_bars(df, session) if slot in ("eod", "weekly") else None
        out = volume_build.attach(uni, data_dir, cfg, session, today)
        status(f"Volume build: {int((out['vol_build'] >= 2).sum())} stocks at 2x or more")
        return out
    except Exception as exc:  # noqa: BLE001 - facts only; scans and alerts don't need them
        status(f"Volume build: FAILED ({type(exc).__name__}), left out")
        return uni


def _with_funds(uni: pd.DataFrame, data_dir: Path, session) -> pd.DataFrame:
    """13F fund holdings from the last complete quarter (`funds13f`). Facts, not rules: a
    problem or no table leaves the columns out."""
    from trading_os import funds13f

    try:
        out = funds13f.attach(uni, data_dir, session)
        if "fund_holders" in out:
            status(f"Funds (13F): {int(out['fund_holders'].notna().sum())} stocks with holdings")
        return out
    except Exception as exc:  # noqa: BLE001 - facts only; scans and alerts don't need them
        status(f"Funds (13F): FAILED ({type(exc).__name__}), left out")
        return uni


def _with_luk(uni: pd.DataFrame, data_dir: Path, cfg, session) -> pd.DataFrame:
    """Martin Luk's AVWAP flush flags (EOD). A problem leaves the scan empty, never fails."""
    from trading_os import luk_live

    try:
        out = luk_live.attach(uni, data_dir, cfg, session)
        status(f"Luk flush: {int(out['luk_flush'].sum())} flagged")
        return out
    except Exception as exc:  # noqa: BLE001 - one scan's inputs; the run goes on
        status(f"Luk flush: FAILED ({type(exc).__name__}), scan empty")
        return uni


def _sectors() -> pd.DataFrame:
    """Indexes, sectors and themes (`sectors.py`) in one TradingView request, for the
    dashboard's Market page. Auxiliary: never fails the run."""
    from trading_os import sectors

    try:
        table = once_more(
            lambda: sectors.fetch(tv.fetch_details), label="TradingView", wait_s=TV_RETRY_WAIT_S
        )
        status(f"Sectors: {len(table)} of {len(sectors.ETFS)} saved")
        return table
    except Exception as exc:  # noqa: BLE001 - the Market page shows the last saved day
        status(f"Sectors: FAILED ({type(exc).__name__}), left out")
        return pd.DataFrame()


def _job_health(cfg) -> list[str]:
    """One line on the timed jobs since yesterday (on time, late, missed, failed), from GitHub's
    run list (needs GH_TOKEN in Actions). Auxiliary: never fails the run."""
    from trading_os import health, timer

    try:
        runs = health.run_list(100)
        if runs.empty:
            return []
        line = timer.health_line(runs, cfg.schedule.windows_et, dt.datetime.now(dt.UTC))
        status("Job check: " + ("all on time" if line.startswith("🩺 All") else "issues found"))
        return [line]
    except Exception as exc:  # noqa: BLE001 - the push goes out without the line
        status(f"Job check: FAILED ({type(exc).__name__}), left out")
        return []


def _position_lines(data_dir: Path, cfg, session, slot: str, uni: pd.DataFrame) -> list[str]:
    """The position manager's block (`manage.py`): each open position's plan, day k of N, the
    day's exits, 20-day MA closes, earnings, R and risk. Auxiliary: never fails the run."""
    from trading_os import dashboard, manage, saxo

    try:
        positions = dashboard.latest_positions(data_dir)
        if positions.empty:
            return []
        # Your working stop orders at Saxo win over the logged stop (scripts/saxo_sync.py).
        positions = saxo.with_broker_stops(positions, saxo.latest_stops(data_dir))
        if slot == "eod":
            market = uni
        else:
            last = clock.previous_session(cfg.schedule, session)
            path = history.universe_snapshot_path(data_dir, last)
            market = pd.read_parquet(path) if path.exists() else pd.DataFrame(columns=["ticker"])
        today = dt.date.today() + dt.timedelta(days=30)
        sessions = [
            *clock.sessions_back(cfg.schedule, session, 400),
            *clock.sessions_after(cfg.schedule, session, 10, today),
        ]
        table = manage.review(positions, market, session, sessions, cfg.grading, slot)
        status(f"Positions: {len(table)} open, {int(table['action'].ne('').sum())} with an action")
        return manage.push_lines(table)
    except Exception as exc:  # noqa: BLE001 - the push goes out without the block
        status(f"Positions: FAILED ({type(exc).__name__}), left out")
        return []


def _from_last_close(data_dir: Path, cfg, session, uni: pd.DataFrame, slot: str = "ah") -> dict:
    """The hits of scans that run at another slot but push in this one (`push_slot`). After
    hours (Emil, 27 Oct 2026): today's close run, so Luk flush, EP9M AVWAP, MA-surf and the
    parabolics arrive with EP-AH and their after-hours move. Pre-market: the last session's.
    `carried_from` is the run they came from. Auxiliary: a problem leaves them out, never
    fails the run."""
    names = [
        name
        for name, scan in cfg.scans.items()
        if scan.enabled
        and scan.action == "push"
        and isinstance(scan.slot, str)
        and scan.slot != slot
        and slot in notify.push_slots(scan)
    ]
    if not names:
        return {}
    try:
        last = session if slot == "ah" else clock.previous_session(cfg.schedule, session)
        folder = Path(data_dir) / "data" / "candidates" / str(last.year)
        moves = {
            "pm": ("pm_price", "pm_change_pct", "pm_volume"),
            "ah": ("ah_price", "ah_change_pct"),
        }
        fields = [c for c in moves.get(slot, ()) if c in uni]
        pm = uni.drop_duplicates("ticker").set_index("ticker")[fields]
        runs, out = {}, {}
        for name in names:
            slot = cfg.scans[name].slot
            if slot not in runs:
                path = folder / f"{last}_{slot}.parquet"
                runs[slot] = pd.read_parquet(path) if path.exists() else None
            if runs[slot] is None:
                continue
            rows = runs[slot][runs[slot]["scan"] == name]
            rows = rows.drop(columns=fields, errors="ignore").join(pm, on="ticker")
            out[name] = rows.assign(carried_from=slot).reset_index(drop=True)
        if not out:
            status("Last close's watch: no run to carry over (the close run not saved yet?)")
            return {}
        status("Last close's watch: " + ", ".join(f"{n} {len(h)}" for n, h in out.items()))
        return out
    except Exception as exc:  # noqa: BLE001 - extra lines in the push; the run goes on
        status(f"Last close's watch: FAILED ({type(exc).__name__}), left out")
        return {}


def _with_short_interest(results: dict, data_dir: Path, cfg, session) -> dict:
    """Days to cover on every hit; A+/A heavily shorted become C (`short_interest`).
    Auxiliary: hits go out as they were on a problem."""
    from trading_os import short_interest

    dtc_max = cfg.grading.get("heavily_shorted_dtc")
    if not cfg.grading["enabled"] or not dtc_max or not any(len(h) for h in results.values()):
        return results
    try:
        table = short_interest.latest(data_dir, session)
        out = short_interest.attach(results, table, float(dtc_max))
        n = sum(int(h["si_tag"].notna().sum()) for h in out.values() if "si_tag" in h)
        status(f"Short interest: {n} hits heavily shorted")
        return out
    except Exception as exc:  # noqa: BLE001
        status(f"Short interest: FAILED ({type(exc).__name__}), left out")
        return results


def _with_float(results: dict) -> dict:
    """Float in dollars, its band and the small-float warning on every hit (`float_size`).
    Facts only: a problem leaves the columns out."""
    from trading_os import float_size

    try:
        out = float_size.attach(results)
        n = sum(int(h["float_tag"].notna().sum()) for h in out.values() if "float_tag" in h)
        status(f"Float: {n} hits with a small float")
        return out
    except Exception as exc:  # noqa: BLE001
        status(f"Float: FAILED ({type(exc).__name__}), left out")
        return results


def _with_sales_note(results: dict) -> dict:
    """The sales-growth note columns on the EP hits (`sales_note`, holdout H7). Facts only: a
    problem leaves the columns out."""
    from trading_os import sales_note

    try:
        out = sales_note.attach(results)
        n = sum(int(h["magna_p1"].sum()) for h in out.values() if "magna_p1" in h)
        status(f"Sales note: {n} hits")
        return out
    except Exception as exc:  # noqa: BLE001
        status(f"Sales note: FAILED ({type(exc).__name__}), left out")
        return results


def _spy_close(data_dir: Path, session, extras: dict) -> float | None:
    """SPY's close of this session: this run's breadth row, else the one the close run stored."""
    row = extras.get("breadth")
    today = row.iloc[0].to_dict() if row is not None and len(row) else None
    spy = ibd.spy_daily(data_dir, session, today)
    ok = len(spy) and spy["session_date"].iloc[-1] == session
    return float(spy["close"].iloc[-1]) if ok else None


def _with_second_opinion(
    results: dict, data_dir: Path, cfg, session, slot: str, df, extras: dict
) -> dict:
    """Take or skip on the hits of our setups (`second_opinion`, holdout H14). A note only: a
    problem leaves the columns out."""
    from trading_os import second_opinion

    if not any(len(results.get(s, ())) for s in second_opinion.SCANS):
        return results
    try:
        today = None
        if slot in ("eod", "ah"):
            today = enrich.todays_bars(df, session)
            today = second_opinion.with_spy(today, _spy_close(data_dir, session, extras))
        stocks = gainers_mark.stocks(data_dir, df["ticker"])
        out = second_opinion.attach(results, data_dir, cfg, session, stocks, today)
        takes = [h["opinion_take"] for h in out.values() if "opinion_take" in h]
        n, unknown = sum(len(t) for t in takes), sum(int(t.isna().sum()) for t in takes)
        status(f"Second opinion: {n} hits, {unknown} unknown")
        return out
    except Exception as exc:  # noqa: BLE001
        status(f"Second opinion: FAILED ({type(exc).__name__}), left out")
        return results


def _with_gainers_mark(results: dict, data_dir: Path, cfg, session, slot: str, df) -> dict:
    """The 1-month gainers mark on the hits of our setups (`gainers_mark`, holdout H12), before
    the grades: MA-surf's needs it. A problem leaves the column out."""
    if not any(len(results.get(s, ())) for s in gainers_mark.SCANS):
        return results
    try:
        today = enrich.todays_bars(df, session) if slot == "eod" else None
        names = gainers_mark.stocks(data_dir, df["ticker"])
        out = gainers_mark.attach(results, data_dir, cfg, session, names, today)
        marks = [h["gainers_1m"] for h in out.values() if "gainers_1m" in h]
        n, unknown = sum(int(m.sum()) for m in marks), sum(int(m.isna().sum()) for m in marks)
        status(f"Gainers mark: {n} hits, {unknown} unknown")
        return out
    except Exception as exc:  # noqa: BLE001
        status(f"Gainers mark: FAILED ({type(exc).__name__}), left out")
        return results


def _ibd_state(data_dir: Path, session, slot: str, extras: dict) -> dict | None:
    """The IBD market state (`ibd`) at the last SPY close: today's at EOD (its breadth row is
    in `extras`, not written yet), else the last stored one before `session`. Tracked, not a
    rule. Auxiliary: None on a problem."""
    try:
        if slot == "eod" and "breadth" in extras and len(extras["breadth"]):
            return ibd.state_at(data_dir, session, extras["breadth"].iloc[0].to_dict())
        if slot == "ah":  # today's close is stored by now
            return ibd.state_at(data_dir, session)
        return ibd.state_at(data_dir, session - dt.timedelta(days=1))
    except Exception as exc:  # noqa: BLE001
        status(f"IBD state: FAILED ({type(exc).__name__}), left out")
        return None


def _close_market_head(data_dir: Path, session, ibd_info: dict | None) -> list[str]:
    """The after-hours push's market line (Emil, 27 Oct 2026): today's close as the close push
    had it (QQQ light, the heat, QQQ against its averages) and the IBD state. Auxiliary."""
    try:
        row = breadth.latest_eod_row(data_dir, session + dt.timedelta(days=1))
        if not row or pd.Timestamp(row["session_date"]).date() != session:
            status("Market line: today's close not saved yet, left out")
            return [ibd.tag(ibd_info)] if ibd_info else []
        light, *qqq_ma = breadth.short_lines(row)
        stats = heat.load(data_dir)
        tag = [ibd.tag(ibd_info)] if ibd_info else []
        thrust = zweig.short_line(row)
        return [light, *heat.short_line(stats, row.get("scan_count")), *thrust, *qqq_ma, *tag]
    except Exception as exc:  # noqa: BLE001 - the push goes out without the line
        status(f"Market line: FAILED ({type(exc).__name__}), left out")
        return []


# The morning reminder per setup (Emil, 27 Oct 2026): which grades, and what to do today. The
# push comes at 10:17 New York: after the open (EP9M AVWAP) and after MA-surf's buy-stop goes
# live at 10:00, so those two are a check that the order is in; Luk flush is bought at 10:30.
PLANNED = {
    "luk_flush": (("A+++", "A++", "A+", "A", "B"), "Luk flush", "buy 10:30 New York"),
    "ep9m_avwap": (("A+++", "A++", "A+", "A", "B"), "EP9M AVWAP", "bought at the open?"),
    "ma_surf": (None, "MA-surf", "buy-stop {pivot} live since 10:00?"),
}


def _planned_today(data_dir: Path, cfg, session) -> list[str]:
    """The morning push's reminder (Emil, 27 Oct 2026): last evening's Luk flush, EP9M AVWAP
    and MA-surf hits, with what to do today and the stop. Auxiliary."""
    try:
        last = clock.previous_session(cfg.schedule, session)
        path = Path(data_dir) / "data" / "candidates" / str(last.year) / f"{last}_eod.parquet"
        if not path.exists():
            return []
        hits = pd.read_parquet(path)
        out = []
        for scan, (grades, label, todo) in PLANNED.items():
            rows = hits[(hits["scan"] == scan) & (hits["tier"] == "alert")]
            if grades is not None and "grade" in rows:
                rows = rows[rows["grade"].isin(grades)]
            for row in rows.to_dict("records"):
                pivot, stop = row.get("pivot"), row.get("plan_stop")
                what = todo.format(pivot=f"{pivot:.2f}" if pd.notna(pivot) else "at the pivot")
                stop_text = f", stop {stop:.2f}" if stop is not None and pd.notna(stop) else ""
                out.append(f"• {label} {row['ticker']}: {what}{stop_text}")
        return ["🗓 Planned today", *out] if out else []
    except Exception as exc:  # noqa: BLE001 - the push goes out without the line
        status(f"Planned today: FAILED ({type(exc).__name__}), left out")
        return []


def _with_ibd(results: dict, info: dict | None) -> dict:
    """`ibd_state`, `ibd_dist` and `ibd_tag` on every hit, for the live check's split."""
    if not info:
        return results
    text = ibd.tag(info)
    return {
        name: hits.assign(ibd_state=info["state"], ibd_dist=info["dist_count"], ibd_tag=text)
        if len(hits)
        else hits
        for name, hits in results.items()
    }


def _with_heat_tags(results: dict, data_dir: Path, session) -> dict:
    """Each hit's heat tag (`heat.tag`): how its setup did at the latest Sunday scan count's
    heat. Auxiliary: hits go out without it on a problem."""
    try:
        stats = heat.load(data_dir)
        count, _ = breadth.latest_scan_count(data_dir, session)
        if not stats or count is None:
            return results
        out = dict(results)
        for name, hits in results.items():
            text = heat.tag(stats, count, name)
            if text and len(hits):
                out[name] = hits.assign(heat_tag=text)
        return out
    except Exception as exc:  # noqa: BLE001
        status(f"Heat tags: FAILED ({type(exc).__name__}), left out")
        return results


def _with_minervini(uni: pd.DataFrame, data_dir: Path, cfg, session) -> pd.DataFrame:
    """Minervini's Trend Template and VCP flags (EOD). A problem leaves them empty."""
    from trading_os import minervini_live

    try:
        out = minervini_live.attach(uni, data_dir, cfg, session)
        status(
            f"Minervini: {int(out['minervini_tt'].sum())} Trend Template, "
            f"{int(out['vcp_watch'].sum())} VCP"
        )
        return out
    except Exception as exc:  # noqa: BLE001 - one scan's inputs; the run goes on
        status(f"Minervini: FAILED ({type(exc).__name__}), scans empty")
        return uni


def _with_avwap(uni: pd.DataFrame, data_dir: Path, cfg, session) -> pd.DataFrame:
    """EP9M anchored-VWAP re-entry flags (EOD). A problem leaves the scan empty, never fails."""
    from trading_os import avwap_live

    try:
        out = avwap_live.attach(uni, data_dir, cfg, session)
        status(f"EP9M AVWAP: {int(out['ep9m_avwap'].sum())} flagged")
        return out
    except Exception as exc:  # noqa: BLE001 - one scan's inputs; the run goes on
        status(f"EP9M AVWAP: FAILED ({type(exc).__name__}), scan empty")
        return uni


def _with_exhaustion_gap(uni: pd.DataFrame, data_dir: Path, cfg, session) -> pd.DataFrame:
    """Exhaustion-gap short flags (EOD, log only). A problem leaves the scan empty."""
    from trading_os import exhaustion_gap

    try:
        out = exhaustion_gap.attach(uni, data_dir, cfg, session)
        status(f"Exhaustion gap: {int(out['exhaustion_gap'].sum())} flagged")
        return out
    except Exception as exc:  # noqa: BLE001 - one scan's inputs; the run goes on
        status(f"Exhaustion gap: FAILED ({type(exc).__name__}), scan empty")
        return uni


def _with_surf(uni: pd.DataFrame, data_dir: Path, cfg, session) -> pd.DataFrame:
    """Qullamaggie's MA-surf flags (EOD). A problem leaves the scan empty, never fails."""
    from trading_os import surf_live

    try:
        out = surf_live.attach(uni, data_dir, cfg, session)
        status(f"MA-surf: {int(out['ma_surf'].sum())} flagged")
        return out
    except Exception as exc:  # noqa: BLE001 - one scan's inputs; the run goes on
        status(f"MA-surf: FAILED ({type(exc).__name__}), scan empty")
        return uni


def _with_grades(results: dict, data_dir: Path, cfg, session, slot: str, extras, df) -> dict:
    """Study grades and the graded plans (SPEC §11.17). Auxiliary: a failure leaves the hits
    ungraded and the push as before."""
    from trading_os import grade_live

    if not cfg.grading["enabled"]:
        return results
    try:
        market = None
        if "breadth" in extras and len(extras["breadth"]):
            market = extras["breadth"].iloc[0].to_dict()
        account, rate = _account_and_rate(data_dir, cfg)
        today = enrich.todays_bars(df, session) if slot in ("eod", "ah") else None
        out = grade_live.add_grades(
            results,
            data_dir,
            cfg,
            session,
            slot,
            market,
            account,
            rate,
            fetch_details=tv.fetch_details,
            today=today,
        )
        counts: dict[str, int] = {}
        for hits in out.values():
            if "grade" in hits:
                for g, n in hits["grade"].value_counts().items():
                    counts[g] = counts.get(g, 0) + int(n)
        status(f"Grades: {dict(sorted(counts.items()))}")
        return out
    except Exception as exc:  # noqa: BLE001 - grades are extra; alerts still go out
        status(f"Grades: FAILED ({type(exc).__name__}), hits sent ungraded")
        return results


def _account_and_rate(data_dir: Path, cfg):
    """(account or None, units of the account currency per USD)."""
    account = sizing.load_account(data_dir)
    if account is None or account.currency == "USD":
        return account, 1.0
    symbol = cfg.sizing["fx_symbol"].format(currency=account.currency)
    rate = once_more(lambda: tv.fetch_fx(symbol), label="TradingView", wait_s=TV_RETRY_WAIT_S)
    return account, rate


def _with_breakout_levels(uni: pd.DataFrame, data_dir: Path, cfg, state, session) -> pd.DataFrame:
    """Pivot and order stop of the active BO-Watch names, from their latest EOD row."""
    names = watchlists.active(state, "bo_watch")
    max_runs = cfg.watchlists["bo_watch_stale_sessions"] + 1
    levels = store.breakout_levels(data_dir, session, names, max_runs)
    status(f"BO levels: {len(levels)} of {len(names)} BO-Watch names have a pivot")
    out = uni.drop(columns=[c for c in levels.columns if c != "ticker" and c in uni])
    return out.merge(levels, on="ticker", how="left")


def _index_quotes(cfg) -> dict:
    """SPY, QQQ (Nasdaq 100) and VIX for the market header. Auxiliary: a missing quote just
    drops its part of the line."""
    symbols = {
        "spy": cfg.context["spy_symbol"],
        "qqq": cfg.market_light["qqq"]["symbol"],
        "vix": cfg.context["vix_symbol"],
    }
    quotes = {}
    for name, symbol in symbols.items():
        try:
            quotes[name] = once_more(
                lambda s=symbol: tv.fetch_index(s),
                label="TradingView",
                wait_s=TV_RETRY_WAIT_S,
            )
        except Exception as exc:  # noqa: BLE001 - header extra only
            status(f"{name.upper()} quote: FAILED ({type(exc).__name__})")
    return quotes


EVENING_NOTE = "flagged last evening (16:50)"


def _flagged_last_evening(results: dict, data_dir: Path, cfg, session) -> dict:
    """EP 10:30 gaps the 16:50 after-hours check pushed the evening before get a note instead
    of a second buy. A hit tagged as a second signal (`second_signal`, Emil 13 Nov 2026) keeps
    its plan, at the tag's size."""
    hits = results.get("ep_am")
    if hits is None or hits.empty:
        return results
    previous = clock.previous_session(cfg.schedule, session)
    evening = store.pushed_in(data_dir, previous, "ah").get("ep_ah", set())
    flagged = hits["ticker"].isin(evening)
    if "second_tag" in hits:
        flagged &= hits["second_tag"].isna()
    status(f"EP 10:30: {int(flagged.sum())} flagged last evening")
    if not flagged.any():
        return results
    note = pd.Series(None, index=hits.index, dtype=object).mask(flagged, EVENING_NOTE)
    return {**results, "ep_am": hits.assign(seen_earlier=note)}


def _not_pushed_earlier(selected: dict, data_dir: Path, session, slot: str) -> dict:
    """A name goes out once per session: drop what the earlier intraday run already pushed."""
    earlier = store.pushed_in(data_dir, session, slot)
    out = {n: hits[~hits["ticker"].isin(earlier.get(n, set()))] for n, hits in selected.items()}
    repeats = sum(len(selected[n]) - len(out[n]) for n in selected)
    status(f"Push: {repeats} already sent at 10:15, skipped")
    return out


def _with_cats(results: dict, data_dir: Path, cfg, session) -> dict:
    """Add the CATS ranking column (SPEC §6.3) to the configured weekly lists."""
    rules = cfg.cats
    growth = set()
    for name in ("growth_bucket_1", "growth_bucket_2"):
        if name in results:
            growth |= set(results[name]["ticker"])
    window = clock.sessions_back(cfg.schedule, session, rules["recent_signal_sessions"])
    recent = cats.recent_signal_tickers(
        outcomes.load_candidates(data_dir), list(rules["recent_signal_scans"]), window
    )
    out = dict(results)
    for name in rules["apply_to"]:
        if name in out:
            out[name] = cats.add_cats(out[name], growth, recent, rules)
    return out


def _with_context(results: dict, selected: dict, cfg, session) -> tuple[dict, dict]:
    """Facts behind the top pushed EPs and breakouts. Auxiliary: never fails the run."""
    conf = cfg.context
    names = [
        n
        for n, hits in selected.items()
        if n in (*context.EP_SCANS, *context.BREAKOUT_SCANS) and len(hits)
    ]
    if not names:
        return results, selected
    try:
        tops = {
            n: selected[n][~notify.partial_rows(selected[n])].head(conf["max_per_scan"])
            for n in names
        }
        tops = {n: top for n, top in tops.items() if len(top)}
        symbols = sorted({t for top in tops.values() for t in top.get("tv_ticker", [])})
        details = once_more(
            lambda: tv.fetch_details(symbols, list(context.DETAIL_FIELDS)),
            label="TradingView",
            wait_s=TV_RETRY_WAIT_S,
        )
        details = context.growth_columns(details.rename(columns=context.DETAIL_FIELDS))
        news = _news_lookup(cfg, session)
        out_results, out_selected = dict(results), dict(selected)
        for name, top in tops.items():
            facts = context.add_context(
                top,
                details,
                news if name in context.EP_SCANS else None,
                premarket=name in context.PREMARKET_SCANS,
            )
            extra = [c for c in (*context.CONTEXT_COLUMNS, "ctx_done") if c in facts]
            by_ticker = facts.set_index("ticker")[extra]
            for frame_map in (out_results, out_selected):
                frame = frame_map[name]
                for column in extra:
                    frame = frame.assign(**{column: frame["ticker"].map(by_ticker[column])})
                frame_map[name] = frame
        status("Context: added")
        return out_results, out_selected
    except Exception as exc:  # noqa: BLE001 - alerts still go out, just without the facts
        status(f"Context: FAILED ({type(exc).__name__}), alerts sent without it")
        return results, selected


def _news_lookup(cfg, session):
    """Latest fresh headline per ticker from Massive, capped per run; None without a key."""
    key = os.environ.get("MASSIVE_API_KEY", "")
    if not key:
        return None
    from trading_os.massive import MassiveClient, RateLimiter

    client = MassiveClient(
        key, cfg.history["massive_base_url"], RateLimiter(cfg.history["calls_per_minute"])
    )
    conf, cache = cfg.context, {}
    # Back to the start of the previous session day (ET) at least, so a Monday run still
    # sees Friday's after-close news.
    previous = clock.previous_session(cfg.schedule, session)
    since_previous = pd.Timestamp(previous).tz_localize(cfg.schedule.timezone)
    recent = pd.Timestamp.now(tz="UTC") - pd.Timedelta(hours=conf["news_max_age_hours"])
    cutoff = min(recent, since_previous)

    def lookup(ticker: str):
        if ticker in cache:
            return cache[ticker]
        if len(cache) >= conf["news_max_tickers"]:
            return None
        try:
            items = client.news(ticker, limit=3)
        except requests.RequestException:
            items = []
        fresh = [
            i
            for i in items
            if i.get("published_utc") and pd.Timestamp(i["published_utc"]) >= cutoff
        ]
        cache[ticker] = fresh[0] if fresh else None
        return cache[ticker]

    return lookup


def _with_sizing(results: dict, data_dir: Path, cfg) -> dict:
    """Entry / stop / shares for every hit of the scans with a rule. The account is private
    (data repo settings/account.yaml) and no amount is ever printed."""
    account = sizing.load_account(data_dir)
    if account is None:
        status("Sizing: no settings/account.yaml in the data repo, skipped")
        return results
    rate = 1.0
    if account.currency != "USD":
        symbol = cfg.sizing["fx_symbol"].format(currency=account.currency)
        try:
            rate = once_more(
                lambda: tv.fetch_fx(symbol), label="TradingView", wait_s=TV_RETRY_WAIT_S
            )
        except Exception as exc:  # noqa: BLE001 - alerts still go out, just without sizes
            status(f"Sizing: FAILED to get the exchange rate ({type(exc).__name__}), skipped")
            return results
    planned = sizing.add_plans(results, cfg.sizing, account, rate)
    for name, hits in planned.items():
        if "plan_shares" in hits:
            planned[name] = hits.assign(plan_fx_rate=rate)
    status("Sizing: added")
    return planned


def _zweig(data_dir: Path, cfg, session) -> dict:
    """The Zweig breadth thrust's columns (`zweig`). A note: a problem leaves them out."""
    try:
        out = zweig.today(data_dir, cfg, session, tv.count_nyse(True), tv.count_nyse(False))
        status("Zweig breadth thrust: saved")
        return out
    except Exception as exc:  # noqa: BLE001
        status(f"Zweig breadth thrust: FAILED ({type(exc).__name__}), left out")
        return {}


def _with_zweig(results: dict, data_dir: Path, session, slot: str, extras: dict) -> dict:
    """Sessions since the last Zweig signal on the hits of our setups: today's row at the close
    and after it, else the last close's. Saved only."""
    try:
        if "breadth" in extras and len(extras["breadth"]):
            row = extras["breadth"].iloc[0].to_dict()
        else:
            until = session + dt.timedelta(days=1) if slot == "ah" else session
            row = breadth.latest_eod_row(data_dir, until)
        return zweig.attach(results, row)
    except Exception as exc:  # noqa: BLE001
        status(f"Zweig mark: FAILED ({type(exc).__name__}), left out")
        return results


def _breadth_and_light(data_dir: Path, cfg, session, slot: str, uni: pd.DataFrame):
    """(extras, the report's header, the push's head). EOD: today's breadth row and lines.
    Pre-market: the light for today, last close's breadth and the pre-market movers. Weekly:
    the Sunday scan count. The header ends with the market heat lines (`heat`); the push
    keeps only the Light, the heat and QQQ against its averages (Emil, 23 Oct 2026)."""
    stats = heat.load(data_dir)
    if slot == "weekly":
        count = breadth.scan_count(uni, cfg)
        field = cfg.market_light["scan_count"]["avg_volume_field"]
        status("Market Light scan count: saved")
        frame = pd.DataFrame([{"scan_count": count, "avg_volume_field": field}])
        return (
            {"market_light_count": frame},
            heat.push_lines(stats, count),
            heat.short_line(stats, count),
        )
    if slot not in ("eod", "pm") or not cfg.scans["breadth"].enabled:
        return {}, [], []
    qqq = once_more(
        lambda: tv.fetch_quote(cfg.market_light["qqq"]["symbol"]),
        label="TradingView",
        wait_s=TV_RETRY_WAIT_S,
    )
    indexes = breadth.index_fields(_index_quotes(cfg))
    if slot == "pm":
        last = breadth.latest_eod_row(data_dir, session)
        pm_row = {**breadth.premarket_row(uni, qqq, cfg, session, last), **indexes}
        if last and not pm_row.get("qqq_light"):  # an EOD row from before the QQQ light
            try:
                pm_row["qqq_light"] = breadth.qqq_light_from_bars(
                    data_dir,
                    cfg.schedule,
                    pm_row["last_eod_session"],
                    cfg.market_light["qqq"]["symbol"],
                    cfg.market_light["qqq"]["slope_lookback"],
                )
            except Exception:  # noqa: BLE001 - the light shows n/a
                pm_row["qqq_light"] = None
        status("Pre-market breadth: saved")
        lines = breadth.premarket_lines(pm_row, last)
        light, *qqq_ma = breadth.short_lines(pm_row, breadth.premarket_suffix(pm_row), last)
        head = [light, *heat.short_line(stats, pm_row.get("scan_count")), *qqq_ma]
        count = pm_row.get("scan_count")
        return {"breadth_pm": pd.DataFrame([pm_row])}, lines + heat.push_lines(stats, count), head
    row = {**breadth.breadth_row(uni, qqq, cfg, data_dir, session), **indexes}
    row.update(_zweig(data_dir, cfg, session))
    status(f"Breadth: saved ({row['ratio_days_available']} of 10 days for the ratios)")
    status("Market Light: " + ("computed" if row["light"] else "waiting for inputs"))
    lines = breadth.push_lines(row) + zweig.short_line(row)
    lines += heat.push_lines(stats, row.get("scan_count"))
    light, *qqq_ma = breadth.short_lines(row)
    head = [light, *heat.short_line(stats, row.get("scan_count")), *zweig.short_line(row), *qqq_ma]
    return {"breadth": pd.DataFrame([row])}, lines, head


def _epstudy(cfg, candidates: pd.DataFrame) -> None:
    """Phase 3 Breakout Log rows. Off unless configured; never fails the run."""
    conf = cfg.epstudy
    secret = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "")
    if not conf["enabled"]:
        return
    if not conf["sheet_id"] or not secret:
        status("EPStudy: enabled but sheet_id or GOOGLE_SERVICE_ACCOUNT_JSON missing, skipped")
        return
    try:
        columns = list(conf["columns"])
        rows = epstudy.rows_for(candidates, conf["scans"], columns)
        http = epstudy.session_from_secret(secret)
        added = epstudy.append_new(http, conf["sheet_id"], conf["worksheet"], columns, rows)
        status(f"EPStudy: {added} rows appended")
    except Exception as exc:  # noqa: BLE001 - auxiliary; the data is already saved
        status(f"EPStudy: FAILED ({type(exc).__name__}), run data unaffected")


def _stats(data_dir: Path, cfg, session, path: Path) -> None:
    """Weekly outcome statistics. Auxiliary: a problem never fails the run."""
    try:
        found = stats.load_outcomes(data_dir)
        table = stats.summarize(outcomes.load_candidates(data_dir), found, cfg.stats["min_signals"])
        text = stats.to_markdown(table, session, len(found), cfg.stats["min_signals"])
        status("Stats: saved" if report.write(path, text) else "Stats: already exists")
    except Exception as exc:  # noqa: BLE001 - auxiliary; the data is already saved
        status(f"Stats: FAILED ({type(exc).__name__}), run data unaffected")


def _report(ctx, cfg, results, selected, header, drawn, path: Path) -> None:
    """The run's Markdown report. Like charts, a problem here never fails the run."""
    try:
        text = report.build(
            ctx, results, selected, header, drawn, path, cfg.report["max_rows_per_scan"]
        )
        status("Report: saved" if report.write(path, text) else "Report: already exists")
    except Exception as exc:  # noqa: BLE001 - auxiliary; the data is already saved
        status(f"Report: FAILED ({type(exc).__name__}), run data unaffected")


def _charts(charts_dir: Path, data_dir: Path, cfg, session, slot: str, selected, df) -> dict:
    """Before-shot PNGs for the pushed candidates. A chart problem never fails the run."""
    try:
        sessions = cfg.charts["sessions"] + max(charts.MA_COLORS)
        past = clock.sessions_back(cfg.schedule, session, sessions)
        bars = history.load_bars(data_dir, [s for s in past if s != session])
        if slot in ("eod", *INTRADAY_SLOTS):  # today's bar comes from this run
            bars = pd.concat([bars, enrich.todays_bars(df, session)], ignore_index=True)
        drawn = charts.draw_for_run(
            charts_dir, session, slot, selected, bars, cfg.charts["sessions"]
        )
        status(f"Charts: {len(drawn)} saved")
        return drawn
    except Exception as exc:  # noqa: BLE001 - charts are auxiliary; the data is already saved
        status(f"Charts: FAILED ({type(exc).__name__}), run data unaffected")
        return {}


def main(slot: str, label: str, description: str, argv: list[str] | None = None) -> int:
    args = parse_args(description, argv)
    return run_guarded(lambda: run(slot, label, args), Path(args.data_dir) / "logs", label)
