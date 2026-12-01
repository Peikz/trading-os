"""Exhaustion-gap short, a log-only forward test (H4, Emil, 1 Dec 2026). Not traded, never
pushed, graded C: the live scan only saves its hits and the plan, so a record builds up.

Everything is known at the signal day's close D:

- Universe: close at least `price_min` (raw), 20-day average dollar volume at least
  `avg_dollar_volume_20d_min`, ordinary stock tickers (the universe already leaves out funds).
- Run-up: a peak close, the highest close of the `peak_window` sessions before D, that was up
  at least `runup_long_pct` % from the lowest close of the `runup_long_days` sessions before it
  (or at least `runup_short_pct` % from the lowest of the `runup_short_days`), and at least
  `peak_over_sma_pct` % above its own 20-day SMA that day.
- Gap day D: opens at or over the prior day's high and at least `gap_min_pct` % over the prior
  close, closes under its open, on at least `vol_mult_min` times the average volume of the
  `vol_avg_days` sessions before it.

Plan (stored, never placed): short at the next open; stop at D's high; cover at the first
session whose low touches the 20-day SMA known at the prior close (at the lower of that
session's open and the SMA), else at the close of session `cover_sessions`, counting the
entry session as 1. If one session reaches both the stop and the SMA, the stop is taken (daily
bars cannot tell the order). `walk` plays a hit out on daily bars, net of the grading study's
costs and the easy-borrow fee.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from trading_os import audit, clock, grading_analysis, history
from trading_os import history_metrics as hm
from trading_os.enrich import todays_bars

EG_SESSIONS = 110  # 50 for the volume average + 20 to the peak + 60 for its run-up, + margin
EPS = 1e-9  # float slack on the percent thresholds (105 over 100 is exactly +5 %)
COLUMNS = ["eg_stop", "eg_sma20", "eg_gap_pct", "eg_vol_mult", "eg_runup_pct", "eg_runup_days"]
HIT_COLUMNS = ["session_date", "ticker", "strategy", *COLUMNS]


def _last_extreme(values: np.ndarray, how: str) -> tuple[int, float] | None:
    """(position, value) of the highest / lowest value, the latest on a tie; None if all NaN."""
    if not len(values) or np.isnan(values).all():
        return None
    flipped = values[::-1]
    pos = int(np.nanargmax(flipped) if how == "max" else np.nanargmin(flipped))
    return len(values) - 1 - pos, float(flipped[pos])


def _run_up(close: np.ndarray, peak: int, conf: Mapping[str, Any]) -> tuple[float, int] | None:
    """(gain %, sessions) of the run-up into the peak close at row `peak`, or None.

    The long rule is tried first (it contains the short one's window), then the short one."""
    for pct_key, days_key in (
        ("runup_long_pct", "runup_long_days"),
        ("runup_short_pct", "runup_short_days"),
    ):
        start = max(0, peak - int(conf[days_key]))
        low = _last_extreme(close[start:peak], "min")
        if low is None or not low[1] > 0:
            continue
        gain = (close[peak] / low[1] - 1) * 100
        if gain >= conf[pct_key] - EPS:
            return float(gain), peak - (start + low[0])
    return None


def find(
    g: Mapping[str, np.ndarray],
    tickers: pd.Index,
    sessions: list[dt.date],
    conf: Mapping[str, Any],
) -> pd.DataFrame:
    """Every exhaustion-gap signal day in the grids (sessions x tickers), one row each.

    Each row uses only bars up to its own session, so a session's hits never change when later
    bars arrive."""
    o, h, c, v = g["open"], g["high"], g["close"], g["volume"]
    with np.errstate(divide="ignore", invalid="ignore"):
        prev_close = hm.shift(c, 1)
        gap_pct = (o / prev_close - 1) * 100
        avg_volume = hm.rolling_mean(hm.shift(v, 1), int(conf["vol_avg_days"]))
        vol_mult = v / avg_volume
        dollar_volume = hm.rolling_mean(c * v, hm.AVG_DAYS)
        sma = hm.rolling_mean(c, int(conf["sma_days"]))
        day = (
            (o >= hm.shift(h, 1))
            & (gap_pct >= conf["gap_min_pct"] - EPS)
            & (c < o)
            & (vol_mult >= conf["vol_mult_min"] - EPS)
            & (c >= conf["price_min"])
            & (dollar_volume >= conf["avg_dollar_volume_20d_min"])
        )
    day &= np.array([audit.ordinary_ticker(t) for t in tickers])[None, :]
    window = int(conf["peak_window"])
    rows = []
    for i, j in zip(*np.nonzero(day), strict=True):
        if i < window:
            continue
        close = c[:, j]
        peak = _last_extreme(close[i - window : i], "max")
        if peak is None:
            continue
        p = i - window + peak[0]
        if not sma[p, j] > 0 or (close[p] / sma[p, j] - 1) * 100 < conf["peak_over_sma_pct"] - EPS:
            continue
        run = _run_up(close, p, conf)
        if run is None:
            continue
        rows.append(
            {
                "session_date": sessions[i],
                "ticker": tickers[j],
                "strategy": "exhaustion_gap",
                "eg_stop": float(h[i, j]),
                "eg_sma20": float(sma[i, j]),
                "eg_gap_pct": float(gap_pct[i, j]),
                "eg_vol_mult": float(vol_mult[i, j]),
                "eg_runup_pct": run[0],
                "eg_runup_days": run[1],
            }
        )
    return pd.DataFrame(rows, columns=HIT_COLUMNS)


def attach(df: pd.DataFrame, data_dir: Path, cfg, session: dt.date) -> pd.DataFrame:
    """`df` plus `exhaustion_gap` (bool) and the plan's numbers, for today's close.

    Reads `EG_SESSIONS` of stored daily bars plus today's, for the names priced over the floor."""
    conf = cfg.scans["exhaustion_gap"]
    out = df.assign(exhaustion_gap=False, **dict.fromkeys(COLUMNS, np.nan))
    near = df[df["close"] >= conf["price_min"]] if "close" in df else df.iloc[0:0]
    if near.empty:
        return out
    sessions = list(clock.sessions_back(cfg.schedule, session, EG_SESSIONS))
    tickers = set(near["ticker"].astype(str))
    past = history.load_bars(data_dir, sessions[:-1])
    past = past[past["ticker"].astype(str).isin(tickers)]
    bars = pd.concat([past, todays_bars(near, session)], ignore_index=True)
    bars["ticker"] = bars["ticker"].astype(str)
    g, names = hm.grids(bars, sessions)
    found = find(g, names, sessions, conf.params)
    found = found[found["session_date"] == session].drop_duplicates("ticker")
    if found.empty:
        return out
    levels = found.set_index("ticker")[COLUMNS]
    key = out["ticker"].astype(str)
    out["exhaustion_gap"] = key.isin(levels.index)
    for column in levels.columns:
        out[column] = key.map(levels[column])
    return out


def walk(
    o: np.ndarray,
    h: np.ndarray,
    low: np.ndarray,
    c: np.ndarray,
    v: np.ndarray,
    t: int,
    conf: Mapping[str, Any],
    costs: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    """The plan played out on one ticker's daily arrays for the signal day at row `t`.

    None when the entry session's open is not there yet. `status` is "closed", or "open" while
    neither the stop, the SMA touch nor the last session has come. Net figures subtract the
    study's costs: commission both ways, slippage at the open and at the exit, a stop's extra
    slip, and the easy-borrow fee for the sessions held. R = percent / stop distance in percent,
    short side.
    """
    costs = {**grading_analysis.COSTS, **(costs or {})}
    n = len(c)
    if t + 1 >= n or np.isnan(o[t + 1]):
        return None
    entry, stop = float(o[t + 1]), float(h[t])
    sma = hm.rolling_mean(c[:, None], int(conf["sma_days"]))[:, 0]
    last = t + int(conf["cover_sessions"])
    exit_price, reason, d_exit = np.nan, "open", None
    for d in range(t + 1, min(last, n - 1) + 1):
        if np.isnan(h[d]) or np.isnan(low[d]) or np.isnan(c[d]):
            break  # a missing bar: unknown, left open
        level = sma[d - 1]
        if h[d] >= stop:  # a gap over the stop fills at the open
            exit_price, reason, d_exit = max(float(o[d]), stop), "stop", d
        elif not np.isnan(level) and low[d] <= level:
            exit_price, reason, d_exit = min(float(o[d]), float(level)), "sma20", d
        elif d == last:
            exit_price, reason, d_exit = float(c[d]), "time", d
        if d_exit is not None:
            break
    out: dict[str, Any] = {"entry": entry, "stop": stop, "exit_reason": reason}
    if d_exit is None:
        return out | {"status": "open"}
    days = d_exit - t
    window = slice(max(0, t - hm.AVG_DAYS + 1), t + 1)
    with np.errstate(divide="ignore", invalid="ignore"):
        dvol = float(np.nanmean(c[window] * v[window]))
        adr_pct = float(np.nanmean(h[window] / low[window] - 1) * 100)
    slip = float(grading_analysis.slippage_pct(np.array([dvol]), np.array([entry]), costs)[0])
    cost_pct = 2 * costs["commission_pct"] + slip * costs["open_mult"] + slip
    if reason == "stop":
        cost_pct += costs["stop_slip_adr"] * adr_pct
    cost_pct += costs["borrow_easy_pct"] * days / 252
    gross_pct = (entry / exit_price - 1) * 100
    stop_pct = (stop / entry - 1) * 100
    risk_ok = stop_pct > 0
    return out | {
        "status": "closed",
        "exit": exit_price,
        "days": days,
        "pnl_pct": gross_pct,
        "cost_pct": cost_pct,
        "net_pct": gross_pct - cost_pct,
        "stop_pct": stop_pct if risk_ok else np.nan,
        "r_gross": gross_pct / stop_pct if risk_ok else np.nan,
        "r_net": (gross_pct - cost_pct) / stop_pct if risk_ok else np.nan,
    }


def plan_summary(table: pd.DataFrame, cap: float = grading_analysis.CAP) -> dict[str, Any]:
    """The played-out plans in a strategy-history table (`eg_plan_*` columns): how many are
    closed, how they ended, and the mean net R (each capped at `cap`) and win rate."""
    status = table.get("eg_plan_status", pd.Series("", index=table.index))
    closed = table[status == "closed"]
    if closed.empty:
        return {"signals": len(table), "closed": 0}
    r = closed["eg_plan_r_net"].dropna().clip(upper=cap)
    ended = closed["eg_plan_exit_reason"].value_counts()
    return {
        "signals": len(table),
        "closed": len(closed),
        "stop": int(ended.get("stop", 0)),
        "sma20": int(ended.get("sma20", 0)),
        "time": int(ended.get("time", 0)),
        "mean_net_r": float(r.mean()) if len(r) else float("nan"),
        "win_pct": float((closed["eg_plan_net_pct"] > 0).mean() * 100),
    }
