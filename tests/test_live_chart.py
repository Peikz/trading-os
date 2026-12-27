"""Minute bars and live prices on the Chart, against a stand-in for Alpaca. Synthetic data only."""

import datetime as dt

import pandas as pd
import pytest
import requests

pytest.importorskip("fastapi")

from tests.test_api import A, B  # noqa: E402
from tests.test_api import data as base_data  # noqa: E402, F401
from tests.test_api_2b import client, config  # noqa: E402, F401
from tests.test_api_pages import data  # noqa: E402, F401
from trading_os import chart_marks, live_chart, remote_data  # noqa: E402
from trading_os import clock as clock_of  # noqa: E402
from trading_os.clock import NEW_YORK  # noqa: E402
from trading_os.config import load_config  # noqa: E402

SCHEDULE = load_config().schedule
MONDAY = dt.date(2026, 11, 2)  # a session; the Friday before is 30 October


def ny(hour, minute=0, day=MONDAY):
    return dt.datetime.combine(day, dt.time(hour, minute), tzinfo=NEW_YORK)


class Feed:
    """One trade a minute from 04:00 to 20:00 of every weekday. The price is 10 plus the minute
    of the day / 100 (SIP) or 50 (IEX), so a bar says which feed it came from."""

    def __init__(self, now):
        self.now, self.calls, self.fail = now, [], None

    def bars(self, symbols, timeframe, start, end, adjustment="all", feed=None):
        self.calls.append((timeframe, start, end, feed))
        if self.fail:
            raise self.fail
        assert adjustment == "split"
        now = self.now()
        if feed == "sip":
            assert end <= now - dt.timedelta(minutes=15), "the free plan refuses this"
        step = {"1Min": 1, "5Min": 5, "15Min": 15, "30Min": 30}[timeframe]
        rows = []
        for ts in pd.date_range(start, min(end, now), freq=f"{step}min"):
            t = ts.tz_convert(NEW_YORK)
            if t.weekday() < 5 and 4 <= t.hour < 20:
                m = t.hour * 60 + t.minute
                p = 50.0 if feed == "iex" else 10 + m / 100
                shares = step * (1.0 if feed == "iex" else 100.0)
                rows.append([ts, p, p + 0.5, p - 0.5, p, shares, p])
        return pd.DataFrame(rows, columns=["ts", "open", "high", "low", "close", "volume", "vwap"])

    def latest_prices(self, symbols):
        self.calls.append(("latest", tuple(symbols)))
        return {s: 20.0 for s in symbols if s != B}


def feed_at(when):
    clock = {"now": when.astimezone(dt.UTC), "tick": 0.0}
    feed = Feed(lambda: clock["now"])
    return clock, feed, live_chart.Live(lambda: feed, lambda: clock["now"], lambda: clock["tick"])


def raw(*rows):
    return pd.DataFrame(
        [{"ts": ny(h, m), "open": o, "high": o + 1, "low": o - 1, "close": o, "volume": v,
          "vwap": o} for h, m, o, v in rows]
    )  # fmt: skip


def test_candles_are_counted_from_the_open_and_keep_their_start():
    out = live_chart.candles(
        raw((9, 29, 1, 10), (9, 31, 2, 10), (10, 29, 4, 30), (10, 30, 8, 5)), 60
    )
    assert list(out["time"]) == ["2026-11-02T08:30", "2026-11-02T09:30", "2026-11-02T10:30"]
    assert list(out["extended"]) == [True, False, False]
    first_hour = out.iloc[1]
    assert (first_hour["open"], first_hour["high"], first_hour["low"], first_hour["close"]) == (
        2, 5, 1, 4)  # fmt: skip
    assert first_hour["volume"] == 40
    assert first_hour["vwap"] == pytest.approx(3.5)  # (2 x 10 + 4 x 30) / 40
    assert len(live_chart.candles(raw((9, 29, 1, 10), (9, 31, 2, 10)), 5, extended=False)) == 1


def test_the_vwap_starts_again_each_day():
    two = pd.concat([raw((8, 0, 9, 99), (9, 30, 2, 10), (9, 31, 4, 30)),
                     raw((9, 30, 7, 10)).assign(ts=ny(9, 30, dt.date(2026, 11, 3)))])  # fmt: skip
    points = live_chart.vwap_points(live_chart.candles(two, 1))
    assert [p["value"] for p in points] == [2, 3.5, 7]


@pytest.mark.parametrize(
    ("when", "state"),
    [(ny(3, 59), "closed"), (ny(4), "pre"), (ny(9, 30), "regular"), (ny(16), "post"),
     (ny(20), "closed"), (ny(12, day=dt.date(2026, 11, 1)), "closed"),
     (ny(13, 5, day=dt.date(2026, 11, 27)), "post")],
)  # fmt: skip
def test_the_state_of_the_session(when, state):
    assert live_chart.session_state(SCHEDULE, when) == state


@pytest.mark.parametrize("name", list(live_chart.FRAMES))
def test_the_chart_is_the_full_market_up_to_16_minutes_ago_then_iex(name):
    _, feed, live = feed_at(ny(11, 7))
    frame = live_chart.FRAMES[name]
    got = live.minutes(SCHEDULE, A, frame)
    ts = pd.to_datetime(got["ts"], utc=True)
    assert ts.is_unique and ts.is_monotonic_increasing
    fast = got[got["close"] == 50.0]
    assert [t.astimezone(NEW_YORK).strftime("%H:%M") for t in (min(fast["ts"]), max(fast["ts"]))] \
        == ["10:51", "11:07"]  # fmt: skip
    # Every minute is in it once: 100 shares a minute from SIP, 1 from IEX
    today = got[ts.dt.tz_convert(NEW_YORK).dt.date == MONDAY]
    assert today["volume"].sum() == (10 * 60 + 51 - 240) * 100 + 17
    days = set(ts.dt.tz_convert(NEW_YORK).dt.date)  # the stand-in also trades on holidays
    assert min(days) == clock_of.sessions_back(SCHEDULE, MONDAY, frame.sessions)[0]
    assert live_chart.candles(got, frame.every)["time"].is_unique


def test_asking_again_reads_the_history_once_and_moves_on():
    clock, feed, live = feed_at(ny(11, 7))
    frame = live_chart.FRAMES["5m"]
    live.minutes(SCHEDULE, A, frame)
    assert [c[0] for c in feed.calls].count("5Min") == 1
    clock["now"] += dt.timedelta(minutes=12)
    clock["tick"] += 720
    again = live.minutes(SCHEDULE, A, frame)
    assert [c[0] for c in feed.calls].count("5Min") == 1
    today = again[pd.to_datetime(again["ts"], utc=True).dt.tz_convert(NEW_YORK).dt.date == MONDAY]
    assert today["volume"].sum() == (11 * 60 + 3 - 240) * 100 + 17
    # In the evening the day is whole, also from a history that was read at 11:07
    clock["now"] = ny(20, 30).astimezone(dt.UTC)
    whole = live.minutes(SCHEDULE, A, frame)
    assert not (whole["close"] == 50.0).any()
    today = whole[pd.to_datetime(whole["ts"], utc=True).dt.tz_convert(NEW_YORK).dt.date == MONDAY]
    assert today["volume"].sum() == 16 * 60 * 100


def test_a_past_day_ends_the_chart_there():
    _, feed, live = feed_at(ny(11, 7))
    got = live.minutes(SCHEDULE, A, live_chart.FRAMES["5m"], dt.date(2026, 10, 28))
    assert max(got["ts"]).astimezone(NEW_YORK) == ny(19, 55, dt.date(2026, 10, 28))
    assert all(c[3] == "sip" for c in feed.calls)


def test_todays_candle_is_regular_hours_only():
    clock, _, live = feed_at(ny(11, 7))
    bar = live.today(SCHEDULE, A)
    assert bar["session_date"] == MONDAY and bar["close"] == 50.0
    assert bar["open"] == pytest.approx(15.7)  # 09:30
    assert bar["volume"] == (10 * 60 + 51 - 570) * 100 + 17
    clock["now"] = ny(9, 29).astimezone(dt.UTC)
    assert live.today(SCHEDULE, A) is None
    daily = pd.DataFrame({"session_date": [dt.date(2026, 10, 30)], "close": [1.0]})
    assert list(live_chart.with_today(daily, bar)["close"]) == [1.0, 50.0]
    assert len(live_chart.with_today(daily.assign(session_date=MONDAY), bar)) == 1


# --- through the API: the synthetic repo's last session is before MONDAY


@pytest.fixture
def live_api(monkeypatch, data, config):  # noqa: F811
    """A client whose Alpaca is the stand-in, on MONDAY 11:07 New York."""
    from fastapi.testclient import TestClient

    from api.main import create_app

    clock = {"now": ny(11, 7).astimezone(dt.UTC)}
    feed = Feed(lambda: clock["now"])
    monkeypatch.setattr(live_chart, "make_client", lambda: feed)
    real = live_chart.Live
    monkeypatch.setattr(live_chart, "Live", lambda: real(lambda: feed, lambda: clock["now"]))
    return TestClient(create_app(data, config)), feed, clock


def test_minute_bars_on_the_chart(live_api):
    api, _, _ = live_api
    out = api.get(f"/api/chart/{A}?timeframe=5m&lines=MA10&pane=rs&pane=rsi&compare={B}").json()
    last = out["candles"][-1]
    assert last["time"] == "2026-11-02T11:05" and last["close"] == 50.0
    assert not last["extended"] and out["candles"][0]["extended"]
    assert [x["name"] for x in out["lines"]] == ["MA 10"]
    assert [x["name"] for x in out["avwaps"]] == ["VWAP"]
    assert [m["time"] for m in out["markers"]] == ["2026-11-02T10:30"]
    assert "prior close" in {x["name"] for x in out["levels"]}
    assert out["live"] | {"note": None} == {"keys": True, "state": "regular", "at": "11:07",
                                            "poll": 10, "note": None}  # fmt: skip
    assert out["compare"]["ticker"] == B and len(out["compare"]["pts"]) == len(out["candles"])
    assert [len(p["values"]) for p in out["panes"]] == [len(out["candles"])] * 2
    assert out["panes"][0]["values"][-1] == 1.0  # both stocks trade at one price here
    regular = api.get(f"/api/chart/{A}?timeframe=5m&ext=false").json()
    assert not any(c["extended"] for c in regular["candles"])
    past = api.get(f"/api/chart/{A}?timeframe=5m&day=2026-10-28").json()
    assert past["candles"][-1]["time"].startswith("2026-10-28") and past["live"]["poll"] is None
    assert api.get(f"/api/chart/{A}?timeframe=5m&until=2026-10-28").status_code == 400


def test_the_daily_chart_grows_todays_candle(live_api):
    api, feed, clock = live_api
    old = api.get(f"/api/chart/{A}?lines=MA10").json()["candles"]
    for again in ("false", "true"):
        out = api.get(f"/api/chart/{A}?lines=MA10&live_bar=true&again={again}").json()
        assert len(out["candles"]) == len(old) + 1
        assert out["candles"][-1]["time"] == "2026-11-02" and out["candles"][-1]["close"] == 50.0
        assert out["lines"][0]["pts"][-1]["time"] == "2026-11-02"
        assert out["live"]["poll"] == 10
    replay = api.get(f"/api/chart/{A}?live_bar=true&until={old[-3]['time']}").json()
    assert replay["candles"][-1]["time"] == old[-3]["time"]
    # Alpaca down: the chart is still there, and says so without the address
    feed.fail = requests.ConnectionError(f"https://example.invalid/?symbols={A}")
    clock["now"] += dt.timedelta(minutes=40)
    out = api.get(f"/api/chart/{A}?live_bar=true").json()
    assert len(out["candles"]) == len(old)
    assert out["live"]["note"] == "No live prices: Alpaca didn't answer (ConnectionError)."
    refused = api.get(f"/api/chart/{B}?timeframe=1m")
    assert refused.status_code == 502 and "http" not in refused.json()["detail"]


def test_live_prices_for_a_list(live_api):
    api, feed, clock = live_api
    out = api.get(f"/api/live?t={A},{B}").json()
    assert out["state"] == "regular" and out["poll"] == 10
    assert set(out["quotes"]) == {A}  # no trade: left out
    assert out["quotes"][A] == {"last": 20.0, "chg_pct": 100.0}  # the evening run's close is 10
    api.get(f"/api/live?t={A},{B}")
    assert [c[0] for c in feed.calls].count("latest") == 1  # two pages, one question
    clock["now"] = ny(12, day=dt.date(2026, 11, 1)).astimezone(dt.UTC)
    closed = api.get(f"/api/live?t={A}").json()
    assert closed["quotes"] == {} and closed["poll"] == 300


def test_without_keys_a_minute_chart_is_a_study_day(client, monkeypatch):  # noqa: F811
    monkeypatch.delenv("ALPACA_API_KEY_ID", raising=False)
    assert client.get(f"/api/live?t={A}").json()["poll"] is None
    none = client.get(f"/api/chart/{A}?timeframe=5m").json()
    assert none["candles"] == [] and "set_local_secrets" in none["live"]["note"]
    day = dt.date(2026, 9, 18)
    folder = remote_data.CACHE / "intraday-minutes"
    folder.mkdir(parents=True)
    pd.DataFrame({"session_date": [day], "ticker": [A]}).to_parquet(folder / "minute_index.parquet")
    ts = pd.date_range("2026-09-18 13:25", periods=10, freq="min", tz="UTC")  # 09:25-09:34 NY
    pd.DataFrame({
        "ticker": A, "session_date": day, "ts": ts, "open": 10.0, "high": 10.5, "low": 9.5,
        "close": [10.0 + i * 0.1 for i in range(10)], "volume": 100.0, "vwap": 10.0,
    }).to_parquet(folder / "2026-09_a.parquet")  # fmt: skip
    out = client.get(f"/api/chart/{A}?timeframe=5m").json()
    assert [c["extended"] for c in out["candles"]] == [True, False]
    assert out["candles"][1]["close"] == pytest.approx(10.9)
    assert len(out["avwaps"][0]["pts"]) == 1  # from the 09:30 open only
    assert {"name": "prior close", "price": pytest.approx(18.0), "colour": "#8b949e"} in out[
        "levels"
    ]
    early = client.get(f"/api/chart/{A}?timeframe=5m&day=2026-09-17").json()
    assert early["candles"] == []


def test_a_drawing_on_minute_bars_keeps_its_times(client, data):  # noqa: F811
    path = f"/api/chart/{A}/drawings/00000000a1"
    body = {"tool": "line", "points": [{"time": "2026-11-02T10:30", "price": 5},
                                       {"time": "2026-11-02T11:00", "price": 6}]}  # fmt: skip
    assert client.put(path, json=body).status_code == 200
    [saved] = client.get(f"/api/chart/{A}/drawings").json()
    assert [p["time"] for p in saved["points"]] == ["2026-11-02T10:30", "2026-11-02T11:00"]
    assert client.get(f"/api/chart/{A}").json()["trend"] == []  # not a line between two days
    assert chart_marks.describe(chart_marks.current(data, A).iloc[0]).startswith("Line")
    # Dragged to days on the daily bars it is an ordinary trend line
    body["points"] = [{"time": "2026-06-01", "price": 5}, {"time": "2026-06-10", "price": 6}]
    client.put(path, json=body)
    assert len(client.get(f"/api/chart/{A}").json()["trend"]) == 1
    body["points"][0]["time"] = "yesterday"
    assert client.put(path, json=body).status_code == 422


# --- headlines


def story(created, headline="Up", **more):
    return {"created_at": created, "headline": headline, "source": "benzinga",
            "url": "https://example.com/a", "symbols": [A], **more}  # fmt: skip


def test_headlines_of_a_day_run_from_the_close_before_it():
    clock, feed, live = feed_at(ny(11, 7))
    feed.asked = []

    def news(symbol, start, end):
        feed.asked.append((symbol, start.astimezone(NEW_YORK), end.astimezone(NEW_YORK)))
        return [story("2026-11-02T12:30:00Z", "Beats &amp; raises"), {"headline": "no time"},
                story("2026-11-02T12:00:00Z", url="javascript:alert(1)")]  # fmt: skip

    feed.news = news
    rows = live.news(SCHEDULE, A, MONDAY, None)
    assert feed.asked == [(A, ny(16, 0, dt.date(2026, 10, 30)), ny(11, 8))]  # over the weekend
    assert (rows[0]["time"], rows[0]["headline"]) == ("2026-11-02T07:30", "Beats & raises")
    assert rows[1]["url"] is None and len(rows) == 2
    live.news(SCHEDULE, A, MONDAY, None)
    assert len(feed.asked) == 1  # kept for a while
    # A replay knows nothing after its day
    live.news(SCHEDULE, A, None, dt.date(2026, 10, 28))
    assert feed.asked[-1][2] == ny(16, 0, dt.date(2026, 10, 28))
    live.news(SCHEDULE, A, dt.date(2026, 10, 30), dt.date(2026, 10, 28))
    assert len(feed.asked) == 2  # a day after the replay's: nothing to ask


def test_four_charts_ask_for_the_same_minutes_once():
    clock, feed, live = feed_at(ny(11, 7))
    for name in ("5m", "15m"):
        live.minutes(SCHEDULE, A, live_chart.FRAMES[name])
    assert [c[3] for c in feed.calls].count("iex") == 1
    clock["tick"] += live_chart.QUOTES_TTL_S
    live.minutes(SCHEDULE, A, live_chart.FRAMES["5m"])
    assert [c[3] for c in feed.calls].count("iex") == 2


def test_news_and_group_on_the_api(live_api):
    api, feed, _ = live_api
    feed.news = lambda *a: [story("2026-11-02T12:30:00Z")]
    out = api.get(f"/api/chart/{A}/news").json()
    assert out["on"] and out["rows"][0]["source"] == "benzinga"
    group = api.get(f"/api/chart/{A}/group").json()
    assert group["industry"] == "Software" and len(group["rows"]) == 2
    pane = api.get(f"/api/chart/{A}?timeframe=5m&pane=grp").json()["panes"][0]
    assert "day, week and month" in pane["error"]

    def broken(*a):
        raise requests.ConnectionError(f"https://example.invalid/?symbols={A}")

    feed.news = broken
    wrong = api.get(f"/api/chart/{B}/news")
    assert wrong.status_code == 502 and A not in wrong.text and B not in wrong.text


def test_the_industry_under_the_chart(live_api, monkeypatch):
    from trading_os import groups

    api, _, _ = live_api
    days = [c["time"] for c in api.get(f"/api/chart/{A}").json()["candles"]]
    line = pd.DataFrame({"session_date": [dt.date.fromisoformat(d) for d in days], "volume": 0.0})
    for k in groups.PRICES:
        line[k] = [100.0 + i for i in range(len(days))]
    monkeypatch.setattr(groups, "line", lambda *a: ("Software", line))
    pane = api.get(f"/api/chart/{A}?pane=grp").json()["panes"][0]
    assert pane["name"] == "Software" and pane["values"][-1] == 100 + len(days) - 1
    week = api.get(f"/api/chart/{A}?pane=grp&timeframe=Weekly").json()
    assert len(week["panes"][0]["values"]) == len(week["candles"])
    assert week["panes"][0]["values"][-1] == pane["values"][-1]
    past = api.get(f"/api/chart/{A}?pane=grp&until={days[-3]}").json()["panes"][0]
    assert past["values"][-1] == pane["values"][-3]

    def wait(*a):
        raise groups.Waiting

    monkeypatch.setattr(groups, "line", wait)
    assert api.get(f"/api/chart/{A}?pane=grp").json()["panes"][0]["waiting"]
