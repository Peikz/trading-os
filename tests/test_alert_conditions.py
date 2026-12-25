"""The conditions of your own alerts (RVOL, change, gap, MA, VWAP, new high, opening range, RSI,
time): what is stored, their words, the numbers by hand, and the watcher that asks for the bars.
Synthetic data only."""

import datetime as dt
import importlib.util
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from trading_os import alert_conditions as ac
from trading_os import alerts
from trading_os.config import load_config

A, B = "".join(["S", "R", "F"]), "".join(["K", "L", "M"])
DAY = dt.date(2026, 10, 22)
NY = ZoneInfo("America/New_York")
CFG = load_config()


def watcher():
    path = Path(__file__).resolve().parents[1] / "scripts" / "alert_watch.py"
    spec = importlib.util.spec_from_file_location("alert_watch", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def at(hour: int, minute: int) -> dt.datetime:
    return dt.datetime(DAY.year, DAY.month, DAY.day, hour, minute, tzinfo=NY)


def cond(kind, side="above", value=None):
    return {"kind": kind, "side": side, "value": value}


def daily_bars(ticker=A, n=60, close=10.0, volume=1000):
    ts = pd.date_range(end=pd.Timestamp(DAY) - pd.Timedelta(days=1), periods=n, tz="UTC")
    return pd.DataFrame(
        {"ticker": ticker, "ts": ts, "open": close, "high": close + 1, "low": close - 1,
         "close": close, "volume": volume, "trades": 1, "vwap": close}
    )  # fmt: skip


def minute_bars(rows, ticker=A):
    """(hour, minute, open, high, low, vwap, volume)"""
    return pd.DataFrame(
        [
            {"ticker": ticker, "ts": pd.Timestamp(at(h, m)).tz_convert("UTC"), "open": o,
             "high": hi, "low": lo, "close": v, "volume": n, "trades": 1, "vwap": v}
            for h, m, o, hi, lo, v, n in rows
        ]
    )  # fmt: skip


MINUTES = [(9, 30, 10.5, 10.9, 10.4, 10.6, 1000), (9, 35, 10.6, 11.0, 10.2, 10.8, 1000),
           (10, 5, 11.0, 11.4, 10.9, 11.2, 500)]  # fmt: skip


def seen_by(price=11.5, daily=None, late=2):
    m = minute_bars(MINUTES)
    return ac.facts(daily_bars() if daily is None else daily, m, m.iloc[:late], price)


def test_the_numbers_by_hand():
    f = seen_by()
    now = at(10, 30)

    def number(c):
        return ac.value_of(c, f, now)

    assert number(cond("rvol", value=2)) == 2.0  # 2,000 of the usual 1,000 a day
    assert number(cond("change", value=5)) == pytest.approx(15)  # 11.50 from 10.00
    assert number(cond("gap", value=5)) == pytest.approx(5)  # opened at 10.50
    assert number(cond("ma", value=10)) == pytest.approx(10.15)  # (9 x 10 + 11.5) / 10
    # (10.6 x 1000 + 10.8 x 1000 + 11.2 x 500) / 2500
    assert number(cond("vwap")) == pytest.approx(10.8)
    assert number(cond("extreme", value=20)) == 11.0
    assert number(cond("extreme", "below", 20)) == 9.0
    assert number(cond("range", value=30)) == 11.0  # 09:30 to 09:59
    assert number(cond("range", "below", 5)) == 10.4  # the 09:30 bar alone
    assert number(cond("rsi", value=70)) == 100  # one move in 14 days, and it is up


def test_each_condition_on_both_sides():
    f, now = seen_by(), at(10, 30)
    for c, want in [
        (cond("rvol", value=2), True), (cond("rvol", value=2.1), False),
        (cond("change", value=15.1), False), (cond("change", "below", 20), True),
        (cond("gap", value=4.9), True), (cond("gap", "below", 4), False),
        (cond("ma", value=50), True), (cond("ma", "below", 50), False),
        (cond("vwap"), True), (cond("vwap", "below"), False),
        (cond("extreme", value=50), True), (cond("extreme", "below", 50), False),
        (cond("range", value=60), True), (cond("range", "below", 60), False),
        (cond("rsi", "below", 30), False),
        (cond("time", value="10:30"), True), (cond("time", value="10:31"), False),
        (cond("time", "below", "10:30"), True), (cond("time", "below", "10:29"), False),
    ]:  # fmt: skip
        assert ac.met(c, f, now) is want, c


def test_what_is_not_known_is_not_met():
    assert not ac.met(cond("range", value=60), seen_by(), at(10, 29))  # its hour is not over
    f = seen_by(daily=daily_bars(n=30))  # too short for 50 days of volume, MA200 or a year's high
    now = at(10, 30)
    for c in (cond("rvol", value=0.1), cond("ma", value=200), cond("extreme", value=252)):
        assert not ac.met(c, f, now)
    none = minute_bars(MINUTES).iloc[:0]
    before = ac.facts(daily_bars(), none, none, 11.5)
    for c in (cond("gap", value=0), cond("vwap"), cond("rvol", value=0.1), cond("range", value=5)):
        assert not ac.met(c, before, now)
    empty = ac.facts(daily_bars(n=0), none, none, 11.5)
    assert not ac.met(cond("change", value=0), empty, now)


def test_what_comes_in_is_checked():
    assert ac.clean([cond("vwap", value=3), cond("time", value="9:45")]) == [
        cond("vwap"), cond("time", value="09:45")
    ]  # fmt: skip
    assert len(ac.clean([cond("rvol", value="2")] * 2)) == 1  # the same one twice
    for bad in (
        cond("moon", value=1), cond("rvol", "below", 1), cond("rvol"), cond("rvol", value=0),
        cond("rvol", value="nan"), cond("ma", value=21), cond("time", value="25:00"),
        cond("rsi", value=101),
    ):  # fmt: skip
        with pytest.raises(ValueError):
            ac.clean([bad])
    with pytest.raises(ValueError):
        ac.clean([cond("rvol", value=x) for x in range(1, 7)])


def test_every_condition_has_words_and_a_default_that_is_valid():
    assert len(ac.CONDITIONS) == 9  # and the price: ten
    for item in ac.catalogue():
        for s in item["sides"]:
            [c] = ac.clean([cond(item["kind"], s["side"], item["default"])])
            assert ac.text(c)
    assert ac.text(cond("extreme", value=252.0)) == "new 52-week high"


# ---------------------------------------------------------------- stored


def test_an_alert_with_conditions_is_kept_changed_and_ends(tmp_path):
    more = [cond("rvol", value=2)]
    until = DAY + dt.timedelta(days=1)
    one = alerts.add(tmp_path, A, 12.5, "above", "", more, "daily", until)
    [row] = alerts.current(tmp_path, DAY).to_dict("records")
    assert alerts.text(row) == "above 12.50 · RVOL ≥ 2" and row["repeat"] == "daily"
    alerts.add(tmp_path, A, None, "above", "", more, alert_id=one)
    [row] = alerts.current(tmp_path, DAY).to_dict("records")
    assert row["alert_id"] == one and alerts.text(row) == "RVOL ≥ 2" and row["until"] == ""
    alerts.add(tmp_path, A, 13, alert_id=one, until=DAY)
    assert len(alerts.current(tmp_path, DAY)) == 1
    assert alerts.current(tmp_path, until).empty  # past its last day
    for level, conditions in ((None, []), (None, [cond("time", value="10:30")]), (0, more)):
        with pytest.raises(ValueError):
            alerts.add(tmp_path, A, level, "above", "", conditions)


def test_alerts_saved_before_the_conditions_still_work(tmp_path):
    old = pd.DataFrame(
        {"alert_id": ["x"], "ticker": [A], "level": [15.0], "direction": ["above"], "note": [""],
         "action": ["add"], "saved_ts": [pd.Timestamp("2026-10-01", tz="UTC")]}
    )  # fmt: skip
    alerts.folder(tmp_path).mkdir(parents=True)
    old.to_parquet(alerts.folder(tmp_path) / "20261001T000000000000.parquet")
    alerts.add(tmp_path, B, None, conditions=[cond("vwap")])
    rows = {r["ticker"]: r for r in alerts.current(tmp_path, DAY).to_dict("records")}
    assert alerts.text(rows[A]) == "above 15.00" and rows[A]["repeat"] == "once"
    assert alerts.own_items(alerts.current(tmp_path, DAY), DAY)["key"].tolist().count("mine:x") == 1


# ---------------------------------------------------------------- the watcher


class Market:
    """Prices and bars, and what was asked for."""

    def __init__(self, price=11.5, fail=False):
        self.price, self.fail, self.asked = price, fail, []

    def latest_prices(self, symbols):
        return dict.fromkeys(symbols, self.price)

    def bars(self, symbols, timeframe, start, end, adjustment="all", feed=None):
        self.asked.append((timeframe, feed, start.astimezone(NY), end.astimezone(NY)))
        if self.fail:
            raise RuntimeError("no bars")
        if timeframe == "1Day":
            return pd.concat([daily_bars(t) for t in symbols])
        all_of = pd.concat([minute_bars(MINUTES, t) for t in symbols])
        return all_of[(all_of["ts"] >= start) & (all_of["ts"] <= end)]


def run(tmp_path, market, now, history=None):
    sent = []
    items = alerts.own_items(alerts.current(tmp_path, DAY), DAY)
    watcher().check(
        tmp_path, CFG, market, DAY, items, lambda *m: sent.append(m), now.astimezone(dt.UTC),
        history,
    )  # fmt: skip
    return sent


def test_the_watcher_fires_when_the_price_and_every_condition_are_true(tmp_path):
    alerts.add(tmp_path, A, 11, "above", "plan", [cond("rvol", value=2), cond("vwap")])
    alerts.add(tmp_path, B, 11, "above", "", [cond("rvol", value=3)])
    market, history = Market(), {}
    # At 09:50 the consolidated bars end at 09:33: 1,000 shares, RVOL 1
    assert run(tmp_path, market, at(9, 50), history) == []
    sip, iex = [a for a in market.asked if a[0] == "1Min"]
    assert sip[1] == "sip" and f"{sip[3]:%H:%M:%S}" == "09:33:59"
    assert iex[1] == "iex" and f"{iex[2]:%H:%M}" == "09:34"
    [(title, body)] = run(tmp_path, market, at(10, 30), history)
    assert title == f"🔔 {A} over 11.00"
    assert "RVOL ≥ 2 (now 2.5)" in body and "above VWAP (10.80)" in body and "plan" in body
    assert [a[0] for a in market.asked].count("1Day") == 1  # the daily bars once a session
    assert alerts.current(tmp_path)["ticker"].tolist() == [B]
    [fired] = alerts.fired(tmp_path, DAY)
    assert fired["note"] == "RVOL ≥ 2 (now 2.5) · above VWAP (10.80) · plan"


def test_no_bars_are_fetched_until_the_price_and_the_time_are_right(tmp_path):
    alerts.add(tmp_path, A, 20, "above", "", [cond("rvol", value=1)])
    alerts.add(tmp_path, B, 11, "above", "", [cond("time", value="10:30"), cond("vwap")])
    market = Market()
    assert run(tmp_path, market, at(10, 29)) == [] and market.asked == []
    assert len(run(tmp_path, market, at(10, 30))) == 1


def test_an_alert_without_a_price_names_its_condition(tmp_path):
    alerts.add(tmp_path, A, None, "above", "", [cond("extreme", value=252), cond("gap", value=5)])
    assert run(tmp_path, Market(), at(10, 30)) == []  # 60 days are no year
    alerts.add(tmp_path, B, None, "above", "", [cond("extreme", value=50), cond("gap", value=5)])
    [(title, body)] = run(tmp_path, Market(), at(10, 30))
    assert title == f"🔔 {B} new 50-day high (11.00)" and "gap ≥ 5% (now +5.0%)" in body
    assert alerts.fired(tmp_path, DAY)[0]["level"] is None


def test_a_daily_alert_fires_once_a_day_and_stays(tmp_path):
    alerts.add(tmp_path, A, 11, "above", repeat="daily")
    assert len(run(tmp_path, Market(), at(10, 30))) == 1
    assert run(tmp_path, Market(), at(10, 31)) == []
    assert len(alerts.current(tmp_path)) == 1
    tomorrow = DAY + dt.timedelta(days=1)
    items = alerts.own_items(alerts.current(tmp_path), tomorrow)
    assert len(alerts.hits(items, {A: 12.0}, alerts.fired_keys(tmp_path, tomorrow))) == 1


def test_missing_bars_never_stop_a_plain_alert(tmp_path, capsys):
    alerts.add(tmp_path, A, 11, "above", "", [cond("rvol", value=1)])
    alerts.add(tmp_path, B, 11, "above")
    sent = run(tmp_path, Market(fail=True), at(10, 30))
    assert [t for t, _ in sent] == [f"🔔 {B} over 11.00"]
    out = capsys.readouterr().out
    assert "conditions FAILED (RuntimeError)" in out and A not in out  # no ticker in the log
    assert alerts.current(tmp_path)["ticker"].tolist() == [A]  # it waits
