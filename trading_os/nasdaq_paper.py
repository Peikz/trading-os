"""The Nasdaq noise-area rule as phone messages, PAPER ONLY (Emil, 27 Dec 2026).

Test H10 (trading-os-data docs/research/2026-12-22-nasdaq-noise-area-paper-plan.md): the signal is
read on QQQ, the trade would be in the micro Nasdaq future (MNQ). No grade, no size, no order. The
paper test itself is scored from the stored bars, never from these messages.

The rule, frozen as tested:
- marks 10:00, 10:30 ... 15:30 New York, on full sessions only;
- width of a mark = the mean of |close at the mark / 09:30 open - 1| over the 14 previous full
  sessions; upper = max(open, prior close) x (1 + width), lower = min(open, prior close) x
  (1 - width); VWAP from 09:30;
- flat: long over the upper line and VWAP, short under the lower line and VWAP;
- out at a later mark: a long under max(upper, VWAP), a short over min(lower, VWAP); the other
  side may open at the same mark;
- hard stop 1 % from the entry; out at 15:55.

Prices: consolidated minute bars, 15 minutes late on the free plan, and for the newest minutes the
real-time IEX bars, whose volume is scaled up to the whole market's for VWAP. So a message can now
and then differ from the paper test's own trades.

What was sent today (the alerts' own log, `alerts.fired`) is the only state: a restarted watcher
knows whether a position is open.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from pathlib import Path

import pandas as pd

from trading_os import alerts, clock

ALERT = True  # False switches the messages off; the paper test goes on
KIND = "nasdaq"
TICKER = "QQQ"
MARKS = range(600, 931, 30)  # 10:00 .. 15:30 New York, in minutes of the day
OPEN, CLOSE, OUT = 570, 960, 955  # 09:30, 16:00 and 15:55
SESSIONS = 14  # full sessions behind the width
STOP = 0.01
LATEST_ENTRY = 5  # minutes after its mark an entry is still sent (5 minutes late was tested)
WAIT = 2  # minutes to wait for the mark's own last minute bar
LATE = dt.timedelta(minutes=16)  # the free plan's consolidated bars are 15 minutes late


def _minute(ts: pd.Series) -> pd.Series:
    ny = ts.dt.tz_convert(clock.NEW_YORK)
    return ny.dt.hour * 60 + ny.dt.minute


def widths(bars: pd.DataFrame, closes: dict[dt.date, int]) -> tuple[dict[int, float], float] | None:
    """(width per mark, prior close) from the earlier sessions' 5-minute bars. `closes` gives each
    of those sessions' closing minute: 960, or 780 on an early close, which counts for the prior
    close but not for the width. None without 14 full sessions."""
    ny = bars["ts"].dt.tz_convert(clock.NEW_YORK)
    x = bars.assign(day=ny.dt.date, m=_minute(bars["ts"])).sort_values("ts")
    x = x[(x["m"] >= OPEN) & (x["m"] < x["day"].map(closes).fillna(0))]
    if x.empty or x["day"].iloc[-1] != max(closes):
        return None  # no prior close: yesterday's bars are missing
    moves = []
    for _, d in x.groupby("day"):
        m = set(d["m"])
        if OPEN not in m or CLOSE - 5 not in m or len(m) < 70:
            continue
        close = d.set_index("m")["close"]
        opened = d["open"].iloc[0]
        moves.append({k: abs(close[close.index < k].iloc[-1] / opened - 1) for k in MARKS})
    if len(moves) < SESSIONS:
        return None
    return pd.DataFrame(moves[-SESSIONS:]).mean().to_dict(), float(x["close"].iloc[-1])


def today_at(sip: pd.DataFrame, iex: pd.DataFrame, mark: int) -> dict | None:
    """Open, close at the mark, VWAP and the last bar's minute, from the session's minute bars:
    `sip` as far as it goes, then `iex` with its volume scaled by what both have."""
    sip = sip.assign(m=_minute(sip["ts"])).sort_values("m") if len(sip) else sip
    if sip.empty:
        return None  # no consolidated open yet: no signal rather than a guess
    cut = sip["m"].iloc[-1]
    iex = iex.assign(m=_minute(iex["ts"])).sort_values("m") if len(iex) else sip.iloc[:0]
    both = iex.loc[iex["m"] <= cut, "volume"].sum()
    if not both:
        return None
    new = iex[iex["m"] > cut]
    new = new.assign(volume=new["volume"] * sip["volume"].sum() / both)
    x = pd.concat([sip, new], ignore_index=True)
    x = x[(x["m"] >= OPEN) & (x["m"] < mark)]
    if x.empty or not x["volume"].sum():
        return None
    return {
        "open": float(x["open"].iloc[0]),
        "close": float(x["close"].iloc[-1]),
        "vwap": float((x["vwap"] * x["volume"]).sum() / x["volume"].sum()),
        "minute": int(x["m"].iloc[-1]),
    }


def lines(opened: float, prior: float, width: float) -> tuple[float, float]:
    return max(opened, prior) * (1 + width), min(opened, prior) * (1 - width)


def side_at(close: float, vwap: float, upper: float, lower: float) -> int:
    """1 long, -1 short, 0 none, for a rule that is flat."""
    if close > upper and close > vwap:
        return 1
    return -1 if close < lower and close < vwap else 0


def leaves(side: int, close: float, vwap: float, upper: float, lower: float) -> bool:
    level = max(upper, vwap) if side > 0 else min(lower, vwap)
    return side * (close - level) < 0


def message(event: dict, now: dt.datetime) -> tuple[str, str]:
    """(title, body) of one push."""
    word = "LONG" if event["side"] > 0 else "SHORT"
    price = f"QQQ {event['price']:.2f} · {clock.both_times(now)}"
    paper = "Paper test, no grade: not proven, nothing is ordered."
    if event["event"] == "entry":
        ny = now.astimezone(clock.NEW_YORK)
        out = clock.both_times(ny.replace(hour=OUT // 60, minute=OUT % 60))
        return f"🧪 PAPER · Nasdaq rule: {word}", "\n".join(
            [
                price,
                f"Traded in MNQ. Stop 1 % from the MNQ entry price (QQQ {event['level']:.2f}).",
                f"A message comes when the rule gets out, at the latest {out}.",
                paper,
            ]
        )
    why = {
        "stop": f"The 1 % stop was hit (QQQ {event['level']:.2f}).",
        "signal": "Back inside the lines: the rule gets out.",
        "time": "End of the day: the rule is always out by now.",
    }[event["event"]]
    entry = f"Entry was QQQ {event['entry']:.2f}."
    return f"🧪 PAPER · Nasdaq rule: OUT of {word}", "\n".join([price, why, entry, paper])


def check(
    data_dir: Path,
    schedule,
    client,
    session: dt.date,
    now: dt.datetime,
    push: Callable[[str, str], None],
    memory: dict,
) -> int:
    """One pass, every minute: the stop, then the newest mark. Returns how many were sent. An event
    is logged after its push, so a failed push is tried again. `memory` lives as long as the
    watcher: the earlier sessions' widths and the last mark looked at."""
    ny = now.astimezone(clock.NEW_YORK)
    minute = ny.hour * 60 + ny.minute
    if minute < MARKS[0] or minute >= CLOSE:
        return 0
    if clock.session_close(schedule, session).hour != 16:
        return 0  # full sessions only
    log = [h for h in alerts.fired(data_dir, session) if h["kind"] == KIND]
    last = log[-1] if log else None
    held = last if last and last["event"] == "entry" else None
    mark = max(m for m in MARKS if m <= minute)
    new_mark = memory.get("mark") != (session, mark)
    if not held and (not new_mark or minute > mark + LATEST_ENTRY):
        return 0
    sent = 0

    def at(m: int) -> dt.datetime:
        return dt.datetime.combine(session, dt.time(m // 60, m % 60), clock.NEW_YORK)

    def bars(start: dt.datetime, end: dt.datetime, feed: str) -> pd.DataFrame:
        span = (start.astimezone(dt.UTC), end.astimezone(dt.UTC))
        return client.bars([TICKER], "1Min", *span, adjustment="raw", feed=feed)

    def fire(event: str, side: int, price: float, level: float, when: int, entry: float) -> dict:
        e = {
            "key": f"{KIND}:{session}:{when}:{event}", "kind": KIND, "ticker": TICKER,
            "event": event, "side": side, "price": price, "level": level, "entry": entry,
            "minute": when, "fired_ts": now.isoformat(),
        }  # fmt: skip
        push(*message(e, now))
        alerts.record(data_dir, session, e)
        return e

    price = client.latest_prices([TICKER]).get(TICKER)
    if price is None:
        return 0

    if held:
        side, stop, entry = held["side"], held["level"], held["entry"]
        # The lows and highs since the entry too: a stop can be hit between two passes
        since = dt.datetime.fromisoformat(held["fired_ts"]).astimezone(clock.NEW_YORK)
        since = since.replace(second=0, microsecond=0) + dt.timedelta(minutes=1)
        seen = bars(since, ny, "iex") if since < ny else None
        worst = [price]
        if seen is not None and len(seen):
            worst.append(float(seen["low"].min() if side > 0 else seen["high"].max()))
        if any(side * (p - stop) <= 0 for p in worst):
            last, held = fire("stop", side, price, stop, minute, entry), None
            sent += 1
        elif minute >= OUT:
            fire("time", side, price, stop, minute, entry)
            return sent + 1
    if minute >= OUT or not new_mark:
        return sent

    if memory.get("session") != session:
        days = clock.sessions_back(schedule, session, 25)[:-1]
        closes = {d: clock.session_close(schedule, d) for d in days}
        closes = {d: c.hour * 60 + c.minute for d, c in closes.items()}
        start = dt.datetime.combine(days[0], dt.time(), dt.UTC)
        end = dt.datetime.combine(session, dt.time(), dt.UTC)
        # adjustment "all": the prior close is lowered by a dividend, as in the backtest
        old = client.bars([TICKER], "5Min", start, end, adjustment="all", feed="sip")
        memory["widths"], memory["session"] = widths(old, closes) if len(old) else None, session
    if memory["widths"] is None:
        memory.pop("session")
        raise RuntimeError("not enough earlier sessions")
    width, prior = memory["widths"]

    cut = max(at(OPEN), (ny - LATE).replace(second=0, microsecond=0))
    sip = bars(at(OPEN), cut - dt.timedelta(seconds=1), "sip")
    now_at = today_at(sip, bars(at(OPEN), ny, "iex"), mark)
    if now_at is None or (now_at["minute"] < mark - 1 and minute < mark + WAIT):
        return sent  # the mark's last minute is not in yet: the next pass
    up, low = lines(now_at["open"], prior, width[mark])
    close, vwap = now_at["close"], now_at["vwap"]
    if held and mark > held["minute"] and leaves(held["side"], close, vwap, up, low):
        last = fire("signal", held["side"], price, held["level"], mark, held["entry"])
        held = None
        sent += 1
    side = side_at(close, vwap, up, low)
    # after a stop only a later mark counts, also when the watcher was restarted in between
    open_again = last is None or mark >= last["minute"]
    if not held and side and open_again and minute <= mark + LATEST_ENTRY:
        fire("entry", side, price, price * (1 - side * STOP), mark, price)
        sent += 1
    memory["mark"] = (session, mark)
    return sent
