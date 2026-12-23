"""The second, smaller fetch of minute bars for the research rebuild, a manual job of its own.

The list (second_fetch.parquet: ticker, session_date, kind, delisted) names stock-days of held and
of delisted stocks that no earlier fetch asked for. Everything that protects the key and the held
files is the delisted job's own code (`delisted_minutes`): 80 requests a minute, the stop between
15:25 and 22:00 Danish time before every request, month by month, counts only in the log.

- a delisted stock is asked for by its key with Alpaca's `asof` (`keyed_bars`); its delisting day
  must be the one of names.parquet;
- held stocks are asked for by their plain ticker, up to 50 a request, as in `intraday_study.fetch`;
- the bars go to a release of their own, `second_YYYY-MM_<run>.parquet` plus `.asked.parquet`, so
  no file of the two other minute releases can be touched. DONE is uploaded when nothing is left.

`evening_of` is a kind only this job has: 16:00 to 20:00 New York of the session itself.
"""

from __future__ import annotations

import datetime as dt
import math
from pathlib import Path

import pandas as pd

from trading_os import delisted_minutes as dm
from trading_os import intraday_study as study
from trading_os.keyed_bars import NEW_YORK, PAGE, KeyedClient, ask_one, plan_months
from trading_os.logsafe import status

PREFIX = "second_"
DONE = "second_done.parquet"
RELEASE = "intraday-minutes-second"
NAME = "Second minutes"
GROUP = {"evening": "gap", "day": study.SAME_DAY[0], "day5": "next_day"}  # kind -> fetch_windows
EVENING_OF = "evening_of"
COLUMNS = ["ticker", "session_date", "kind", "delisted"]


def read_list(path: Path, names: Path) -> tuple[pd.DataFrame, dict[str, dt.date]]:
    """The list and key -> delisting day of its delisted stocks. Stops when the list and the names
    file disagree on which stocks are delisted, so no stock is asked for the wrong way."""
    ask = pd.read_parquet(path, columns=COLUMNS)
    for column in ("session_date", "delisted"):
        ask[column] = pd.to_datetime(ask[column]).dt.date
    if ask.empty or not ask["kind"].isin([*GROUP, EVENING_OF]).all():
        raise ValueError("an empty list, or a kind this job does not know")
    if ask.duplicated(["ticker", "session_date", "kind"]).any():
        raise ValueError("a stock-day twice")
    gone = ask["delisted"].notna()
    keys = dm.keys_of(ask[gone], names) if gone.any() else {}
    if (ask.loc[gone, "ticker"].map(keys) != ask.loc[gone, "delisted"]).any():
        raise ValueError("a delisting day that is not the one of the names file")
    known = pd.read_parquet(names, columns=["ticker", "verdict"])
    held = ask.loc[~gone, "ticker"]
    if held.str.contains("@").any() or held.isin(known["ticker"][known["verdict"] == "new"]).any():
        raise ValueError("a delisted stock marked as held")
    return ask, keys


def windows_of(ask: pd.DataFrame, cfg) -> pd.DataFrame:
    """The study's own windows, one group for each kind, plus `evening_of`."""
    parts = []
    usual = ask[ask["kind"] != EVENING_OF]
    if len(usual):
        # Kind by kind: fetch_windows would drop a stock's second kind of the same day.
        for kind, part in usual.groupby("kind"):
            parts.append(dm.windows_of(part.assign(group=GROUP[kind]), cfg))
    for day, part in ask[ask["kind"] == EVENING_OF].groupby("session_date"):
        start, end = (pd.Timestamp(f"{day} {t}", tz=NEW_YORK) for t in ("16:00", "20:00"))
        row = {
            "kind": EVENING_OF,
            "timeframe": "1Min",
            "session_date": day,
            "month": f"{day:%Y-%m}",
            "tickers": sorted(part["ticker"]),
            "start": start.tz_convert("UTC").to_pydatetime(),
            "end": end.tz_convert("UTC").to_pydatetime(),
        }
        parts.append(pd.DataFrame([row]))
    return pd.concat(parts, ignore_index=True)


def held_requests(windows: pd.DataFrame, have: set[tuple]) -> dict[str, tuple[list, list]]:
    """month -> (requests, stock-days asked for) of the held stocks not asked for before."""
    out: dict[str, tuple[list, list]] = {}
    for w in windows.itertuples(index=False):
        todo = [t for t in w.tickers if (w.session_date, t, w.kind) not in have]
        size = study.BATCH[w.timeframe]
        for k in range(0, len(todo), size):
            requests_, done = out.setdefault(w.month, ([], []))
            symbols = todo[k : k + size]
            requests_.append(
                {
                    "symbols": symbols,
                    "timeframe": w.timeframe,
                    "start": w.start,
                    "end": w.end,
                    "session_date": w.session_date,
                    "kind": w.kind,
                }
            )
            done += [(w.session_date, t, w.kind) for t in symbols]
    return out


def make_plan(ask: pd.DataFrame, keys: dict[str, dt.date], cfg, have: set[tuple]) -> list[tuple]:
    """[(month, requests, stock-days)], newest month first, held and delisted stocks together."""
    gone = ask["ticker"].isin(set(keys))
    months: dict[str, tuple[list, list]] = {}
    if (~gone).any():
        months = held_requests(windows_of(ask[~gone], cfg), have)
    if gone.any():
        for month, requests_, done in plan_months(windows_of(ask[gone], cfg), keys, have):
            there = months.setdefault(month, ([], []))
            there[0].extend(requests_)
            there[1].extend(done)
    return [(month, *months[month]) for month in sorted(months, reverse=True)]


def ask_any(keyed: KeyedClient, request: dict) -> tuple[pd.DataFrame | None, int]:
    """One request of the plan: (the asked stock-days' bars or None, pages used)."""
    r = request
    if "key" in r:
        return ask_one(keyed, r)
    bars = keyed.bars(r["symbols"], r["timeframe"], r["start"], r["end"])
    if not len(bars):
        return None, 1
    if not bars["ticker"].isin(r["symbols"]).all():
        raise ValueError("bars of a stock that was not asked for")
    marked = study._compact(bars).assign(session_date=r["session_date"], kind=r["kind"])
    return marked, math.ceil(len(bars) / PAGE)


def main(argv: list[str] | None = None) -> int:
    import argparse
    import os

    from trading_os.config import load_config
    from trading_os.headlines import gh_upload
    from trading_os.logsafe import run_guarded

    parser = argparse.ArgumentParser(description="Second fetch of minute bars (Alpaca)")
    parser.add_argument("mode", choices=["count", "fetch"])
    parser.add_argument("--ask", type=Path, required=True, help="second_fetch.parquet")
    parser.add_argument("--names", type=Path, required=True, help="names.parquet")
    parser.add_argument("--out", type=Path, required=True, help="holds the *.asked files so far")
    parser.add_argument("--repo", help="fetch: the private data repo, OWNER/NAME")
    parser.add_argument("--minutes", type=float, default=120, help="stop after this, at most 300")
    args = parser.parse_args(argv)
    if args.mode == "fetch" and not args.repo:
        parser.error("fetch needs --repo")

    def run() -> int:
        check = dm.stopper(min(args.minutes, 300))
        args.out.mkdir(parents=True, exist_ok=True)
        ask, keys = read_list(args.ask, args.names)
        cfg = load_config()
        plan = make_plan(ask, keys, cfg, study.asked(args.out))
        dm.count(plan, NAME)
        if args.mode == "count":
            return 0
        key = os.environ.get("ALPACA_API_KEY_ID", "")
        secret = os.environ.get("ALPACA_API_SECRET_KEY", "")
        if not key or not secret:
            status(f"{NAME}: ALPACA_API_KEY_ID / ALPACA_API_SECRET_KEY not set")
            return 1
        upload = gh_upload(args.repo, RELEASE)
        client = dm.StoppingClient(key, secret, check)
        code = dm.fetch(client, plan, keys, args.out, upload, PREFIX, ask_any, NAME)
        seen = study.asked(args.out)
        if code == 0 and not make_plan(ask, keys, cfg, seen):
            pd.DataFrame({"stock_days": [len(seen)]}).to_parquet(args.out / DONE, index=False)
            upload(args.out / DONE)
            status(f"{NAME}: everything is fetched")
        return code

    return run_guarded(run, None, NAME)


if __name__ == "__main__":
    raise SystemExit(main())
