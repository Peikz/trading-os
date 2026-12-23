"""Minute bars of the joined delisted stocks (release bars-alpaca-delisted), a manual job.

The list of stock-days comes from the rebuild plan's `ask` step (ask_minutes.parquet: ticker,
session_date, group). `count` logs stock-days, requests and hours and asks Alpaca for nothing.
`fetch` asks per stock and month with Alpaca's `asof` (`keyed_bars`), newest month first, and
hands each finished month to `upload`: `delisted_YYYY-MM_<run>.parquet` (the bars), then
`delisted_YYYY-MM_<run>.asked.parquet` (the stock-days asked for). They go to a release of their
own, so no file of the held stocks can be touched, and one release holds at most 1,000 files.

The run stops by itself between 15:25 and 22:00 Danish time (the live price alerts use the same
key) and at its time limit. Both are checked before every single request; the month in progress
is dropped and the next run starts there. When nothing is left, DONE is uploaded: the research
runner needs it, so a rebuild never runs on half a fetch.

Private, non-commercial research. This repo is public: the log gets counts only, no month names
next to them, no tickers, no prices, no URLs.
"""

from __future__ import annotations

import datetime as dt
import math
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path

import pandas as pd
import requests

from trading_os import intraday_study as study
from trading_os.alpaca import AlpacaClient
from trading_os.clock import COPENHAGEN
from trading_os.headlines import PER_MINUTE, gh_upload  # 80 a minute: the live jobs share the key
from trading_os.keyed_bars import (
    PAGE,
    STEP,
    KeyedClient,
    ask_one,
    base_ticker,
    most_bars,
    plan_months,
)
from trading_os.logsafe import status

PREFIX = "delisted_"
NAME = "Delisted minutes"  # begins every line of the log
DONE = "delisted_done.parquet"
RELEASE = "intraday-minutes-delisted"
PAUSE_FROM, PAUSE_UNTIL = dt.time(15, 25), dt.time(22)  # Danish time, every day
TRIES = 4  # per page, for server and connection errors (the client itself waits out a 429)
SILENT = 20  # a month of this many requests without one bar is a fault, not thin trading
GROUPS = ("gap", "next_day", *study.SAME_DAY)


class Stop(Exception):
    """A planned stop; the text is safe for the public log."""


class SipRefused(RuntimeError):
    """Alpaca refused the full feed; IEX has a sliver of the volume and must not be saved."""


def stopper(
    minutes: float,
    now: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.UTC),
    clock: Callable[[], float] = time.monotonic,
) -> Callable[[], None]:
    """A check that raises `Stop` in the daily pause or once `minutes` have passed from now."""
    started = clock()

    def check() -> None:
        if PAUSE_FROM <= now().astimezone(COPENHAGEN).time() < PAUSE_UNTIL:
            raise Stop("paused from 15:25 to 22:00 Danish time, start the job again after 22:00")
        if clock() - started >= minutes * 60:
            raise Stop("the time limit is reached, start the job again")

    return check


class StoppingClient(AlpacaClient):
    """Asks `check` right before every request, after any waiting for the request rate."""

    def __init__(self, key_id: str, secret: str, check: Callable[[], None], **kwargs) -> None:
        super().__init__(key_id, secret, PER_MINUTE, **kwargs)
        self._check = check

    @property
    def _http(self):
        self._check()
        if self.feed != "sip":
            raise SipRefused
        return super()._http

    def _get(self, url: str, params: dict) -> dict | list:
        for attempt in range(1, TRIES + 1):
            try:
                return super()._get(url, params)
            except requests.RequestException as exc:
                code = exc.response.status_code if exc.response is not None else None
                refused = isinstance(exc, requests.HTTPError) and (code is None or code < 500)
                if refused or attempt == TRIES:
                    raise
                self._sleep(15 * 2 ** (attempt - 1))
        raise AssertionError("unreachable")


def read_ask(path: Path) -> pd.DataFrame:
    ask = pd.read_parquet(path, columns=["ticker", "session_date", "group"])
    ask["session_date"] = pd.to_datetime(ask["session_date"]).dt.date
    if ask.empty or not ask["group"].isin(GROUPS).all():
        raise ValueError("an empty list, or a group the study does not know")
    return ask


def keys_of(ask: pd.DataFrame, names_path: Path) -> dict[str, dt.date]:
    """key -> delisting day for every stock of the list. A key is a plain ticker, or TICKER@date
    when another company has the ticker too (keyed_bars). Stops on a stock that the fetch of the
    daily bars did not call new: a held stock can never get in."""
    names = pd.read_parquet(names_path, columns=["series_id", "ticker", "delisted", "verdict"])
    names = names[names["verdict"] == "new"]
    day = pd.to_datetime(names["delisted"]).dt.date
    by_series = dict(zip(names["series_id"], day, strict=True))
    once = ~names["ticker"].duplicated(keep=False)
    by_ticker = dict(zip(names["ticker"][once], day[once], strict=True))
    keys = {k: (by_series if "@" in k else by_ticker).get(k) for k in ask["ticker"].unique()}
    if any(pd.isna(d) for d in keys.values()):
        raise ValueError("a stock that is not one new delisted name")
    if any("@" in k and k != f"{base_ticker(k)}@{d}" for k, d in keys.items()):
        raise ValueError("a key that does not fit its delisting day")
    return keys


def windows_of(ask: pd.DataFrame, cfg) -> pd.DataFrame:
    days = ask["session_date"]
    return study.fetch_windows(ask, study.calendar_sessions(cfg, days.min().year, days.max()))


def count(plan: list[tuple], name: str = NAME) -> dict:
    """What is left to fetch: stock-days, requests, and the most pages they can take (every page
    is a request; thinly traded names need fewer). A request with `symbols` asks for several."""
    days = sum(len(done) for _, _, done in plan)
    asks = [r for _, requests_, _ in plan for r in requests_]
    pages = sum(
        max(1, math.ceil(len(r.get("symbols", "1")) * most / PAGE))
        for r in asks
        for most in [most_bars(r["start"], r["end"], STEP[r["timeframe"]])]
    )
    hours = [n / PER_MINUTE / 60 for n in (len(asks), pages)]
    status(
        f"{name}: left to fetch {days} stock-days in {len(plan)} months: "
        f"{len(asks)} requests, at most {pages} with all pages; "
        f"{hours[0]:.1f} to {hours[1]:.1f} hours at {PER_MINUTE} a minute"
    )
    return {"stock_days": days, "requests": len(asks), "pages": pages}


def _month(keyed: KeyedClient, requests_: list[dict], ask=ask_one) -> list[tuple]:
    """All answers of a month. The first error drops the requests still waiting."""
    pool = ThreadPoolExecutor(study.WORKERS)
    try:
        return list(pool.map(partial(ask, keyed), requests_))
    finally:
        pool.shutdown(wait=True, cancel_futures=True)


def fetch(
    client: StoppingClient,
    plan: list[tuple],
    keys: dict[str, dt.date],
    out: Path,
    upload: Callable[[Path], None],
    prefix: str = PREFIX,
    ask: Callable[[KeyedClient, dict], tuple] = ask_one,
    name: str = NAME,
) -> int:
    """Fetch and upload month after month. 0 = done or a planned stop, 1 = an error. The second
    fetch (`second_minutes`) uses it too, with its own file names and way to ask."""
    keyed, run = KeyedClient(client, keys), time.strftime("%Y%m%d%H%M%S", time.gmtime())
    left = sum(len(done) for _, _, done in plan)
    for k, (month, requests_, done) in enumerate(plan, 1):
        try:
            answers = _month(keyed, requests_, ask)
            frames = [f for f, _ in answers if f is not None]
            if not frames and len(requests_) >= SILENT:
                raise ValueError("no bars for a whole month")
            bars = study.write_month(out, f"{prefix}{month}", run, frames, done)
            stem = f"{prefix}{month}_{run}"
            upload(out / f"{stem}.parquet")  # the bars first: "asked" says that they are there
            upload(out / f"{stem}{study.ASKED}")
            (out / f"{stem}.parquet").unlink()
        except Stop as exc:
            # "::warning::" puts the line on the run's page: a green run may still be unfinished.
            status(f"::warning::{name}: {left} stock-days left: {exc}")
            return 0
        except (requests.RequestException, ValueError, RuntimeError) as exc:
            # Type and HTTP code only: the message could hold a URL.
            answer = getattr(exc, "response", None)
            code = f", HTTP {answer.status_code}" if answer is not None else ""
            status(f"{name}: stopped at {k} of {len(plan)} ({type(exc).__name__}{code})")
            status(f"{name}: {left} stock-days left")
            return 1
        left -= len(done)
        status(
            f"{name}: {k} of {len(plan)}: {len(done)} stock-days, {len(requests_)} "
            f"requests ({sum(n for _, n in answers)} pages, {len(answers) - len(frames)} without "
            f"bars), {bars} bars"
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    import argparse
    import os

    from trading_os.config import load_config
    from trading_os.logsafe import run_guarded

    parser = argparse.ArgumentParser(description="Minute bars of the delisted stocks (Alpaca)")
    parser.add_argument("mode", choices=["count", "fetch"])
    parser.add_argument("--ask", type=Path, required=True, help="ask_minutes.parquet")
    parser.add_argument("--names", type=Path, required=True, help="names.parquet")
    parser.add_argument("--out", type=Path, required=True, help="holds the *.asked files so far")
    parser.add_argument("--repo", help="fetch: the private data repo, OWNER/NAME")
    parser.add_argument("--minutes", type=float, default=300, help="stop after this, at most 300")
    args = parser.parse_args(argv)
    if args.mode == "fetch" and not args.repo:
        parser.error("fetch needs --repo")

    def run() -> int:
        check = stopper(min(args.minutes, 300))  # the job itself ends after 340
        args.out.mkdir(parents=True, exist_ok=True)
        ask = read_ask(args.ask)
        keys = keys_of(ask, args.names)
        plan = list(plan_months(windows_of(ask, load_config()), keys, study.asked(args.out)))
        count(plan)
        if args.mode == "count":
            return 0
        key = os.environ.get("ALPACA_API_KEY_ID", "")
        secret = os.environ.get("ALPACA_API_SECRET_KEY", "")
        if not key or not secret:
            status("Delisted minutes: ALPACA_API_KEY_ID / ALPACA_API_SECRET_KEY not set")
            return 1
        upload = gh_upload(args.repo, RELEASE)
        code = fetch(StoppingClient(key, secret, check), plan, keys, args.out, upload)
        seen = study.asked(args.out)
        if code == 0 and not list(plan_months(windows_of(ask, load_config()), keys, seen)):
            pd.DataFrame({"stock_days": [len(seen)]}).to_parquet(args.out / DONE, index=False)
            upload(args.out / DONE)
            status("Delisted minutes: everything is fetched")
        return code

    return run_guarded(run, None, "Delisted minutes")


if __name__ == "__main__":
    raise SystemExit(main())
