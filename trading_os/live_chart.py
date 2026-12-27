"""Minute bars and live prices for the Chart (Emil, 27 Dec 2026: one chart, no TradingView).

Everything is Alpaca's free plan. Its full-market feed (SIP) is 15 minutes late, its real-time
feed (IEX) is one exchange with a small part of the volume. So a chart is SIP up to 16 minutes
ago, and IEX minute bars from there to now, which SIP replaces as time passes. Only read when the
keys are in the environment; nothing here is saved.
"""

from __future__ import annotations

import datetime as dt
import html
import os
import threading
import time
from collections.abc import Callable
from typing import NamedTuple

import pandas as pd

from trading_os import clock

LATE = dt.timedelta(minutes=16)  # SIP on the free plan is 15 minutes late
OPEN_MINUTE, CLOSE_MINUTE = 570, 960  # 09:30 and 16:00 New York
CLOSED = dt.time(16, 0)
FIRST, LAST = dt.time(4, 0), dt.time(20, 0)  # pre-market opens, after-hours ends
POLL_S = 10  # a chart or a list asks again after this long while there is trading
IDLE_S = 300
HISTORY_TTL_S = 1800
QUOTES_TTL_S = 5
NEWS_TTL_S = 120
NEWS_DAYS = 30  # the News tab goes this far back
KEEP_NEWS = 50
MAX_QUOTES = 200
KEEP = 12  # histories kept in memory


class Frame(NamedTuple):
    every: int  # minutes a candle
    ask: str  # Alpaca's timeframe for the history (an hour is counted from 09:30, not 09:00)
    sessions: int


FRAMES = {
    "1m": Frame(1, "1Min", 5),
    "5m": Frame(5, "5Min", 20),
    "15m": Frame(15, "15Min", 60),
    "30m": Frame(30, "30Min", 90),
    "1h": Frame(60, "30Min", 180),
}
TODAY = Frame(30, "30Min", 1)
COLUMNS = ["ts", "open", "high", "low", "close", "volume", "vwap"]


def make_client():
    """The Alpaca client from the environment's keys, or None without them."""
    key, secret = os.environ.get("ALPACA_API_KEY_ID"), os.environ.get("ALPACA_API_SECRET_KEY")
    if not (key and secret):
        return None
    from trading_os.alpaca import AlpacaClient

    return AlpacaClient(key, secret, per_minute=150)


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def session_state(schedule, now: dt.datetime) -> str:
    """`pre`, `regular`, `post` or `closed`, New York time."""
    ny = clock.ny_time(schedule, now)
    if not clock.is_session(schedule, ny.date()) or not FIRST <= ny.time() < LAST:
        return "closed"
    if ny.time() < dt.time(9, 30):
        return "pre"
    return "regular" if ny < clock.session_close(schedule, ny.date()) else "post"


def _at(day: dt.date, when: dt.time) -> dt.datetime:
    return dt.datetime.combine(day, when, tzinfo=clock.NEW_YORK)


def bucket_start(when: dt.datetime, every: int) -> dt.datetime:
    """The start of the candle `when` (New York) is in, counted from 09:30."""
    minute = when.hour * 60 + when.minute
    start = max(OPEN_MINUTE + (minute - OPEN_MINUTE) // every * every, 0)
    return when.replace(hour=start // 60, minute=start % 60, second=0, microsecond=0)


def candles(raw: pd.DataFrame, every: int, extended: bool = True) -> pd.DataFrame:
    """Minute (or longer) bars as `every`-minute candles, oldest first: `time` is the candle's
    start in New York (YYYY-MM-DDTHH:MM), `session_date` the same as a timestamp, `minute` after
    midnight, `extended` outside 09:30-16:00 (left out unless asked for)."""
    cols = ["session_date", "open", "high", "low", "close", "volume", "vwap", "minute", "time",
            "extended"]  # fmt: skip
    if raw.empty:
        return pd.DataFrame(columns=cols)
    ny = pd.to_datetime(raw["ts"], utc=True).dt.tz_convert(clock.NEW_YORK).dt.tz_localize(None)
    minute = ny.dt.hour * 60 + ny.dt.minute
    start = OPEN_MINUTE + (minute - OPEN_MINUTE) // every * every
    price = raw["vwap"] if "vwap" in raw else raw["close"]
    data = raw.assign(
        at=ny.dt.normalize() + pd.to_timedelta(start, unit="min"),
        order=ny,
        pv=pd.to_numeric(price, errors="coerce").fillna(raw["close"]) * raw["volume"],
    ).sort_values("order", kind="stable")
    out = (
        data.groupby("at")
        .agg(open=("open", "first"), high=("high", "max"), low=("low", "min"),
             close=("close", "last"), volume=("volume", "sum"), pv=("pv", "sum"))
        .rename_axis("session_date")
        .reset_index()
    )  # fmt: skip
    out["vwap"] = (out["pv"] / out["volume"].where(out["volume"] > 0)).fillna(out["close"])
    out["minute"] = out["session_date"].dt.hour * 60 + out["session_date"].dt.minute
    out["time"] = out["session_date"].dt.strftime("%Y-%m-%dT%H:%M")
    out["extended"] = ~out["minute"].between(OPEN_MINUTE, CLOSE_MINUTE - 1)
    if not extended:
        out = out[~out["extended"]].reset_index(drop=True)
    return out[cols]


def vwap_points(data: pd.DataFrame) -> list[dict]:
    """The VWAP of each day from its 09:30 open."""
    if data.empty:
        return []
    regular = data["minute"].between(OPEN_MINUTE, CLOSE_MINUTE - 1)
    day = data["session_date"].dt.normalize()
    pv = (data["vwap"] * data["volume"]).where(regular, 0.0).groupby(day).cumsum()
    v = data["volume"].where(regular, 0.0).groupby(day).cumsum()
    value = (pv / v.where(v > 0)).where(data["minute"] >= OPEN_MINUTE)
    return [
        {"time": t, "value": round(float(x), 4)}
        for t, x in zip(data["time"], value, strict=True)
        if x == x
    ]


class Live:
    """Alpaca for the Chart, with a short memory so that several open pages ask once."""

    def __init__(
        self,
        make: Callable = make_client,
        now: Callable[[], dt.datetime] = utc_now,
        tick: Callable[[], float] = time.monotonic,
    ) -> None:
        self._make, self.now, self._tick = make, now, tick
        self._client = None
        self._lock = threading.Lock()
        self._history: dict[tuple, tuple[float, dt.datetime, pd.DataFrame]] = {}
        self._prices: dict[str, tuple[float, float | None]] = {}
        self._recent: dict[tuple, tuple[float, pd.DataFrame]] = {}
        self._news: dict[tuple, tuple[float, list[dict]]] = {}

    @property
    def client(self):
        if self._client is None:
            self._client = self._make()
        return self._client

    @property
    def on(self) -> bool:
        return self.client is not None

    def _bars(self, ticker: str, ask: str, start, end, feed: str) -> pd.DataFrame:
        """Bars that start in [start, end)."""
        if start >= end:
            return pd.DataFrame(columns=COLUMNS)
        a, b = start.astimezone(dt.UTC), end.astimezone(dt.UTC)
        key = (ticker, ask, a, b, feed)  # four charts of one stock ask for the same minutes
        found = self._recent.get(key)
        if found and self._tick() - found[0] < QUOTES_TTL_S:
            return found[1]
        out = self.client.bars(
            [ticker], ask, a, b - dt.timedelta(seconds=1), adjustment="split", feed=feed
        )
        ts = pd.to_datetime(out["ts"], utc=True)
        out = out[(ts >= a) & (ts < b)].reindex(columns=COLUMNS)
        with self._lock:
            self._recent = {
                k: v for k, v in self._recent.items() if self._tick() - v[0] < QUOTES_TTL_S
            }
            self._recent[key] = (self._tick(), out)
        return out

    def _past(self, ticker: str, frame: Frame, start, end) -> tuple[pd.DataFrame, dt.datetime]:
        """The full-market history from `start` and where it ends (an earlier answer that is
        still young ends a little before `end`; the minute bars fill that in)."""
        key = (ticker, frame, start)
        found = self._history.get(key)
        if found and found[1] <= end and self._tick() - found[0] < HISTORY_TTL_S:
            return found[2], found[1]
        data = self._bars(ticker, frame.ask, start, end, "sip")
        with self._lock:
            self._history.pop(key, None)
            self._history[key] = (self._tick(), end, data)
            for old in list(self._history)[:-KEEP]:
                self._history.pop(old, None)
        return data, end

    def minutes(self, schedule, ticker: str, frame: Frame, day: dt.date | None = None):
        """The bars behind a minute chart: the last sessions up to now, or up to `day`."""
        now = clock.ny_time(schedule, self.now()).replace(second=0, microsecond=0)
        until = min(day, now.date()) if day else now.date()
        sessions = clock.sessions_back(schedule, until, frame.sessions)
        start, end = _at(sessions[0], FIRST), _at(sessions[-1], LAST)
        cut = now - LATE
        if end <= cut:  # a finished session: the full market has all of it
            past, had = self._past(ticker, frame, start, end)
            rest = self._bars(ticker, "1Min", had, end, "sip")
            return pd.concat([past, rest], ignore_index=True) if len(rest) else past
        split = min(max(bucket_start(cut, frame.every), start), cut)
        past, had = self._past(ticker, frame, start, split) if split > start else (None, start)
        parts = [
            past,
            self._bars(ticker, "1Min", had, cut, "sip"),
            self._bars(ticker, "1Min", max(cut, start), now + dt.timedelta(minutes=1), "iex"),
        ]
        parts = [p for p in parts if p is not None and len(p)]
        return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=COLUMNS)

    def today(self, schedule, ticker: str) -> dict | None:
        """Today's daily candle so far (09:30-16:00), None before the first trade of the
        session. The last 16 minutes hold only IEX's part of the volume."""
        ny = clock.ny_time(schedule, self.now())
        if not clock.is_session(schedule, ny.date()) or ny.time() < dt.time(9, 30):
            return None
        data = candles(self.minutes(schedule, ticker, TODAY), TODAY.every, extended=False)
        if data.empty:
            return None
        return {
            "session_date": ny.date(),
            "ticker": ticker,
            "open": float(data["open"].iloc[0]),
            "high": float(data["high"].max()),
            "low": float(data["low"].min()),
            "close": float(data["close"].iloc[-1]),
            "volume": float(data["volume"].sum()),
        }

    def prices(self, tickers: list[str]) -> dict[str, float]:
        """The last trade of each stock (IEX, real time)."""
        now = self._tick()
        wanted = list(dict.fromkeys(tickers))[:MAX_QUOTES]
        old = [t for t in wanted if now - self._prices.get(t, (-1e18, None))[0] > QUOTES_TTL_S]
        if old:
            got = self.client.latest_prices(old)
            for t in old:
                self._prices[t] = (now, got.get(t))
        return {t: p for t in wanted if (p := self._prices[t][1]) is not None}

    def news(self, schedule, ticker: str, day: dt.date | None, until: dt.date | None) -> list[dict]:
        """Headlines on the stock, newest first: of the last weeks, or behind the move of `day`
        (from the close before it to its own close). `until`: a replay, nothing after that
        day's close."""
        now = clock.ny_time(schedule, self.now()).replace(second=0, microsecond=0)
        end = now + dt.timedelta(minutes=1)
        if until:
            end = min(end, _at(until, CLOSED))
        start = end - dt.timedelta(days=NEWS_DAYS)
        if day:
            before = clock.sessions_back(schedule, day - dt.timedelta(days=1), 1)[0]
            start, end = _at(before, CLOSED), min(end, _at(day, CLOSED))
        if start >= end:
            return []
        key = (ticker, day, until)
        found = self._news.get(key)
        if found and self._tick() - found[0] < NEWS_TTL_S:
            return found[1]
        raw = self.client.news(ticker, start.astimezone(dt.UTC), end.astimezone(dt.UTC))
        out = [item for n in raw if (item := headline(n)) is not None]
        with self._lock:
            self._news.pop(key, None)
            self._news[key] = (self._tick(), out)
            for old in list(self._news)[:-KEEP_NEWS]:
                self._news.pop(old, None)
        return out


def headline(raw: dict) -> dict | None:
    """One of Alpaca's articles as the page shows it: New York time, plain text, and the link
    only when it is a web address."""
    text, made = html.unescape(str(raw.get("headline") or "")).strip(), raw.get("created_at")
    if not text or not made:
        return None
    at = pd.Timestamp(made).tz_convert(clock.NEW_YORK)
    url = str(raw.get("url") or "")
    return {
        "time": f"{at:%Y-%m-%dT%H:%M}",
        "headline": text,
        "source": str(raw.get("source") or ""),
        "url": url if url.startswith(("https://", "http://")) else None,
        "stocks": len(raw.get("symbols") or []),  # many: a list of movers, not about this one
    }


def with_today(daily: pd.DataFrame, bar: dict | None) -> pd.DataFrame:
    """`daily` plus today's candle, unless the file already has the day."""
    if bar is None or daily.empty or daily["session_date"].max() >= bar["session_date"]:
        return daily
    row = pd.DataFrame([bar])
    return pd.concat([daily, row[[c for c in daily.columns if c in row]]], ignore_index=True)
