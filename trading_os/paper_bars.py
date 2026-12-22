"""Paper bars (Emil, 22 Dec 2026): 5-minute bars of QQQ and the micro Nasdaq future (MNQ), saved
once a week for the paper test he approved. Nothing is traded, signalled or pushed from them.

One table per symbol and session in the private data repo, written once and never rewritten:

  data/paper_bars/<symbol>/YYYY-MM-DD.parquet
  data/paper_bars/gaps.json     sessions the source no longer has (only ever added to)

Sources: QQQ from Alpaca (raw prices, history always available), MNQ from Yahoo's delayed
continuous front contract, which keeps 5-minute bars for the last 60 days only. So every run asks
for every session since FIRST_SESSION that is not saved yet, not just the last week: a missed week
is repaired by the next run, and it takes about eight missed weeks in a row to lose a day.

A session is saved only when its bars are complete enough (`is_complete`). Any session still
missing after the run makes the job fail, after the good ones are saved. A day the source has
dropped (older than its oldest bar) is written to gaps.json: that run fails, later runs only count
it. A run where the source did not answer never writes a gap.

This repo is public and so are its logs: row and session counts only, never a price.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import time
from collections.abc import Callable
from pathlib import Path

import pandas as pd
import requests

from trading_os import clock, timer
from trading_os.alpaca import AlpacaClient
from trading_os.config import load_config
from trading_os.logsafe import run_guarded, status
from trading_os.store import PARQUET_OPTIONS

LABEL = "Paper bars"
FIRST_SESSION = dt.date(2026, 12, 1)  # the test starts 28 Dec; its widths need 14 sessions before
SYMBOLS = ("QQQ", "MNQ")
BAR_MINUTES = 5
MIN_SHARE = 70 / 78  # the backtest's rule for a full session: at least 70 of its 78 bars
SETTLE = dt.timedelta(hours=2)  # Yahoo is delayed: a session counts as over 2 hours after it closed
YAHOO_URL = "https://query1.finance.yahoo.com/v8/finance/chart/MNQ=F"
YAHOO_DAYS = 60  # at least this many calendar days of 5-minute bars (22 Dec 2026: 71 came back)
SOON_DAYS = 21  # a missing session this close to leaving Yahoo is counted apart
USER_AGENT = "Mozilla/5.0 (compatible; data-archive-bot)"
TIMEOUT = 30
ATTEMPTS = 3
COLUMNS = ["ts", "open", "high", "low", "close", "volume", "vwap", "contract"]

Fetch = Callable[[dt.date, dt.date], pd.DataFrame]  # first and last session -> bars (ts in UTC)


class SourceError(RuntimeError):
    """A source's answer was not what the parser expects."""


# --------------------------------------------------------------------------- paths


def bar_path(data_dir: Path, symbol: str, day: dt.date) -> Path:
    return Path(data_dir) / "data" / "paper_bars" / symbol / f"{day.isoformat()}.parquet"


def gaps_path(data_dir: Path) -> Path:
    return Path(data_dir) / "data" / "paper_bars" / "gaps.json"


def load_gaps(data_dir: Path) -> dict[str, list[str]]:
    path = gaps_path(data_dir)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def add_gaps(data_dir: Path, symbol: str, days: list[dt.date]) -> None:
    gaps = load_gaps(data_dir)
    gaps[symbol] = sorted({*gaps.get(symbol, []), *(d.isoformat() for d in days)})
    path = gaps_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(gaps, indent=1) + "\n", encoding="utf-8")
    tmp.replace(path)


def write_once(data_dir: Path, symbol: str, day: dt.date, bars: pd.DataFrame) -> bool:
    """Save one session. False (nothing written) when it is already there."""
    path = bar_path(data_dir, symbol, day)
    if path.exists():
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    bars.to_parquet(tmp, **PARQUET_OPTIONS)
    tmp.replace(path)
    return True


# --------------------------------------------------------------------------- sources


def parse_yahoo(body: dict) -> pd.DataFrame:
    """Yahoo's chart answer as bars. Slots without a price (null) are left out."""
    try:
        result = body["chart"]["result"][0]
        meta, stamps = result["meta"], result["timestamp"]
        quote = result["indicators"]["quote"][0]
        frame = pd.DataFrame({k: quote[k] for k in ("open", "high", "low", "close", "volume")})
        frame.insert(0, "ts", pd.to_datetime(pd.Series(stamps, dtype="int64"), unit="s", utc=True))
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise SourceError(f"Yahoo's answer has another shape ({type(exc).__name__})") from None
    if meta.get("dataGranularity") != f"{BAR_MINUTES}m":
        raise SourceError("Yahoo sent another bar size")
    prices = ["open", "high", "low", "close"]
    frame[[*prices, "volume"]] = frame[[*prices, "volume"]].astype("float64")
    frame = frame.dropna(subset=prices)
    frame["vwap"] = float("nan")
    contract = meta.get("underlyingSymbol")  # which month is the front one, when Yahoo says so
    frame["contract"] = pd.Series(contract, index=frame.index, dtype="string")
    return frame[COLUMNS]


def fetch_yahoo(
    first: dt.date,
    last: dt.date,
    *,
    session: requests.Session | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> pd.DataFrame:
    """All 5-minute MNQ bars Yahoo still has (one request; the dates are not needed)."""
    http = session or requests.Session()
    problem = "no answer"
    for attempt in range(1, ATTEMPTS + 1):
        try:
            response = http.get(
                YAHOO_URL,
                params={"interval": f"{BAR_MINUTES}m", "range": f"{YAHOO_DAYS}d"},
                headers={"User-Agent": USER_AGENT},
                timeout=TIMEOUT,
            )
            if response.status_code == 200:
                return parse_yahoo(response.json())
            problem = f"HTTP {response.status_code}"
        except (requests.RequestException, ValueError) as exc:
            problem = type(exc).__name__
        if attempt < ATTEMPTS:
            sleep(20 * attempt)
    raise SourceError(f"Yahoo: {problem}")


def fetch_alpaca(
    first: dt.date, last: dt.date, *, client: AlpacaClient | None = None
) -> pd.DataFrame:
    """Raw QQQ bars from the full (SIP) tape, as in the backtest. The thin IEX fallback has a sliver
    of the volume, so its bars are refused."""
    client = client or AlpacaClient(
        os.environ.get("ALPACA_API_KEY_ID", ""), os.environ.get("ALPACA_API_SECRET_KEY", "")
    )
    start = dt.datetime.combine(first, dt.time(0), tzinfo=dt.UTC)
    end = dt.datetime.combine(last + dt.timedelta(days=1), dt.time(0), tzinfo=dt.UTC)
    bars = client.bars(["QQQ"], f"{BAR_MINUTES}Min", start, end, adjustment="raw")
    if client.feed != "sip":
        raise SourceError("Alpaca: only the thin feed was available")
    return bars.assign(contract=pd.Series(pd.NA, index=bars.index, dtype="string"))[COLUMNS]


FETCH: dict[str, Fetch] = {"QQQ": fetch_alpaca, "MNQ": fetch_yahoo}
KEEPS_DAYS: dict[str, int | None] = {"QQQ": None, "MNQ": YAHOO_DAYS}  # None: any age


# --------------------------------------------------------------------------- sessions


def session_bars(bars: pd.DataFrame, day: dt.date, close: dt.datetime) -> pd.DataFrame:
    """The bars that start between 09:30 and the session's close (New York), oldest first."""
    opens = dt.datetime.combine(day, dt.time(9, 30), tzinfo=clock.NEW_YORK)
    inside = bars[(bars["ts"] >= opens) & (bars["ts"] < close)]
    on_grid = inside["ts"].dt.minute.mod(BAR_MINUTES).eq(0) & inside["ts"].dt.second.eq(0)
    return inside[on_grid].drop_duplicates("ts").sort_values("ts").reset_index(drop=True)


def is_complete(bars: pd.DataFrame, day: dt.date, close: dt.datetime) -> bool:
    """The first and last bar are there, and at least 70 of 78 (the same share of a half day)."""
    opens = dt.datetime.combine(day, dt.time(9, 30), tzinfo=clock.NEW_YORK)
    slots = round((close - opens).total_seconds() / 60 / BAR_MINUTES)
    if bars.empty or len(bars) < MIN_SHARE * slots - 1e-9:
        return False
    last = close - dt.timedelta(minutes=BAR_MINUTES)
    return bars["ts"].iloc[0] == opens and bars["ts"].iloc[-1] == last


def wanted(schedule, now: dt.datetime) -> list[dt.date]:
    """Every session since FIRST_SESSION that ended at least SETTLE ago."""
    days = clock.sessions_between(schedule, FIRST_SESSION, clock.ny_time(schedule, now).date())
    return [d for d in days if clock.session_close(schedule, d) + SETTLE <= now]


# --------------------------------------------------------------------------- run


def save_symbol(data_dir: Path, schedule, symbol: str, now: dt.datetime, fetch: Fetch) -> bool:
    """Save every session of `symbol` that is not saved yet. True when none is missing."""
    known = set(load_gaps(data_dir).get(symbol, []))
    todo = [
        d
        for d in wanted(schedule, now)
        if d.isoformat() not in known and not bar_path(data_dir, symbol, d).exists()
    ]
    if not todo:
        status(f"{LABEL}: {symbol} nothing new, {len(known)} known gaps")
        return True
    problem = ""
    try:
        bars = fetch(todo[0], todo[-1])
    except Exception as exc:  # noqa: BLE001 - the other symbol is still saved; no detail in a public log
        bars = pd.DataFrame(columns=COLUMNS)
        bars["ts"] = pd.to_datetime(bars["ts"], utc=True)
        problem = str(exc) if isinstance(exc, SourceError) else type(exc).__name__
    missing, saved, rows = [], 0, 0
    for day in todo:
        close = clock.session_close(schedule, day)
        part = session_bars(bars, day, close)
        if not is_complete(part, day, close):
            missing.append(day)
        elif write_once(data_dir, symbol, day, part):
            saved, rows = saved + 1, rows + len(part)
    keeps, today = KEEPS_DAYS[symbol], clock.ny_time(schedule, now).date()
    ages = {d: (today - d).days for d in missing}
    lost: list[dt.date] = []
    if keeps is not None and not problem and len(bars):  # only when the source answered
        oldest = bars["ts"].min().tz_convert(clock.NEW_YORK).date()
        lost = [d for d in missing if d < oldest and ages[d] > keeps]
    soon = [
        d for d in missing if keeps is not None and d not in lost and ages[d] > keeps - SOON_DAYS
    ]
    if lost:
        add_gaps(data_dir, symbol, lost)
    status(
        f"{LABEL}: {symbol} {saved} sessions saved ({rows} rows), {len(missing)} missing "
        f"({len(soon)} may leave the source within {SOON_DAYS} days, {len(lost)} lost), "
        f"{len(known)} known gaps"
    )
    if problem:
        status(f"{LABEL}: {symbol} source FAILED ({problem})")
    return not missing and not problem


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Paper bars: 5-minute QQQ and MNQ bars, weekly")
    parser.add_argument("--data-dir", type=Path, default=os.environ.get("DATA_DIR"))
    args = parser.parse_args(argv)
    if args.data_dir is None:
        parser.error("--data-dir or DATA_DIR is required")
    if timer.skip("paper-bars", LABEL):
        return 0
    return run_guarded(lambda: _run(args), Path(args.data_dir) / "logs", LABEL)


def _run(args: argparse.Namespace) -> int:
    schedule, now = load_config().schedule, dt.datetime.now(dt.UTC)
    good = [save_symbol(args.data_dir, schedule, s, now, FETCH[s]) for s in SYMBOLS]
    if all(good):
        status(f"{LABEL}: complete")
        return 0
    status(f"{LABEL}: bars are missing, the job fails so that it is seen")
    return 1
