"""A stand-in for Alpaca in the end-to-end tests (`serve.py --live`): the session after the
synthetic repo's last run, from 11:07 New York on, with prices that rise a little every second.
Synthetic data only; nothing is asked of the internet."""

from __future__ import annotations

import datetime as dt
import math
import time

import pandas as pd

from trading_os import clock, live_chart
from trading_os.alpaca import BAR_FIELDS


class Feed:
    def __init__(self, session: dt.date, schedule) -> None:
        self.schedule, self.started = schedule, time.monotonic()
        self.first = dt.datetime.combine(session, dt.time(11, 7), tzinfo=clock.NEW_YORK)

    def now(self) -> dt.datetime:
        return (self.first + dt.timedelta(seconds=self._run())).astimezone(dt.UTC)

    def _run(self) -> float:
        return time.monotonic() - self.started

    def _price(self, minutes: float) -> float:
        return 20 + math.sin(minutes / 40) + minutes / 2000

    def bars(self, symbols, timeframe, start, end, adjustment="all", feed=None):
        step = int(timeframe.removesuffix("Min"))
        now, rows = self.now(), []
        for ts in pd.date_range(start, min(end, now), freq=f"{step}min"):
            t = ts.tz_convert(clock.NEW_YORK)
            if not clock.is_session(self.schedule, t.date()) or not 4 <= t.hour < 20:
                continue
            m = t.hour * 60 + t.minute
            a, b = self._price(m), self._price(m + step)
            if feed == "iex" and now - ts < dt.timedelta(minutes=1):
                b = self.latest_prices(symbols)[symbols[0]]
            volume = step * (4000 if 570 <= m < 960 else 300) * (0.03 if feed == "iex" else 1)
            rows.append([symbols[0], ts, a, max(a, b) + 0.05, min(a, b) - 0.05, b, volume, 9, a])
        return pd.DataFrame(rows, columns=BAR_FIELDS)

    def latest_prices(self, symbols):
        return {s: round(self._price(667) + self._run() / 50, 2) for s in symbols}


def install(session: dt.date, schedule) -> None:
    feed = Feed(session, schedule)
    real = live_chart.Live
    live_chart.Live = lambda: real(lambda: feed, feed.now)
    live_chart.POLL_S = 1
    live_chart.QUOTES_TTL_S = 0
