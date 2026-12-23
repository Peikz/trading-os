"""Minute bars of joined delisted stocks: a made-up Alpaca that heeds `asof`."""

import datetime as dt

import pandas as pd
import pytest

from trading_os import alpaca, gapminutes, intraday_study, keyed_bars, openminutes
from trading_os.keyed_bars import KeyedClient, alive, base_ticker, read_keys

D = dt.date
FAR = D(2099, 1, 1)
# (ticker, from, until, price): who held the ticker. QZOLD changed hands on 8 January 2020.
HOLDERS = [
    ("QZOLD", D(2016, 1, 1), D(2020, 1, 8), 5.0),
    ("QZOLD", D(2020, 1, 8), FAR, 90.0),
    ("GONE", D(2016, 1, 1), D(2020, 1, 9), 7.0),
    ("SAME", D(2016, 1, 1), D(2020, 1, 8), 8.0),
    ("QZQA", D(2016, 1, 1), FAR, 10.0),
]
KEYS = {"QZOLD@2020-01-08": D(2020, 1, 8), "GONE": D(2020, 1, 9), "SAME": D(2020, 1, 8)}
STEP = {"1Min": "1min", "5Min": "5min", "30Min": "30min", "1Day": "1D"}


class Alpaca:
    """Two bars a day per step grid (09:30 and 09:35 NY), a daily bar at midnight NY. Without
    `asof` the last holder of a ticker answers; `careless` ignores `asof`, as a fault would."""

    feed = "sip"

    def __init__(self, careless=False):
        self.calls, self.careless = [], careless

    def assets(self, which):
        return [{"symbol": "QZQA", "exchange": "NYSE", "name": "x"}] if which == "active" else []

    def bars(self, symbols, timeframe, start, end, max_pages=1000, adjustment="all", asof=None):
        self.calls.append((tuple(symbols), timeframe, adjustment, asof))
        day_ = (
            FAR - dt.timedelta(days=1) if asof is None or self.careless else D.fromisoformat(asof)
        )
        rows = []
        for s in symbols:
            assert "@" not in s
            for t, a, b, price in HOLDERS:
                if t != s or not a <= day_ < b:
                    continue
                since = max(pd.Timestamp(start), pd.Timestamp(a, tz="America/New_York"))
                until = min(pd.Timestamp(end), pd.Timestamp(b, tz="America/New_York"))
                for d in pd.bdate_range("2019-12-02", "2020-01-31", tz="America/New_York"):
                    times = ["00:00"] if timeframe == "1Day" else ["09:30", "09:35", "16:30"]
                    for c in times:
                        ts = pd.Timestamp(f"{d:%Y-%m-%d} {c}", tz="America/New_York").tz_convert(
                            "UTC"
                        )
                        if since <= ts < until:
                            jump = 1.5 if f"{d:%Y-%m-%d}" == "2020-01-07" else 1.0
                            rows.append(
                                [s, ts, price * jump, price * 2, price / 2, price, 100, 3, price]
                            )
        out = pd.DataFrame(rows, columns=alpaca.BAR_FIELDS)
        out["ts"] = pd.to_datetime(out["ts"], utc=True)
        return out


def utc(text):
    return pd.Timestamp(text, tz="America/New_York").tz_convert("UTC").to_pydatetime()


JAN = (utc("2020-01-02"), utc("2020-01-15"))


def days(bars, ticker):
    part = bars[bars["ticker"] == ticker]
    return sorted(set(part["ts"].dt.tz_convert("America/New_York").dt.strftime("%m-%d")))


def test_plain_names_only_is_the_same_request_and_answer():
    a, b = Alpaca(), Alpaca()
    got = KeyedClient(a, KEYS).bars(["QZQA"], "1Min", *JAN, adjustment="raw")
    pd.testing.assert_frame_equal(got, b.bars(["QZQA"], "1Min", *JAN, adjustment="raw"))
    assert a.calls == b.calls and a.calls[0][3] is None


def test_each_delisting_day_has_its_own_request_and_day():
    a = Alpaca()
    KeyedClient(a, KEYS).bars(
        ["QZOLD@2020-01-08", "QZQA", "SAME", "GONE"], "5Min", *JAN, adjustment="raw"
    )
    assert a.calls == [
        (("QZQA",), "5Min", "raw", None),
        (("QZOLD", "SAME"), "5Min", "raw", "2020-01-07"),
        (("GONE",), "5Min", "raw", "2020-01-08"),
    ]


def test_asof_goes_back_over_a_weekend():
    a = Alpaca()
    KeyedClient(a, {"QZQA": D(2020, 1, 13)}).bars(["QZQA"], "1Min", *JAN)  # a Monday
    assert a.calls[0][3] == "2020-01-10"


def test_two_companies_with_one_ticker_stay_apart():
    got = KeyedClient(Alpaca(), KEYS).bars(["QZOLD", "QZOLD@2020-01-08"], "1Min", *JAN)
    assert set(got.loc[got.ticker == "QZOLD", "close"]) == {90.0}
    assert set(got.loc[got.ticker == "QZOLD@2020-01-08", "close"]) == {5.0}
    assert days(got, "QZOLD")[0] == "01-08" and days(got, "QZOLD@2020-01-08")[-1] == "01-07"


def test_nothing_on_or_after_the_delisting_day_even_when_asof_is_ignored():
    got = KeyedClient(Alpaca(careless=True), KEYS).bars(["QZOLD@2020-01-08"], "1Min", *JAN)
    assert got.empty
    a = Alpaca()
    late = KeyedClient(a, KEYS).bars(["QZOLD@2020-01-08"], "1Min", utc("2020-01-08"), JAN[1])
    assert late.empty and list(late.columns) == alpaca.BAR_FIELDS and a.calls == []


def test_unknown_key_stops():
    with pytest.raises(ValueError):
        KeyedClient(Alpaca(), KEYS).bars(["QZOLD@2019-01-01"], "1Min", *JAN)


def key_file(folder):
    path = folder / "keys.parquet"
    pd.DataFrame(
        {
            "key": list(KEYS),
            "ticker": [base_ticker(k) for k in KEYS],
            "delisted": pd.to_datetime(list(KEYS.values())),
        }
    ).to_parquet(path)
    return path


def test_key_file(tmp_path):
    assert read_keys(key_file(tmp_path)) == KEYS
    assert alive(KEYS, D(2020, 1, 1)) == ["GONE", "QZOLD@2020-01-08", "SAME"]
    assert alive(KEYS, D(2020, 1, 8)) == ["GONE"]
    pd.DataFrame({"key": ["B@2020-01-08"], "ticker": ["A"], "delisted": ["2020-01-08"]}).to_parquet(
        tmp_path / "x"
    )
    with pytest.raises(ValueError):
        read_keys(tmp_path / "x")


def test_intraday_fetch_writes_the_key(tmp_path):
    cands = pd.DataFrame(
        {
            "session_date": [D(2020, 1, 7)] * 2,
            "ticker": ["QZOLD@2020-01-08", "QZQA"],
            "group": ["gap", "next_day"],
        }
    )
    a = Alpaca()
    windows = intraday_study.fetch_windows(cands, [D(2020, 1, 6), D(2020, 1, 7)])
    intraday_study.fetch(KeyedClient(a, KEYS), windows, tmp_path)
    bars = pd.concat(pd.read_parquet(f) for f in tmp_path.glob("*[0-9].parquet"))
    old = bars[bars.ticker == "QZOLD@2020-01-08"]
    assert set(old["kind"]) == {"evening"} and set(old["close"]) == {5.0}
    assert (D(2020, 1, 7), "QZOLD@2020-01-08", "evening") in intraday_study.asked(tmp_path)
    assert {c[3] for c in a.calls} == {None, "2020-01-07"}


def test_gap_minutes_job_for_the_keys(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(gapminutes, "_client", Alpaca)
    args = [
        "build",
        "--month",
        "2020-01",
        "--out",
        str(tmp_path / "out"),
        "--keys",
        str(key_file(tmp_path)),
    ]
    assert gapminutes._main(args) == 0
    out = pd.read_parquet(tmp_path / "out/delisted_gapmin_2020-01.parquet")
    assert set(out["symbol"]) == set(KEYS) and set(out["day"]) == {D(2020, 1, 7)}
    # GONE still traded on the 8th; the other two were gone, and nobody else's bars came in.
    after = out[out["role"] == "next"]
    assert set(after["symbol"]) == {"GONE"} and set(out["c"]) == {5.0, 7.0, 8.0}
    assert out["adj_factor"].notna().all()
    assert "GONE" not in capsys.readouterr().out


def test_open_minutes_jobs_for_the_keys(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(openminutes, "_client", Alpaca)
    keys, out = str(key_file(tmp_path)), tmp_path / "out"
    base = ["--out", str(out), "--keys", keys]
    assert openminutes._main(["bars30", "--months", "2020-01..2020-02", *base]) == 0
    b = pd.read_parquet(out / "delisted_bars30_2020-01.parquet")
    assert set(b["symbol"]) == set(KEYS) and max(b["day"]) == D(2020, 1, 8)
    assert max(b.loc[b.symbol == "QZOLD@2020-01-08", "day"]) == D(2020, 1, 7)
    assert pd.read_parquet(out / "delisted_bars30_2020-02.parquet").empty
    assert openminutes._main(["open5", "--month", "2020-01", *base]) == 0
    o = pd.read_parquet(out / "delisted_open5_2020-01.parquet")
    assert o.groupby("symbol")["day"].max().to_dict() == {
        "GONE": D(2020, 1, 8),
        "QZOLD@2020-01-08": D(2020, 1, 7),
        "SAME": D(2020, 1, 7),
    }
    assert set(o["m1_c"]) == {5.0, 7.0, 8.0}
    assert not list(out.glob("bars30_*")) and not list(out.glob("open5_*"))
    assert "GONE" not in capsys.readouterr().out


def test_without_a_key_file_the_jobs_get_the_client_itself():
    a = Alpaca()
    assert keyed_bars.with_keys(a, None) == (a, {})
