"""The Nasdaq paper rule's messages: the lines worked out by hand, and a day played minute by
minute. Synthetic prices only."""

import datetime as dt
import importlib.util
from pathlib import Path

import pandas as pd
import pytest

from trading_os import alerts, clock
from trading_os import nasdaq_paper as rule
from trading_os.config import load_config

SCHEDULE = load_config().schedule
DAY = dt.date(2026, 10, 22)  # a Thursday, a full session


def at(day: dt.date, minute: int, second: int = 0) -> dt.datetime:
    when = dt.datetime.combine(day, dt.time(minute // 60, minute % 60, second), clock.NEW_YORK)
    return when.astimezone(dt.UTC)


def frame(day: dt.date, prices: dict[int, float], volume: float = 100) -> pd.DataFrame:
    """Flat bars: minute of the day -> price."""
    rows = [
        {"ticker": "QQQ", "ts": at(day, m), "open": p, "high": p, "low": p, "close": p,
         "volume": volume, "vwap": p}
        for m, p in prices.items()
    ]  # fmt: skip
    out = pd.DataFrame(
        rows, columns=["ticker", "ts", "open", "high", "low", "close", "volume", "vwap"]
    )
    out["ts"] = pd.to_datetime(out["ts"], utc=True)
    return out


def before(day: dt.date = DAY, move: float = 1.01) -> pd.DataFrame:
    """20 sessions that open at 100 and trade at 100 x `move` after the first bar."""
    days = clock.sessions_back(SCHEDULE, day, 21)[:-1]
    return pd.concat(
        [frame(d, {m: 100.0 if m == 570 else 100 * move for m in range(570, 960, 5)}) for d in days]
    )


class Feed:
    """Alpaca with the free plan's delay: `prices` is today, minute -> price."""

    def __init__(self, prices: dict[int, float], old: pd.DataFrame | None = None):
        self.old, self.now = before() if old is None else old, None
        self.sip, self.iex = frame(DAY, prices), frame(DAY, prices, volume=2)

    def bars(self, symbols, timeframe, start, end, adjustment, feed):
        x = self.old if timeframe == "5Min" else self.sip if feed == "sip" else self.iex
        assert timeframe == "5Min" or feed == "iex" or end <= self.now - dt.timedelta(minutes=16)
        return x[(x["ts"] >= start) & (x["ts"] <= min(end, self.now))]

    def latest_prices(self, symbols):
        x = self.iex[self.iex["ts"] <= self.now]
        return {"QQQ": float(x["close"].iloc[-1])}


def play(tmp_path, prices, minutes=range(570, 960), feed=None, push=None, memory=None):
    feed, sent, memory = feed or Feed(prices), [], {} if memory is None else memory
    for m in minutes:
        feed.now = at(DAY, m, 20)
        rule.check(
            tmp_path, SCHEDULE, feed, DAY, feed.now, push or (lambda *x: sent.append(x)), memory
        )
    return [(h["event"], h["side"], h["minute"]) for h in alerts.fired(tmp_path, DAY)], sent


def day(**steps: float) -> dict[int, float]:
    """Today's price from each minute on: day(m570=100, m590=104)."""
    changes = {int(k[1:]): v for k, v in steps.items()}
    out, price = {}, None
    for m in range(570, 960):
        price = changes.get(m, price)
        out[m] = price
    return out


def test_the_lines_by_hand():
    # open 100, prior close 104, width 1 %: 104 x 1.01 and 100 x 0.99
    assert rule.lines(100, 104, 0.01) == pytest.approx((105.04, 99.0))
    assert rule.side_at(105.1, 102, 105.04, 99) == 1
    assert rule.side_at(105.1, 105.2, 105.04, 99) == 0  # under VWAP
    assert rule.side_at(98.9, 100, 105.04, 99) == -1
    assert rule.leaves(1, 105.0, 102, 105.04, 99) and not rule.leaves(1, 105.1, 102, 105.04, 99)
    assert rule.leaves(1, 105.1, 105.2, 105.04, 99)  # VWAP over the line
    assert rule.leaves(-1, 99.1, 100, 105.04, 99) and not rule.leaves(-1, 98.9, 100, 105.04, 99)


def test_the_width_uses_14_full_sessions_and_the_last_close():
    old = before()
    days = clock.sessions_back(SCHEDULE, DAY, 21)[:-1]
    closes = dict.fromkeys(days, 960)
    width, prior = rule.widths(old, closes)
    assert width[600] == pytest.approx(0.01) and prior == pytest.approx(101)
    # the last session closes early: its 12:55 bar is the prior close, the width leaves it out
    early = days[-1]
    old.loc[(old["ts"] >= at(early, 780)), "close"] = 500.0
    old.loc[(old["ts"] == at(early, 775)), "close"] = 102.0
    width, prior = rule.widths(old, closes | {early: 780})
    assert width[600] == pytest.approx(0.01) and prior == 102
    few = days[-13:]
    assert rule.widths(old[old["ts"] >= at(few[0], 0)], dict.fromkeys(few, 960)) is None
    assert rule.widths(old[old["ts"] < at(early, 0)], closes) is None  # yesterday is missing


def test_vwap_scales_the_newest_iex_volume():
    sip = frame(DAY, {570: 100, 571: 100}, volume=1000)
    iex = frame(DAY, {570: 100, 571: 100, 572: 103, 573: 103}, volume=10)
    seen = rule.today_at(sip, iex, 574)
    assert seen["open"] == 100 and seen["close"] == 103 and seen["minute"] == 573
    assert seen["vwap"] == pytest.approx(101.5)  # each minute weighs the same
    assert rule.today_at(sip.iloc[:0], iex, 574) is None


def test_a_long_is_sent_once_and_out_by_1555(tmp_path):
    # prior close 101, width 1 %: the upper line is 102.01
    events, sent = play(tmp_path, day(m570=100, m590=103))
    assert events == [("entry", 1, 600), ("time", 1, 955)]
    title, body = sent[0]
    assert title == "🧪 PAPER · Nasdaq rule: LONG"
    assert "Stop 1 % from the MNQ entry price (QQQ 101.97)" in body
    assert "15:55 NY · 21:55 CPH" in body and "no grade" in body
    assert sent[1][0] == "🧪 PAPER · Nasdaq rule: OUT of LONG"


def test_a_half_hour_later_the_other_side_can_open(tmp_path):
    events, _ = play(tmp_path, day(m570=100, m590=102.05, m625=101.5, m640=98, m690=100))
    # 10:30: back under the line (still over the stop); 11:00: short under 99; 12:00: over it
    # (the short's 1 % stop, 98.98, is hit first)
    assert events[:3] == [("entry", 1, 600), ("signal", 1, 630), ("entry", -1, 660)]
    assert events[3] == ("stop", -1, 690)


def test_the_stop_is_seen_between_two_passes_and_the_same_mark_never_reopens(tmp_path):
    prices = day(m570=100, m590=103)
    feed = Feed(prices)
    feed.iex.loc[feed.iex["ts"] == at(DAY, 603), "low"] = 101.0  # one minute's dip
    events, _ = play(tmp_path, prices, range(600, 605), feed)
    assert events == [("entry", 1, 600), ("stop", 1, 603)]
    play(tmp_path, prices, range(605, 606), feed)  # a restarted watcher: empty memory
    assert len(alerts.fired(tmp_path, DAY)) == 2
    events, _ = play(tmp_path, prices, range(606, 632), feed)
    assert events[2] == ("entry", 1, 630)


def test_a_failed_push_is_tried_again_and_a_late_entry_is_not_sent(tmp_path):
    def down(*_):
        raise RuntimeError("no push channel")

    prices, memory = day(m570=100, m590=103), {}
    with pytest.raises(RuntimeError):
        play(tmp_path, prices, range(600, 601), push=down, memory=memory)
    assert alerts.fired(tmp_path, DAY) == []
    assert play(tmp_path, prices, range(601, 602), memory=memory)[0] == [("entry", 1, 600)]
    assert play(tmp_path / "late", prices, range(606, 630))[0] == []


def test_a_restarted_watcher_knows_the_open_position(tmp_path):
    prices = day(m570=100, m590=103)
    play(tmp_path, prices, range(600, 764))
    assert play(tmp_path, prices, range(765, 960))[0] == [("entry", 1, 600), ("time", 1, 955)]


def test_nothing_on_an_early_close(tmp_path):
    feed = Feed({})
    early = dt.date(2026, 11, 27)
    now = at(early, 600, 20)
    assert rule.check(tmp_path, SCHEDULE, feed, early, now, None, {}) == 0


def test_too_little_history_is_an_error_not_a_signal(tmp_path):
    prices = day(m570=100, m590=103)
    old = before()
    feed = Feed(prices, old[old["ts"] >= at(clock.sessions_back(SCHEDULE, DAY, 6)[0], 0)])
    with pytest.raises(RuntimeError):
        play(tmp_path, prices, range(600, 601), feed)


def test_the_watcher_goes_on_when_the_paper_rule_fails(tmp_path, monkeypatch):
    path = Path(__file__).resolve().parents[1] / "scripts" / "alert_watch.py"
    spec = importlib.util.spec_from_file_location("alert_watch", path)
    watcher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(watcher)
    asked = []

    def broken(*args):
        asked.append(args[3])
        raise RuntimeError("no bars")

    monkeypatch.setenv("ALPACA_API_KEY_ID", "k")
    monkeypatch.setenv("ALPACA_API_SECRET_KEY", "s")
    monkeypatch.setattr(watcher.dashboard, "pull", lambda *_: (True, ""))
    monkeypatch.setattr(watcher.nasdaq_paper, "check", broken)
    now = at(DAY, 600).astimezone(clock.NEW_YORK)
    monkeypatch.setattr(watcher.clock, "ny_time", lambda *_: now)
    assert watcher.main(["--data-dir", str(tmp_path), "--once", "--no-push"]) == 0
    assert asked == [DAY]
