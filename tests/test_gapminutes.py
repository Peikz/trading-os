"""Gap-day minute bars on synthetic data (no network)."""

import datetime as dt

import pandas as pd

from trading_os import gapminutes as gm
from trading_os.alpaca import AlpacaClient

D = dt.date


def daily(rows):
    """rows: (ticker, date, open, close)."""
    return pd.DataFrame(rows, columns=["ticker", "session_date", "open", "close"])


SESSIONS = [D(2024, 3, 1), D(2024, 3, 4), D(2024, 3, 5), D(2024, 3, 6)]


def test_find_gaps_threshold_and_consecutive_session():
    frame = daily(
        [
            ("AAA", SESSIONS[0], 10, 10),
            ("AAA", SESSIONS[1], 12, 12),  # exactly +20 %: counts
            ("BBB", SESSIONS[0], 10, 10),
            ("BBB", SESSIONS[1], 11.9, 12),  # below
            ("CCC", SESSIONS[0], 10, 10),
            ("CCC", SESSIONS[2], 20, 20),  # missed a session: not a gap
        ]
    )
    out = gm.find_gaps(frame, SESSIONS, SESSIONS[0], SESSIONS[-1], 1.20)
    assert list(zip(out["symbol"], out["day"], strict=True)) == [("AAA", SESSIONS[1])]


def test_find_gaps_only_inside_month():
    frame = daily([("AAA", SESSIONS[0], 10, 10), ("AAA", SESSIONS[1], 15, 15)])
    out = gm.find_gaps(frame, SESSIONS, SESSIONS[2], SESSIONS[3], 1.20)
    assert out.empty


def test_instrument_filter():
    def asset(symbol, name, exchange="NASDAQ"):
        return {"symbol": symbol, "name": name, "exchange": exchange}

    assets = [
        asset("AAA", "Alpha Widgets Inc. Common Stock"),
        asset("BRK.B", "Beta Holdings Class B"),
        asset("FND", "Some Index ETF"),
        asset("FUNDX", "Capital Income Fund"),
        asset("WRNT", "Gamma Acquisition Warrants"),
        asset("UNIT", "Gamma Acquisition Units"),
        asset("PREF", "Delta Corp Depositary Shares Preferred"),
        asset("OTCX", "Epsilon Corp", exchange="OTC"),
        asset("123456789", "Placeholder"),
        asset("MTL", "Metal Trust"),
        asset("GTR", "Gold Trust"),
    ]
    assert gm.common_stocks(assets) == ["AAA", "BRK.B", "MTL"]


def test_merge_pairs_dedupe_and_neighbours():
    gaps = pd.DataFrame({"symbol": ["AAA", "BBB"], "day": [SESSIONS[1], SESSIONS[1]]})
    extra = pd.DataFrame(
        {
            "symbol": ["AAA", "CCC", "DDD", "EEE"],
            "day": [SESSIONS[1], SESSIONS[3], D(2024, 3, 2), SESSIONS[0]],
        }
    )
    out = gm.merge_pairs(gaps, extra, SESSIONS, SESSIONS[0], SESSIONS[3])
    # AAA appears once; the weekend day and the first session (no prior) are dropped
    assert list(zip(out["symbol"], out["day"], strict=True)) == [
        ("AAA", SESSIONS[1]),
        ("BBB", SESSIONS[1]),
        ("CCC", SESSIONS[3]),
    ]
    assert out.loc[0, "prior"] == SESSIONS[0] and out.loc[0, "next"] == SESSIONS[2]
    assert out.loc[2, "next"] is None


def test_read_extra_accepts_csv_and_column_names(tmp_path):
    path = tmp_path / "x.csv"
    path.write_text("ticker,session_date\n aaa ,2024-03-04\n,2024-03-05\n")
    out = gm.read_extra(path)
    assert list(zip(out["symbol"], out["day"], strict=True)) == [("AAA", D(2024, 3, 4))]
    assert gm.read_extra(None).empty


def test_batches_and_estimate():
    assert [len(b) for b in gm.batches(list(range(60)), 25)] == [25, 25, 10]
    pairs = pd.DataFrame(
        {
            "symbol": [f"S{i}" for i in range(30)],
            "day": [SESSIONS[1]] * 30,
            "prior": [SESSIONS[0]] * 30,
            "next": [SESSIONS[2]] * 30,
        }
    )
    est = gm.estimate(pairs, per_minute=100)
    assert est["pairs"] == 30 and est["requests"] == 2 * 3  # 2 batches x 3 roles
    assert est["minutes"] == est["calls"] / 100


def test_windows_cover_extended_hours():
    spans = gm.windows(D(2024, 3, 5), D(2024, 3, 4), D(2024, 3, 6))
    assert spans["gapday"][0].isoformat() == "2024-03-05T09:00:00+00:00"  # 04:00 ET
    assert spans["gapday"][1].isoformat() == "2024-03-06T01:00:00+00:00"  # 20:00 ET
    assert spans["prior"][0].isoformat() == "2024-03-04T20:00:00+00:00"  # 15:00 ET
    assert "next" not in gm.windows(D(2024, 3, 5), D(2024, 3, 4), None)


def test_plan_skips_uploaded_months_unless_redo():
    have = {"gapmin_2024-02.parquet"}
    items = gm.plan("2024-01..2024-03", have)
    assert [i["month"] for i in items] == ["2024-01", "2024-03"]
    assert [i["month"] for i in gm.plan("2024-01..2024-03", have, redo=True)] == [
        "2024-01",
        "2024-02",
        "2024-03",
    ]
    assert gm.month_range("2023-11..2024-02") == ["2023-11", "2023-12", "2024-01", "2024-02"]


def test_rate_limiter_spaces_requests():
    class Response:
        status_code, ok = 200, True

        def json(self):
            return {"bars": {}}

    class Http:
        def get(self, url, params, headers, timeout):
            return Response()

    now = [0.0]
    slept = []

    def sleep(seconds):
        slept.append(seconds)
        now[0] += seconds

    client = AlpacaClient(
        "k", "s", per_minute=gm.PER_MINUTE, session=Http(), sleep=sleep, clock=lambda: now[0]
    )
    for _ in range(4):
        client.bars(
            ["AAA"],
            "1Min",
            dt.datetime(2024, 3, 5, tzinfo=dt.UTC),
            dt.datetime(2024, 3, 6, tzinfo=dt.UTC),
        )
    assert len(slept) == 3 and all(abs(s - 60 / gm.PER_MINUTE) < 1e-9 for s in slept)
    assert gm.PER_MINUTE <= 180


class FakeClient:
    def __init__(self):
        self.calls = []

    def bars(self, symbols, timeframe, start, end, adjustment="all"):
        self.calls.append((tuple(symbols), timeframe, start, adjustment))
        ts = pd.Timestamp(start)
        rows = [
            {
                "ticker": s,
                "ts": ts,
                "open": 1.0,
                "high": 2.0,
                "low": 0.5,
                "close": 1.5,
                "volume": 10,
                "trades": 2,
                "vwap": 1.2,
            }
            for s in symbols
        ]
        return pd.DataFrame(rows)


def test_build_month_roles_and_requests():
    pairs = gm.merge_pairs(
        pd.DataFrame({"symbol": ["AAA", "BBB"], "day": [SESSIONS[1]] * 2}),
        pd.DataFrame(columns=["symbol", "day"]),
        SESSIONS,
        SESSIONS[0],
        SESSIONS[3],
    )
    client = FakeClient()
    factor = {("AAA", SESSIONS[1]): 0.5}
    frame, requests_ = gm.build_month(client, pairs, factor)
    assert requests_ == 3 and len(client.calls) == 3  # one batch, three roles
    assert all(c[1] == "1Min" and c[3] == "raw" for c in client.calls)
    assert set(frame["role"]) == {"gapday", "prior", "next"}
    assert list(frame.columns) == gm.OUT_COLUMNS
    gap_aaa = frame[(frame["symbol"] == "AAA") & (frame["role"] == "gapday")]
    assert gap_aaa["adj_factor"].iloc[0] == 0.5
    assert set(frame["day"]) == {SESSIONS[1]}


def test_probe_delisted_counts_only():
    class Probe:
        def bars(self, symbols, timeframe, start, end, **kw):
            return pd.DataFrame({"x": [1]}) if symbols[0].startswith("A") else pd.DataFrame()

    assets = [
        {"symbol": s, "name": "Corp", "exchange": "NYSE", "status": "inactive"}
        for s in ("AAA", "BBB", "ACC")
    ] + [{"symbol": "ZZZ", "name": "Corp", "exchange": "NYSE", "status": "active"}]
    assert gm.probe_delisted(Probe(), assets, tries=3) == (3, 2)
    assert gm.probe_delisted(Probe(), [], tries=3) == (0, 0)
