"""The 1-month gainers mark on our setups (Emil, 26 Dec 2026: "as a note if not a grade").
A note, tracked as holdout "H12". On MA-surf it also decides the grade (Emil, 30 Dec 2026):
an A whose stock is not on the list becomes C (config `qm_surf.gainers_off`, `grade_live`).
On the other setups it changes no grade, score, size, threshold or filter.

The list is made after the close of every fifth session, counted from `ANCHOR` as in the study
(data repo docs/research/2026-12-26-c395-gainers-list.md): stocks over $5 with $10M+ a day over
20 sessions and 130+ sessions listed, whose close is in the top 2 % by close / lowest low of 22
sessions, and whose ADR is at least 4 %. The mark is yes when a stock was on it at one or more
of the last 13 looks (about 63 sessions) up to the evening before the buy. A stock that changed
its ticker counts as newly listed for 130 sessions, unlike in the study.

Every signal of the five setups with a live grade says yes or no with the study's results, as the
first line under it in the push and on the card, and in the report's first section. On EP 10:30
and Luk flush the mark made no difference, and the note says so.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from trading_os import clock, history

ANCHOR = dt.date(2016, 2, 9)  # the study's first look; every fifth session from here
STEP, LOOKS = 5, 13
LOW_DAYS, MIN_LOWS = 22, 19
ADR_DAYS, ADR_MIN = 20, 0.04
PRICE_MIN, DVOL_MIN, LISTED_MIN = 5.0, 10e6, 130
TOP = 0.98
SCANS = ("ep_am", "ep_ah", "ep9m_pace", "luk_flush", "ma_surf")  # the mark is stored
NEXT_DAY = ("luk_flush", "ma_surf")  # bought the session after the signal's close
# Average R per signal day of the study's trades 2016-26, on the list / not on it (data repo
# docs/research/2026-12-26-c397-mark-by-grade.md).
STUDY = {
    "ep_am": (0.58, 0.61),
    "ep_ah": (1.17, 0.45),
    "ep9m_pace": (1.12, 0.53),
    "luk_flush": (0.52, 0.50),
    "ma_surf": (0.81, -0.15),
}
HELPED = ("ep_ah", "ep9m_pace", "ma_surf")
BEFORE = "grade_before_gainers"  # the grade without the list, on MA-surf (H12-H15 count these)
TICKERS = Path("data") / "ep_enrich" / "tickers.parquet"  # Massive's list, with the type
STOCK_TYPES = ("CS", "ADRC", "ADRP", "ADRS", "OS", "GDR", "NYRS")
COLUMNS = ["ticker", "open", "high", "low", "close", "volume"]


def looks(schedule, last: dt.date) -> list[dt.date]:
    """The last `LOOKS` list days up to and including `last`, oldest first."""
    grid = clock.sessions_between(schedule, ANCHOR, last)[::STEP]
    return list(grid[-LOOKS:])


def split_factors(o: np.ndarray, c: np.ndarray, v: np.ndarray) -> np.ndarray:
    """Per session and stock, what prices before it are multiplied by when the bars show a
    split (they are stored as fetched), else 1. A reverse split opens 40 %+ higher on less than
    half the usual share volume; a real gap that size trades far more. A split opens at 1/2,
    1/3 ... of the last close (within 3 %)."""
    out = np.ones_like(c)
    for t in range(1, len(c)):
        with np.errstate(invalid="ignore", divide="ignore"):
            jump = o[t] / c[t - 1]
            base = pd.DataFrame(v[max(0, t - 20) : t]).mean().to_numpy()
            reverse = (jump >= 1.4) & (v[t] < base / 2)
            n = np.round(1 / jump)
            forward = (n >= 2) & (np.abs(jump * n - 1) <= 0.03)
        out[t] = np.where(reverse | forward, jump, 1.0)
    return out


def on_list(bars: pd.DataFrame, sessions: list[dt.date], listed: set[str]) -> set[str]:
    """The list at the close of the last of `sessions` (22, oldest first). `listed`: the
    tickers that traded `LISTED_MIN` sessions before."""
    if bars.empty:
        return set()
    wide = {
        k: bars.pivot_table(index="session_date", columns="ticker", values=k, aggfunc="last")
        .reindex(sessions)
        for k in COLUMNS[1:]
    }  # fmt: skip
    names = wide["close"].columns
    o, h, low, c, v = (wide[k].reindex(columns=names).to_numpy(dtype=float) for k in COLUMNS[1:])
    after = np.ones_like(c)  # product of the splits after each session
    after[:-1] = np.cumprod(split_factors(o, c, v)[::-1], axis=0)[::-1][1:]
    lows = pd.DataFrame(low * after)
    enough = (lows.notna().sum() >= MIN_LOWS).to_numpy()
    adr = pd.DataFrame(h / low - 1).iloc[-ADR_DAYS:].mean().to_numpy()  # a halted day is skipped
    dvol = pd.DataFrame(c * v).iloc[-ADR_DAYS:].mean().to_numpy()
    with np.errstate(invalid="ignore", divide="ignore"):
        gain = c[-1] / lows.min().to_numpy()
        ok = enough & np.isfinite(gain) & (c[-1] > PRICE_MIN) & (dvol >= DVOL_MIN)
    ok &= np.array([t in listed for t in names])
    if not ok.any():
        return set()
    hit = ok & (gain >= np.quantile(gain[ok], TOP)) & (adr >= ADR_MIN)
    return set(names[hit].astype(str))


def stocks(data_dir: Path, universe: Iterable[str]) -> set[str]:
    """The stocks to rank, funds left out: today's `universe` and every common stock or ADR in
    Massive's list. Today's universe alone misses small stocks that ran up and fell back out of
    it, which sets the bar too low at the older looks."""
    listed = pd.read_parquet(Path(data_dir) / TICKERS, columns=["ticker", "type"])
    listed = listed.loc[listed["type"].isin(STOCK_TYPES), "ticker"]
    return set(listed.astype(str)) | {str(t) for t in universe}


def _tickers(data_dir: Path, sessions: Iterable[dt.date]) -> set[str]:
    """Every ticker with a bar in one of `sessions`."""
    out: set[str] = set()
    for s in sessions:
        path = history.bars_path(data_dir, "massive", s)
        if path.exists():
            out |= set(pd.read_parquet(path, columns=["ticker"])["ticker"].astype(str))
    return out


def lists(
    data_dir: Path, cfg, last: dt.date, names: set[str], today: pd.DataFrame | None = None
) -> dict[dt.date, set[str] | None]:
    """The list at each look up to `last`; None at a look without that day's bars. `names`: the
    stocks to rank (no funds). `today`: the bars of `last` when they are not stored yet."""
    days = looks(cfg.schedule, last)
    first = clock.sessions_back(cfg.schedule, days[0], LISTED_MIN + 1)[0]
    span = list(clock.sessions_between(cfg.schedule, first, last))
    at = {s: i for i, s in enumerate(span)}
    start = at[days[0]] - LOW_DAYS + 1
    bars = history.load_bars(data_dir, span[start:])
    if today is not None and len(today):
        bars = pd.concat([bars[bars["session_date"] != last], today], ignore_index=True)
    bars = bars[bars["ticker"].astype(str).isin(names)]
    have = set(bars["session_date"])
    out: dict[dt.date, set[str] | None] = {}
    for day in days:
        i = at[day]
        if day not in have:
            out[day] = None
            continue
        window = span[i - LOW_DAYS + 1 : i + 1]
        old = i - LISTED_MIN + 1
        listed = _tickers(data_dir, span[max(0, old - 2) : old + 1])
        out[day] = on_list(bars[bars["session_date"].isin(window)], window, listed)
    return out


def mark(found: Mapping[dt.date, set[str] | None], ticker: str) -> bool | None:
    """On the list at a look; None when it was on none but a look is missing."""
    if any(ticker in s for s in found.values() if s is not None):
        return True
    return None if any(s is None for s in found.values()) else False


def attach(
    results: Mapping[str, pd.DataFrame],
    data_dir: Path,
    cfg,
    session: dt.date,
    names: set[str],
    today: pd.DataFrame | None = None,
) -> dict[str, pd.DataFrame]:
    """`gainers_1m` on the hits of the five setups, before they are graded; other frames, and
    rows carried over from an earlier run, go out unchanged."""
    out = dict(results)
    cache: dict[dt.date, dict] = {}
    for name in SCANS:
        hits = results.get(name)
        if hits is None or hits.empty or "gainers_1m" in hits or "carried_from" in hits:
            continue
        last = session if name in NEXT_DAY else clock.previous_session(cfg.schedule, session)
        if last not in cache:
            bars = today if last == session else None
            cache[last] = lists(data_dir, cfg, last, names, bars)
        marks = [mark(cache[last], str(t)) for t in hits["ticker"]]
        out[name] = hits.assign(gainers_1m=pd.array(marks, dtype="boolean"))
    return out


def with_notes(results: Mapping[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    """`gainers_note` on the marked hits, once they have their grade. An MA-surf the list took
    from A to C keeps its note, so the reason is seen."""
    out = dict(results)
    for name in SCANS:
        hits = results.get(name)
        if hits is None or "gainers_1m" not in hits or "gainers_note" in hits:
            continue
        none = [None] * len(hits)
        grades = hits.get("grade", none)
        before = hits.get(BEFORE, none)
        out[name] = hits.assign(
            gainers_note=[
                note(name, b if isinstance(b, str) else g, m)
                for g, b, m in zip(grades, before, hits["gainers_1m"], strict=True)
            ]
        )
    return out


def note(scan: str, grade: Any, marked: Any) -> str | None:
    """The line on a signal with a live grade: yes or no, and how both kinds did in the study."""
    if scan not in STUDY or not isinstance(grade, str) or grade == "C":
        return None
    if marked is None or pd.isna(marked):
        return "❔ 1-month gainers: not known, bars missing"
    on, off = STUDY[scan]
    head, mine, rest, other = (
        ("🏆 1-month gainers: YES", on, "not on it", off)
        if marked
        else ("▫️ 1-month gainers: no", off, "on it", on)
    )
    tail = "" if scan in HELPED else " · no help here"
    return f"{head} · old trades {mine:+.2f}R, {rest} {other:+.2f}R{tail}"


def report_lines(results: Mapping[str, pd.DataFrame], labels: Mapping[str, str]) -> list[str]:
    """The report's first section: each signal with a live grade, those on the list first."""
    rows = [
        (not bool(r["gainers_1m"]) if pd.notna(r["gainers_1m"]) else True, name, r)
        for name in SCANS
        if name in results and "gainers_note" in results[name]
        for r in results[name].to_dict("records")
        if isinstance(r["gainers_note"], str)
    ]
    if not rows:
        return []
    lines = [
        f"- **{r['ticker']}** · {labels.get(name, name)} {r['grade']} · {r['gainers_note']}"
        for _, name, r in sorted(rows, key=lambda x: x[0])
    ]
    return ["## 1-month gainers (a note, not a grade)", "", *lines, "",
            "_Average R per signal day, 2016-26, costs included. Old trades, not yet confirmed "
            "on new ones (paper test H12)._", ""]  # fmt: skip
