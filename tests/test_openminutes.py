"""Opening-range data on synthetic bars (no network)."""

import datetime as dt

import pandas as pd

from trading_os import openminutes as om

D = dt.date
START = D(2024, 1, 2)


def sessions(n: int) -> list[dt.date]:
    out, d = [], START
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += dt.timedelta(days=1)
    return out


def row(symbol, day, v5=1000.0, *, vol=2_000_000.0, high=11.0, low=9.0, close=10.0, factor=1.0):
    r = {c: float("nan") for c in om.OPEN5_COLUMNS}
    r.update(symbol=symbol, day=day, m1_v=v5, day_h=high, day_l=low, day_c=close)
    r.update(day_o=close, day_v=vol, adj_factor=factor)
    return r


def table(per_symbol: dict[str, list[dict]]):
    """per_symbol: symbol -> list of per-session overrides (None skips the session)."""
    rows = []
    for symbol, spec in per_symbol.items():
        for day, kw in zip(sessions(len(spec)), spec, strict=True):
            if kw is not None:
                rows.append(row(symbol, day, **kw))
    return pd.DataFrame(rows, columns=om.OPEN5_COLUMNS)


def rank(frame, n):
    days = sessions(n)
    return om.rank_open5(frame, days[-1], days[-1])


def test_rvol_uses_exactly_14_prior_sessions():
    # 14 prior sessions at 1000, then 3000: rvol 3, the day itself is not in the baseline.
    frame = table({"AAA": [{}] * 14 + [{"v5": 3000.0}]})
    out = rank(frame, 15)
    assert out["rvol"].tolist() == [3.0]
    assert out["rank"].tolist() == [1]


def test_fewer_than_14_prior_sessions_excluded():
    frame = table({"AAA": [{}] * 13 + [{"v5": 3000.0}]})
    assert rank(frame, 14).empty


def test_missing_prior_session_excluded():
    spec = [{}] * 15
    spec[5] = None
    assert rank(table({"AAA": spec[:14] + [{"v5": 3000.0}]}), 15).empty


def test_old_sessions_outside_window_do_not_count():
    # Sessions 1..3 are huge but only the 14 sessions right before the day enter the mean.
    spec = [{"v5": 1e9}] * 3 + [{}] * 14 + [{"v5": 2000.0}]
    out = rank(table({"AAA": spec}), 18)
    assert out["rvol"].tolist() == [2.0]


def test_rvol_must_exceed_one():
    frame = table({"AAA": [{}] * 14 + [{"v5": 1000.0}], "BBB": [{}] * 14 + [{"v5": 1001.0}]})
    assert rank(frame, 15)["symbol"].tolist() == ["BBB"]


def test_filter_uses_only_prior_data():
    # Today's own bar is huge or tiny: it must not move the filter inputs.
    base = [{}] * 14
    big_today = base + [{"v5": 3000.0, "vol": 1.0, "close": 1.0, "high": 1.0, "low": 1.0}]
    out = rank(table({"AAA": big_today}), 15)
    assert out["symbol"].tolist() == ["AAA"]
    assert out["prior_close"].tolist() == [10.0]
    assert out["avgvol14"].tolist() == [2_000_000.0]
    assert out["atr14"].tolist() == [2.0]
    # A weak prior close (5.0 is not above 5) excludes.
    weak = [{}] * 13 + [{"close": 5.0}] + [{"v5": 3000.0}]
    assert rank(table({"AAA": weak}), 15).empty


def test_filter_thresholds():
    up = {"v5": 3000.0}
    frame = table(
        {
            "LOWV": [{"vol": 999_999.0}] * 14 + [up],
            "OKV": [{"vol": 1_000_000.0}] * 14 + [up],
            "LOWATR": [{"high": 10.2, "low": 9.8}] * 14 + [up],
            "OKATR": [{"high": 10.25, "low": 9.75}] * 14 + [up],
        }
    )
    assert sorted(rank(frame, 15)["symbol"]) == ["OKATR", "OKV"]


def test_split_factor_scales_volume_and_price():
    # A 2:1 split after the baseline: adjusted baseline volume is 2000, so 4000 is rvol 2
    # and 2000 is exactly 1 (not above).
    before = [{"v5": 1000.0, "factor": 0.5}] * 14
    out = rank(table({"AAA": [*before, {"v5": 4000.0}]}), 15)
    assert out["rvol"].tolist() == [2.0]
    assert rank(table({"AAA": [*before, {"v5": 2000.0}]}), 15).empty


def test_top_n_with_ties_is_deterministic():
    names = [f"S{k:02d}" for k in range(8)]
    spec = {n: [{}] * 14 + [{"v5": 2000.0}] for n in names}  # all tie at rvol 2
    spec["BIG"] = [{}] * 14 + [{"v5": 5000.0}]
    out = om.rank_open5(table(spec), sessions(15)[-1], sessions(15)[-1], top=5)
    assert out["symbol"].tolist() == ["BIG", "S00", "S01", "S02", "S03"]
    assert out["rank"].tolist() == [1, 2, 3, 4, 5]


def test_rank_restarts_each_day_and_respects_range():
    spec = {"AAA": [{}] * 14 + [{"v5": 3000.0}, {"v5": 3000.0}]}
    days = sessions(16)
    both = om.rank_open5(table(spec), days[14], days[15])
    assert both["day"].tolist() == [days[14], days[15]]
    assert both["rank"].tolist() == [1, 1]
    assert om.rank_open5(table(spec), days[0], days[3]).empty


def test_batches_and_estimates():
    ranks = pd.DataFrame(
        {"symbol": [f"S{k}" for k in range(120)], "day": [START] * 100 + [D(2024, 1, 3)] * 20}
    )
    est = om.estimate_days(ranks, per_minute=100)
    assert est["requests"] == (2 + 1) * om.DAY_PAGES
    assert est["minutes"] == est["requests"] / 100
    raw = pd.DataFrame({"ticker": [f"S{k}" for k in range(1001)], "session_date": [START] * 1001})
    assert om.minute_requests(raw, [START], D(2030, 1, 1)) == 3
    assert om.minute_requests(raw, [START], START) == 0  # today is not asked for


def test_plan_open5_skips_uploaded_months():
    items = om.plan("open5", "2024-01..2024-03", ["open5_2024-02.parquet"])
    assert [i["month"] for i in items] == ["2024-01", "2024-03"]
    assert len(om.plan("open5", "2024-01..2024-03", ["open5_2024-02.parquet"], redo=True)) == 3


def test_plan_days_needs_inputs_and_skips_done():
    have = ["open5_2024-01.parquet", "open5_2024-02.parquet", "open5_2024-04.parquet"]
    items = om.plan("days", "2024-01..2024-04", have)
    # Jan is the earliest uploaded month; Feb has Jan; Mar has no open5; Apr lacks Mar.
    assert [i["month"] for i in items] == ["2024-01", "2024-02"]
    done = [*have, "orbday_2024-01.parquet", "orbrank_2024-01.parquet", "orbday_2024-02.parquet"]
    assert [i["month"] for i in om.plan("days", "2024-01..2024-04", done)] == ["2024-02"]
    assert len(om.plan("days", "2024-01..2024-04", done, redo=True)) == 2


def test_previous_month_and_symbols(tmp_path):
    assert om.previous_month("2024-01") == "2023-12"
    assert om.previous_month("2024-03") == "2024-02"
    f = tmp_path / "x.txt"
    f.write_text("bbb\n# note\naaa # inline\n\nbbb\n")
    assert om.read_symbols(f) == ["AAA", "BBB"]
    assert om.read_symbols(tmp_path / "missing.txt") == []
    assert om.read_symbols(None) == []


def minute_bars(rows):
    return pd.DataFrame(
        rows, columns=["ticker", "ts", "open", "high", "low", "close", "volume", "trades", "vwap"]
    ).assign(ts=lambda f: pd.to_datetime(f["ts"], utc=True))


def test_open_minutes_wide_keeps_five_minutes():
    # 14:30 UTC is 09:30 ET in January.
    rows = [
        ("AAA", f"2024-01-02 14:{30 + k}:00", 1 + k, 2 + k, 0.5, 1.5, 100 + k, 1, 1.0)
        for k in range(7)
    ]
    wide = om.open_minutes_wide(minute_bars(rows))
    assert len(wide) == 1
    r = wide.iloc[0]
    assert r["day"] == D(2024, 1, 2)
    assert r["m1_o"] == 1 and r["m5_v"] == 104 and r["m5_o"] == 5
    assert "m6_o" not in wide.columns
    assert om.open_minutes_wide(minute_bars([])).empty


def test_day_rows_regular_session_only():
    rows = [
        ("AAA", ts, 1, 1, 1, 1, 10, 1, 1.0)
        for ts in (
            "2024-01-02 14:29:00",
            "2024-01-02 14:30:00",
            "2024-01-02 20:59:00",
            "2024-01-02 21:00:00",
        )
    ]
    out = om.day_rows(minute_bars(rows))
    assert len(out) == 2  # 09:29 pre-market and 16:00 after-hours dropped


class FakeClient:
    def __init__(self):
        self.calls = []

    def bars(self, symbols, timeframe, start, end, adjustment="all"):
        self.calls.append((list(symbols), start, end))
        ts = "2024-01-02 14:30:00"
        return minute_bars([(s, ts, 1, 1, 1, 1, 10, 1, 1.0) for s in symbols])


def test_build_days_one_request_per_batch():
    ranks = pd.DataFrame({"symbol": [f"S{k}" for k in range(60)], "day": [START] * 60})
    client = FakeClient()
    frame, requests_ = om.build_days(client, ranks)
    assert requests_ == 2 and len(client.calls) == 2
    assert len(frame) == 60
    assert list(frame.columns) == om.DAY_COLUMNS


def test_split_after_window_restates_atr_and_volume_on_prior_basis():
    # A 2:1 split after 13 sessions: those carry factor 0.5 (adjusted range 4, volume 2M from a
    # raw 1M), the session before the day carries 1.0 (range 2, true range 3 against the
    # adjusted prior close 7). On the prior session's basis the figures stay as adjusted.
    early = {"factor": 0.5, "high": 18.0, "low": 10.0, "close": 14.0, "vol": 1_000_000.0}
    prior = {"factor": 1.0, "high": 6.0, "low": 4.0, "close": 5.5}
    out = rank(table({"AAA": [*[early] * 13, prior, {"v5": 3000.0}]}), 15)
    assert out["prior_close"].tolist() == [5.5]  # raw close, not adjusted
    assert out["avgvol14"].tolist() == [2_000_000.0]
    assert abs(out["atr14"].iloc[0] - (13 * 4.0 + 3.0) / 14) < 1e-9


def test_short_history_days_counted():
    days = sessions(16)
    frame = table({"AAA": [{}] * 16})
    assert om.short_history_days(frame, days[0], days[15]) == 14
    assert om.short_history_days(frame, days[14], days[15]) == 0
    assert om.short_history_days(frame.iloc[0:0], days[0], days[15]) == 0


def test_bars30_names_and_plan_groups_months():
    assert om.bars30_name("2024-03") == "bars30_2024-03.parquet"
    have = ["bars30_2024-02.parquet", "open5_2024-01.parquet"]
    items = om.plan("bars30", "2024-01..2024-05", have, per_job=2)
    assert [i["months"] for i in items] == ["2024-01 2024-03", "2024-04 2024-05"]
    assert items[0]["month"] == "2024-01" and items[0]["name"] == "bars30_2024-01.parquet"
    redo = om.plan("bars30", "2024-01..2024-03", have, redo=True, per_job=12)
    assert [i["months"] for i in redo] == ["2024-01 2024-02 2024-03"]
    assert om.plan("bars30", "2024-02", have) == []
    # A job of twelve months stays well under the 330-minute timeout (planning figures).
    assert om.BARS30_MONTHS_PER_JOB * 250 / om.PER_MINUTE < 330 / 3


def bars30_input():
    # 14:00 UTC = 09:00 ET (pre-market), 14:30 = 09:30, 20:30 = 15:30, 21:00 = 16:00 (after).
    stamps = ["14:00", "14:30", "15:00", "20:30", "21:00"]
    rows = [("BBB", f"2024-01-02 {t}:00", 10.5, 11.0, 10.0, 10.75, 1_000, 7, 10.6) for t in stamps]
    rows += [("AAA", "2024-01-02 14:30:00", 1.5, 2.0, 1.0, 1.75, 3_000_000_000, 9, 1.6)]
    rows += [("AAA", "2024-01-02 14:30:00", 1.5, 2.0, 1.0, 1.75, 3_000_000_000, 9, 1.6)]  # repeat
    return minute_bars(rows)


def test_bars30_rows_regular_session_only_and_dtypes():
    out = om.bars30_rows(bars30_input())
    assert list(out.columns) == om.BARS30_COLUMNS
    assert out["symbol"].tolist() == ["AAA", "BBB", "BBB", "BBB"]  # sorted, repeat dropped
    assert out["start"].dt.strftime("%H:%M").tolist() == ["09:30", "09:30", "10:00", "15:30"]
    assert out["day"].nunique() == 1 and out["day"].iloc[0] == D(2024, 1, 2)
    assert str(out["symbol"].dtype) == "category"
    for col in ("o", "h", "l", "c", "vwap"):
        assert str(out[col].dtype) == "float32"
    assert str(out["v"].dtype) == "int64" and out["v"].iloc[0] == 3_000_000_000
    assert str(out["trade_count"].dtype) == "int32" and out["trade_count"].iloc[1] == 7
    assert out["vwap"].iloc[1] == 10.6 or abs(out["vwap"].iloc[1] - 10.6) < 1e-5
    assert om.bars30_rows(minute_bars([])).empty


def test_bars30_window_and_estimate():
    start, end = om.bars30_window(D(2024, 1, 1), D(2024, 1, 31), D(2030, 1, 1))
    assert start.isoformat() == "2024-01-01T05:00:00+00:00"
    assert end.isoformat() == "2024-02-01T05:00:00+00:00"
    _, capped = om.bars30_window(D(2024, 1, 1), D(2024, 1, 31), D(2024, 1, 10))
    assert capped.isoformat() == "2024-01-10T05:00:00+00:00"  # never reaches today
    est = om.estimate_bars30(10_000, 450)
    assert est["bars"] == 130_000
    assert est["requests"] == 13 + 3
    assert est["minutes"] == est["requests"] / om.PER_MINUTE
    assert om.estimate_bars30(0, 450)["requests"] == 0


class Fake30Client:
    def __init__(self):
        self.calls = []

    def bars(self, symbols, timeframe, start, end, adjustment="all"):
        self.calls.append((list(symbols), timeframe, adjustment))
        return minute_bars(
            [(s, "2024-01-02 14:30:00", 1, 1, 1, 1, 10, 1, 1.0) for s in symbols]
            + [(s, "2024-01-02 21:00:00", 1, 1, 1, 1, 10, 1, 1.0) for s in symbols]
        )


def test_build_bars30_batches_and_filters():
    client = Fake30Client()
    symbols = [f"S{k:03d}" for k in range(450)]
    frame, _ = om.build_bars30(client, symbols, "2024-01")
    assert len(client.calls) == 3  # 200 + 200 + 50
    assert all(c[1] == "30Min" and c[2] == "raw" for c in client.calls)
    assert len(frame) == 450  # after-hours bars dropped
    assert list(frame.columns) == om.BARS30_COLUMNS
    assert str(frame["symbol"].dtype) == "category"
