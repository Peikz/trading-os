"""The Zweig breadth thrust (Emil, 29 Dec 2026: "how can we implement it", on top of the
dashboard). A note only: it changes no grade, score, size, threshold or filter.

The reading is the 10-day exponential average of rising / (rising + falling) NYSE issues. The
signal comes when it closes above 61.5 % within 10 sessions of a close below 40 %. Past days are
counted from the stored daily bars (every NYSE issue in Massive's list, funds and preferreds in,
as the exchange counts them), today from two TradingView counts. Checked on the bars of 2025-26:
the one signal falls on 24 Apr 2025 as published.

Our setups did better in the 63 sessions after a signal, but on four signals only (data repo
docs/research/2026-12-29-c469-zweig-look.md): too few for a rule.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pandas as pd

from trading_os import clock, history
from trading_os.gainers_mark import TICKERS

LOW, HIGH, DAYS = 0.40, 0.615, 10
AFTER = 63  # sessions after a signal in which the note stays up
WARM_UP = 40  # sessions before that: the average's start no longer counts
MIN_ISSUES = 500  # fewer counted issues: the day counts as missing
STUDY = "our setups after 4 old signals +1.51R, else +0.30R"
SCANS = ("ep_am", "ep_ah", "ep9m_pace", "luk_flush", "ma_surf")


def nyse_issues(data_dir: Path) -> set[str]:
    """Every ticker Massive lists on the NYSE."""
    listed = pd.read_parquet(Path(data_dir) / TICKERS, columns=["ticker", "primary_exchange"])
    return set(listed.loc[listed["primary_exchange"] == "XNYS", "ticker"].astype(str))


def past_shares(data_dir: Path, sessions: list[dt.date], issues: set[str]) -> pd.Series:
    """session -> share of the issues that moved which rose, for all but the first session.
    A session without bars, or following one without, is NaN."""
    out, before = {}, None
    for day in sessions:
        path = history.bars_path(data_dir, "massive", day)
        close = None
        if path.exists():
            bars = pd.read_parquet(path, columns=["ticker", "close"])
            bars = bars[bars["ticker"].isin(issues)].drop_duplicates("ticker")
            close = bars.set_index("ticker")["close"].astype(float)
        if close is not None and before is not None:
            move = (close - before).dropna()
            out[day] = share(int((move > 0).sum()), int((move < 0).sum()))
        else:
            out[day] = float("nan")
        before = close
    return pd.Series(out, dtype=float).iloc[1:]


def share(up: int, down: int) -> float:
    return up / (up + down) if up + down >= MIN_ISSUES else float("nan")


def average(shares: pd.Series) -> pd.Series:
    """The 10-day exponential average (missing days are skipped)."""
    return shares.dropna().ewm(span=DAYS, adjust=False).mean()


def state(avg: pd.Series) -> dict[str, Any]:
    """Where the average stands at its last day. `zweig_state`: "signal" up to 63 sessions
    after one (`zweig_day` 0 = the signal's close), "watching" while a signal can still come
    (`zweig_left` sessions left), else "quiet"."""
    values = list(avg)
    low = [v < LOW for v in values]
    last = len(values) - 1
    fired = [
        i for i in range(1, len(values)) if values[i] > HIGH and any(low[max(0, i - DAYS) : i])
    ]
    # one thrust can stay over the line for days: its first close is the signal
    firsts = [i for i in fired if i - 1 not in fired]
    out = {"zweig_avg": values[last], "zweig_state": "quiet", "zweig_day": None}
    out["zweig_left"] = None
    if firsts and last - firsts[-1] <= AFTER:
        return {**out, "zweig_state": "signal", "zweig_day": last - firsts[-1]}
    lows = [i for i in range(len(values)) if low[i]]
    if lows and last - lows[-1] < DAYS:
        left = DAYS - (last - lows[-1])
        return {**out, "zweig_state": "watching", "zweig_left": left}
    return out


def today(data_dir: Path, cfg, session: dt.date, up: int, down: int) -> dict[str, Any]:
    """The columns for the breadth row of `session`'s close."""
    days = clock.sessions_back(cfg.schedule, session, AFTER + WARM_UP + 2)
    past = past_shares(data_dir, days[:-1], nyse_issues(data_dir))
    now = share(up, down)
    if now != now:
        raise ValueError("too few NYSE issues counted")
    missing = int(past.iloc[-WARM_UP:].isna().sum())
    if missing > 2:  # an average over holes would name a wrong signal
        raise ValueError(f"bars missing on {missing} of the last {WARM_UP} sessions")
    shares = pd.concat([past, pd.Series({session: now})])
    out = {"zweig_up": up, "zweig_down": down, **state(average(shares))}
    left = out["zweig_left"]
    until = None
    if left:
        until = session
        for _ in range(left):
            until = clock.next_session(cfg.schedule, until)
    return {**out, "zweig_until": until}


def _known(value: Any) -> bool:
    return value is not None and not pd.isna(value)


def text(row: Mapping[str, Any] | None) -> str | None:
    """`56.7 %, needs 61.5 % by 30 Dec`: the reading in words, None without one."""
    if not row or not _known(row.get("zweig_avg")):
        return None
    pct = f"{100 * float(row['zweig_avg']):.1f} %"
    if row.get("zweig_state") == "signal":
        return f"signal, day {int(row['zweig_day'])} of {AFTER}"
    if row.get("zweig_state") == "watching" and _known(row.get("zweig_until")):
        day = pd.Timestamp(row["zweig_until"])
        return f"{pct}, needs 61.5 % by {day.day} {day:%b}"
    return f"{pct}, quiet"


def short_line(row: Mapping[str, Any] | None) -> list[str]:
    """The push's line: only while a signal can come or is up to 63 sessions old."""
    words = text(row)
    if words is None or row.get("zweig_state") == "quiet":
        return []
    if row["zweig_state"] == "signal":
        return [f"📈 Zweig {words}: {STUDY}. Few cases, a note only"]
    return [f"📈 Zweig {words}"]


def reason(row: Mapping[str, Any] | None) -> dict[str, str] | None:
    """The line under the market word on top of the dashboard."""
    words = text(row)
    if words is None:
        return None
    level = {"signal": "green", "watching": "amber"}.get(row.get("zweig_state"), "none")
    tail = f" ({STUDY}; few cases, a note only)" if row.get("zweig_state") == "signal" else ""
    return {"level": level, "text": f"Zweig breadth thrust: {words}{tail}."}


def attach(
    results: Mapping[str, pd.DataFrame], row: Mapping[str, Any] | None
) -> dict[str, pd.DataFrame]:
    """`zweig_day` on the hits of the five setups: sessions since the signal at the last close,
    empty when there was none in 63 sessions. Kept for a later count, shown nowhere."""
    out = dict(results)
    if not row or not _known(row.get("zweig_avg")):
        return out
    day = row.get("zweig_day")
    for name in SCANS:
        hits = results.get(name)
        if hits is None or hits.empty or "zweig_day" in hits or "carried_from" in hits:
            continue
        values = [int(day) if _known(day) else None] * len(hits)
        out[name] = hits.assign(zweig_day=pd.array(values, dtype="Int64"))
    return out
