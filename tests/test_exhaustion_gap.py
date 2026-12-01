"""Exhaustion-gap short (forward test H4): the rule on synthetic bars, one condition failing at a
time, no look-ahead, the plan's walk, and that the scan is log only and stays out of heat and
grading. Tickers and prices are made up."""

import datetime as dt

import numpy as np
import pandas as pd
import pytest

from trading_os import clock, exhaustion_gap, grader, heat, history, notify
from trading_os.config import load_config
from trading_os.scans import REGISTRY

NAME = "TSTA"
CONF = load_config().scans["exhaustion_gap"].params
PEAK = 95  # row of the run-up's peak close in the base series
BASE_D = 110  # the gap day when the peak is 15 sessions old


def sessions_of(n):
    return list(pd.bdate_range("2026-01-05", periods=n).date)


def series(shape, d, scale=10.0, volume=2_000_000.0, **day):
    """Daily arrays (sessions x 1) from a close `shape` (relative to the flat base) for rows
    before the gap day `d`; the gap day's open / close / volume come from `day` overrides."""
    close = np.array(shape, dtype=float) * scale
    n = d + 1
    close = np.concatenate([close, np.full(max(0, n - len(close)), close[-1])])[:n].copy()
    prev = close[d - 1]
    open_ = close.copy()
    high, low = close * 1.01, close * 0.99
    vol = np.full(n, volume)
    open_[d] = day.get("open", prev * 1.08)
    close[d] = day.get("close", open_[d] * 0.97)
    high[d] = day.get("high", max(open_[d], close[d]) * 1.02)
    low[d] = day.get("low", close[d] * 0.98)
    vol[d] = day.get("day_volume", volume * 2.5)
    if "prev_high" in day:
        high[d - 1] = day["prev_high"]
    g = {"open": open_, "high": high, "low": low, "close": close, "volume": vol}
    return {k: v[:, None] for k, v in g.items()}


def ramp_shape(flat=86, ramp=(1.2, 1.4, 1.6, 1.8, 2.0, 2.2, 2.4, 2.6, 2.8, 3.0), after=14):
    return [1.0] * flat + list(ramp) + [2.8] * after


def hits(g, conf=CONF, ticker=NAME):
    return exhaustion_gap.find(g, pd.Index([ticker]), sessions_of(len(g["close"])), conf)


def last_day(g):
    return len(g["close"]) - 1


def test_a_clear_hit_stores_the_plan():
    g = series(ramp_shape(), BASE_D)
    found = hits(g)
    assert len(found) == 1
    row = found.iloc[0]
    assert row["session_date"] == sessions_of(BASE_D + 1)[BASE_D]
    assert row["ticker"] == NAME and row["strategy"] == "exhaustion_gap"
    assert row["eg_stop"] == pytest.approx(g["high"][BASE_D, 0])
    assert row["eg_sma20"] == pytest.approx(g["close"][BASE_D - 19 : BASE_D + 1, 0].mean())
    assert row["eg_gap_pct"] == pytest.approx(8.0)
    assert row["eg_vol_mult"] == pytest.approx(2.5)
    assert row["eg_runup_pct"] == pytest.approx(200.0) and row["eg_runup_days"] == 10


def test_the_short_runup_rule_alone_is_enough():
    # up 70 % in 3 sessions (under 100 %), and the peak is 50 %+ over its SMA20
    shape = [1.0] * 90 + [1.23, 1.47, 1.7] + [1.6] * 17
    g = series(shape, BASE_D, scale=17.6)
    found = hits(g)
    assert len(found) == 1 and found.iloc[0]["eg_runup_pct"] == pytest.approx(70.0, abs=0.5)
    assert found.iloc[0]["eg_runup_days"] == 3
    # and it is not a hit when it only rose 40 %
    weak = series([1.0] * 90 + [1.1, 1.2, 1.4] + [1.3] * 17, BASE_D, scale=17.6)
    assert hits(weak).empty


FAILS = {
    "no gap over the prior high": dict(prev_high=31.0),
    "gap under 5 %": dict(open=28.0 * 1.049, close=28.0 * 1.049 * 0.97),
    "closes over its open": dict(close=28.0 * 1.08 + 0.1),
    "volume under 2x": dict(day_volume=2_000_000 * 1.99),
}


@pytest.mark.parametrize("why", FAILS)
def test_each_day_condition_failing_alone_means_no_hit(why):
    assert len(hits(series(ramp_shape(), BASE_D))) == 1  # the same series passes untouched
    assert hits(series(ramp_shape(), BASE_D, **FAILS[why])).empty


def test_gap_of_exactly_five_percent_and_volume_of_exactly_two_times_pass():
    g = series(ramp_shape(), BASE_D, open=28.0 * 1.05, close=29.0, day_volume=4_000_000)
    assert len(hits(g)) == 1


def test_price_under_ten_dollars_fails_alone():
    # prices x 0.3 (close 8.8), volumes x 1 / 0.3: the dollar volume and the ratios stay
    g = series(ramp_shape(), BASE_D, scale=3.0, volume=2_000_000 / 0.3)
    assert g["close"][BASE_D, 0] < 10 and hits(g).empty
    ok = series(ramp_shape(), BASE_D, scale=3.5, volume=2_000_000 / 0.35)
    assert ok["close"][BASE_D, 0] >= 10 and len(hits(ok)) == 1


def test_dollar_volume_under_the_floor_fails_alone():
    assert len(hits(series(ramp_shape(), BASE_D, volume=1_800_000))) == 1  # about $54M
    assert hits(series(ramp_shape(), BASE_D, volume=1_500_000)).empty  # about $45M


def test_no_runup_means_no_hit():
    assert hits(series([1.0] * 100, BASE_D)).empty


def test_a_runup_too_slow_for_the_sma_condition_fails_alone():
    # +200 % over 25 sessions: the long rule holds, but the peak is only ~34 % over its SMA20
    slow = [1.0] * 71 + [1.0 + 2.0 * k / 24 for k in range(1, 25)] + [2.8] * 15
    g = series(slow, BASE_D)
    assert g["close"][:, 0].max() == pytest.approx(30.0)
    assert hits(g).empty
    close = g["close"][:, 0]
    sma = pd.Series(close).rolling(20).mean()
    assert 1.2 < close[95] / sma[95] < 1.5


def test_a_peak_older_than_twenty_sessions_is_no_hit():
    # the peak close is the window's oldest session when D = peak + 20: still a hit; one later: no
    assert len(hits(series(ramp_shape(after=19), PEAK + 20))) == 1
    assert hits(series(ramp_shape(after=20), PEAK + 21)).empty


def test_adding_later_bars_never_changes_a_signal_day():
    g = series(ramp_shape(), BASE_D)
    before = hits(g)
    rng = np.random.default_rng(1)
    later = {k: np.concatenate([v, v[-1:] * rng.uniform(0.2, 3.0, (15, 1))]) for k, v in g.items()}
    later["high"] = np.maximum(later["high"], later["close"])
    after = hits(later)
    assert len(before) == 1
    kept = after[after["session_date"] <= sessions_of(BASE_D + 1)[BASE_D]]
    pd.testing.assert_frame_equal(before.reset_index(drop=True), kept.reset_index(drop=True))
    # and a crash right after D does not remove it either
    crash = {k: np.concatenate([v, v[-1:] * 0.1]) for k, v in g.items()}
    assert len(hits(crash)) == 1


def test_a_non_stock_ticker_shape_is_left_out():
    g = series(ramp_shape(), BASE_D)
    assert hits(g, ticker="TSTA.U").empty and hits(g, ticker="TSTAW").empty


# --- the plan's walk ---------------------------------------------------------------------


def plan_arrays(extra, sma_up=False):
    """The base hit's bars plus `extra` sessions after it: dicts with open/high/low/close."""
    g = series(ramp_shape(), BASE_D)
    arr = {k: v[:, 0].copy() for k, v in g.items()}
    for row in extra:
        for k in ("open", "high", "low", "close", "volume"):
            arr[k] = np.append(arr[k], row.get(k, 2_000_000.0 if k == "volume" else np.nan))
    return arr


def quiet(**kw):
    """A session far from both the stop (about 32) and the SMA (about 28)."""
    base = {"open": 30.0, "high": 30.5, "low": 29.5, "close": 30.0}
    return base | kw


def walk(arr, costs=None):
    return exhaustion_gap.walk(
        arr["open"], arr["high"], arr["low"], arr["close"], arr["volume"], BASE_D, CONF, costs
    )


def test_the_walk_covers_at_the_sma_touch_at_the_lower_of_open_and_level():
    arr = plan_arrays([quiet(), quiet(), quiet(open=29.0, low=26.0, high=29.5, close=27.0)])
    sma = arr["close"][BASE_D - 17 : BASE_D + 3].mean()  # the SMA known at the prior close
    prior = pd.Series(arr["close"]).rolling(20).mean().iloc[BASE_D + 2]
    assert prior == pytest.approx(sma)
    res = walk(arr)
    assert res["exit_reason"] == "sma20" and res["days"] == 3
    assert res["entry"] == pytest.approx(30.0) and res["exit"] == pytest.approx(min(29.0, prior))
    assert res["status"] == "closed" and res["pnl_pct"] > 0


def test_a_touch_on_the_entry_session_uses_the_sma_known_at_the_signal_close():
    d_sma = exhaustion_gap.hm.rolling_mean(plan_arrays([])["close"][:, None], 20)[BASE_D, 0]
    arr = plan_arrays([quiet(open=29.5, low=d_sma - 0.5, high=30.0, close=d_sma)])
    res = walk(arr)
    assert res["exit_reason"] == "sma20" and res["days"] == 1
    assert res["exit"] == pytest.approx(min(29.5, d_sma))


def test_the_stop_is_the_signal_days_high_and_wins_a_same_day_tie():
    stop = series(ramp_shape(), BASE_D)["high"][BASE_D, 0]
    arr = plan_arrays([quiet(), quiet(high=stop + 0.2, low=20.0, open=30.0, close=25.0)])
    res = walk(arr)
    assert res["exit_reason"] == "stop" and res["days"] == 2
    assert res["exit"] == pytest.approx(stop) and res["pnl_pct"] < 0 and res["r_gross"] < 0
    gapped = plan_arrays([quiet(), quiet(open=stop + 1.0, high=stop + 1.5, low=stop + 0.5)])
    # a gap over the stop fills at the open
    assert walk(gapped)["exit"] == pytest.approx(stop + 1.0)


def test_the_walk_covers_at_the_close_of_session_ten_when_nothing_else_happens():
    arr = plan_arrays([quiet() for _ in range(12)])
    res = walk(arr)
    assert res["exit_reason"] == "time" and res["days"] == 10 and res["exit"] == 30.0


def test_the_walk_waits_for_bars_and_needs_the_entry_open():
    assert walk(plan_arrays([])) is None
    res = walk(plan_arrays([quiet(), quiet()]))
    assert res["status"] == "open" and "exit" not in res
    assert res["entry"] == 30.0


def test_net_is_gross_minus_costs_and_the_borrow_fee_grows_with_the_days():
    short = walk(plan_arrays([quiet(open=29.0, low=20.0, high=29.5, close=21.0)]))
    long_ = walk(plan_arrays([quiet() for _ in range(12)]))
    for res in (short, long_):
        assert res["net_pct"] == pytest.approx(res["pnl_pct"] - res["cost_pct"])
        assert res["r_net"] < res["r_gross"]
    base = 2 * 0.08  # commissions both ways, then slippage: 0.05 % a side at this dollar volume
    assert short["cost_pct"] == pytest.approx(base + 0.05 * 2 + 0.05 + 1.0 * 1 / 252)
    assert long_["cost_pct"] - short["cost_pct"] == pytest.approx(1.0 * 9 / 252)
    stopped = walk(plan_arrays([quiet(high=40.0, low=29.0, open=31.0, close=35.0)]))
    assert stopped["cost_pct"] > base + 0.05 * 2 + 0.05  # the stop's extra slip


def test_plan_summary_counts_how_plans_ended():
    rows = pd.DataFrame(
        {
            "eg_plan_status": ["closed", "closed", "closed", "open"],
            "eg_plan_exit_reason": ["stop", "sma20", "time", "open"],
            "eg_plan_r_net": [-1.1, 2.0, 0.5, np.nan],
            "eg_plan_net_pct": [-3.0, 6.0, 1.0, np.nan],
        }
    )
    out = exhaustion_gap.plan_summary(rows)
    counts = (out["signals"], out["closed"], out["stop"], out["sma20"], out["time"])
    assert counts == (4, 3, 1, 1, 1)
    assert out["mean_net_r"] == pytest.approx(1.4 / 3) and out["win_pct"] == pytest.approx(200 / 3)
    assert exhaustion_gap.plan_summary(pd.DataFrame({"x": [1]})) == {"signals": 1, "closed": 0}


# --- the live scan -------------------------------------------------------------------------


def flagged(**kw):
    row = {
        "ticker": NAME,
        "tier": "alert",
        "close": 29.0,
        "dollar_volume": 1e8,
        "gap_pct": 7.0,
        "exhaustion_gap": True,
        "eg_stop": 31.0,
        "eg_sma20": 20.0,
        "eg_gap_pct": 8.0,
        "eg_vol_mult": 2.5,
        "eg_runup_pct": 200.0,
        "eg_runup_days": 10,
    }
    return pd.DataFrame([row | kw])


def test_the_scan_takes_the_flagged_rows_with_the_plans_numbers():
    cfg = load_config()
    out = REGISTRY["exhaustion_gap"](flagged(), cfg.scans["exhaustion_gap"])
    assert out["ticker"].tolist() == [NAME] and out.iloc[0]["rank"] == 1
    assert out.iloc[0]["gap_pct"] == 8.0 and out.iloc[0]["eg_stop"] == 31.0
    empty = REGISTRY["exhaustion_gap"](flagged(exhaustion_gap=False), cfg.scans["exhaustion_gap"])
    assert empty.empty
    plain = flagged().drop(columns=["exhaustion_gap"])
    assert REGISTRY["exhaustion_gap"](plain, cfg.scans["exhaustion_gap"]).empty
    no_plan = flagged().drop(columns=[c for c in flagged() if c.startswith("eg_")])
    assert REGISTRY["exhaustion_gap"](no_plan, cfg.scans["exhaustion_gap"]).empty


def test_it_is_a_log_only_eod_scan_that_never_pushes_and_is_graded_c():
    cfg = load_config()
    scan = cfg.scans["exhaustion_gap"]
    assert (scan.enabled, scan.phase, scan.slot, scan.action) == (True, 1, "eod", "log")
    assert "push_tier" not in scan.params and "push_slot" not in scan.params
    results = {"exhaustion_gap": REGISTRY["exhaustion_gap"](flagged(), scan)}
    assert len(results["exhaustion_gap"]) == 1
    assert scan.runs_in("eod") and not scan.runs_in("ah")  # run_scans picks it at the close
    for slot in (None, "eod", "ah", "pm", "am"):
        assert not notify.pushes_now(scan, slot)
    assert "exhaustion_gap" not in notify.select_for_push(results, cfg, "eod")
    assert "exhaustion_gap" not in notify.select_for_push(results, cfg, "ah")
    # no scorecard or quality count picks it up: the grader's answer is C, ungraded
    assert grader.quality_for("exhaustion_gap", cfg.grading) is None
    assert grader.strategy_for("exhaustion_gap", cfg.grading) is None
    assert grader.grade("exhaustion_gap", {}, cfg.grading).grade == "C"
    assert notify.SCAN_LABELS["exhaustion_gap"] == "Exhaustion gap (test)"
    assert notify.SECTION_ICONS["exhaustion_gap"]


def test_it_does_not_count_in_market_heat():
    assert "exhaustion_gap" not in heat.SCAN_KEYS
    stats = {
        "bands": [[None, "warm"]],
        "setups": [{"key": "mb_down", "label": "MB down", "kind": "short", "plan": "x"}],
        "rows": [],
        "min_trades": 30,
    }
    assert heat.tag(stats, 25, "exhaustion_gap") is None


def test_attach_flags_todays_signal_from_stored_bars(tmp_path):
    cfg = load_config()
    session = dt.date(2026, 6, 12)
    sessions = clock.sessions_back(cfg.schedule, session, exhaustion_gap.EG_SESSIONS)
    d = len(sessions) - 1
    g = series([1.0] * (d - 24) + list(np.linspace(1.2, 3.0, 10)) + [2.8] * 14, d)
    frame = pd.DataFrame(
        {
            "session_date": sessions,
            "ticker": NAME,
            **{k: v[:, 0] for k, v in g.items()},
        }
    )
    extra = {"vwap": 1.0, "trades": 1, "source": "massive", "adjusted": True,
             "fetched_ts": pd.Timestamp("2026-06-13", tz="UTC")}  # fmt: skip
    for day, part in frame.iloc[:-1].groupby("session_date"):
        history.write_bars(tmp_path, "massive", day, part.assign(**extra))
    today = frame.iloc[-1]
    uni = pd.DataFrame(
        [
            {"ticker": NAME, "tier": "alert", "dollar_volume": 1e8} | {k: today[k] for k in g},
            {"ticker": "TSTB", "tier": "alert", "dollar_volume": 5e6, "open": 5.0, "high": 5.2,
             "low": 4.9, "close": 5.0, "volume": 1e6},
        ]
    )  # fmt: skip
    out = exhaustion_gap.attach(uni, tmp_path, cfg, session)
    assert out["exhaustion_gap"].tolist() == [True, False]
    row = out.iloc[0]
    assert row["eg_stop"] == pytest.approx(today["high"])
    assert row["eg_vol_mult"] == pytest.approx(2.5)
    assert np.isnan(out.iloc[1]["eg_stop"])
    # the scan on that frame saves the plan's fields under the audit columns
    hits = REGISTRY["exhaustion_gap"](out, cfg.scans["exhaustion_gap"])
    assert hits["ticker"].tolist() == [NAME]


def test_the_strategy_history_replay_finds_the_hit_and_plays_the_plan():
    from trading_os import strategy_history as sh

    g = series(ramp_shape(), BASE_D)
    extra = [quiet(), quiet(open=29.0, low=22.0, high=29.5, close=23.0)] + [quiet()] * 6
    arr = plan_arrays(extra)
    days = sessions_of(len(arr["close"]))
    bars = pd.DataFrame({"session_date": days, "ticker": NAME, **arr})
    found = sh.find(bars, days, load_config(), caps={})
    mine = found[found["strategy"] == "exhaustion_gap"]
    assert len(mine) == 1
    row = mine.iloc[0]
    assert row["side"] == "short" and row["session_date"] == days[BASE_D]
    assert row["entry"] == pytest.approx(30.0)  # the next session's open
    assert row["stop"] == pytest.approx(g["high"][BASE_D, 0])  # the signal day's high
    assert row["eg_plan_exit_reason"] == "sma20" and row["eg_plan_days"] == 2
    assert row["eg_plan_status"] == "closed" and row["eg_plan_r_net"] > 0
    assert exhaustion_gap.plan_summary(mine)["closed"] == 1
