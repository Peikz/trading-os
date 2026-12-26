"""The extra conditions of your own price alerts (Emil, 25 Dec 2026: "price above x with RVOL
above 2"). An alert fires in the minute its price and ALL its conditions are true. Facts only.

This file is the plain part: which conditions there are (`CONDITIONS`, also what the dashboard's
form offers), the check of what comes in (`clean`), their words (`text`), and the test against a
stock's bars (`facts`, `value_of`, `met`). The watcher (`scripts/alert_watch.py`) fetches.

Bars: consolidated (SIP) daily and minute bars, which the free feed gives 15 minutes late, and
the real-time IEX minutes after them. So RVOL and VWAP run about 15 minutes behind; the price is
real time. A condition whose number is not known (no bars yet) is not met.
"""

from __future__ import annotations

import datetime as dt
import json
import math
from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np
import pandas as pd

from trading_os.formulas import _rsi

RVOL_DAYS = 50  # SPEC §5: today's volume / the 50-day average, today excluded
OPEN = dt.time(9, 30)
MAX_CONDITIONS = 5


@dataclass(frozen=True)
class Kind:
    name: str
    sides: Mapping[str, str]  # side -> its words
    default: float | str | None
    unit: str = ""
    choices: tuple[int, ...] | None = None  # a menu instead of a typed number
    low: float = -math.inf  # what a typed number may be
    high: float = math.inf
    hint: str = ""


MORE = {"above": "at least", "below": "at most"}
SIDES = {"above": "above", "below": "below"}
# The tenth is the price itself, the alert's `level` and `direction`
CONDITIONS: dict[str, Kind] = {
    "rvol": Kind("RVOL", {"above": "at least"}, 2, "×", None, 0.01, 1000,
                 "Today's volume so far against a whole average day, about 15 minutes behind."),
    "change": Kind("Change today", MORE, 5, "%", None, -100, 10_000, "From the last close."),
    "gap": Kind("Opening gap", MORE, 5, "%", None, -100, 10_000, "The open from the last close."),
    "ma": Kind("Price and moving average", SIDES, 20, "day MA", (10, 20, 50, 200),
               hint="With the price now as today's close, like the line on the chart."),
    "vwap": Kind("Price and VWAP", SIDES, None, hint="Today's VWAP, about 15 minutes behind."),
    "extreme": Kind("New high or low", {"above": "new high of", "below": "new low of"}, 252, "days",
                    (20, 50, 252), hint="Past every one of the days before. 252 is a year."),
    "range": Kind("Opening range", {"above": "over the high of the first",
                                    "below": "under the low of the first"}, 30, "minutes",
                  (5, 15, 30, 60), hint="Waits until those minutes are over."),
    "rsi": Kind("RSI 14", SIDES, 70, "", None, 0, 100,
                "On daily bars, the price now as today's close."),
    "time": Kind("Time in New York", {"above": "from", "below": "until"}, "10:30", "",
                 hint="The session is 09:30 to 16:00."),
}  # fmt: skip


def catalogue() -> list[dict]:
    """What the dashboard's form offers."""
    return [
        {
            "kind": k,
            "name": c.name,
            "sides": [{"side": s, "text": t} for s, t in c.sides.items()],
            "default": c.default,
            "unit": c.unit,
            "choices": list(c.choices) if c.choices else None,
            "hint": c.hint,
        }
        for k, c in CONDITIONS.items()
    ]


def _clock(value: object) -> dt.time:
    try:
        return dt.datetime.strptime(str(value), "%H:%M").time()
    except ValueError as exc:
        raise ValueError(f"not a time (HH:MM): {value!r}") from exc


def clean(conditions: list[dict] | None) -> list[dict]:
    """The conditions as they are stored; a ValueError says what is wrong with one."""
    out = []
    for c in conditions or []:
        spec = CONDITIONS.get(str(c.get("kind")))
        if spec is None:
            raise ValueError(f"unknown condition: {c.get('kind')!r}")
        side, value = c.get("side"), c.get("value")
        if side not in spec.sides:
            raise ValueError(f"{spec.name}: pick one of {', '.join(spec.sides.values())}")
        if c["kind"] == "vwap":
            value = None
        elif c["kind"] == "time":
            value = f"{_clock(value):%H:%M}"
        else:
            try:
                value = float(value)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{spec.name}: a number is missing") from exc
            if spec.choices and value not in spec.choices:
                raise ValueError(f"{spec.name}: pick one of {', '.join(map(str, spec.choices))}")
            if not spec.low <= value <= spec.high:
                raise ValueError(f"{spec.name}: from {spec.low:g} to {spec.high:g}")
        row = {"kind": c["kind"], "side": side, "value": value}
        if row not in out:
            out.append(row)
    if len(out) > MAX_CONDITIONS:
        raise ValueError(f"at most {MAX_CONDITIONS} conditions")
    return out


def dump(conditions: list[dict]) -> str:
    return json.dumps(conditions) if conditions else ""


def load(stored: object) -> list[dict]:
    """The stored conditions of an alert; alerts from before them have none."""
    return json.loads(stored) if isinstance(stored, str) and stored else []


def text(c: Mapping) -> str:
    """One condition in words."""
    side, v = c["side"], c["value"]
    over = side == "above"
    sign = "≥" if over else "≤"
    match c["kind"]:
        case "rvol":
            return f"RVOL {sign} {v:g}"
        case "change":
            return f"change {sign} {v:g}%"
        case "gap":
            return f"gap {sign} {v:g}%"
        case "ma":
            return f"{side} MA{v:g}"
        case "vwap":
            return f"{side} VWAP"
        case "extreme":
            days = "52-week" if v == 252 else f"{v:g}-day"
            return f"new {days} {'high' if over else 'low'}"
        case "range":
            return f"{'over' if over else 'under'} the first {v:g} min"
        case "rsi":
            return f"RSI {side} {v:g}"
        case "time":
            return f"{'from' if over else 'until'} {v} NY"
    raise ValueError(c["kind"])


# ---------------------------------------------------------------- against the bars


def facts(daily: pd.DataFrame, minutes: pd.DataFrame, late: pd.DataFrame, price: float) -> dict:
    """What the conditions ask of one stock. `daily`: the sessions before today, oldest first.
    `minutes`: today's bars from 09:30, consolidated and then IEX. `late`: only the consolidated
    ones (their volume is the whole market's). A number that can't be known is left out."""
    out: dict = {"price": price, "daily": daily, "minutes": minutes}
    if len(daily) and daily["close"].iloc[-1] > 0:
        last = float(daily["close"].iloc[-1])
        out["change"] = (price / last - 1) * 100
        if len(minutes):
            out["gap"] = (float(minutes["open"].iloc[0]) / last - 1) * 100
    if len(late) and len(daily) >= RVOL_DAYS:
        usual = float(daily["volume"].tail(RVOL_DAYS).mean())
        if usual > 0:
            out["rvol"] = float(late["volume"].sum()) / usual
    traded = minutes.dropna(subset=["vwap"]) if len(minutes) else minutes
    if len(traded) and traded["volume"].sum() > 0:
        out["vwap"] = float((traded["vwap"] * traded["volume"]).sum() / traded["volume"].sum())
    if len(daily) >= 14:  # as the Chart's RSI 14
        closes = np.append(daily["close"].to_numpy(float), price)[:, None]
        out["rsi"] = float(_rsi(closes, 14, wilder=False)[-1, 0])
    return out


def value_of(c: Mapping, f: Mapping, now: dt.datetime) -> float | None:
    """The number the condition compares with (the MA, the high to pass ...), or, for RVOL,
    change, gap and RSI, the stock's own number. None: not known. `now` is New York time."""
    kind, v, over = c["kind"], c["value"], c["side"] == "above"
    daily, minutes = f["daily"], f["minutes"]
    if kind in ("rvol", "change", "gap", "vwap", "rsi"):
        out = f.get(kind)
    elif kind == "ma":
        n = int(v)
        out = None
        if len(daily) >= n - 1:
            out = (float(daily["close"].tail(n - 1).sum()) + f["price"]) / n
    elif kind == "extreme":
        n = int(v)
        out = None
        if len(daily) >= n:
            days = daily.tail(n)
            out = float(days["high"].max() if over else days["low"].min())
    elif kind == "range":
        end = dt.datetime.combine(now.date(), OPEN, now.tzinfo) + dt.timedelta(minutes=int(v))
        first = minutes[minutes["ts"] < end] if len(minutes) else minutes
        out = None
        if now >= end and len(first):
            out = float(first["high"].max() if over else first["low"].min())
    else:
        out = None
    return None if out is None or math.isnan(out) else out


def in_time(conditions: list[dict], now: dt.datetime) -> bool:
    """The time conditions alone, before anything is fetched."""
    at = f"{now:%H:%M}"
    return all(
        at >= c["value"] if c["side"] == "above" else at <= c["value"]
        for c in conditions
        if c["kind"] == "time"
    )


def met(c: Mapping, f: Mapping, now: dt.datetime) -> bool:
    if c["kind"] == "time":
        return in_time([dict(c)], now)
    number = value_of(c, f, now)
    if number is None:
        return False
    over = c["side"] == "above"
    if c["kind"] in ("rvol", "change", "gap", "rsi"):  # the stock's number against yours
        return number >= c["value"] if over else number <= c["value"]
    return f["price"] > number if over else f["price"] < number  # the price against a level


def seen(c: Mapping, f: Mapping, now: dt.datetime) -> str:
    """The condition with what the watcher saw, for the push."""
    number = value_of(c, f, now)
    if number is None:
        return text(c)
    if c["kind"] in ("rvol", "rsi"):
        return f"{text(c)} (now {number:.1f})"
    if c["kind"] in ("change", "gap"):
        return f"{text(c)} (now {number:+.1f}%)"
    return f"{text(c)} ({number:.2f})"
