"""Study grades on live hits and in the push (synthetic data only)."""

import datetime as dt

import numpy as np
import pandas as pd
import pytest

from trading_os import clock, grade_live, history, notify, sizing
from trading_os.config import load_config
from trading_os.scans.history_scans import luk_flush
from trading_os.store import RunContext

CFG = load_config()
A, B, C = ("".join(["A", "A", "Q"]), "".join(["B", "B", "Q"]), "".join(["C", "C", "Q"]))
SESSION = dt.date(2026, 10, 16)


def market_row(**kw):
    row = {
        "light": "GREEN",
        "qqq_trend": "up",
        "breadth_state": "neutral",
        "scan_count": 10,
        "ratio_10d": 1.2,
        "spy_close": 500.0,
        "spy_sma200": 450.0,
        "qqq_close": 400.0,
        "qqq_sma50": 410.0,
    }
    return row | kw


def test_market_features_from_the_breadth_row():
    f = grade_live.market_features(market_row())
    assert f["mkt_light"] == "GREEN" and f["mkt_scan_count"] == 10
    assert f["mkt_spy_above_ma200"] == 1.0 and f["mkt_qqq_above_ma50"] == 0.0
    assert grade_live.market_features(None) == {}


def test_stock_features_come_from_the_asof_close_only():
    days = clock.sessions_back(CFG.schedule, SESSION, 80)
    close = np.linspace(10, 12, len(days))
    bars = pd.DataFrame(
        {
            "session_date": days,
            "ticker": A,
            "open": close,
            "high": close * 1.02,
            "low": close * 0.98,
            "close": close,
            "volume": 1e6,
        }
    )
    asof = days[-2]
    feats = grade_live.stock_features(bars, asof, list(days))
    expected = (close[-2] / close[-7] - 1) * 100
    assert feats.loc[A, "d_ret_5"] == pytest.approx(expected)


def hit(ticker, close=20.0, **kw):
    return {
        "ticker": ticker,
        "tv_ticker": f"NASDAQ:{ticker}",
        "close": close,
        "low": close * 0.95,
        "adr20_usd": close * 0.05,
        "adr20_pct": 5.0,
        "avg_dollar_volume_20d": 60e6,
        "gap_pct": 12.0,
        "rvol50": 4.0,
        "volume": 2e6,
        "dollar_volume": 40e6,
        "earnings_flag": False,
        "tier": "alert",
        "rank": 1,
    } | kw


def test_a_scan_with_a_scorecard_is_graded_and_others_are_c():
    hits = pd.DataFrame([hit(A)])
    market = grade_live.market_features(market_row(scan_count=10, light="GREEN"))
    graded = grade_live.grade_hits(hits, "ep_close", CFG, market, pd.DataFrame())
    row = graded.iloc[0]
    assert row["grade_strategy"] == "ep" and row["grade"] in ("A", "B", "C")
    assert row["grade_stop"] == pytest.approx(19.0)  # 1 ADR under 20.0
    assert row["grade_entry_rule"] == "close" and row["grade_hold_sessions"] == 21
    other = grade_live.grade_hits(hits, "breakout_trigger", CFG, market, pd.DataFrame())
    assert other.iloc[0]["grade"] == "C" and "no edge" in other.iloc[0]["grade_why"]


def test_the_study_plan_sizes_from_the_grade():
    hits = pd.DataFrame([hit(A)]).assign(
        grade="A", grade_strategy="ep", grade_stop=19.0, grade_risk_mult=1.5
    )
    account = sizing.Account("USD", 100_000, 0.5, 25)
    out = grade_live.resize(hits, account, 1.0)
    # 0.5 % x 1.5 = 750 risk on a 1.00 stop: 750 shares, $15k (under the 25 % cap)
    assert out.iloc[0]["plan_shares"] == 750 and out.iloc[0]["plan_stop"] == 19.0
    assert out.iloc[0]["plan_stop_basis"] == "1 ADR (study plan)"


def test_add_grades_reads_bars_and_the_market_row(monkeypatch):
    days = clock.sessions_back(CFG.schedule, SESSION, 80)
    close = np.full(len(days), 20.0)
    bars = pd.DataFrame(
        {
            "session_date": days,
            "ticker": A,
            "open": close,
            "high": close * 1.03,
            "low": close * 0.97,
            "close": close,
            "volume": 1e6,
        }
    )
    monkeypatch.setattr(history, "load_bars", lambda data_dir, sessions: bars)
    results = {"ep_close": pd.DataFrame([hit(A)]), "ep_pm": pd.DataFrame([hit(B)])}
    out = grade_live.add_grades(results, ".", CFG, SESSION, "close", market_row())
    assert out["ep_close"].iloc[0]["grade_strategy"] == "ep"
    assert not pd.isna(out["ep_close"].iloc[0]["grade_score"])
    assert out["ep_pm"].iloc[0]["grade"] == "C"


def test_push_shows_a_full_block_b_on_one_line_and_counts_c():
    stats = {
        "grade_stat_trades": 1099,
        "grade_stat_win_pct": 37.1,
        "grade_stat_mean_r": 0.459,
        "grade_stat_median_r": -1.08,
        "grade_stat_years_pos": 6,
        "grade_stat_years": 8,
        "grade_stat_days_median": 11,
    }
    common = {
        "grade_strategy": "ep",
        "grade_entry_rule": "close",
        "grade_hold_sessions": 21,
        "grade_why": "",
    }
    rows = [
        hit(A, rank=2) | common | stats | {"grade": "A", "grade_score": 0.52},
        hit(B, rank=1) | common | {"grade": "B", "grade_score": 0.18},
        hit(C, rank=3) | {"grade": "C", "grade_score": -0.2},
    ]
    results = {"ep_close": pd.DataFrame(rows)}
    selected = notify.select_for_push(results, CFG)
    assert selected["ep_close"]["ticker"].tolist() == [A, B]  # A first; C stays out
    ctx = RunContext(
        session=SESSION, slot="close", run_ts=pd.Timestamp.now(tz="UTC"), run_kind="scheduled"
    )
    body = notify.build_message(ctx, results, selected, CFG).body
    assert "Study A · +0.52R" in body and "1,099 trades" in body and "6/8 yrs +" in body
    assert "buy 15:45-15:58 NY" in body and "B +0.18R" in body
    assert "Study C, saved: EP close 1" in body


def test_luk_flush_takes_the_flagged_rows():
    df = pd.DataFrame([hit(A, luk_flush=True), hit(B, luk_flush=False), hit(C, luk_flush=None)])
    out = luk_flush(df, CFG.scans["luk_flush"])
    assert out["ticker"].tolist() == [A] and out["rank"].tolist() == [1]
    assert luk_flush(df.drop(columns="luk_flush"), CFG.scans["luk_flush"]).empty


def test_earnings_facts_count_sessions_since_the_last_report():
    import datetime as dt

    rec = {"earnings_flag": True, "earnings_date_last": pd.Timestamp("2026-10-12", tz="UTC")}
    out = grade_live.earnings_facts(rec, CFG.schedule, dt.date(2026, 10, 16))
    assert out["is_earnings_reaction_day"] is True and out["sessions_since_earnings"] == 4
    assert "sessions_since_earnings" not in grade_live.earnings_facts({}, CFG.schedule, SESSION)


def test_after_hours_grades_from_todays_close_and_the_post_market_price():
    assert grade_live.asof_session(CFG, SESSION, "ah") == SESSION
    assert grade_live.asof_session(CFG, SESSION, "am") == clock.previous_session(
        CFG.schedule, SESSION
    )
    rec = {"close": 20.0, "ah_price": 22.0, "ah_change_pct": 10.0}
    assert grade_live.entry_price(rec, "ep_ah") == 22.0
    assert grade_live.entry_price(rec | {"ah_price": None}, "ep_ah") == pytest.approx(22.0)
    assert grade_live.entry_price(rec, "ep_am") == 20.0


def test_ep9m_names_found_at_noon_take_the_noon_plan():
    hits = pd.DataFrame([hit(A)])
    morning = grade_live.grade_hits(hits, "ep9m_pace", CFG, {}, pd.DataFrame(), slot="am")
    noon = grade_live.grade_hits(hits, "ep9m_pace", CFG, {}, pd.DataFrame(), slot="mid")
    assert morning["grade_entry_rule"].iloc[0] == "t_1015"
    assert noon["grade_entry_rule"].iloc[0] == "t_1200"
    assert noon["grade_basis"].iloc[0] == "quality"


def test_quality_grades_show_their_own_entrys_history():
    stats = {
        "ep": {
            "grades": {"B": {"trades": 1335, "mean_r": 0.28}},
            "quality": {"t_1030": {"B": {"trades": 1256, "mean_r": 0.12}}},
        }
    }
    hits = pd.DataFrame(
        {
            "grade_strategy": ["ep", "ep", None],
            "grade": ["B", "B", "C"],
            "grade_entry_rule": ["t_1030", "close", None],
            "grade_basis": ["quality", "scorecard", None],
        }
    )
    out = grade_live.with_stats(hits, stats)
    assert out["grade_stat_trades"].iloc[:2].tolist() == [1256, 1335]
    assert pd.isna(out["grade_stat_trades"].iloc[2])


def test_push_shows_quality_points_not_r():
    row = hit(A) | {
        "grade": "A+",
        "grade_score": 5.0,
        "grade_why": "5 of 6 quality points",
        "grade_entry_rule": "pm_0915",
        "grade_hold_sessions": 21,
    }
    lines = notify.grade_lines(row)
    assert lines[0].endswith("Study A+ · 5 of 6 quality points")
    assert "pre-market ~09:15 NY" in " ".join(lines)


def test_ep9m_a_plus_under_a_20m_pace_at_1015_is_b():
    hits = pd.DataFrame([hit(A, proj_volume=12e6), hit(B, proj_volume=25e6), hit(C)])
    points = {"sessions_since_earnings": 2, "d_neglect_months": 1.5, "revenue_growth_accel": 3.0,
              "eps_yoy_pct": 20.0, "d_from_52w_high": -5.0}  # fmt: skip
    extra = pd.DataFrame([points] * 3, index=[A, B, C])
    market = {"mkt_scan_count": 10}
    am = grade_live.grade_hits(hits, "ep9m_pace", CFG, market, pd.DataFrame(), extra, slot="am")
    assert list(am["grade"]) == ["B", "A+", "A+"]  # no pace known: left as it was
    assert am["grade_risk_mult"].iloc[0] == CFG.grading["risk_mult"]["B"]
    assert "under 20M" in am["grade_why"].iloc[0]
    noon = grade_live.grade_hits(hits, "ep9m_pace", CFG, market, pd.DataFrame(), extra, slot="mid")
    assert list(noon["grade"]) == ["A+", "A+", "A+"]  # the 12:00 plan was not tested


def test_ep9m_under_a_20m_pace_without_an_earlier_signal_is_c():
    tickers = [A, B, C, "DDQ"]
    hits = pd.DataFrame([hit(t, proj_volume=12e6) for t in tickers])
    points = {"sessions_since_earnings": 2, "d_neglect_months": 1.5, "revenue_growth_accel": 3.0,
              "eps_yoy_pct": 20.0, "d_from_52w_high": -5.0}  # fmt: skip
    extra = pd.DataFrame([points] * 4, index=tickers)
    stocks = pd.DataFrame(
        {"d_under_w10": [1.0, 1.0, np.nan, 0.0], "d_earlier_ep": [1.0, 0.0, 0.0, np.nan]},
        index=tickers,
    )
    market = {"mkt_scan_count": 10}
    am = grade_live.grade_hits(hits, "ep9m_pace", CFG, market, stocks, extra, slot="am")
    # earlier signal: B; none: C, also without a 10-week MA; not known: B as before
    assert list(am["grade"]) == ["B", "C", "C", "B"]
    mult = CFG.grading["risk_mult"]
    assert list(am["grade_risk_mult"]) == [mult["B"], mult["C"], mult["C"], mult["B"]]
    assert "no EP/EP9M in the 90 days before: C" in am["grade_why"].iloc[1]
    assert "days before" not in am["grade_why"].iloc[0]
    noon = grade_live.grade_hits(hits, "ep9m_pace", CFG, market, stocks, extra, slot="mid")
    assert list(noon["grade"]) == ["A+"] * 4  # the 12:00 plan: unchanged


def weekly_bars(ticker, weekly_closes, last_friday):
    """One bar a session; each week's sessions close at that week's value."""
    rows = []
    fridays = pd.date_range(end=pd.Timestamp(last_friday), periods=len(weekly_closes), freq="W-FRI")
    for fri, close in zip(fridays, weekly_closes, strict=True):
        for back in range(4, -1, -1):
            rows.append({"ticker": ticker, "session_date": (fri - pd.Timedelta(days=back)).date(),
                         "close": float(close)})  # fmt: skip
    return pd.DataFrame(rows)


def test_under_weekly_ma_uses_weeks_that_ended_before_the_entry_week():
    friday = dt.date(2026, 11, 6)
    falling = weekly_bars(A, np.linspace(30, 10, 45), friday)
    rising = weekly_bars(B, np.linspace(10, 30, 45), friday)
    short = weekly_bars(C, np.linspace(30, 10, 30), friday)
    out = grade_live.under_weekly_ma(pd.concat([falling, rising, short]), dt.date(2026, 11, 9))
    assert out[A] == 1.0 and out[B] == 0.0
    assert C not in out  # fewer than 40 completed weeks: missing
    # entry on Friday 6 Nov: that week hasn't ended, so a spike in it doesn't count
    spike = pd.concat([weekly_bars(A, np.linspace(30, 10, 45), friday)])
    spike.loc[spike["session_date"] >= dt.date(2026, 11, 2), "close"] = 100.0
    assert grade_live.under_weekly_ma(spike, friday)[A] == 1.0
    assert grade_live.under_weekly_ma(spike, dt.date(2026, 11, 9))[A] == 0.0


def test_luk_flush_a_under_its_40_week_ma_is_a_plus_at_twice_the_a_size():
    hits = pd.DataFrame([hit(A), hit(B), hit(C)])
    stocks = pd.DataFrame(
        {"d_tight5_adr": [2.0, 2.0, 2.0], "d_under_w40": [1.0, 0.0, np.nan]}, index=[A, B, C]
    )
    out = grade_live.grade_hits(hits, "luk_flush", CFG, {"mkt_scan_count": 10}, stocks)
    assert list(out["grade"]) == ["A+", "A", "A"]  # A under its 40-week MA -> A+ at 2x A
    base = CFG.grading["risk_mult"]["A"]
    assert list(out["grade_risk_mult"]) == [2 * base, base, base]
    assert "40-week MA" in out["grade_why"].iloc[0] and "40-week" not in out["grade_why"].iloc[1]


def test_ep_a_plus_at_1030_is_graded_by_its_10_week_ma_and_an_earlier_signal():
    tickers = [A, B, C, "DDQ", "EEQ"]
    hits = pd.DataFrame([hit(t, earnings_flag=True) for t in tickers])
    points = {"d_neglect_months": 1.5, "revenue_growth_accel": 3.0, "eps_yoy_pct": 20.0,
              "d_from_52w_high": -5.0}  # fmt: skip
    stocks = pd.DataFrame([points] * 5, index=tickers).assign(
        d_under_w10=[1.0, 1.0, 0.0, 0.0, np.nan], d_earlier_ep=[1.0, 0.0, 1.0, 0.0, 1.0]
    )
    am = grade_live.grade_hits(hits, "ep_am", CFG, {"mkt_scan_count": 10}, stocks, slot="am")
    assert list(am["grade"]) == ["A+++", "A++", "A+", "C", "A+"]  # no 10-week MA: as it was
    size = CFG.grading["risk_mult"]["A+"]
    assert list(am["grade_risk_mult"]) == [size, size, size, CFG.grading["risk_mult"]["C"], size]
    why = list(am["grade_why"])
    assert "under its 10-week MA, an EP/EP9M in the 90 days before: A+++" in why[0]
    assert "study 57 trades, 42% won, +1.69R a trade" in why[0]
    assert "over its 10-week MA, no EP/EP9M in the 90 days before: C (no push)" in why[3]
    assert "10-week" not in why[4]
    ah = grade_live.grade_hits(hits, "ep_ah", CFG, {"mkt_scan_count": 10}, stocks, slot="ah")
    assert not ah["grade_why"].str.contains("10-week").any()  # the 16:45 plan: unchanged


def test_ep9m_a_plus_at_1015_is_graded_by_its_10_week_ma_and_an_earlier_signal():
    tickers = [A, B, C, "DDQ"]
    hits = pd.DataFrame([hit(t, proj_volume=30e6) for t in tickers])
    points = {"sessions_since_earnings": 2, "d_neglect_months": 1.5, "revenue_growth_accel": 3.0,
              "eps_yoy_pct": 20.0, "d_from_52w_high": -5.0}  # fmt: skip
    extra = pd.DataFrame([points] * 4, index=tickers)
    stocks = pd.DataFrame(
        {"d_under_w10": [1.0, 1.0, 0.0, 0.0], "d_earlier_ep": [1.0, 0.0, 1.0, 0.0]}, index=tickers
    )
    market = {"mkt_scan_count": 10}
    am = grade_live.grade_hits(hits, "ep9m_pace", CFG, market, stocks, extra, slot="am")
    assert list(am["grade"]) == ["A++", "C", "A+", "C"]
    noon = grade_live.grade_hits(hits, "ep9m_pace", CFG, market, stocks, extra, slot="mid")
    assert list(noon["grade"]) == ["A+"] * 4  # the 12:00 plan was not tested


def ep_bars(ticker, days, spikes):
    """Flat bars at 20 with 1M volume; `spikes`: session -> (open, close, volume)."""
    rows = []
    for d in days:
        o, c, v = spikes.get(d, (20.0, 20.0, 1e6))
        rows.append({"ticker": ticker, "session_date": d, "open": o, "high": max(o, c),
                     "low": min(o, c), "close": c, "volume": v})  # fmt: skip
    return rows


def test_earlier_signal_finds_an_ep_day_or_ep9m_in_the_90_days_before():
    days = list(clock.sessions_back(CFG.schedule, dt.date(2026, 11, 9), 200))
    session = days[-1]
    near, far, ep9 = days[-30], days[-120], days[-10]
    rows = (
        ep_bars(A, days, {near: (23.0, 24.0, 5e6)})  # EP-Day: gap 15 %, RVOL 5
        + ep_bars(B, days, {far: (23.0, 24.0, 5e6)})  # over 90 days back
        + ep_bars(C, days, {ep9: (20.0, 21.0, 10e6)})  # EP9M: 10M shares, +5 %
        + ep_bars("DDQ", days, {session: (23.0, 24.0, 5e6)})  # the day itself doesn't count
    )
    out = grade_live.earlier_signal(pd.DataFrame(rows), session, CFG, days=90)
    assert out.to_dict() == {A: 1.0, B: 0.0, C: 1.0, "DDQ": 0.0}


def test_weekly_ma_weeks_per_scan():
    assert grade_live.weekly_ma_weeks("ep_am", CFG.grading) == {10}
    assert grade_live.weekly_ma_weeks("luk_flush", CFG.grading) == {40}
    assert grade_live.weekly_ma_weeks("ep9m_pace", CFG.grading) == {10}
