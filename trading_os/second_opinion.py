"""The second opinion on our setups: TAKE or SKIP (Emil, 28 Dec 2026: "can we use the take or skip
as notes also"). A note only: it changes no grade, score, size, threshold or filter. Tracked as
holdout "H14".

A small fixed formula (logistic regression), learned once from the study's old trades and frozen:
no AI model runs here. It adds up 17 measures of the stock and the market on the evening before
the buy, plus the setup, and says SKIP when the sum is under the cut. The weights, the cut and the
study's results come from old trades, so they live in the private data repo (`MODEL`); without
that file there is no note. The study: data repo
docs/research/2026-12-28-c440-c442-second-opinion-market-state.md.

The bars are stored as fetched, so a split inside the last year is put right with
`gainers_mark.split_factors`, which can miss small ones and drops that day's opening move. A stock
with fewer than 50 sessions of bars, or an evening without bars, gets "not known".
"""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from trading_os import clock, history
from trading_os.gainers_mark import split_factors

MODEL = Path("data") / "models" / "second_opinion.json"
SCANS = ("ep_am", "ep_ah", "ep9m_pace", "luk_flush", "ma_surf")
SAME_EVENING = ("ep_ah", "luk_flush", "ma_surf")  # bought after this session's close
SPAN = 253  # sessions: 252 back plus the evening itself
MARKET_DAYS, MIN_DAYS = 50, 50
PRICE_MIN, DVOL_MIN = 5.0, 5e6
MEASURES = ("adrp", "ldvol", "r5", "r21", "r63", "r126", "r252", "d10", "d20", "d50", "d200",
            "high", "tight", "dry", "spy21", "spy200", "breadth")  # fmt: skip
COLUMNS = ["session_date", "ticker", "open", "high", "low", "close", "volume"]


def load_model(data_dir: Path) -> dict[str, Any] | None:
    path = Path(data_dir) / MODEL
    if not path.exists():
        return None
    model = json.loads(path.read_text(encoding="utf-8"))
    if tuple(model["measures"]) != MEASURES:
        raise ValueError("the model's measures are not the ones built here")
    return model


def _wide(bars: pd.DataFrame, sessions: list[dt.date]) -> tuple[pd.Index, dict[str, np.ndarray]]:
    """One column per ticker, one row per session; prices before a split put right."""
    grids = {
        k: bars.pivot_table(index="session_date", columns="ticker", values=k, aggfunc="last")
        .reindex(sessions)
        for k in COLUMNS[2:]
    }  # fmt: skip
    names = grids["close"].columns
    out = {k: g.reindex(columns=names).to_numpy(dtype=float) for k, g in grids.items()}
    after = np.ones_like(out["close"])
    steps = split_factors(out["open"], out["close"], out["volume"])
    after[:-1] = np.cumprod(steps[::-1], axis=0)[::-1][1:]
    out["dollars"] = out["close"] * out["volume"]
    for k in ("open", "high", "low", "close"):
        out[k] = out[k] * after
    out["volume"] = out["volume"] / after
    return names, out


def breadth(bars: pd.DataFrame, sessions: list[dt.date]) -> float:
    """Share of stocks over $5 with $5M+ a day that close above their 50-day average."""
    _, w = _wide(bars, sessions[-MARKET_DAYS:])
    c = w["close"]
    if len(c) < MARKET_DAYS or not np.isfinite(c[-1]).any():
        return float("nan")
    ma = c.mean(axis=0)  # nan with a day missing
    dvol = w["dollars"][-20:].mean(axis=0)
    with np.errstate(invalid="ignore"):
        ok = np.isfinite(ma) & (c[-1] >= PRICE_MIN) & (dvol >= DVOL_MIN)
        return float((c[-1] > ma)[ok].mean()) if ok.any() else float("nan")


def stock_measures(o, h, low, c, v, dollars) -> dict[str, float] | None:
    """The 14 measures of one stock from its own traded sessions, oldest first; the last one is
    the evening before the buy."""
    n = len(c)
    if n < MIN_DAYS:
        return None
    adr = float(np.mean(h[-20:] / low[-20:] - 1))
    usd = adr * c[-1]

    def back(k: int) -> float:
        return float(c[-1] / c[-1 - k] - 1) if n > k else float("nan")

    def dist(k: int) -> float:
        return float((c[-1] - c[-k:].mean()) / usd) if n >= k else float("nan")

    base = float(v[-50:].mean())
    return {
        "adrp": adr,
        "ldvol": float(np.log(dollars[-20:].mean())),
        **{f"r{k}": back(k) for k in (5, 21, 63, 126, 252)},
        **{f"d{k}": dist(k) for k in (10, 20, 50, 200)},
        "high": float((h.max() - c[-1]) / usd),
        "tight": float((h[-10:].max() - low[-10:].min()) / usd),
        "dry": float(v[-5:].mean() / base) if base > 0 else float("nan"),
    }


def score(model: Mapping[str, Any], scan: str, measures: Mapping[str, float]) -> float:
    """The weighted sum; a missing measure counts as average."""
    x = np.array([measures.get(k, np.nan) for k in MEASURES], dtype=float)
    z = (x - np.array(model["mean"])) / np.array(model["sd"])
    z = np.nan_to_num(np.clip(z, -model["clip"], model["clip"]))
    return float(z @ np.array(model["weights"]) + model["setup"][scan] + model["constant"])


def with_spy(today: pd.DataFrame | None, close: Any) -> pd.DataFrame | None:
    """The evening run's bars hold stocks only: SPY's close of the day as a row of its own."""
    if today is None or close is None or pd.isna(close) or (today["ticker"] == "SPY").any():
        return today
    price = float(close)
    row = {"ticker": "SPY", "open": price, "high": price, "low": price, "close": price}
    if "session_date" in today:
        row["session_date"] = today["session_date"].iloc[0]
    return pd.concat([today, pd.DataFrame([{**row, "volume": 1.0}])], ignore_index=True)


def evening(
    data_dir: Path,
    cfg,
    last: dt.date,
    tickers: Iterable[str],
    stocks: set[str],
    today: pd.DataFrame | None = None,
) -> dict[str, dict[str, float]]:
    """The 17 measures of each ticker at the close of `last`; a ticker is left out when it has
    no bar that evening or too few before. `stocks`: the names the market's share is counted on.
    `today`: the bars of `last` when they are not stored yet."""
    wanted = {str(t) for t in tickers} | {"SPY"}
    span = list(clock.sessions_back(cfg.schedule, last, SPAN))
    recent = set(span[-MARKET_DAYS:])
    own, market = [], []
    for day in span:
        if day == last and today is not None and len(today):
            bars = today.assign(session_date=day)
        else:
            bars = history.load_bars(data_dir, [day])
        if bars.empty:
            continue
        names = bars["ticker"].astype(str)
        own.append(bars.loc[names.isin(wanted), COLUMNS])
        if day in recent:
            market.append(bars.loc[names.isin(stocks), COLUMNS])
    if not own or not market:
        return {}
    mine = pd.concat(own, ignore_index=True)
    names, w = _wide(mine, span)
    share = breadth(pd.concat(market, ignore_index=True), span)
    found: dict[str, dict[str, float]] = {}
    spy: dict[str, float] = {}
    for i, name in enumerate(names):
        c, vol = w["close"][:, i], w["volume"][:, i]
        if not np.isfinite(c[-1]):
            continue
        on = np.isfinite(c) & (vol > 0)
        parts = [w[k][on, i] for k in ("open", "high", "low", "close", "volume", "dollars")]
        if name == "SPY":
            s = parts[3]
            if len(s) >= 200:
                spy = {"spy21": s[-1] / s[-22] - 1, "spy200": s[-1] / s[-200:].mean() - 1}
        if (m := stock_measures(*parts)) is not None:
            found[str(name)] = m
    if not spy or not np.isfinite(share):  # the opinion leans on the market: no guess without it
        return {}
    return {t: {**m, **spy, "breadth": share} for t, m in found.items()}


def attach(
    results: Mapping[str, pd.DataFrame],
    data_dir: Path,
    cfg,
    session: dt.date,
    stocks: set[str],
    today: pd.DataFrame | None = None,
) -> dict[str, pd.DataFrame]:
    """`opinion_take`, `opinion_score` and `opinion_note` on the hits of the five setups; other
    frames, and rows carried over from an earlier run, go out unchanged."""
    out = dict(results)
    model = load_model(data_dir)
    if model is None:
        return out
    todo = {
        name: hits
        for name in SCANS
        if (hits := results.get(name)) is not None
        and not hits.empty
        and "opinion_note" not in hits
        and "carried_from" not in hits
    }
    days: dict[dt.date, set[str]] = {}
    when = {}
    for name, hits in todo.items():
        same = name in SAME_EVENING
        when[name] = session if same else clock.previous_session(cfg.schedule, session)
        days.setdefault(when[name], set()).update(hits["ticker"].astype(str))
    found = {
        day: evening(data_dir, cfg, day, names, stocks, today if day == session else None)
        for day, names in days.items()
    }
    for name, hits in todo.items():
        have = found[when[name]]
        scores = [
            score(model, name, have[t]) if t in have else np.nan for t in hits["ticker"].astype(str)
        ]
        takes = [None if np.isnan(s) else bool(s >= model["cut"]) for s in scores]
        grades = hits["grade"] if "grade" in hits else [None] * len(hits)
        out[name] = hits.assign(
            opinion_take=pd.array(takes, dtype="boolean"),
            opinion_score=scores,
            opinion_note=[
                note(model, name, g, t) for g, t in zip(grades, takes, strict=True)
            ],
        )  # fmt: skip
    return out


def note(model: Mapping[str, Any], scan: str, grade: Any, take: bool | None) -> str | None:
    """The line on a signal with a live grade, and how both kinds did in the study."""
    if scan not in model["study"] or not isinstance(grade, str) or grade == "C":
        return None
    if take is None or pd.isna(take):
        return "❔ Second opinion: not known, bars missing"
    old = model["study"][scan]
    yes, no = f"{old['take']:+.2f}R", f"{old['skip']:+.2f}R"
    # `both`: take beat skip in both halves of the study (EP 10:30 did not)
    tail = "" if old.get("both", True) else " · unsure here"
    if take:
        return f"✅ Second opinion: TAKE · old trades {yes}, skipped {no}{tail}"
    return f"⛔ Second opinion: SKIP · old trades {no}, taken {yes}{tail}"


def report_lines(results: Mapping[str, pd.DataFrame], labels: Mapping[str, str]) -> list[str]:
    """The report's section: each signal with a live grade, TAKE first."""
    rows = [
        (0 if r["opinion_take"] is True or r["opinion_take"] == True else 1, name, r)  # noqa: E712
        for name in SCANS
        if name in results and "opinion_note" in results[name]
        for r in results[name].astype({"opinion_take": object}).to_dict("records")
        if isinstance(r["opinion_note"], str)
    ]
    if not rows:
        return []
    lines = [
        f"- **{r['ticker']}** · {labels.get(name, name)} {r['grade']} · {r['opinion_note']}"
        for _, name, r in sorted(rows, key=lambda x: x[0])
    ]
    return ["## Second opinion: take or skip (a note, not a grade)", "", *lines, "",
            "_Average R per entry day, 2018-26, costs included. A fixed formula learned from old "
            "trades, not yet confirmed on new ones (paper test H14)._", ""]  # fmt: skip
