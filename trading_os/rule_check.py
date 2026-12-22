"""Rule check on your real trades (Emil, 22 Dec 2026): did the trade follow the rules, and if
not, why. LOCAL USE ONLY: journal content stays in the private data repo, never in this public
repo or its logs.

For each journal trade the code fills in what it can check and you confirm yes or no, with a
reason. Each item is `ok`, `differs` or `unknown` (cannot be checked, never counted as ok);
nothing is guessed. The items are worked out again each time from the fills, your logged stop,
the signal as it was saved on its day (grade, entry rule, stop, planned risk, holding period)
and the daily bars. The kind of exit (hold or trail) comes from today's config.

Only your answer is stored: append-only rows under data/journal/rule_checks/, the newest one
per trade counts. A trade with no signal is "no signal found", not a broken rule: you decide.
"""

from __future__ import annotations

import datetime as dt
import math
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import pandas as pd

from trading_os import clock, dashboard, journal, live_tracking, manage, notify, outcomes, report
from trading_os.store import PARQUET_OPTIONS, unique_stamp

OK, DIFFERS, UNKNOWN = "ok", "differs", "unknown"
ITEMS = ("signal", "grade", "entry_day", "entry_time", "stop", "size", "exit")
ITEM_NAMES = {
    "signal": "Signal that day",
    "grade": "Grade",
    "entry_day": "Entry day",
    "entry_time": "Entry time",
    "stop": "Stop",
    "size": "Size",
    "exit": "Exit",
}
# Fills carry no time of day, so this item never decides the proposed answer.
NOT_DECIDING = ("entry_time",)
RISK_TOLERANCE = 0.20  # your risk / the plan's, and your stop distance / the plan's: 1 ± this
SAME_STOP_PCT = 0.5  # your stop this close to the plan's stop price is the plan's stop
MIN_SPLIT = 20  # closed trades on each side before results are split by followed or not
REASONS = {
    "plan": "Followed the plan",
    "timing": "Bought early or late",
    "size": "Sized it differently",
    "stop": "Different or moved stop",
    "sold_early": "Sold early",
    "held_on": "Held too long",
    "own_idea": "Not one of my setups",
    "mistake": "Mistake or emotion",
    "bad_data": "The data is wrong or missing",
    "other": "Other",
}
ANSWERS = ("yes", "no", "unclear")
COLUMNS = [
    "saved_ts",
    "trade_id",
    "ticker",
    "direction",
    "entry_date",
    "followed",
    "reason",
    "note",
    "proposed",
]
SHORT_SCANS = manage.COVER_SETUPS
_GRADE_ORDER = {g: i for i, g in enumerate(live_tracking.LIVE_GRADES)} | {"C": 10}


def _day(value: Any) -> dt.date | None:
    if value is None or (not isinstance(value, str) and pd.isna(value)):
        return None
    return pd.Timestamp(value).date()


def _num(value: Any) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return math.nan
    return v


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _item(name: str, status: str, reason: str) -> dict[str, str]:
    return {"item": name, "label": ITEM_NAMES[name], "status": status, "reason": reason}


def match_signal(
    trade: Mapping[str, Any], candidates: pd.DataFrame, sessions: list[dt.date], lookback: int
) -> dict[str, Any] | None:
    """The signal the trade came from: same stock and side, from the last `lookback` sessions
    up to the entry. Preferred: its plan bought on your entry day, then the best grade, pushed,
    newest. None when there is none."""
    if candidates.empty:
        return None
    entry_day = _day(trade["entry_date"])
    window = [s for s in sessions if s <= entry_day][-lookback:]
    pool = candidates[
        (candidates["ticker"] == trade["ticker"]) & candidates["session_date"].isin(window)
    ]
    short = trade.get("direction") == "short"
    pool = pool[pool["scan"].isin(SHORT_SCANS) == short]
    if pool.empty:
        return None

    def key(row: Mapping[str, Any]) -> tuple:
        planned = live_tracking.entry_session(
            row["session_date"], _text(row.get("grade_entry_rule")), sessions
        )
        pushed = row.get("pushed")
        return (
            planned != entry_day,
            _GRADE_ORDER.get(_text(row.get("grade")), 20),
            not (pd.notna(pushed) and bool(pushed)),
            -row["session_date"].toordinal(),
        )

    return min(pool.to_dict("records"), key=key)


def _entry_items(trade, signal, sessions) -> list[dict[str, str]]:
    rule = _text(signal.get("grade_entry_rule"))
    planned = live_tracking.entry_session(signal["session_date"], rule, sessions) if rule else None
    bought = _day(trade["entry_date"])
    if planned is None:
        day = _item("entry_day", UNKNOWN, "The signal has no saved entry rule.")
    elif planned == bought:
        day = _item("entry_day", OK, f"Bought on the plan's day, {planned}.")
    else:
        day = _item("entry_day", DIFFERS, f"Bought {bought}; the plan's day was {planned}.")
    window = notify.ENTRY_TEXT.get(rule)
    want = f" The plan: {window}." if window else ""
    return [day, _item("entry_time", UNKNOWN, f"Fills carry no time of day.{want}")]


def _stop_item(trade, signal, own_stop: float) -> dict[str, str]:
    plan_stop = _num(signal.get("grade_stop"))
    if math.isnan(plan_stop):
        plan_stop = _num(signal.get("plan_stop"))
    if math.isnan(own_stop):
        return _item("stop", UNKNOWN, "You logged no stop of your own for this trade.")
    sign = 1 if trade.get("direction") == "long" else -1
    entry = _num(trade["entry_avg"])
    if (entry - own_stop) * sign <= 0:
        return _item("stop", DIFFERS, "Your stop is on the winning side of your entry.")
    if math.isnan(plan_stop):
        return _item("stop", UNKNOWN, "The signal has no saved stop.")
    if abs(own_stop / plan_stop - 1) * 100 <= SAME_STOP_PCT:
        return _item("stop", OK, "Your stop is the plan's stop.")
    plan_entry = _num(signal.get("plan_entry"))
    planned = (plan_entry - plan_stop) * sign
    if not planned > 0:
        return _item("stop", UNKNOWN, "The signal has no saved entry to measure its stop from.")
    ratio = (entry - own_stop) * sign / planned
    if abs(ratio - 1) <= RISK_TOLERANCE:
        return _item("stop", OK, f"Your stop distance is {ratio:.2f} x the plan's.")
    wider = "wider" if ratio > 1 else "tighter"
    return _item("stop", DIFFERS, f"Your stop was {wider}: {ratio:.2f} x the plan's distance.")


def _size_item(trade, signal, own_stop: float) -> dict[str, str]:
    planned = _num(signal.get("plan_risk_usd"))
    if not planned > 0:
        return _item("size", UNKNOWN, "The signal has no saved planned risk.")
    sign = 1 if trade.get("direction") == "long" else -1
    per_share = (_num(trade["entry_avg"]) - own_stop) * sign
    if not per_share > 0:
        return _item("size", UNKNOWN, "Your risk needs your own stop under the entry.")
    ratio = per_share * _num(trade["quantity"]) / planned
    if abs(ratio - 1) <= RISK_TOLERANCE:
        return _item("size", OK, f"Your risk was {ratio:.2f} x the plan's.")
    more = "more" if ratio > 1 else "less"
    return _item("size", DIFFERS, f"You risked {more} than planned: {ratio:.2f} x.")


def _exit_item(
    trade, signal, grading, sessions, bars: pd.DataFrame | None, is_open: bool, today: dt.date
) -> dict[str, str]:
    """Your exit against the plan's, on daily bars: the plan's stop, then `hold` sessions from
    your entry day, or the first close under the 20-day MA (sold that day or the next)."""

    def unknown(why: str) -> dict[str, str]:
        return _item("exit", UNKNOWN, why)

    stop = _num(signal.get("grade_stop"))
    if math.isnan(stop):
        stop = _num(signal.get("plan_stop"))
    if trade.get("direction") != "long":
        return unknown("The short exit rule is not checked yet.")
    entry, bought = _num(trade["entry_avg"]), _day(trade["entry_date"])
    if not stop < entry:
        return unknown("No plan stop under your entry.")
    exits = live_tracking.exit_rules(grading)
    trail = exits.get(signal.get("grade_strategy")) == "trail_ma20"
    hold = live_tracking.TRAIL_SESSIONS if trail else _num(signal.get("grade_hold_sessions"))
    if math.isnan(hold):
        return unknown("The signal has no saved holding period.")
    if bars is None or bars.empty:
        return unknown("No daily bars for this stock.")
    bars = bars.assign(session_date=pd.to_datetime(bars["session_date"]).dt.date)
    bars = bars.drop_duplicates("session_date").sort_values("session_date")
    bars = bars.set_index("session_date")
    bars = bars.assign(ma20=bars["close"].rolling(live_tracking.MA_SESSIONS).mean())
    first_out = _day(trade.get("first_exit_date")) or _day(trade.get("exit_date"))
    last_out = None if is_open else _day(trade.get("exit_date"))
    if first_out is not None and first_out <= bought:
        if bought not in bars.index:
            return unknown("No daily bar for the entry day.")
        if _num(bars.loc[bought, "low"]) <= stop:
            return unknown("Sold on the entry day, which also reached the stop: order unknown.")
        return _item("exit", DIFFERS, "Sold on the entry day without the stop being reached.")
    path = bars[bars.index > bought]
    result = live_tracking.play_out(entry, stop, int(hold), path, trail)
    due = path.index[result["sessions"] - 1] if result["status"] == "closed" else None
    newest = bars.index[-1]
    upto = due or (first_out if first_out else newest)
    if any(s not in path.index for s in sessions if bought < s <= min(upto, newest)):
        return unknown("Daily bars are missing for part of the trade.")
    if trail and _trail_needs_ma(path, due, upto):
        return unknown("Too few daily bars for the 20-day MA.")
    if due is None:
        if first_out is not None:
            if first_out > newest:
                return unknown("Daily bars stop before your exit.")
            return _item("exit", DIFFERS, f"Sold {first_out}, before the plan had an exit.")
        if not len(path):
            return unknown("No daily bar after the entry day yet.")
        return _item("exit", OK, f"Nothing due up to {newest} (still open).")
    last_ok = due
    if trail and result["exit"] == _num(path.loc[due, "close"]):  # a close: sell next day too
        later = [s for s in sessions if s > due]
        last_ok = later[0] if later else due
    if first_out is not None and first_out < due:
        return _item("exit", DIFFERS, f"Sold {first_out}, before the plan's exit on {due}.")
    if last_out is not None:
        if last_out > last_ok:
            return _item("exit", DIFFERS, f"Held to {last_out}; the plan was out {due}.")
        return _item("exit", OK, f"Out on the plan's exit day, {last_out}.")
    if today > last_ok:
        return _item("exit", DIFFERS, f"Still open; the plan was out {due}.")
    return _item("exit", OK, f"The plan's exit is {due} (still open).")


def _trail_needs_ma(path: pd.DataFrame, due: dt.date | None, upto: dt.date) -> bool:
    """A trail can only be read where the 20-day MA exists."""
    used = path[path.index <= (due or upto)]
    return bool(used["ma20"].isna().any())


def check(
    trade: Mapping[str, Any],
    signal: Mapping[str, Any] | None,
    grading: Mapping[str, Any],
    sessions: list[dt.date],
    bars: pd.DataFrame | None,
    own_stop: float | None,
    today: dt.date,
    is_open: bool = False,
    had_scans: bool = True,
) -> list[dict[str, str]]:
    """The items of one trade. `signal`: `match_signal`'s row; `sessions`: trading days, oldest
    first; `bars`: the stock's daily bars; `own_stop`: the stop you logged (never the signal's);
    `had_scans`: whether scans were saved on the days before the entry."""
    if signal is None:
        why = (
            "No signal found in the scans of the days before."
            if had_scans
            else "No scan data saved for those days."
        )
        first = _item("signal", UNKNOWN, why)
        rest = [_item(n, UNKNOWN, "No signal to compare with.") for n in ITEMS[1:]]
        return [first, *rest]
    scan = report.SCAN_LABELS.get(signal["scan"], signal["scan"])
    found = _item("signal", OK, f"{scan} signal of {signal['session_date']}.")
    grade = _text(signal.get("grade"))
    if grade == "C":
        graded = _item("grade", DIFFERS, "Graded C when the signal was saved: not a buy.")
        rest = [_item(n, UNKNOWN, "A C signal has no buy plan.") for n in ITEMS[2:]]
        return [found, graded, *rest]
    if grade not in live_tracking.LIVE_GRADES:
        graded = _item("grade", UNKNOWN, "The signal was saved without a grade.")
    else:
        graded = _item("grade", OK, f"Graded {grade} when the signal was saved.")
    stop = _num(own_stop)
    return [
        found,
        graded,
        *_entry_items(trade, signal, sessions),
        _stop_item(trade, signal, stop),
        _size_item(trade, signal, stop),
        _exit_item(trade, signal, grading, sessions, bars, is_open, today),
    ]


def propose(items: list[dict[str, str]]) -> str:
    """'no' when anything differs, 'yes' when every deciding item is ok, else 'unclear'."""
    if any(i["status"] == DIFFERS for i in items):
        return "no"
    if all(i["status"] == OK for i in items if i["item"] not in NOT_DECIDING):
        return "yes"
    return "unclear"


def folder(data_dir: Path) -> Path:
    return Path(data_dir) / "data" / "journal" / "rule_checks"


def save_answer(
    data_dir: Path,
    trade: Mapping[str, Any],
    followed: bool,
    reason: str = "",
    note: str = "",
    proposed: str = "unclear",
) -> Path:
    """Your answer for one trade. Appends a row; earlier answers are kept."""
    reason = reason or ("plan" if followed else "")
    if reason not in REASONS:
        raise ValueError("pick a reason from the list")
    stamp = unique_stamp()
    row = {
        "saved_ts": stamp,
        "trade_id": str(trade["trade_id"]),
        "ticker": trade["ticker"],
        "direction": trade["direction"],
        "entry_date": _day(trade["entry_date"]),
        "followed": bool(followed),
        "reason": reason,
        "note": note.strip(),
        "proposed": proposed,
    }
    out = folder(data_dir) / str(stamp.year)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{stamp:%Y%m%dT%H%M%S%f}.parquet"
    pd.DataFrame([row], columns=COLUMNS).to_parquet(path, **PARQUET_OPTIONS)
    return path


def load_answers(data_dir: Path) -> pd.DataFrame:
    """Every saved answer, oldest first."""
    files = sorted(folder(data_dir).glob("*/*.parquet"))
    if not files:
        return pd.DataFrame(columns=COLUMNS)
    rows = pd.concat([pd.read_parquet(f) for f in files], ignore_index=True)
    rows["entry_date"] = pd.to_datetime(rows["entry_date"]).dt.date
    return rows.sort_values("saved_ts", kind="stable").reset_index(drop=True)


def answers_for(trades: list[Mapping[str, Any]], saved: pd.DataFrame) -> dict[str, dict]:
    """trade_id -> its newest answer. A trade's id changes when a broker fill replaces a
    hand-logged one, so an answer for an id that is gone follows the stock, side and entry day
    when only one trade matches."""
    if saved.empty:
        return {}
    ids = {str(t["trade_id"]) for t in trades}
    keys: dict[tuple, list[str]] = {}
    for t in trades:
        key = (t["ticker"], t["direction"], _day(t["entry_date"]))
        keys.setdefault(key, []).append(str(t["trade_id"]))
    out: dict[str, dict] = {}
    for row in saved.to_dict("records"):
        target = row["trade_id"]
        if target not in ids:
            same = keys.get((row["ticker"], row["direction"], row["entry_date"]), [])
            if len(same) != 1:
                continue
            target = same[0]
        out[target] = row
    return out


def checks(
    data_dir: Path,
    cfg,
    bars: Callable[[str], pd.DataFrame],
    today: dt.date,
    candidates: pd.DataFrame | None = None,
) -> list[dict[str, Any]]:
    """Every journal trade, closed then open, with its items, the proposed answer and yours.
    Read-only. `bars`: a stock's daily bars."""
    closed = dashboard.latest_journal(data_dir).to_dict("records")
    held = dashboard.latest_positions(data_dir).to_dict("records")
    trades = [(t, False) for t in closed] + [(t, True) for t in held]
    if not trades:
        return []
    if candidates is None:
        candidates = outcomes.load_candidates(data_dir)
    first = min(_day(t["entry_date"]) for t, _ in trades)
    sessions = clock.sessions_between(
        cfg.schedule, first - dt.timedelta(days=30), today + dt.timedelta(days=10)
    )
    stops = journal.load_stops(data_dir)
    own = {(r["ticker"], r["entry_date"]): r["stop"] for r in stops.to_dict("records")}
    lookback = cfg.journal["signal_lookback_sessions"]
    scanned = set(candidates["session_date"]) if len(candidates) else set()
    answers = answers_for([t for t, _ in trades], load_answers(data_dir))
    cache: dict[str, pd.DataFrame] = {}
    out = []
    for trade, is_open in trades:
        ticker, day = trade["ticker"], _day(trade["entry_date"])
        signal = match_signal(trade, candidates, sessions, lookback)
        if signal is not None and ticker not in cache:
            cache[ticker] = bars(ticker)
        window = [s for s in sessions if s <= day][-lookback:]
        items = check(
            trade,
            signal,
            cfg.grading,
            sessions,
            cache.get(ticker),
            own.get((ticker, day)),
            today,
            is_open,
            bool(scanned.intersection(window)),
        )
        mine = answers.get(str(trade["trade_id"]))
        out.append(
            {
                "trade_id": str(trade["trade_id"]),
                "ticker": ticker,
                "direction": trade["direction"],
                "entry_date": day,
                "open": is_open,
                "r": _num(trade.get("r_multiple")),
                "items": items,
                "proposed": propose(items),
                "answer": None
                if mine is None
                else {
                    "followed": bool(mine["followed"]),
                    "reason": mine["reason"],
                    "note": mine["note"],
                },
            }
        )
    return out


def summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Closed trades only. Followed and not followed are your answers; the ones you haven't
    answered are counted by what the code proposes. Results are split once each side has
    `MIN_SPLIT` closed trades."""
    closed = [r for r in rows if not r["open"]]
    mine = [r for r in closed if r["answer"] is not None]
    waiting = [r for r in closed if r["answer"] is None]
    sides = {
        "followed": [r for r in mine if r["answer"]["followed"]],
        "not_followed": [r for r in mine if not r["answer"]["followed"]],
    }
    out: dict[str, Any] = {
        "closed": len(closed),
        "answered": len(mine),
        "followed": len(sides["followed"]),
        "not_followed": len(sides["not_followed"]),
        "unanswered": len(waiting),
        "proposed": {a: sum(r["proposed"] == a for r in waiting) for a in ANSWERS},
        "split": None,
    }
    if all(len(side) >= MIN_SPLIT for side in sides.values()):
        out["split"] = {}
        for name, side in sides.items():
            r = pd.Series([x["r"] for x in side], dtype=float).dropna()
            out["split"][name] = {
                "with_r": len(r),
                "mean_r": float(r.mean()) if len(r) else math.nan,
                "win_pct": float((r > 0).mean() * 100) if len(r) else math.nan,
            }
    return out


def summary_line(s: Mapping[str, Any]) -> str:
    p = s["proposed"]
    return (
        f"Rule check: {s['closed']} closed trades · followed {s['followed']}, "
        f"not followed {s['not_followed']} · {s['unanswered']} to confirm "
        f"(proposed: {p['yes']} yes, {p['no']} no, {p['unclear']} unclear)"
    )


def report_lines(s: Mapping[str, Any]) -> list[str]:
    """The monthly live check's section (private report)."""
    lines = ["## Did your trades follow the rules", "", summary_line(s), ""]
    if s["split"] is None:
        lines.append(
            f"Results are split once you have {MIN_SPLIT} closed trades confirmed as followed "
            f"and {MIN_SPLIT} as not followed."
        )
    else:
        for name, label in (("followed", "Followed"), ("not_followed", "Not followed")):
            side = s["split"][name]
            if side["with_r"]:
                lines.append(
                    f"- {label}: mean {side['mean_r']:+.2f}R, {side['win_pct']:.0f} % won "
                    f"({side['with_r']} with R)"
                )
            else:
                lines.append(f"- {label}: no trade with R.")
    return [*lines, ""]
