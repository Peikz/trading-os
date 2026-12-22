"""Monthly live check (Emil, 21 Oct 2026): how the live A+ / A / B signals did by their study plan,
against the history each grade carried, and how Emil's own trades did against the plan of the
signal they came from. Writes `docs/live-tracking/<date>.md` in the data repo (private) and
pushes one summary. Public logs: counts only.

uv run python scripts/live_check.py --data-dir ../trading-os-data --no-push
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
from pathlib import Path

import pandas as pd

from trading_os import clock, dashboard, history, notify, outcomes, report, rule_check
from trading_os import live_tracking as lt
from trading_os.config import load_config
from trading_os.logsafe import run_guarded, status

LOOKBACK = 400  # sessions of daily bars searched for the live signals' paths


def table_md(df: pd.DataFrame, cols: list[str]) -> list[str]:
    def cell(v):
        if isinstance(v, float):
            return "" if v != v else f"{v:+.2f}" if abs(v) < 100 else f"{v:,.0f}"
        return str(v)

    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    out += ["| " + " | ".join(cell(r[c]) for c in cols) + " |" for r in df.to_dict("records")]
    return out


def rules_summary(data_dir: Path, cfg, today: dt.date, cands: pd.DataFrame) -> dict:
    """Your journal trades against the rules (`rule_check.summary`)."""
    trades = [dashboard.latest_journal(data_dir), dashboard.latest_positions(data_dir)]
    days = [pd.Timestamp(d).date() for t in trades if len(t) for d in t["entry_date"]]
    bars = pd.DataFrame(columns=["ticker", "session_date"])
    if days:
        start = min(days) - dt.timedelta(days=60)  # the 20-day MA before the first entry
        bars = history.load_bars(data_dir, clock.sessions_between(cfg.schedule, start, today))
    rows = rule_check.checks(
        data_dir, cfg, lambda t: bars[bars["ticker"] == t], today, candidates=cands
    )
    return rule_check.summary(rows)


def build(data_dir: Path, today: dt.date) -> tuple[list[str], list[str], dict]:
    """(report lines, push lines, counts)."""
    cfg = load_config()
    cands = outcomes.load_candidates(data_dir)
    live = cands[cands["grade"].isin(lt.LIVE_GRADES)] if "grade" in cands else cands.iloc[0:0]
    bsig = lt.basket_signals(cands)  # live + the heavily shorted A+ / A, for the paper basket
    head = [f"# Live check, {today:%d %B %Y}", ""]
    rules = rules_summary(data_dir, cfg, today, cands)
    if live.empty:
        line = "No live A+ / A / B signals yet."
        return (
            [*head, line, "", *rule_check.report_lines(rules)],
            [line, rule_check.summary_line(rules)],
            {"signals": 0, "rule_checked": rules["closed"]},
        )
    back = clock.sessions_back(cfg.schedule, today, LOOKBACK)
    first = next((i for i, s in enumerate(back) if s >= min(bsig["session_date"])), len(back))
    sessions = back[max(0, first - lt.MA_SESSIONS) :]  # the 20-day MA from the first signal
    all_bars = history.load_bars(data_dir, sessions)
    bars = all_bars[all_bars["ticker"].isin(set(live["ticker"]))]
    res = lt.plan_results(live, bars, lt.exit_rules(cfg.grading))
    table = lt.compare(res)
    trades = dashboard.latest_journal(data_dir)
    if not trades.empty and "r_multiple" in trades:
        trades = trades.dropna(subset=["r_multiple"])
    gaps = lt.execution(res, trades, sessions)
    labels = report.SCAN_LABELS | {"ep": "EP", "ep9m": "EP9M", "luk_avwap_flush": "Luk flush"}
    pushes = lt.push_lines(table, labels)
    bbars = all_bars[all_bars["ticker"].isin(set(bsig["ticker"]))]
    bres = (
        res if len(bsig) == len(live) else lt.plan_results(bsig, bbars, lt.exit_rules(cfg.grading))
    )
    basket = lt.basket_results(bres, bbars)
    bsum = lt.basket_summary(basket, res)
    mean = "" if bsum["mean_pct"] != bsum["mean_pct"] else f" {bsum['mean_pct']:+.1f} %"
    pushes.append(
        f"A+ basket (paper) · {bsum['closed']} closed{mean} (study +{lt.BASKET_STUDY_MEAN_PCT} %)"
        f" · {bsum['verdict']}"
    )
    if len(gaps):
        pushes.append(
            f"Your trades: {len(gaps)} matched · you {gaps['your_r'].mean():+.2f}R vs plan "
            f"{gaps['plan_r'].mean():+.2f}R"
        )
    pushes.append(rule_check.summary_line(rules))
    lines = [
        *head,
        "How the live A+ / A / B signals did by their study plan (bought at the plan's price, "
        "out at the stop or at the close after the plan's sessions, net of the study's cost; "
        "MA-surf: a buy-stop at the pivot the next session, no trade when it doesn't fill, out "
        "at the stop or the first close under the 20-day MA), against "
        "the history each grade carried. 'Below the study' needs at least "
        f"{lt.MIN_TRADES} closed trades and both the mean R and the win rate clearly under the "
        "study's. Facts, not advice.",
        "",
        "## Per grade",
        "",
        *table_md(
            table,
            [
                "grade_strategy",
                "entry_rule",
                "grade",
                "closed",
                "open",
                "not_filled",
                "live_mean_r",
                "live_win_pct",
                "study_mean_r",
                "study_win_pct",
                "verdict",
            ],
        ),  # fmt: skip
        "",
        "## By IBD market state (tracked, not a rule)",
        "",
        "In the 2016-26 study MA-surf A and EP9M A+ did better in an IBD uptrend than in a "
        "correction, but that was found with both periods in view. This split decides it.",
        "",
        *table_md(
            lt.by_market(res),
            ["grade_strategy", "grade", "ibd_state", "closed", "live_mean_r", "live_win_pct"],
        ),
        "",
        "## By float (tracked, not a rule)",
        "",
        "In the 2016-26 study small floats (under $300M) were weaker in 2022-26 but not in "
        "2016-21 (research doc, 12 Nov). This split shows which way it goes now. Float = "
        "TradingView float shares x the price at the signal.",
        "",
        *table_md(
            lt.by_float(res),
            ["grade_strategy", "grade", "float_band", "closed", "live_mean_r", "live_win_pct"],
        ),
        "",
        "## A+ basket, on paper",
        "",
        f"Every EP / EP9M A+ and Luk flush A at {lt.BASKET_SIZE_PCT:g} % of the account, no price "
        "stop: sold at the close of session 10, 21 or 42 after the entry when that close is under "
        "the entry price, or at the first close under the entry day's low; a stock up "
        f"{lt.BASKET_RUN_GAIN:.0%}+ at session 21 runs to {lt.BASKET_RUN_HOLD} sessions (out at "
        "63, "
        "84 or 105 under its session-21 close); otherwise out after "
        f"{lt.BASKET_HOLD} sessions. A later signal on a held stock is "
        "skipped. Heavily shorted A+ / A (graded C for the 1-ADR plans) are in the basket, as in "
        "the study. Net of the study's cost + 0.10 %. Tracked because it beat random stocks in "
        "every year of 2016-26 but not on 2010-15 (data repo docs/research/"
        "2026-11-05-hold-longer-and-basket.md). A paper plan, not a buy signal.",
        "",
        f"- Closed: {bsum['closed']}, open: {bsum['open']}",
        f"- Mean net % a trade: {bsum['mean_pct']:+.1f} % (study 2022-26: "
        f"+{lt.BASKET_STUDY_MEAN_PCT} %), win rate {bsum['win_pct']:.0f} % (study "
        f"{lt.BASKET_STUDY_WIN_PCT} %)",
        f"- Verdict: {bsum['verdict']}",
        f"- Same signals in % of the account, closed trades: basket {bsum['account_pct']:+.1f} %, "
        f"today's plans {bsum['plans_account_pct']:+.1f} % (1 % / 0.75 % risk, before caps)",
        "",
        *(
            table_md(
                basket.sort_values("session_date"),
                [
                    "session_date",
                    "ticker",
                    "grade_strategy",
                    "entry",
                    "status",
                    "sessions",
                    "net_pct",
                ],
            )
            if len(basket)
            else ["No basket trades yet."]
        ),
        "",
        "## Your trades against the plan",
        "",
        *(
            table_md(
                gaps,
                ["ticker", "signal_session", "grade", "entry_rule", "plan_r", "your_r", "gap_r"],
            )
            if len(gaps)
            else ["No closed journal trades matched to a live A+ / A / B signal yet."]
        ),
        "",
        *rule_check.report_lines(rules),
        "## Every live signal",
        "",
        *table_md(
            res.sort_values("session_date"),
            [
                "session_date",
                "ticker",
                "grade_strategy",
                "entry_rule",
                "grade",
                "entry",
                "stop",
                "status",
                "sessions",
                "r_net",
            ],
        ),  # fmt: skip
    ]
    counts = {
        "signals": len(res),
        "closed": int((res["status"] == "closed").sum()),
        "open": int((res["status"] == "open").sum()),
        "matched_trades": len(gaps),
        "below_study": int((table["verdict"] == "below the study").sum()),
        "basket_closed": bsum["closed"],
        "rule_checked": rules["closed"],
    }
    return lines, pushes, counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data-dir", type=Path, default=os.environ.get("DATA_DIR"))
    parser.add_argument("--no-push", action="store_true")
    args = parser.parse_args(argv)
    if args.data_dir is None:
        parser.error("--data-dir or DATA_DIR is required")

    def run() -> int:
        today = clock.ny_time(load_config().schedule, dt.datetime.now(dt.UTC)).date()
        lines, pushes, counts = build(args.data_dir, today)
        out = args.data_dir / "docs" / "live-tracking" / f"{today.isoformat()}.md"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text("\n".join(lines) + "\n", encoding="utf-8")
        status("Live check: " + ", ".join(f"{k} {v}" for k, v in counts.items()))
        topic = os.environ.get("NTFY_TOPIC", "")
        if not args.no_push and topic:
            cfg = load_config()
            message = notify.Message(f"Trading OS · live check {today:%d %b}", "\n".join(pushes))
            notify.push_all(cfg.notify["server"], topic, message)  # logs each channel's status
        return 0

    return run_guarded(run, args.data_dir / "logs", "live-check")


if __name__ == "__main__":
    raise SystemExit(main())
