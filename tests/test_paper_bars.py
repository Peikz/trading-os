"""The paper bars: which sessions are wanted, what counts as complete, a missed week repaired, a gap
that fails the job, append-only files and the two parsers. Synthetic prices, no network."""

import datetime as dt
import json

import pandas as pd
import pytest
import requests

from trading_os import paper_bars as pb
from trading_os import timer
from trading_os.config import load_config

SCHEDULE = load_config().schedule
SAT = dt.datetime(2026, 12, 5, 9, 0, tzinfo=dt.UTC)  # a Saturday morning
WEEK = [dt.date(2026, 12, d) for d in (1, 2, 3, 4)]  # the sessions since FIRST_SESSION
FULL, HALF = 78, 42


def day_bars(day, slots=FULL, drop=(), price=100.0):
    """One session of 5-minute bars from 09:30 New York (14:30 UTC in winter)."""
    first = pd.Timestamp(dt.datetime.combine(day, dt.time(14, 30)), tz="UTC")
    keep = [k for k in range(slots) if k not in drop]
    ts = first + pd.to_timedelta([5 * k for k in keep], unit="min")
    out = pd.DataFrame({"ts": ts})
    for c in ("open", "high", "low", "close", "volume", "vwap"):
        out[c] = price
    out["contract"] = pd.Series(pd.NA, index=out.index, dtype="string")
    return out[pb.COLUMNS]


def source(*parts):
    bars = pd.concat(parts, ignore_index=True)
    calls = []

    def fetch(first, last):
        calls.append((first, last))
        return bars

    fetch.calls = calls
    return fetch


def saved(tmp_path, symbol="MNQ"):
    return sorted(p.stem for p in (tmp_path / "data" / "paper_bars" / symbol).glob("*.parquet"))


# --------------------------------------------------------------------------- sessions


def test_wanted_leaves_out_weekends_holidays_and_a_session_that_just_closed():
    assert pb.wanted(SCHEDULE, SAT) == WEEK
    friday = dt.datetime(2026, 12, 4, 22, 30, tzinfo=dt.UTC)  # 17:30 New York, 1.5 hours after
    assert pb.wanted(SCHEDULE, friday) == WEEK[:3]
    days = pb.wanted(SCHEDULE, dt.datetime(2026, 12, 26, 12, tzinfo=dt.UTC))
    assert dt.date(2026, 12, 25) not in days and dt.date(2026, 12, 24) in days


@pytest.mark.parametrize(
    ("bars", "good"),
    [
        (day_bars(WEEK[0]), True),
        (day_bars(WEEK[0], drop=range(5, 13)), True),  # 70 of 78
        (day_bars(WEEK[0], drop=range(5, 14)), False),  # 69 of 78
        (day_bars(WEEK[0], drop=[0]), False),  # no 09:30 bar
        (day_bars(WEEK[0], drop=[77]), False),  # no 15:55 bar
        (day_bars(WEEK[0], slots=0), False),
    ],
)
def test_a_session_needs_its_first_and_last_bar_and_70_of_78(bars, good):
    close = pb.clock.session_close(SCHEDULE, WEEK[0])
    assert pb.is_complete(pb.session_bars(bars, WEEK[0], close), WEEK[0], close) is good


def test_a_half_day_is_complete_at_13_00():
    day = dt.date(2026, 12, 24)
    close = pb.clock.session_close(SCHEDULE, day)
    part = pb.session_bars(
        day_bars(day, slots=FULL), day, close
    )  # the future trades on after 13:00
    assert len(part) == HALF and pb.is_complete(part, day, close)


def test_session_bars_keeps_the_grid_and_the_session_only():
    extra = day_bars(WEEK[0]).iloc[[3]]
    odd = extra.assign(ts=extra["ts"] + pd.Timedelta(minutes=2))  # a stub of the running bar
    early = extra.assign(ts=pd.Timestamp("2026-12-01 14:25", tz="UTC"))
    late = extra.assign(ts=pd.Timestamp("2026-12-01 21:00", tz="UTC"))
    bars = pd.concat([late, day_bars(WEEK[0]), extra, odd, early], ignore_index=True)
    part = pb.session_bars(bars, WEEK[0], pb.clock.session_close(SCHEDULE, WEEK[0]))
    assert part["ts"].tolist() == day_bars(WEEK[0])["ts"].tolist()


def test_new_york_summer_time():
    day = dt.date(2027, 6, 1)
    bars = day_bars(day)
    bars["ts"] -= pd.Timedelta(hours=1)  # 09:30 New York is 13:30 UTC in summer
    close = pb.clock.session_close(SCHEDULE, day)
    assert pb.is_complete(pb.session_bars(bars, day, close), day, close)


# --------------------------------------------------------------------------- saving


def test_saves_each_session_once_and_never_rewrites_it(tmp_path):
    fetch = source(*(day_bars(d) for d in WEEK))
    assert pb.save_symbol(tmp_path, SCHEDULE, "MNQ", SAT, fetch)
    assert saved(tmp_path) == [d.isoformat() for d in WEEK]
    path = pb.bar_path(tmp_path, "MNQ", WEEK[0])
    before = path.read_bytes()
    assert len(pd.read_parquet(path)) == FULL
    assert pb.save_symbol(tmp_path, SCHEDULE, "MNQ", SAT, fetch)
    assert len(fetch.calls) == 1  # nothing left to ask for
    assert not pb.write_once(tmp_path, "MNQ", WEEK[0], day_bars(WEEK[0], price=5.0))
    assert path.read_bytes() == before


def test_missed_weeks_are_repaired_by_the_next_run(tmp_path):
    pb.save_symbol(tmp_path, SCHEDULE, "MNQ", SAT, source(*(day_bars(d) for d in WEEK)))
    later = dt.datetime(2027, 1, 16, 9, tzinfo=dt.UTC)  # five Saturdays without a run
    days = pb.wanted(SCHEDULE, later)
    fetch = source(*(day_bars(d) for d in days))
    assert pb.save_symbol(tmp_path, SCHEDULE, "MNQ", later, fetch)
    assert saved(tmp_path) == [d.isoformat() for d in days]
    assert fetch.calls == [(dt.date(2026, 12, 7), dt.date(2027, 1, 15))]


def test_a_hole_in_the_middle_fails_is_not_saved_and_is_filled_later(tmp_path, capsys):
    holed = source(
        day_bars(WEEK[0]), day_bars(WEEK[1], drop=range(9, 30)), *map(day_bars, WEEK[2:])
    )
    assert not pb.save_symbol(tmp_path, SCHEDULE, "MNQ", SAT, holed)
    assert saved(tmp_path) == [WEEK[d].isoformat() for d in (0, 2, 3)]
    assert "3 sessions saved (234 rows), 1 missing" in capsys.readouterr().out
    assert pb.load_gaps(tmp_path) == {}
    whole = source(*map(day_bars, WEEK))
    assert pb.save_symbol(tmp_path, SCHEDULE, "MNQ", SAT, whole)
    assert whole.calls == [(WEEK[1], WEEK[1])]


def test_a_day_the_source_dropped_fails_once_and_is_written_down(tmp_path, capsys):
    late = dt.datetime(2027, 2, 13, 9, tzinfo=dt.UTC)
    days = pb.wanted(SCHEDULE, late)
    fetch = source(*(day_bars(d) for d in days if d > WEEK[1]))
    assert not pb.save_symbol(tmp_path, SCHEDULE, "MNQ", late, fetch)
    assert pb.load_gaps(tmp_path) == {"MNQ": ["2026-12-01", "2026-12-02"]}
    assert "2 lost" in capsys.readouterr().out
    assert pb.save_symbol(tmp_path, SCHEDULE, "MNQ", late, fetch)
    assert "2 known gaps" in capsys.readouterr().out


def test_a_source_that_fails_never_writes_a_gap(tmp_path, capsys):
    late = dt.datetime(2027, 3, 13, 9, tzinfo=dt.UTC)

    def broken(first, last):
        raise requests.ConnectionError("a secret address")

    assert not pb.save_symbol(tmp_path, SCHEDULE, "MNQ", late, broken)
    assert pb.load_gaps(tmp_path) == {}
    out = capsys.readouterr().out
    assert "source FAILED (ConnectionError)" in out and "secret" not in out
    assert "0 lost" in out and "(0 may leave" not in out


def test_alpaca_days_are_never_called_lost(tmp_path):
    late = dt.datetime(2027, 3, 13, 9, tzinfo=dt.UTC)
    recent = source(*(day_bars(d) for d in pb.wanted(SCHEDULE, late)[-3:]))
    assert not pb.save_symbol(tmp_path, SCHEDULE, "QQQ", late, recent)
    assert pb.load_gaps(tmp_path) == {}


def test_one_bad_symbol_fails_the_job_and_the_other_is_saved(tmp_path, monkeypatch, capsys):
    whole = [d for d in pb.wanted(SCHEDULE, dt.datetime.now(dt.UTC))]
    if not whole:
        pytest.skip("run before the first session")

    def broken(first, last):
        raise pb.SourceError("Yahoo: HTTP 429")

    good = source(*(shifted(d) for d in whole))
    monkeypatch.setattr(pb, "FETCH", {"QQQ": good, "MNQ": broken})
    assert pb.main(["--data-dir", str(tmp_path)]) == 1
    assert len(saved(tmp_path, "QQQ")) == len(whole) and saved(tmp_path) == []
    out = capsys.readouterr().out
    assert "HTTP 429" in out and "100.0" not in out
    monkeypatch.setattr(pb, "FETCH", {"QQQ": good, "MNQ": good})
    assert pb.main(["--data-dir", str(tmp_path)]) == 0


def shifted(day):
    """A session's bars at 09:30 New York in winter and summer."""
    bars = day_bars(day)
    opens = pd.Timestamp(dt.datetime.combine(day, dt.time(9, 30)), tz="America/New_York")
    return bars.assign(ts=bars["ts"] + (opens.tz_convert("UTC") - bars["ts"].iloc[0]))


# --------------------------------------------------------------------------- sources


def yahoo_body(granularity="5m", **meta):
    quote = {k: [1.0, None, 3.0] for k in ("open", "high", "low", "close")}
    result = {
        "meta": {"dataGranularity": granularity, **meta},
        "timestamp": [1796135400, 1796135700, 1796136000],  # 1 Dec 2026, 14:30 UTC on
        "indicators": {"quote": [{**quote, "volume": [10, None, 30]}]},
    }
    return {"chart": {"result": [result], "error": None}}


class FakeHttp:
    def __init__(self, *answers):
        self.answers, self.calls = list(answers), 0

    def get(self, url, **kwargs):
        self.calls += 1
        code, body = self.answers.pop(0)
        response = requests.Response()
        response.status_code, response._content = code, json.dumps(body).encode()
        return response


def test_parse_yahoo_drops_empty_slots_and_keeps_the_contract():
    bars = pb.parse_yahoo(yahoo_body(underlyingSymbol="MNQH27.CME"))
    assert bars["ts"].tolist() == [
        pd.Timestamp("2026-12-01 14:30", tz="UTC"),
        pd.Timestamp("2026-12-01 14:40", tz="UTC"),
    ]
    assert bars["close"].tolist() == [1.0, 3.0] and bars["volume"].tolist() == [10, 30]
    assert set(bars["contract"]) == {"MNQH27.CME"}
    assert pb.parse_yahoo(yahoo_body())["contract"].isna().all()


@pytest.mark.parametrize("body", [{}, {"chart": {"result": None}}, yahoo_body("1h")])
def test_parse_yahoo_refuses_another_shape(body):
    with pytest.raises(pb.SourceError):
        pb.parse_yahoo(body)


def test_yahoo_is_asked_again_then_given_up():
    waits = []
    http = FakeHttp((429, {}), (200, yahoo_body()))
    assert len(pb.fetch_yahoo(WEEK[0], WEEK[0], session=http, sleep=waits.append)) == 2
    assert waits == [20]
    http = FakeHttp((429, {}), (500, {}), (429, {}))
    with pytest.raises(pb.SourceError, match="HTTP 429"):
        pb.fetch_yahoo(WEEK[0], WEEK[0], session=http, sleep=waits.append)
    assert http.calls == 3


def test_alpaca_asks_raw_bars_and_refuses_the_thin_feed():
    class Client:
        feed = "sip"

        def bars(self, symbols, timeframe, start, end, adjustment):
            self.asked = (symbols, timeframe, start.date(), end.date(), adjustment)
            return day_bars(WEEK[0]).drop(columns="contract").assign(ticker="QQQ", trades=1)

    client = Client()
    bars = pb.fetch_alpaca(WEEK[0], WEEK[3], client=client)
    assert list(bars.columns) == pb.COLUMNS
    assert client.asked == (["QQQ"], "5Min", WEEK[0], dt.date(2026, 12, 5), "raw")
    client.feed = "iex"
    with pytest.raises(pb.SourceError):
        pb.fetch_alpaca(WEEK[0], WEEK[3], client=client)


def test_runs_yaml_has_the_weekly_run_and_its_retry():
    lines = [j for j in timer.load() if j.key == "paper-bars"]
    assert [j.retry for j in lines] == [False, True]
    assert {(j.workflow, j.name, j.days) for j in lines} == {("paper-bars.yml", "Paper bars", (6,))}
