"""Minute bars for gap days (Emil, 2 Dec 2026), for the gap-and-go and EP entry-timing studies.

One file per month, `gapmin_YYYY-MM.parquet`. A pair is a (stock, day). Pairs come from two
places: every US common stock whose open was at least 1.20 x the prior close that day (found
from Alpaca daily bars, listed and delisted names), plus an optional private list of pairs
(a parquet or CSV with `symbol` and `day`) so signal days that must not live in this public
repo can be added. For each pair the file holds 1-minute bars (SIP feed, raw prices) for the
day 04:00-20:00 ET (role `gapday`), the prior session 15:00-20:00 ET (`prior`) and the next
session 04:00-20:00 ET (`next`). `adj_factor` is split-adjusted close / raw close of that
bar's own session: multiply raw prices by it to compare across a split.

Jobs print counts only (the repo is public). Alpaca free plan: at most 180 requests a minute.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import re
import sys
from collections.abc import Iterable, Iterator
from pathlib import Path

import pandas as pd

from trading_os.alpaca import SYMBOL_SHAPE, AlpacaClient
from trading_os.keyed_bars import alive, with_keys
from trading_os.logsafe import status

GAP_RATIO = 1.20  # open / prior close
PER_MINUTE = 170  # under Alpaca's 180 a minute
DAILY_BATCH = 200  # symbols per daily-bar request
MINUTE_BATCH = 25  # symbols per minute-bar request (about one page of 10,000 bars)
PAGES_PER_REQUEST = 1.5  # planning figure for the estimate
MARGIN_DAYS = 10  # calendar days read around the month for the prior and next session
OUT_COLUMNS = ["symbol", "day", "role", "ts", "o", "h", "l", "c", "v", "vwap", "n", "adj_factor"]
NOT_COMMON = re.compile(
    r"\b(etf|etn|etp|fund|funds|warrants?|rights?|units?|preferred|pref|depositary|"
    r"notes?|index|ishares|spdr|proshares|direxion|vaneck|wisdomtree|grayscale|"
    r"(gold|silver|bitcoin|ether|ethereum|currency|commodity|oil)\s+trust)\b",
    re.IGNORECASE,
)
NO_EXCHANGE = ("OTC", None, "")


def output_name(month: str) -> str:
    return f"gapmin_{month}.parquet"


def month_range(spec: str) -> list[str]:
    """'2016-01..2016-03' -> ['2016-01', '2016-02', '2016-03']; a single month is allowed."""
    first, _, last = spec.strip().partition("..")
    last = last or first
    y, m = int(first[:4]), int(first[5:7])
    end = (int(last[:4]), int(last[5:7]))
    out = []
    while (y, m) <= end:
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def month_bounds(month: str) -> tuple[dt.date, dt.date]:
    y, m = int(month[:4]), int(month[5:7])
    first = dt.date(y, m, 1)
    return first, dt.date(y + m // 12, m % 12 + 1, 1) - dt.timedelta(days=1)


def plan(spec: str, existing: Iterable[str], *, redo: bool = False) -> list[dict]:
    """Matrix items {month, name} still to build; files already uploaded are skipped."""
    have = set(existing)
    return [
        {"month": month, "name": output_name(month)}
        for month in month_range(spec)
        if redo or output_name(month) not in have
    ]


def is_common_stock(asset: dict) -> bool:
    """A listed or delisted US exchange stock that is not a fund, warrant, unit, right,
    note or preferred share (judged from the symbol shape, exchange and name)."""
    symbol = asset.get("symbol") or ""
    if asset.get("exchange") in NO_EXCHANGE or not SYMBOL_SHAPE.match(symbol):
        return False
    return not NOT_COMMON.search(asset.get("name") or "")


def common_stocks(assets: Iterable[dict]) -> list[str]:
    return sorted({a["symbol"] for a in assets if is_common_stock(a)})


def batches(items: list, size: int) -> Iterator[list]:
    for k in range(0, len(items), size):
        yield items[k : k + size]


def prepare_daily(bars: pd.DataFrame) -> pd.DataFrame:
    """ticker, session_date, open, close from client daily bars."""
    from trading_os.metrics import NEW_YORK

    if bars.empty:
        return pd.DataFrame(columns=["ticker", "session_date", "open", "close"])
    out = bars[["ticker", "ts", "open", "close"]].copy()
    out["session_date"] = out["ts"].dt.tz_convert(NEW_YORK).dt.date
    return out.drop(columns="ts").drop_duplicates(["ticker", "session_date"])


def sessions_of(daily: pd.DataFrame, min_symbols: int = 1) -> list[dt.date]:
    """Trading days seen in the daily bars (a day counts when `min_symbols` stocks traded)."""
    if daily.empty:
        return []
    counts = daily.groupby("session_date")["ticker"].nunique()
    return sorted(counts[counts >= min_symbols].index)


def find_gaps(
    daily: pd.DataFrame, sessions: list[dt.date], first: dt.date, last: dt.date, ratio: float
) -> pd.DataFrame:
    """(symbol, day) where open >= ratio x the close of the immediately preceding session.
    A stock missing from that preceding session is not a gap (a halt or no trades)."""
    cols = ["symbol", "day"]
    if daily.empty or len(sessions) < 2:
        return pd.DataFrame(columns=cols)
    previous = dict(zip(sessions[1:], sessions[:-1], strict=True))
    frame = daily.sort_values(["ticker", "session_date"]).copy()
    frame["prev_close"] = frame.groupby("ticker")["close"].shift()
    frame["prev_date"] = frame.groupby("ticker")["session_date"].shift()
    frame["expected"] = frame["session_date"].map(previous)
    hit = (
        (frame["session_date"] >= first)
        & (frame["session_date"] <= last)
        & (frame["prev_date"] == frame["expected"])
        & (frame["prev_close"] > 0)
        & (frame["open"] >= ratio * frame["prev_close"])
    )
    return (
        frame.loc[hit, ["ticker", "session_date"]]
        .rename(columns={"ticker": "symbol", "session_date": "day"})
        .reset_index(drop=True)
    )


def read_extra(path: Path | None) -> pd.DataFrame:
    """The private pair list (parquet or CSV): columns symbol and day (ticker and
    session_date are accepted too)."""
    cols = ["symbol", "day"]
    if path is None or not Path(path).exists():
        return pd.DataFrame(columns=cols)
    path = Path(path)
    frame = pd.read_parquet(path) if path.suffix == ".parquet" else pd.read_csv(path)
    frame = frame.rename(columns={"ticker": "symbol", "session_date": "day"})
    out = frame[cols].dropna().copy()
    out["symbol"] = out["symbol"].astype(str).str.strip().str.upper()
    out["day"] = pd.to_datetime(out["day"]).dt.date
    return out


def merge_pairs(
    gaps: pd.DataFrame,
    extra: pd.DataFrame,
    sessions: list[dt.date],
    first: dt.date,
    last: dt.date,
) -> pd.DataFrame:
    """Union of both lists, deduplicated, inside the month and on a trading day, with the
    prior and next session of each day (`next` is None when there is none)."""
    both = pd.concat([gaps[["symbol", "day"]], extra[["symbol", "day"]]], ignore_index=True)
    both = both.drop_duplicates().sort_values(["day", "symbol"]).reset_index(drop=True)
    index = {d: i for i, d in enumerate(sessions)}
    keep = both["day"].map(lambda d: first <= d <= last and index.get(d, 0) > 0)
    both = both[keep].reset_index(drop=True)
    both["prior"] = both["day"].map(lambda d: sessions[index[d] - 1])
    both["next"] = both["day"].map(
        lambda d: sessions[index[d] + 1] if index[d] + 1 < len(sessions) else None
    )
    return both


def windows(
    day: dt.date, prior: dt.date, nxt: dt.date | None
) -> dict[str, tuple[dt.datetime, dt.datetime]]:
    """role -> (start, end) in UTC."""
    from trading_os.metrics import NEW_YORK

    def span(d: dt.date, a: str, b: str):
        def at(t: str):
            return pd.Timestamp(f"{d} {t}", tz=NEW_YORK).tz_convert("UTC").to_pydatetime()

        return at(a), at(b)

    out = {"gapday": span(day, "04:00", "20:00"), "prior": span(prior, "15:00", "20:00")}
    if nxt is not None:
        out["next"] = span(nxt, "04:00", "20:00")
    return out


def estimate(pairs: pd.DataFrame, per_minute: float = PER_MINUTE) -> dict[str, float]:
    """Minute-bar requests and runtime for the pairs (planning figures)."""
    requests_ = 0
    for _, part in pairs.groupby("day"):
        roles = 2 + int(part["next"].notna().any())
        requests_ += math.ceil(len(part) / MINUTE_BATCH) * roles
    calls = requests_ * PAGES_PER_REQUEST
    return {
        "pairs": len(pairs),
        "requests": requests_,
        "calls": calls,
        "minutes": calls / per_minute,
    }


def make_client(key: str, secret: str) -> AlpacaClient:
    return AlpacaClient(key, secret, per_minute=PER_MINUTE)


def fetch_daily(
    client, symbols: list[str], start: dt.date, end: dt.date, adjustment: str
) -> pd.DataFrame:
    s = dt.datetime(start.year, start.month, start.day, tzinfo=dt.UTC)
    e = dt.datetime(end.year, end.month, end.day, 23, 59, tzinfo=dt.UTC)
    yesterday = dt.datetime.now(dt.UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    e = min(e, yesterday)  # SIP is refused for the last 15 minutes
    frames = [
        client.bars(chunk, "1Day", s, e, adjustment=adjustment)
        for chunk in batches(symbols, DAILY_BATCH)
    ]
    frames = [f for f in frames if len(f)]
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def month_pairs(
    client, symbols: list[str], month: str, extra: pd.DataFrame, ratio: float = GAP_RATIO
) -> tuple[pd.DataFrame, list[dt.date]]:
    """(pairs, sessions) for one month."""
    first, last = month_bounds(month)
    start, end = first - dt.timedelta(days=MARGIN_DAYS), last + dt.timedelta(days=MARGIN_DAYS)
    daily = prepare_daily(fetch_daily(client, symbols, start, end, "split"))
    sessions = sessions_of(daily, min_symbols=max(1, len(symbols) // 50))
    gaps = find_gaps(daily, sessions, first, last, ratio)
    pairs = merge_pairs(gaps, extra, sessions, first, last)
    # A next session this recent is not safe to ask for (SIP needs 15 minutes of age).
    today = dt.datetime.now(dt.UTC).date()
    pairs["next"] = pairs["next"].map(lambda d: d if d is not None and d < today else None)
    return pairs, sessions


def factors(client, pairs: pd.DataFrame, month: str) -> dict[tuple[str, dt.date], float]:
    """(symbol, session) -> split-adjusted close / raw close."""
    first, last = month_bounds(month)
    start, end = first - dt.timedelta(days=MARGIN_DAYS), last + dt.timedelta(days=MARGIN_DAYS)
    symbols = sorted(set(pairs["symbol"]))
    adj = prepare_daily(fetch_daily(client, symbols, start, end, "split"))
    raw = prepare_daily(fetch_daily(client, symbols, start, end, "raw"))
    both = adj.merge(raw, on=["ticker", "session_date"], suffixes=("_adj", "_raw"))
    both = both[both["close_raw"] > 0]
    ratio = both["close_adj"] / both["close_raw"]
    return dict(zip(zip(both["ticker"], both["session_date"], strict=True), ratio, strict=True))


def minute_rows(
    bars: pd.DataFrame, role: str, day_of: dict[str, dt.date], session: dt.date, factor: dict
) -> pd.DataFrame:
    if bars.empty:
        return pd.DataFrame(columns=OUT_COLUMNS)
    out = pd.DataFrame(
        {
            "symbol": bars["ticker"],
            "day": bars["ticker"].map(day_of),
            "role": role,
            "ts": bars["ts"],
            "o": bars["open"],
            "h": bars["high"],
            "l": bars["low"],
            "c": bars["close"],
            "v": bars["volume"],
            "vwap": bars["vwap"],
            "n": bars["trades"],
        }
    )
    out["adj_factor"] = [factor.get((s, session)) for s in bars["ticker"]]
    return out[OUT_COLUMNS]


def build_month(client, pairs: pd.DataFrame, factor: dict) -> tuple[pd.DataFrame, int]:
    """Minute bars for every pair. Returns (frame, request count)."""
    frames: list[pd.DataFrame] = []
    requests_ = 0
    for day, part in pairs.groupby("day"):
        prior = part["prior"].iloc[0]
        nxt = part["next"].iloc[0] if part["next"].notna().all() else None
        spans = windows(day, prior, nxt)
        sessions = {"gapday": day, "prior": prior, "next": nxt}
        day_of = dict(zip(part["symbol"], part["day"], strict=True))
        for chunk in batches(sorted(part["symbol"]), MINUTE_BATCH):
            for role, (start, end) in spans.items():
                bars = client.bars(chunk, "1Min", start, end, adjustment="raw")
                requests_ += 1
                if len(bars):
                    frames.append(minute_rows(bars, role, day_of, sessions[role], factor))
    frame = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=OUT_COLUMNS)
    return frame.sort_values(["symbol", "day", "ts"]).reset_index(drop=True), requests_


def probe_delisted(client, assets: list[dict], tries: int = 5) -> tuple[int, int]:
    """Does Alpaca return bars for delisted names? Counts (probed, with bars) over a few
    inactive assets spread across the list; the symbols are never printed."""
    inactive = sorted(
        a["symbol"] for a in assets if a.get("status") == "inactive" and is_common_stock(a)
    )
    if not inactive:
        return 0, 0
    picked = inactive[:: max(1, len(inactive) // tries)][:tries]
    start = dt.datetime(2016, 1, 4, tzinfo=dt.UTC)
    end = dt.datetime(2022, 12, 30, tzinfo=dt.UTC)
    return len(picked), sum(1 for s in picked if len(client.bars([s], "1Day", start, end)))


def check(folder: Path) -> int:
    files = sorted(folder.glob("gapmin_*.parquet"))
    rows = sum(len(pd.read_parquet(f, columns=["symbol"])) for f in files)
    status(f"Gap minutes: {len(files)} files, {rows} rows")
    return 0 if files else 1


def _client() -> AlpacaClient | None:
    import os

    key = os.environ.get("ALPACA_API_KEY_ID", "")
    secret = os.environ.get("ALPACA_API_SECRET_KEY", "")
    if not key or not secret:
        status("Gap minutes: ALPACA_API_KEY_ID / ALPACA_API_SECRET_KEY not set")
        return None
    return make_client(key, secret)


def _all_assets(client) -> list[dict]:
    return [{**a, "status": s} for s in ("active", "inactive") for a in client.assets(s)]


def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Minute bars for gap days")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan", help="print the matrix JSON of the months still to build")
    p.add_argument("--months", required=True, help="FIRST..LAST as YYYY-MM")
    p.add_argument("--existing", type=Path, help="text file, one uploaded asset name per line")
    p.add_argument("--redo", action="store_true")
    sub.add_parser("probe", help="count: does Alpaca return bars for delisted stocks")
    b = sub.add_parser("build", help="build one month")
    b.add_argument("--month", required=True, help="YYYY-MM")
    b.add_argument("--out", type=Path, required=True)
    b.add_argument("--extra", type=Path, help="parquet or CSV of extra (symbol, day) pairs")
    b.add_argument(
        "--keys",
        type=Path,
        help="keys.parquet of the joined delisted stocks: ask for those stocks only",
    )
    b.add_argument("--estimate-only", action="store_true", help="find the pairs, fetch no minutes")
    c = sub.add_parser("check", help="count the files and rows in a folder")
    c.add_argument("folder", type=Path)
    args = parser.parse_args(argv)

    if args.cmd == "plan":
        have = set(args.existing.read_text().split()) if args.existing else set()
        items = plan(args.months, have, redo=args.redo)
        print(json.dumps({"include": items}))  # stdout is the matrix only
        print(f"Gap minutes: {len(items)} files to build, {len(have)} uploaded", file=sys.stderr)
        return 0
    if args.cmd == "check":
        return check(args.folder)
    keyed = getattr(args, "keys", None)
    client, keys = with_keys(_client(), keyed)
    if client is None:
        return 1
    assets = [] if keyed else _all_assets(client)
    if args.cmd == "probe":
        probed, found = probe_delisted(client, assets)
        status(f"Gap minutes probe: {probed} delisted stocks tried, {found} returned bars")
        return 0

    symbols = alive(keys, month_bounds(args.month)[0]) if keyed else common_stocks(assets)
    extra = read_extra(args.extra)
    if keyed:  # the other pairs of the list are in the held files already
        extra = extra[extra["symbol"].isin(set(symbols))]
    pairs, sessions = month_pairs(client, symbols, args.month, extra)
    est = estimate(pairs)
    daily_requests = 3 * math.ceil(len(symbols) / DAILY_BATCH)
    status(
        f"Gap minutes {args.month}: {len(symbols)} stocks, {len(sessions)} sessions, "
        f"{est['pairs']} pairs ({len(extra)} in the extra list), "
        f"about {est['calls'] + daily_requests:.0f} requests, {est['minutes']:.0f} minutes"
    )
    if args.estimate_only:
        return 0
    if len(pairs):
        frame, requests_ = build_month(client, pairs, factors(client, pairs, args.month))
    else:
        frame, requests_ = pd.DataFrame(columns=OUT_COLUMNS), 0
    status(f"Gap minutes {args.month}: {requests_} minute requests, {len(frame)} rows")
    from trading_os.store import PARQUET_OPTIONS

    args.out.mkdir(parents=True, exist_ok=True)
    path = args.out / (("delisted_" if keyed else "") + output_name(args.month))
    tmp = path.with_name(path.name + ".tmp")
    frame.to_parquet(tmp, **PARQUET_OPTIONS)
    tmp.replace(path)
    return 0


def main(argv: list[str] | None = None) -> int:
    from trading_os.logsafe import run_guarded

    return run_guarded(lambda: _main(argv), None, "Gap minutes")


if __name__ == "__main__":
    raise SystemExit(main())
