"""Opening-range data for a 5-minute opening-range study (Emil, 2 Dec 2026).

Two stages, one file per month each, both printing counts only (the repo is public).

Stage `open5`: for every session and every US common stock (listed or delisted, plus an
optional private list of extra symbols) the first five 1-minute bars 09:30-09:34 ET (SIP,
raw prices) and that day's daily bar, as `open5_YYYY-MM.parquet`. One row per stock and day:
`m1_o .. m5_v` (minute k = 09:29+k), `day_o/h/l/c/v` (raw) and `adj_factor` (split-adjusted
close / raw close of that session: multiply raw prices by it to compare across a split, divide
volume by it).

Stage `days` (needs the month's open5 file and the previous month's): relative volume of the
first five minutes against the mean of the same figure over the 14 prior sessions (all 14 must
exist), a universe filter known before the open (prior close above 5, 14-session mean daily
volume at least 1M shares, 14-session ATR at least 0.50, from the daily bars), the top 50 per
day by relative volume above 1, and for those the full-day 1-minute bars 09:30-15:59 ET. Output
`orbrank_YYYY-MM.parquet` and `orbday_YYYY-MM.parquet`. The ATR and mean volume are
computed on split-adjusted bars (`adj_factor`) and restated on the price basis of the session
before the day; the prior-close test uses that session's raw close.

Stage `bars30`: for every session and every stock of the open5 universe the 30-minute bars of
the regular session (09:30-15:59 ET, 13 bars, SIP, raw prices) as `bars30_YYYY-MM.parquet`:
symbol, day, bar start (ET wall clock), open, high, low, close, volume, vwap, trade_count.
Compact dtypes (float32 prices, int64 volume, categorical symbol). A bar exists only when the
stock traded in those 30 minutes. A job builds several months so the matrix stays small.

Alpaca free plan: at most 180 requests a minute.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import sys
from collections.abc import Iterable
from pathlib import Path

import numpy as np
import pandas as pd

from trading_os.alpaca import AlpacaClient
from trading_os.gapminutes import (
    PER_MINUTE,
    batches,
    common_stocks,
    fetch_daily,
    make_client,
    month_bounds,
    month_range,
    sessions_of,
)
from trading_os.keyed_bars import alive, with_keys
from trading_os.logsafe import status

STAGES = ("open5", "days", "bars30")
LOOKBACK = 14  # prior sessions for relative volume, mean volume and ATR
TOP_N = 50
MIN_PRICE = 5.0  # prior close above
MIN_AVG_VOLUME = 1_000_000.0  # 14-session mean daily volume, at least
MIN_ATR = 0.50
MINUTE_BATCH = 500  # symbols per request: 500 x 5 bars fits one 10,000-bar page
DAY_BATCH = 50  # symbols per full-day request (about two pages)
DAY_PAGES = 2  # planning figure: 50 x 390 bars over 10,000-bar pages
OPEN_MINUTES = 5
BARS30_BATCH = 200  # symbols per request; a request asks for the whole month, pages fill up
BARS30_PAGE = 10_000  # bars the API returns per page
BARS30_PER_DAY = 13  # 09:30 .. 15:30 starts: upper bound of bars per stock and session
BARS30_MONTHS_PER_JOB = 12  # about 150-250 requests a month, so far under the job timeout
BARS30_SESSION = (9 * 60 + 30, 16 * 60)  # minutes after midnight ET, end exclusive
FIELDS = ("o", "h", "l", "c", "v")
OPEN5_COLUMNS = [
    "symbol",
    "day",
    *[f"m{k}_{f}" for k in range(1, OPEN_MINUTES + 1) for f in FIELDS],
    *[f"day_{f}" for f in FIELDS],
    "adj_factor",
]
RANK_COLUMNS = ["symbol", "day", "rvol", "rank", "atr14", "avgvol14", "prior_close"]
BARS30_COLUMNS = ["symbol", "day", "start", "o", "h", "l", "c", "v", "vwap", "trade_count"]
DAY_COLUMNS = ["symbol", "day", "ts", "o", "h", "l", "c", "v"]


def open5_name(month: str) -> str:
    return f"open5_{month}.parquet"


def rank_name(month: str) -> str:
    return f"orbrank_{month}.parquet"


def day_name(month: str) -> str:
    return f"orbday_{month}.parquet"


def bars30_name(month: str) -> str:
    return f"bars30_{month}.parquet"


def previous_month(month: str) -> str:
    y, m = int(month[:4]), int(month[5:7])
    return f"{y - 1:04d}-12" if m == 1 else f"{y:04d}-{m - 1:02d}"


def plan(
    stage: str,
    spec: str,
    existing: Iterable[str],
    *,
    redo: bool = False,
    per_job: int = BARS30_MONTHS_PER_JOB,
) -> list[dict]:
    """Matrix items still to build. `open5`: months whose file is not uploaded. `days`: months
    whose open5 file is uploaded and whose previous month's is too (the earliest uploaded month
    is allowed to have no predecessor), and whose two outputs are not both uploaded. `bars30`:
    months whose file is not uploaded, grouped `per_job` months to a job ("months" is the
    space-separated list, "month" the first, "name" the first file)."""
    have = set(existing)
    months = month_range(spec)
    if stage == "open5":
        return [
            {"month": m, "prev": previous_month(m), "name": open5_name(m)}
            for m in months
            if redo or open5_name(m) not in have
        ]
    if stage == "bars30":
        todo = [m for m in months if redo or bars30_name(m) not in have]
        size = max(1, per_job)
        return [
            {"month": g[0], "months": " ".join(g), "name": bars30_name(g[0])}
            for g in (todo[k : k + size] for k in range(0, len(todo), size))
        ]
    uploaded = sorted(n[6:13] for n in have if n.startswith("open5_") and n.endswith(".parquet"))
    earliest = uploaded[0] if uploaded else None
    out = []
    for m in months:
        ready = open5_name(m) in have and (open5_name(previous_month(m)) in have or m == earliest)
        done = day_name(m) in have and rank_name(m) in have
        if ready and (redo or not done):
            out.append({"month": m, "prev": previous_month(m), "name": day_name(m)})
    return out


def read_symbols(path: Path | None) -> list[str]:
    """The private extra symbol list: one symbol per line, '#' starts a comment."""
    if path is None or not Path(path).exists():
        return []
    lines = (ln.split("#")[0].strip().upper() for ln in Path(path).read_text().splitlines())
    return sorted({ln for ln in lines if ln})


# ---------------------------------------------------------------- stage open5


def prepare_daily_full(bars: pd.DataFrame) -> pd.DataFrame:
    """ticker, session_date, open, high, low, close, volume from client daily bars."""
    from trading_os.metrics import NEW_YORK

    cols = ["ticker", "session_date", "open", "high", "low", "close", "volume"]
    if bars.empty:
        return pd.DataFrame(columns=cols)
    out = bars[["ticker", "ts", "open", "high", "low", "close", "volume"]].copy()
    out["session_date"] = out["ts"].dt.tz_convert(NEW_YORK).dt.date
    return out[cols].drop_duplicates(["ticker", "session_date"])


def minute_window(day: dt.date) -> tuple[dt.datetime, dt.datetime]:
    from trading_os.metrics import NEW_YORK

    def at(t: str) -> dt.datetime:
        return pd.Timestamp(f"{day} {t}", tz=NEW_YORK).tz_convert("UTC").to_pydatetime()

    return at("09:30"), at("09:35")


def open_minutes_wide(bars: pd.DataFrame) -> pd.DataFrame:
    """Client minute bars -> one row per (symbol, day) with m1_o .. m5_v (minute 1 = 09:30).
    Bars outside 09:30-09:34 ET are dropped."""
    from trading_os.metrics import NEW_YORK

    cols = [c for c in OPEN5_COLUMNS if c.startswith("m")]
    if bars.empty:
        return pd.DataFrame(columns=["symbol", "day", *cols])
    local = bars["ts"].dt.tz_convert(NEW_YORK)
    k = (local.dt.hour - 9) * 60 + local.dt.minute - 29  # 09:30 -> 1
    frame = pd.DataFrame(
        {
            "symbol": bars["ticker"].to_numpy(),
            "day": local.dt.date.to_numpy(),
            "k": k.to_numpy(),
            "o": bars["open"].to_numpy(),
            "h": bars["high"].to_numpy(),
            "l": bars["low"].to_numpy(),
            "c": bars["close"].to_numpy(),
            "v": bars["volume"].to_numpy(),
        }
    )
    frame = frame[(frame["k"] >= 1) & (frame["k"] <= OPEN_MINUTES)]
    frame = frame.drop_duplicates(["symbol", "day", "k"])
    wide = frame.pivot(index=["symbol", "day"], columns="k", values=list(FIELDS))
    wide.columns = [f"m{k}_{f}" for f, k in wide.columns]
    return wide.reindex(columns=cols).reset_index()


def adj_factors(adjusted: pd.DataFrame, raw: pd.DataFrame) -> pd.DataFrame:
    """symbol, day, adj_factor = split-adjusted close / raw close."""
    both = adjusted[["ticker", "session_date", "close"]].merge(
        raw[["ticker", "session_date", "close"]],
        on=["ticker", "session_date"],
        suffixes=("_adj", "_raw"),
    )
    both = both[both["close_raw"] > 0]
    return pd.DataFrame(
        {
            "symbol": both["ticker"],
            "day": both["session_date"],
            "adj_factor": both["close_adj"] / both["close_raw"],
        }
    )


def daily_columns(raw: pd.DataFrame, factor: pd.DataFrame) -> pd.DataFrame:
    out = pd.DataFrame(
        {
            "symbol": raw["ticker"],
            "day": raw["session_date"],
            "day_o": raw["open"],
            "day_h": raw["high"],
            "day_l": raw["low"],
            "day_c": raw["close"],
            "day_v": raw["volume"],
        }
    )
    return out.merge(factor, on=["symbol", "day"], how="left")


def minute_requests(raw: pd.DataFrame, sessions: list[dt.date], today: dt.date) -> int:
    """Minute-bar requests the month needs: stocks with a daily bar, per session, in batches."""
    per_day = raw.groupby("session_date")["ticker"].nunique()
    return sum(math.ceil(per_day.get(d, 0) / MINUTE_BATCH) for d in sessions if d < today)


def estimate_open5(requests_: int, per_minute: float = PER_MINUTE) -> dict[str, float]:
    return {"requests": requests_, "minutes": requests_ / per_minute}


def build_open5(
    client, symbols: list[str], month: str, *, estimate_only: bool = False
) -> tuple[pd.DataFrame, dict[str, float], int]:
    """(frame, estimate, session count) for one month."""
    first, last = month_bounds(month)
    raw = prepare_daily_full(fetch_daily(client, symbols, first, last, "raw"))
    raw = raw[raw["volume"] > 0]
    sessions = sessions_of(raw, max(1, len(symbols) // 50))
    raw = raw[raw["session_date"].isin(sessions)]
    today = dt.datetime.now(dt.UTC).date()
    minutes = minute_requests(raw, sessions, today)
    daily_requests = 2 * math.ceil(len(symbols) / 200)
    est = estimate_open5(minutes + daily_requests)
    if estimate_only:
        return pd.DataFrame(columns=OPEN5_COLUMNS), est, len(sessions)
    adjusted = prepare_daily_full(fetch_daily(client, symbols, first, last, "split"))
    daily = daily_columns(raw, adj_factors(adjusted, raw))
    frames = []
    for day in sessions:
        if day >= today:
            continue
        names = sorted(raw.loc[raw["session_date"] == day, "ticker"])
        start, end = minute_window(day)
        for chunk in batches(names, MINUTE_BATCH):
            bars = client.bars(chunk, "1Min", start, end, adjustment="raw")
            if len(bars):
                frames.append(open_minutes_wide(bars))
    minute = pd.concat(frames, ignore_index=True) if frames else open_minutes_wide(pd.DataFrame())
    # Every stock with a daily bar keeps a row; no minute bar in the window means NaN minutes.
    merged = daily.merge(minute, on=["symbol", "day"], how="left")
    merged = merged[merged["day"] < today]
    return (
        merged[OPEN5_COLUMNS].sort_values(["day", "symbol"]).reset_index(drop=True),
        est,
        len(sessions),
    )


# ---------------------------------------------------------------- stage bars30


def bars30_rows(bars: pd.DataFrame) -> pd.DataFrame:
    """Client 30-minute bars -> bars30 rows with compact dtypes, regular session only
    (bars starting 09:30-15:59 ET). `start` is the ET wall-clock start of the bar."""
    from trading_os.metrics import NEW_YORK

    if bars.empty:
        return pd.DataFrame(columns=BARS30_COLUMNS)
    local = bars["ts"].dt.tz_convert(NEW_YORK)
    minutes = local.dt.hour * 60 + local.dt.minute
    keep = ((minutes >= BARS30_SESSION[0]) & (minutes < BARS30_SESSION[1])).to_numpy()
    out = pd.DataFrame(
        {
            "symbol": bars["ticker"].to_numpy(),
            "day": local.dt.date.to_numpy(),
            "start": local.dt.tz_localize(None).to_numpy(),
            "o": bars["open"].to_numpy(dtype="float32"),
            "h": bars["high"].to_numpy(dtype="float32"),
            "l": bars["low"].to_numpy(dtype="float32"),
            "c": bars["close"].to_numpy(dtype="float32"),
            "v": bars["volume"].fillna(0).to_numpy(dtype="int64"),
            "vwap": bars["vwap"].to_numpy(dtype="float32"),
            "trade_count": bars["trades"].fillna(0).to_numpy(dtype="int32"),
        }
    )
    out = out[keep].drop_duplicates(["symbol", "start"])
    out["symbol"] = out["symbol"].astype("category")
    return out[BARS30_COLUMNS].sort_values(["symbol", "start"]).reset_index(drop=True)


def bars30_window(first: dt.date, last: dt.date, today: dt.date) -> tuple[dt.datetime, dt.datetime]:
    """UTC window covering the sessions of the month, never reaching today (SIP is refused
    for the last 15 minutes)."""
    from trading_os.metrics import NEW_YORK

    start = pd.Timestamp(f"{first} 00:00", tz=NEW_YORK).tz_convert("UTC").to_pydatetime()
    end_day = min(last + dt.timedelta(days=1), today)
    end = pd.Timestamp(f"{end_day} 00:00", tz=NEW_YORK).tz_convert("UTC").to_pydatetime()
    return start, end


def estimate_bars30(symbol_days: int, symbols: int) -> dict[str, float]:
    """Planning figures: every stock-session with a daily bar is taken to have 13 bars (an
    upper bound; thin stocks miss bars), pages of 10,000 bars, one extra page per batch."""
    batches_ = math.ceil(symbols / BARS30_BATCH)
    bars_ = symbol_days * BARS30_PER_DAY
    requests_ = math.ceil(bars_ / BARS30_PAGE) + batches_ if symbol_days else 0
    return {"bars": bars_, "requests": requests_, "minutes": requests_ / PER_MINUTE}


def build_bars30(
    client, symbols: list[str], month: str, *, estimate_only: bool = False
) -> tuple[pd.DataFrame, dict[str, float]]:
    """(frame, estimate) for one month: 30-minute bars, one request series per symbol batch
    covering the whole month (pages are full, whatever the number of sessions)."""
    first, last = month_bounds(month)
    today = dt.datetime.now(dt.UTC).date()
    if first >= today:
        return pd.DataFrame(columns=BARS30_COLUMNS), estimate_bars30(0, 0)
    if estimate_only:
        raw = prepare_daily_full(fetch_daily(client, symbols, first, last, "raw"))
        raw = raw[(raw["volume"] > 0) & (raw["session_date"] < today)]
        return pd.DataFrame(columns=BARS30_COLUMNS), estimate_bars30(len(raw), len(symbols))
    start, end = bars30_window(first, last, today)
    frames = []
    for chunk in batches(symbols, BARS30_BATCH):
        bars = client.bars(chunk, "30Min", start, end, adjustment="raw")
        if len(bars):
            frames.append(bars30_rows(bars))
    frames = [f for f in frames if len(f)]
    if not frames:
        return pd.DataFrame(columns=BARS30_COLUMNS), estimate_bars30(0, 0)
    frame = pd.concat(frames, ignore_index=True)
    frame["symbol"] = frame["symbol"].astype(str).astype("category")
    frame = frame.sort_values(["symbol", "start"]).reset_index(drop=True)
    return frame, estimate_bars30(0, 0)


# ----------------------------------------------------------------- stage days


def first5_volume(frame: pd.DataFrame) -> pd.Series:
    """Volume of the first five minutes (zero when no minute traded)."""
    return frame[[f"m{k}_v" for k in range(1, OPEN_MINUTES + 1)]].sum(axis=1, min_count=0)


def rank_open5(
    frame: pd.DataFrame,
    first: dt.date,
    last: dt.date,
    *,
    top: int = TOP_N,
    lookback: int = LOOKBACK,
    min_price: float = MIN_PRICE,
    min_volume: float = MIN_AVG_VOLUME,
    min_atr: float = MIN_ATR,
) -> pd.DataFrame:
    """Rank the stocks of each day in [first, last] by first-five-minute volume relative to its
    mean over the `lookback` sessions before. Only prior sessions feed the filter and the
    baseline (volume and ATR are split-adjusted, then restated on the prior session's basis);
    a stock missing any of those sessions is left out. `frame` holds open5 rows of the
    sessions before the month too. Ties on relative volume are broken by symbol."""
    f = frame.drop_duplicates(["symbol", "day"]).copy()
    factor = f["adj_factor"].where(f["adj_factor"] > 0).fillna(1.0)
    f["v5"] = first5_volume(f) / factor
    f["dv"] = f["day_v"] / factor
    f["fac"] = factor
    f["ah"], f["al"], f["ac"] = f["day_h"] * factor, f["day_l"] * factor, f["day_c"] * factor

    def pivot(col: str) -> pd.DataFrame:
        return f.pivot(index="day", columns="symbol", values=col).sort_index()

    v5, dv, ah, al, ac, rc = (pivot(c) for c in ("v5", "dv", "ah", "al", "ac", "day_c"))
    fac = pivot("fac")

    def prior_mean(m: pd.DataFrame) -> pd.DataFrame:
        return m.shift(1).rolling(lookback, min_periods=lookback).mean()

    pc = ac.shift(1)
    # True range; with no earlier close (the first session of the history) it is high - low.
    gap = np.fmax((ah - pc).abs(), (al - pc).abs())
    tr = (ah - al).where(gap.isna(), np.maximum(ah - al, gap))
    base = prior_mean(v5)
    rvol = v5 / base.where(base > 0)
    # The adjusted figures are put back on the price basis of the session just before the day
    # (undoing splits that happen after it), so the thresholds see what was quoted then.
    basis = fac.shift(1)
    avgvol, atr, prior_close = prior_mean(dv) * basis, prior_mean(tr) / basis, rc.shift(1)

    days = rvol.index
    rows = np.flatnonzero([first <= d <= last for d in days])
    empty = pd.DataFrame(columns=RANK_COLUMNS)
    if not len(rows):
        return empty
    arrays = [m.to_numpy()[rows] for m in (rvol, atr, avgvol, prior_close)]
    r, a, v, p = arrays
    with np.errstate(invalid="ignore"):
        ok = (r > 1) & (p > min_price) & (v >= min_volume) & (a >= min_atr)
    ri, ci = np.nonzero(ok)
    if not len(ri):
        return empty
    out = pd.DataFrame(
        {
            "symbol": rvol.columns.to_numpy()[ci],
            "day": days.to_numpy()[rows][ri],
            "rvol": r[ri, ci],
            "atr14": a[ri, ci],
            "avgvol14": v[ri, ci],
            "prior_close": p[ri, ci],
        }
    )
    out = out.sort_values(["day", "rvol", "symbol"], ascending=[True, False, True])
    out["rank"] = out.groupby("day").cumcount() + 1
    return out[out["rank"] <= top][RANK_COLUMNS].reset_index(drop=True)


def short_history_days(frame: pd.DataFrame, first: dt.date, last: dt.date) -> int:
    """Sessions in [first, last] with fewer than `LOOKBACK` sessions before them in `frame`."""
    if frame.empty:
        return 0
    days = sorted(frame["day"].unique())
    return sum(1 for k, d in enumerate(days) if first <= d <= last and k < LOOKBACK)


def estimate_days(ranks: pd.DataFrame, per_minute: float = PER_MINUTE) -> dict[str, float]:
    requests_ = sum(
        math.ceil(n / DAY_BATCH) * DAY_PAGES for n in ranks.groupby("day").size().tolist()
    )
    return {"requests": requests_, "minutes": requests_ / per_minute}


def day_rows(bars: pd.DataFrame) -> pd.DataFrame:
    """Client minute bars -> orbday rows, regular session only (09:30-15:59 ET)."""
    from trading_os.metrics import NEW_YORK

    if bars.empty:
        return pd.DataFrame(columns=DAY_COLUMNS)
    local = bars["ts"].dt.tz_convert(NEW_YORK)
    minutes = local.dt.hour * 60 + local.dt.minute
    keep = (minutes >= 9 * 60 + 30) & (minutes < 16 * 60)
    out = pd.DataFrame(
        {
            "symbol": bars["ticker"],
            "day": local.dt.date,
            "ts": bars["ts"],
            "o": bars["open"],
            "h": bars["high"],
            "l": bars["low"],
            "c": bars["close"],
            "v": bars["volume"],
        }
    )
    return out[keep].reset_index(drop=True)


def build_days(client, ranks: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Full-day minute bars for every ranked (symbol, day). Returns (frame, requests)."""
    frames: list[pd.DataFrame] = []
    requests_ = 0
    for day, part in ranks.groupby("day"):
        start = minute_window(day)[0]
        end = pd.Timestamp(f"{day} 16:00", tz="America/New_York").tz_convert("UTC").to_pydatetime()
        for chunk in batches(sorted(part["symbol"]), DAY_BATCH):
            bars = client.bars(chunk, "1Min", start, end, adjustment="raw")
            requests_ += 1
            if len(bars):
                frames.append(day_rows(bars))
    frame = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=DAY_COLUMNS)
    return frame.sort_values(["symbol", "day", "ts"]).reset_index(drop=True), requests_


def load_open5(folder: Path, months: Iterable[str], *, with_delisted: bool = False) -> pd.DataFrame:
    prefixes = ("", "delisted_") if with_delisted else ("",)
    paths = [folder / (p + open5_name(m)) for m in months for p in prefixes]
    files = [f for f in paths if f.exists()]
    frames = [pd.read_parquet(f) for f in files]
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=OPEN5_COLUMNS)


def write_parquet(frame: pd.DataFrame, path: Path) -> None:
    from trading_os.store import PARQUET_OPTIONS

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    frame.to_parquet(tmp, **PARQUET_OPTIONS)
    tmp.replace(path)


def check(folder: Path) -> int:
    parts = {
        p: sorted(folder.glob(f"{p}_*.parquet")) for p in ("open5", "orbrank", "orbday", "bars30")
    }
    for prefix, files in parts.items():
        rows = sum(len(pd.read_parquet(f, columns=["symbol"])) for f in files)
        status(f"Open minutes {prefix}: {len(files)} files, {rows} rows")
    return 0 if any(parts.values()) else 1


def _client() -> AlpacaClient | None:
    import os

    key = os.environ.get("ALPACA_API_KEY_ID", "")
    secret = os.environ.get("ALPACA_API_SECRET_KEY", "")
    if not key or not secret:
        status("Open minutes: ALPACA_API_KEY_ID / ALPACA_API_SECRET_KEY not set")
        return None
    return make_client(key, secret)


def _prefix(keys: Path | None) -> str:
    """Files of the delisted stocks get their own names: the held files are never replaced."""
    return "delisted_" if keys else ""


def _universe(client, extra: list[str]) -> list[str]:
    assets = [{**a, "status": s} for s in ("active", "inactive") for a in client.assets(s)]
    return sorted(set(common_stocks(assets)) | set(extra))


def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Opening-range minute data")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan", help="print the matrix JSON of the months still to build")
    p.add_argument("--stage", choices=STAGES, required=True)
    p.add_argument("--months", required=True, help="FIRST..LAST as YYYY-MM")
    p.add_argument("--existing", type=Path, help="text file, one uploaded asset name per line")
    p.add_argument("--redo", action="store_true")
    o = sub.add_parser("open5", help="build one month of first-five-minute bars")
    o.add_argument("--month", required=True)
    o.add_argument("--out", type=Path, required=True)
    o.add_argument("--extra", type=Path, help="text file of extra symbols, one per line")
    o.add_argument(
        "--keys",
        type=Path,
        help="keys.parquet of the joined delisted stocks: ask for those stocks only",
    )
    o.add_argument("--estimate-only", action="store_true")
    b = sub.add_parser("bars30", help="build months of 30-minute bars of every stock")
    b.add_argument("--months", required=True, help="space-separated YYYY-MM list or FIRST..LAST")
    b.add_argument("--out", type=Path, required=True)
    b.add_argument("--extra", type=Path, help="text file of extra symbols, one per line")
    b.add_argument(
        "--keys",
        type=Path,
        help="keys.parquet of the joined delisted stocks: ask for those stocks only",
    )
    b.add_argument("--estimate-only", action="store_true")
    d = sub.add_parser("days", help="rank one month and fetch full-day bars")
    d.add_argument("--month", required=True)
    d.add_argument("--inputs", type=Path, required=True, help="folder with the open5 files")
    d.add_argument("--out", type=Path, required=True)
    d.add_argument("--keys", type=Path, help="keys.parquet of the joined delisted stocks")
    d.add_argument("--estimate-only", action="store_true")
    c = sub.add_parser("check", help="count the files and rows in a folder")
    c.add_argument("folder", type=Path)
    args = parser.parse_args(argv)

    if args.cmd == "plan":
        have = set(args.existing.read_text().split()) if args.existing else set()
        items = plan(args.stage, args.months, have, redo=args.redo)
        print(json.dumps({"include": items}))  # stdout is the matrix only
        print(
            f"Open minutes {args.stage}: {len(items)} months to build, {len(have)} uploaded",
            file=sys.stderr,
        )
        return 0
    if args.cmd == "check":
        return check(args.folder)

    if args.cmd == "open5":
        client, keys = with_keys(_client(), args.keys)
        if client is None:
            return 1
        extra = read_symbols(args.extra)
        month_first = month_bounds(args.month)[0]
        symbols = alive(keys, month_first) if args.keys else _universe(client, extra)
        frame, est, n_sessions = build_open5(
            client, symbols, args.month, estimate_only=args.estimate_only
        )
        status(
            f"Open minutes open5 {args.month}: {len(symbols)} stocks ({len(extra)} extra), "
            f"{n_sessions} sessions, about {est['requests']:.0f} requests, "
            f"{est['minutes']:.0f} minutes"
        )
        if args.estimate_only:
            return 0
        status(f"Open minutes open5 {args.month}: {len(frame)} rows")
        write_parquet(frame, args.out / (_prefix(args.keys) + open5_name(args.month)))
        return 0

    if args.cmd == "bars30":
        client, keys = with_keys(_client(), args.keys)
        if client is None:
            return 1
        extra = read_symbols(args.extra)
        symbols = [] if args.keys else _universe(client, extra)
        months = [m for part in args.months.split() for m in month_range(part)]
        total = {"requests": 0.0, "minutes": 0.0}
        for month in months:
            if args.keys:
                symbols = alive(keys, month_bounds(month)[0])
            frame, est = build_bars30(client, symbols, month, estimate_only=args.estimate_only)
            total = {k: total[k] + est[k] for k in total}
            if args.estimate_only:
                status(
                    f"Open minutes bars30 {month}: {len(symbols)} stocks ({len(extra)} extra), "
                    f"up to {est['bars']:.0f} bars, about {est['requests']:.0f} requests, "
                    f"{est['minutes']:.0f} minutes"
                )
                continue
            status(f"Open minutes bars30 {month}: {len(frame)} rows")
            write_parquet(frame, args.out / (_prefix(args.keys) + bars30_name(month)))
        if args.estimate_only:
            status(
                f"Open minutes bars30 total {len(months)} months: about "
                f"{total['requests']:.0f} requests, {total['minutes']:.0f} minutes"
            )
        return 0

    first, last = month_bounds(args.month)
    pair = [previous_month(args.month), args.month]
    frame = load_open5(args.inputs, pair, with_delisted=args.keys is not None)
    ranks = rank_open5(frame, first, last)
    est = estimate_days(ranks)
    status(
        f"Open minutes days {args.month}: {frame['day'].nunique() if len(frame) else 0} sessions "
        f"read, {short_history_days(frame, first, last)} days without 14 prior sessions "
        f"(skipped), {len(ranks)} ranked rows, about {est['requests']:.0f} requests, "
        f"{est['minutes']:.0f} minutes"
    )
    if args.estimate_only:
        return 0
    client, _ = with_keys(_client(), args.keys)
    if client is None:
        return 1
    bars, requests_ = build_days(client, ranks)
    status(f"Open minutes days {args.month}: {requests_} requests, {len(bars)} minute rows")
    write_parquet(ranks, args.out / (_prefix(args.keys) + rank_name(args.month)))
    write_parquet(bars, args.out / (_prefix(args.keys) + day_name(args.month)))
    return 0


def main(argv: list[str] | None = None) -> int:
    from trading_os.logsafe import run_guarded

    return run_guarded(lambda: _main(argv), None, "Open minutes")


if __name__ == "__main__":
    raise SystemExit(main())
