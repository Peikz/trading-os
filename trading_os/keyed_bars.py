"""Bars of the joined delisted stocks by their key, for the minute-bar jobs.

The joined daily files name a delisted stock by its key: the plain ticker, or `TICKER@YYYY-MM-DD`
(the delisting day) when another company has or had that ticker. `KeyedClient` wraps the Alpaca
client, so every job that asks `client.bars` for a key gets the bars of that company:

- the request carries the plain ticker and Alpaca's `asof`, the last weekday before the delisting.
  One request has one `asof`, so stocks delisted on different days never share a request;
- bars on or after the delisting day are cut (another company may trade under the ticker by then),
  and a window that starts there is not asked for at all;
- the answer names the stock by its key again.

Stocks without a key go through unchanged, in the request and in the answer.

`fetch_months` is the intraday job's fetch for the keys. As one request has one `asof`, asking per
stock-day would cost a request for nearly every stock-day; it asks per stock and month instead, and
cuts the stock-days out of the answer.
"""

from __future__ import annotations

import datetime as dt
import math
import time
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path

import pandas as pd

from trading_os.alpaca import _empty_bars
from trading_os.delisted import asof_day

NEW_YORK = "America/New_York"
PAGE = 10_000  # bars in one answer page; every page is a request
STEP = {"1Min": 1, "5Min": 5}  # minutes a bar


def base_ticker(key: str) -> str:
    """The plain symbol of a key."""
    return key.split("@", 1)[0]


def read_keys(path: Path) -> dict[str, dt.date]:
    """key -> delisting day, from the join's keys.parquet (columns key, ticker, delisted)."""
    frame = pd.read_parquet(path, columns=["key", "ticker", "delisted"])
    days = pd.to_datetime(frame["delisted"])
    if days.isna().any() or frame["key"].duplicated().any():
        raise ValueError("a key without a delisting day, or a key twice")
    if not (frame["key"].map(base_ticker) == frame["ticker"]).all():
        raise ValueError("a key that does not fit its ticker")
    return dict(zip(frame["key"], days.dt.date, strict=True))


def alive(keys: dict[str, dt.date], first: dt.date) -> list[str]:
    """The keys still listed on `first`: a month's job asks for no others."""
    return sorted(k for k, day in keys.items() if day > first)


class KeyedClient:
    """An Alpaca client that knows the keys; everything but `bars` is the wrapped client's."""

    def __init__(self, client, keys: dict[str, dt.date]):
        self._client, self._keys = client, dict(keys)

    def __getattr__(self, name):
        return getattr(self._client, name)

    def bars(self, symbols, timeframe, start: dt.datetime, end: dt.datetime, *args, **kwargs):
        symbols = list(symbols)
        if any("@" in s and s not in self._keys for s in symbols):
            raise ValueError("a TICKER@date name that is not in the key file")
        plain = [s for s in symbols if s not in self._keys]
        frames = []
        if plain:
            frames.append(self._client.bars(plain, timeframe, start, end, *args, **kwargs))
        groups: dict[dt.date, list[str]] = {}
        for key in symbols:
            if key in self._keys:
                groups.setdefault(self._keys[key], []).append(key)
        for day, keys in sorted(groups.items()):
            cut = pd.Timestamp(day, tz=NEW_YORK)
            if pd.Timestamp(start) >= cut:
                continue
            frames.append(self._one_day(keys, day, cut, timeframe, start, end, args, kwargs))
        frames = [f for f in frames if len(f)] or [_empty_bars()]
        return frames[0] if len(frames) == 1 else pd.concat(frames, ignore_index=True)

    def _one_day(self, keys, day, cut, timeframe, start, end, args, kwargs) -> pd.DataFrame:
        key_of = {base_ticker(k): k for k in keys}
        if len(key_of) != len(keys):
            raise ValueError("two keys with one ticker and one delisting day")
        asof = f"{asof_day(pd.Timestamp(day)):%Y-%m-%d}"
        bars = self._client.bars(
            list(key_of), timeframe, start, end, *args, **{**kwargs, "asof": asof}
        )
        if bars.empty:
            return bars
        if not bars["ticker"].isin(set(key_of)).all():
            raise ValueError("bars of a stock that was not asked for")
        bars = bars[bars["ts"] < cut].reset_index(drop=True)
        return bars.assign(ticker=bars["ticker"].map(key_of))


def with_keys(client, path: Path | None):
    """(client, keys): the client wrapped when a key file is given, else as it was and no keys."""
    if client is None or path is None:
        return client, {}
    keys = read_keys(path)
    return KeyedClient(client, keys), keys


# ------------------------------------------------------------------ several days in one request


def most_bars(start: dt.datetime, end: dt.datetime, step: int) -> int:
    """The most bars a stock can have in [start, end]: one a step, 04:00-20:00 ET on weekdays."""
    a, b = (pd.Timestamp(t).tz_convert(NEW_YORK).tz_localize(None) for t in (start, end))
    total = 0
    for day in pd.bdate_range(a.normalize(), b.normalize()):
        first = max(a, day + pd.Timedelta(hours=4))
        last = min(b, day + pd.Timedelta(hours=20) - pd.Timedelta(minutes=step))
        if last >= first:
            total += int((last - first) / pd.Timedelta(minutes=step)) + 1
    return total


def pages(start: dt.datetime, end: dt.datetime, step: int) -> int:
    return max(1, math.ceil(most_bars(start, end, step) / PAGE))


def month_requests(asks: pd.DataFrame, delisted: dt.date) -> list[dict]:
    """The requests for one stock's days of one month and timeframe. `asks`: start, end,
    session_date, kind, timeframe. A day joins the request before it unless the days in between
    could cost more pages than a request of its own, so this never takes more pages than asking
    per stock-day. No request reaches the delisting day."""
    cut = pd.Timestamp(delisted, tz=NEW_YORK)
    out: list[dict] = []
    for ask in asks.sort_values(["start", "end"]).itertuples(index=False):
        if pd.Timestamp(ask.start) >= cut:
            continue
        end = min(pd.Timestamp(ask.end), cut - pd.Timedelta(seconds=1)).to_pydatetime()
        step = STEP[ask.timeframe]
        if out:
            r = out[-1]
            joined = max(r["end"], end)
            apart = pages(r["start"], r["end"], step) + pages(ask.start, end, step)
            if pages(r["start"], joined, step) <= apart:
                r["end"] = joined
                r["days"].append((ask.session_date, ask.kind, ask.start, end))
                continue
        days = [(ask.session_date, ask.kind, ask.start, end)]
        out.append({"start": ask.start, "end": end, "timeframe": ask.timeframe, "days": days})
    return out


def plan_months(windows: pd.DataFrame, keys: dict[str, dt.date], have: set[tuple]):
    """month -> (requests, stock-days asked for), newest month first; `have`: asked before."""
    rows = [
        (w.month, t, w.timeframe, w.session_date, w.kind, w.start, w.end)
        for w in windows.itertuples(index=False)
        for t in w.tickers
        if (w.session_date, t, w.kind) not in have
    ]
    names = ["month", "key", "timeframe", "session_date", "kind", "start", "end"]
    flat = pd.DataFrame(rows, columns=names)
    if not flat["key"].isin(set(keys)).all():
        raise ValueError("a stock without a key")
    for month, part in sorted(flat.groupby("month"), reverse=True):
        requests_ = [
            {"key": key, **r}
            for (key, _), asks in part.groupby(["key", "timeframe"])
            for r in month_requests(asks, keys[key])
        ]
        done = list(part[["session_date", "key", "kind"]].itertuples(index=False, name=None))
        yield month, requests_, done


def cut_days(bars: pd.DataFrame, days: list[tuple]) -> pd.DataFrame:
    """The bars of each asked stock-day (both ends included, as Alpaca answers), marked with it."""
    parts = []
    for session_date, kind, start, end in days:
        inside = (bars["ts"] >= pd.Timestamp(start)) & (bars["ts"] <= pd.Timestamp(end))
        parts.append(bars[inside].assign(session_date=session_date, kind=kind))
    return pd.concat(parts, ignore_index=True)


def ask_one(keyed: KeyedClient, request: dict) -> tuple[pd.DataFrame | None, int]:
    """One request of `month_requests`: (the asked stock-days' bars or None, pages used)."""
    from trading_os.intraday_study import _compact

    r = request
    bars = keyed.bars([r["key"]], r["timeframe"], r["start"], r["end"])
    if not len(bars):
        return None, 1
    days = cut_days(bars, r["days"])
    marks = days[["session_date", "kind"]]
    return _compact(days).assign(**marks), max(1, math.ceil(len(bars) / PAGE))


def fetch_months(
    client, windows: pd.DataFrame, keys: dict[str, dt.date], out_dir, deadline: float | None = None
) -> dict[str, int]:
    """`intraday_study.fetch` for keys: the same files and rows with far fewer requests. One
    stock and one `asof` a request. Resumes like `fetch`; counts only in the log."""
    from trading_os import intraday_study as study
    from trading_os.logsafe import status

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    run = time.strftime("%Y%m%d%H%M%S", time.gmtime())
    keyed = KeyedClient(getattr(client, "_client", client), keys)
    written, asked, got = {}, 0, 0

    if windows.empty:
        return written
    for month, requests_, done in plan_months(windows, keys, study.asked(out_dir)):
        if deadline is not None and time.time() > deadline:
            status("Intraday minutes, delisted: stopped at the deadline, the next run resumes")
            break
        with ThreadPoolExecutor(study.WORKERS) as pool:
            answers = list(pool.map(partial(ask_one, keyed), requests_))
        study.write_month(out_dir, month, run, [f for f, _ in answers if f is not None], done)
        asked, got = asked + len(requests_), got + sum(n for _, n in answers)
        written[month] = len(done)
    status(
        f"Intraday minutes, delisted: {len(written)} months, {sum(written.values())} stock-days "
        f"asked in {asked} requests, about {got} pages"
    )
    return written
