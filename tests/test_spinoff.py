"""Spin-off forward log (H5): the rule on synthetic bars, one condition failing at a time, no
look-ahead, the SpinCo list from mocked EDGAR answers, the two holds' walk, and that the scan is
log only and stays out of heat and grading. Tickers, CIKs and prices are made up; no network."""

import datetime as dt
import json

import numpy as np
import pandas as pd
import pytest

from trading_os import clock, grader, heat, history, notify, spinoff
from trading_os.config import load_config
from trading_os.scans import REGISTRY

NAME = "TSTS"
CONF = load_config().scans["spinoff"].params
FORM10 = dt.date(2026, 1, 5)
FIRST = 10  # row of the first regular session in the synthetic grid


def sessions_of(n):
    return list(pd.bdate_range("2026-01-05", periods=n).date)


def grid(n=60, price=10.0, volume=1_000_000.0, first=FIRST, spy=True):
    """One SpinCo (NaN before row `first`) and a SPY column; flat bars."""
    close = np.full(n, price)
    close[:first] = np.nan
    vol = np.full(n, volume)
    cols = [close]
    names = [NAME]
    if spy:
        cols.append(np.linspace(400.0, 440.0, n))
        names.append("SPY")
    stack = np.column_stack(cols)
    vols = np.column_stack([vol] * len(cols))
    g = {"open": stack, "high": stack * 1.01, "low": stack * 0.99, "close": stack, "volume": vols}
    return g, pd.Index(names)


def spincos(ticker=NAME, filed=FORM10):
    return pd.DataFrame([{"ticker": ticker, "cik": 123456, "form10_date": filed.isoformat()}])


def hits(g, names, conf=CONF, cos=None):
    n = len(g["close"])
    return spinoff.find(g, names, sessions_of(n), conf, spincos() if cos is None else cos)


def test_a_clear_hit_lands_on_the_twentieth_session_and_stores_the_plan():
    g, names = grid()
    found = hits(g, names)
    assert len(found) == 1
    row = found.iloc[0]
    days = sessions_of(60)
    assert row["session_date"] == days[FIRST + 19]  # session 1 is row FIRST
    assert row["ticker"] == NAME and row["strategy"] == "spinoff"
    assert row["sp_cik"] == "123456" and row["sp_form10_date"] == FORM10.isoformat()
    assert row["sp_first_session"] == days[FIRST].isoformat()
    assert row["sp_dollar_volume_20d"] == pytest.approx(10.0 * 1_000_000)
    assert row["sp_spy_close"] == pytest.approx(g["close"][FIRST + 19, 1])


def test_no_hit_on_the_nineteenth_or_the_twenty_first_session():
    g, names = grid()
    found = hits(g, names)
    assert set(found["session_date"]) == {sessions_of(60)[FIRST + 19]}
    # grids that end before / one after the 20th session
    assert hits({k: v[: FIRST + 19] for k, v in g.items()}, names).empty  # ends on session 19
    assert len(hits({k: v[: FIRST + 21] for k, v in g.items()}, names)) == 1  # still session 20


def test_price_under_five_dollars_fails_alone():
    g, names = grid(price=4.99)
    assert hits(g, names).empty
    g, names = grid(price=5.0, volume=2_000_000.0)
    assert len(hits(g, names)) == 1  # exactly $5 passes


def test_dollar_volume_under_five_million_fails_alone():
    g, names = grid(price=10.0, volume=499_999.0)
    assert hits(g, names).empty
    g, names = grid(price=10.0, volume=500_000.0)
    assert len(hits(g, names)) == 1


def test_a_missing_bar_in_the_dollar_volume_window_is_no_hit():
    g, names = grid()
    g["volume"][FIRST + 5, 0] = np.nan
    assert hits(g, names).empty


def test_bars_before_the_form_10_date_do_not_start_the_count():
    g, names = grid(first=0)
    cos = spincos(filed=sessions_of(60)[30])  # filed at row 30: the old bars belong to another name
    found = hits(g, names, cos=cos)
    assert len(found) == 1 and found.iloc[0]["session_date"] == sessions_of(60)[30 + 19]


def test_a_stock_already_trading_at_the_grids_start_has_no_known_first_session():
    g, names = grid(first=0)
    old = spincos(filed=dt.date(2025, 12, 1))
    assert hits(g, names, cos=old).empty  # filed before the grid, bars from row 0: skip, not guess


def test_a_non_stock_ticker_shape_is_left_out():
    g, names = grid()
    assert hits(g, pd.Index(["TSTS.U", "SPY"]), cos=spincos("TSTS.U")).empty


def test_adding_later_bars_never_changes_a_signal_day():
    g, names = grid()
    before = hits(g, names)
    rng = np.random.default_rng(1)
    later = {
        k: np.concatenate([v, v[-1:] * rng.uniform(0.01, 5.0, (30, v.shape[1]))])
        for k, v in g.items()
    }
    after = hits(later, names)
    kept = after[after["session_date"] <= before.iloc[0]["session_date"]]
    pd.testing.assert_frame_equal(before.reset_index(drop=True), kept.reset_index(drop=True))
    crash = {k: np.concatenate([v, v[-1:] * 0.01]) for k, v in g.items()}
    assert len(hits(crash, names)) == 1


# --- the SpinCo list (EDGAR mocked) ------------------------------------------------------

TODAY = dt.date(2026, 12, 1)


def idx_line(form, name, cik, date, accession):
    return f"{form:<12}{name:<40}{cik:<12}{date}  edgar/data/{cik}/{accession}.txt"


class FakeEdgar:
    """Answers `text` / `json` like BulkClient; counts calls, never touches the network."""

    def __init__(self, index_by_quarter, docs, subs):
        self.index, self.docs, self.subs, self.calls = index_by_quarter, docs, subs, []

    def text(self, url):
        self.calls.append(url)
        if "full-index" in url:
            year, quarter = url.split("/full-index/")[1].split("/")[:2]
            return self.index.get((int(year), int(quarter[-1])), "")
        return self.docs.get(url.split("/Archives/")[1])

    def json(self, url):
        self.calls.append(url)
        return self.subs.get(int(url.rsplit("CIK", 1)[1][:10]))


def edgar():
    rows = [
        idx_line("10-12B", "ALPHA SPIN CO", 1001, "2026-03-02", "a1"),
        idx_line("10-12B/A", "ALPHA SPIN CO", 1001, "2026-05-04", "a2"),
        idx_line("10-12G", "BRAVO SPIN CO", 1002, "2026-04-06", "b1"),
        idx_line("10-12G", "CHARLIE PLAIN CO", 1003, "2026-04-07", "c1"),
        idx_line("10-12B", "DELTA BLANK CHECK", 1004, "2026-04-08", "d1"),
        idx_line("10-12B", "ECHO FUND", 1005, "2026-04-09", "e1"),
        idx_line("10-12B", "FOXTROT OLD CO", 1006, "2024-01-09", "f1"),
        idx_line("8-K", "GOLF IRRELEVANT", 1007, "2026-04-10", "g1"),
    ]
    header = "Form Type   Company Name   CIK   Date Filed   File Name\n" + "-" * 80 + "\n"
    docs = {
        "edgar/data/1002/b1.txt": "The board approved the spin-off of the business.",
        "edgar/data/1003/c1.txt": "A registration of common stock for employee plans.",
    }
    subs = {
        1001: {"sic": "3559", "tickers": ["TSTA"]},
        1002: {"sic": "2834", "tickers": ["TSTB"]},
        1003: {"sic": "2834", "tickers": ["TSTC"]},
        1004: {"sic": "6770", "tickers": ["TSTD"]},
        1005: {"sic": "6722", "tickers": ["TSTE"]},
    }
    index = {(2026, 1): "", (2026, 2): header + "\n".join(rows[1:]), (2026, 4): ""}
    index[(2026, 1)] = header + rows[0] + "\n" + rows[6] + "\n"
    index[(2026, 2)] = header + "\n".join(rows[1:6] + rows[7:]) + "\n"
    return FakeEdgar(index, docs, subs)


def test_the_list_takes_form_10b_and_spin_worded_10g_and_drops_spacs_funds_and_old_ones():
    client = edgar()
    cache = spinoff.build_list(client, CONF, TODAY, {})
    frame = spinoff.spincos_from(cache).set_index("ticker")
    assert set(frame.index) == {"TSTA", "TSTB"}  # plain 10-12G, SIC 6770 and a fund SIC are out
    assert frame.loc["TSTA", "form10_date"] == "2026-05-04"  # the latest Form 10 (amendment)
    assert frame.loc["TSTA", "cik"] == 1001
    # the 2024 filing is outside 400 days, the 8-K is not a Form 10
    assert 1006 not in {f["cik"] for f in cache["filings"].values()}
    assert 1007 not in {f["cik"] for f in cache["filings"].values()}


def test_the_spin_wording_test():
    assert spinoff.has_spin_text("this Spinoff will")
    assert spinoff.has_spin_text(
        "the distribution of all of the shares of our common stock by our parent"
    )
    assert not spinoff.has_spin_text("shares for employee plans")


def test_the_list_refreshes_at_most_once_a_day_and_keeps_the_cache(tmp_path):
    client = edgar()
    first = spinoff.load_spincos(tmp_path, TODAY, CONF, client=client)
    calls = len(client.calls)
    assert calls > 0 and set(first["ticker"]) == {"TSTA", "TSTB"}
    again = spinoff.load_spincos(tmp_path, TODAY, CONF, client=client)
    assert len(client.calls) == calls  # same day: no EDGAR call
    pd.testing.assert_frame_equal(first.reset_index(drop=True), again.reset_index(drop=True))
    assert (
        json.loads((tmp_path / spinoff.CACHE_FILE).read_text())["fetched_on"] == TODAY.isoformat()
    )

    # a failed refresh the next day falls back to the cached list
    class Down:
        def text(self, url):
            raise OSError("down")

        json = text

    later = spinoff.load_spincos(tmp_path, TODAY + dt.timedelta(days=1), CONF, client=Down())
    assert set(later["ticker"]) == {"TSTA", "TSTB"}


def test_no_contact_means_no_refresh_and_an_empty_list(tmp_path, monkeypatch):
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    assert spinoff.load_spincos(tmp_path, TODAY, CONF).empty


def test_the_request_rate_is_in_config_and_at_most_eight_a_second():
    assert CONF["requests_per_second"] <= 8


# --- the plan's walk ---------------------------------------------------------------------


def walk_arrays(n=300, t=20, drift=0.0, spy_drift=0.0):
    c = 10.0 * (1 + drift * np.maximum(np.arange(n) - t, 0) / 100)
    spy = 400.0 * (1 + spy_drift * np.maximum(np.arange(n) - t, 0) / 100)
    return c, np.full(n, 1_000_000.0), spy


def test_the_walk_plays_both_holds_net_of_costs_and_against_spy():
    c, v, spy = walk_arrays(drift=1.0, spy_drift=0.5)
    res = spinoff.walk(c, v, 20, spy, CONF)
    for hold in (126, 252):
        key = f"spin_exit_{hold}"
        assert res[f"{key}_status"] == "closed"
        gross = (c[20 + hold] / c[20] - 1) * 100
        assert res[f"{key}_pnl_pct"] == pytest.approx(gross)
        assert res[f"{key}_net_pct"] == pytest.approx(gross - res[f"{key}_cost_pct"])
        assert res[f"{key}_cost_pct"] > 0
        bench = (spy[20 + hold] / spy[20] - 1) * 100
        assert res[f"{key}_spy_pct"] == pytest.approx(bench)
        assert res[f"{key}_excess_pct"] == pytest.approx(res[f"{key}_net_pct"] - bench)


def test_a_hold_stays_open_until_its_exit_bar_exists():
    c, v, spy = walk_arrays(n=20 + 126 + 1)  # the +126 close is the last bar, +252 is not there
    res = spinoff.walk(c, v, 20, spy, CONF)
    assert res["spin_exit_126_status"] == "closed" and res["spin_exit_252_status"] == "open"
    assert np.isnan(res["spin_exit_252_net_pct"])
    res = spinoff.walk(c[:140], v[:140], 20, spy[:140], CONF)
    assert res["spin_exit_126_status"] == "open"
    c[20 + 126] = np.nan  # a missing exit bar is unknown, not zero
    assert spinoff.walk(c, v, 20, spy, CONF)["spin_exit_126_status"] == "open"


def test_the_walk_without_spy_leaves_the_excess_unknown():
    c, v, _ = walk_arrays()
    res = spinoff.walk(c, v, 20, None, CONF)
    assert np.isnan(res["spin_exit_126_excess_pct"]) and res["spin_exit_126_status"] == "closed"


def test_plan_summary_counts_closed_holds():
    rows = pd.DataFrame(
        {
            "spin_exit_126_status": ["closed", "open"],
            "spin_exit_126_net_pct": [10.0, np.nan],
            "spin_exit_126_excess_pct": [4.0, np.nan],
            "spin_exit_252_status": ["open", "open"],
        }
    )
    out = spinoff.plan_summary(rows)
    assert out["signals"] == 2 and out["closed_126"] == 1 and out["closed_252"] == 0
    assert out["mean_net_126"] == 10.0 and out["mean_excess_126"] == 4.0


# --- the scan: log only, no heat, no push, graded C -------------------------------------


def flagged(**kw):
    row = {
        "ticker": NAME, "tier": "alert", "close": 10.0, "dollar_volume": 1e7, "spinoff": True,
        "sp_cik": "123456", "sp_form10_date": "2026-01-05", "sp_first_session": "2026-01-19",
        "sp_dollar_volume_20d": 1e7, "sp_spy_close": 420.0,
    }  # fmt: skip
    return pd.DataFrame([row | kw])


def test_the_scan_takes_the_flagged_rows():
    scan = load_config().scans["spinoff"]
    out = REGISTRY["spinoff"](flagged(), scan)
    assert out["ticker"].tolist() == [NAME] and out.iloc[0]["rank"] == 1
    assert REGISTRY["spinoff"](flagged(spinoff=False), scan).empty
    assert REGISTRY["spinoff"](flagged().drop(columns=["spinoff"]), scan).empty


def test_it_is_a_log_only_eod_scan_that_never_pushes_and_is_graded_c():
    cfg = load_config()
    scan = cfg.scans["spinoff"]
    assert (scan.enabled, scan.phase, scan.slot, scan.action) == (True, 1, "eod", "log")
    assert "push_tier" not in scan.params and "push_slot" not in scan.params
    results = {"spinoff": REGISTRY["spinoff"](flagged(), scan)}
    assert scan.runs_in("eod") and not scan.runs_in("ah")
    for slot in (None, "eod", "ah", "pm", "am"):
        assert not notify.pushes_now(scan, slot)
    assert "spinoff" not in notify.select_for_push(results, cfg, "eod")
    assert "spinoff" not in notify.select_for_push(results, cfg, "ah")
    assert grader.quality_for("spinoff", cfg.grading) is None
    assert grader.strategy_for("spinoff", cfg.grading) is None
    assert grader.grade("spinoff", {}, cfg.grading).grade == "C"
    assert notify.SCAN_LABELS["spinoff"] and notify.SECTION_ICONS["spinoff"]


def test_it_does_not_count_in_market_heat():
    assert "spinoff" not in heat.SCAN_KEYS
    stats = {
        "bands": [[None, "warm"]],
        "setups": [{"key": "mb_down", "label": "MB down", "kind": "short", "plan": "x"}],
        "rows": [],
        "min_trades": 30,
    }
    assert heat.tag(stats, 25, "spinoff") is None


def test_attach_flags_the_twentieth_session_from_stored_bars(tmp_path):
    cfg = load_config()
    session = dt.date(2026, 6, 12)
    days = clock.sessions_back(cfg.schedule, session, spinoff.SPIN_SESSIONS)
    d = len(days) - 1
    first = d - 19
    close = np.full(len(days), 10.0)
    close[:first] = np.nan
    spy = np.linspace(400, 430, len(days))
    extra = {"vwap": 1.0, "trades": 1, "source": "massive", "adjusted": True,
             "fetched_ts": pd.Timestamp("2026-06-13", tz="UTC")}  # fmt: skip

    def bars(name, px):
        ok = ~np.isnan(px)
        return pd.DataFrame(
            {"session_date": np.array(days)[ok], "ticker": name, "open": px[ok], "high": px[ok],
             "low": px[ok], "close": px[ok], "volume": 1e6}
        )  # fmt: skip

    frame = pd.concat([bars(NAME, close), bars("SPY", spy)], ignore_index=True)
    for day, part in frame[frame["session_date"] < session].groupby("session_date"):
        history.write_bars(tmp_path, "massive", day, part.assign(**extra))
    uni = pd.DataFrame(
        [
            {"ticker": NAME, "tier": "alert", "dollar_volume": 1e7, "open": 10.0, "high": 10.0,
             "low": 10.0, "close": 10.0, "volume": 1e6},
            {"ticker": "SPY", "tier": "alert", "dollar_volume": 1e9, "open": 430.0, "high": 430.0,
             "low": 430.0, "close": 430.0, "volume": 1e7},
            {"ticker": "TSTZ", "tier": "alert", "dollar_volume": 1e7, "open": 10.0, "high": 10.0,
             "low": 10.0, "close": 10.0, "volume": 1e6},
        ]
    )  # fmt: skip
    cos = pd.DataFrame(
        [
            {"ticker": NAME, "cik": 1, "form10_date": days[first - 3].isoformat()},
            {"ticker": "TSTZ", "cik": 2, "form10_date": days[first - 3].isoformat()},
        ]
    )
    out = spinoff.attach(uni, tmp_path, cfg, session, spincos=cos)
    assert out["spinoff"].tolist() == [True, False, False]  # TSTZ has no history: no hit
    row = out.iloc[0]
    assert row["sp_first_session"] == days[first].isoformat()
    assert row["sp_spy_close"] == pytest.approx(430.0)
    assert REGISTRY["spinoff"](out, cfg.scans["spinoff"])["ticker"].tolist() == [NAME]


def test_the_strategy_history_replay_finds_the_hit_and_plays_both_holds():
    from trading_os import strategy_history as sh

    n = 20 + FIRST + 300
    days = sessions_of(n)
    close = np.full(n, 10.0)
    close[:FIRST] = np.nan
    close[FIRST + 19 :] = 10.0 * np.linspace(1.0, 1.5, n - FIRST - 19)
    spy = np.linspace(400, 500, n)
    frames = []
    for name, px in ((NAME, close), ("SPY", spy)):
        ok = ~np.isnan(px)
        frames.append(
            pd.DataFrame(
                {
                    "session_date": np.array(days)[ok],
                    "ticker": name,
                    "open": px[ok],
                    "high": px[ok] * 1.01,
                    "low": px[ok] * 0.99,
                    "close": px[ok],
                    "volume": 1e6,
                }
            )  # fmt: skip
        )
    bars = pd.concat(frames, ignore_index=True)
    found = sh.find(bars, days, load_config(), caps={}, spincos=spincos())
    mine = found[found["strategy"] == "spinoff"]
    assert len(mine) == 1
    row = mine.iloc[0]
    assert row["side"] == "long" and row["session_date"] == days[FIRST + 19]
    assert row["entry"] == pytest.approx(10.0)  # the signal day's close
    assert row["spin_exit_126_status"] == "closed" and row["spin_exit_252_status"] == "closed"
    assert row["spin_exit_126_net_pct"] == pytest.approx(
        row["spin_exit_126_pnl_pct"] - row["spin_exit_126_cost_pct"]
    )
    assert not np.isnan(row["spin_exit_252_excess_pct"])
    assert spinoff.plan_summary(mine)["closed_252"] == 1
