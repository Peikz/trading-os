"""The second opinion (`second_opinion`): the measures, the sum, the evening used, the note."""

import datetime as dt
import json

import numpy as np
import pandas as pd
import pytest

from trading_os import board_data, clock, history, notify, report, second_opinion
from trading_os.config import load_config

CFG = load_config()
K = len(second_opinion.MEASURES)
MODEL = {
    "measures": list(second_opinion.MEASURES), "mean": [0.0] * K, "sd": [1.0] * K, "clip": 3,
    "weights": [0.0] * K, "setup": dict.fromkeys(second_opinion.SCANS, 0.0),
    "constant": 0.0, "cut": 0.5,
    "study": {s: {"take": 0.9, "skip": -0.2} for s in second_opinion.SCANS},
}  # fmt: skip


def weights(**kw):
    return {**MODEL, "weights": [kw.get(k, 0.0) for k in second_opinion.MEASURES]}


def save(tmp_path, model):
    path = tmp_path / second_opinion.MODEL
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(model), encoding="utf-8")


def test_the_measures_of_a_stock_by_hand():
    c = np.arange(1.0, 61.0) + 40  # 41 ... 100
    v = np.where(np.arange(60) >= 55, 3e6, 1e6)
    m = second_opinion.stock_measures(c, c * 1.05, c, c, v, c * v)
    assert m["adrp"] == pytest.approx(0.05)
    assert m["r5"] == pytest.approx(100 / 95 - 1)
    assert m["r21"] == pytest.approx(100 / 79 - 1)
    assert np.isnan(m["r63"]) and np.isnan(m["d200"])  # too short: counts as average
    assert m["d10"] == pytest.approx((100 - 95.5) / 5)  # ADR in dollars = 5 % of 100
    assert m["d50"] == pytest.approx((100 - 75.5) / 5)
    assert m["high"] == pytest.approx((105 - 100) / 5)
    assert m["tight"] == pytest.approx((105 - 91) / 5)
    assert m["dry"] == pytest.approx(3 / 1.2)
    dollars = (sum(range(81, 96)) * 1e6 + sum(range(96, 101)) * 3e6) / 20
    assert m["ldvol"] == pytest.approx(np.log(dollars))
    assert second_opinion.stock_measures(*(x[:49] for x in (c, c, c, c, v, c * v))) is None


def test_score_clips_and_counts_a_missing_measure_as_average():
    model = {**weights(r5=2.0, d50=1.0), "constant": 0.25}
    model["mean"] = [0.1 if k == "r5" else 0.0 for k in second_opinion.MEASURES]
    model["sd"] = [0.1 if k == "r5" else 1.0 for k in second_opinion.MEASURES]
    model["setup"] = {**MODEL["setup"], "ep_am": -0.5}
    assert second_opinion.score(model, "ep_am", {"r5": 0.2}) == pytest.approx(2.0 - 0.25)
    assert second_opinion.score(model, "ep_ah", {"r5": 9.0, "d50": -8}) == pytest.approx(3.25)


def write(tmp_path, last, n=253, split=None, skip=()):
    """Stock U rises 1 % a day, D falls, SPY rises 0.1 %; `split`: U trades 2:1 from there."""
    for i, day in enumerate(clock.sessions_back(CFG.schedule, last, n)):
        if day in skip:
            continue
        up = 10 * 1.01**i / (2 if split is not None and i >= split else 1)
        price = {"U": up, "D": 90 * 0.999**i, "SPY": 500 * 1.001**i, "F": 50 * 0.99**i}
        rows = pd.DataFrame({"ticker": list(price), "close": list(price.values())})
        rows = rows.assign(
            session_date=day, open=rows["close"], high=rows["close"] * 1.04, low=rows["close"],
            volume=1e7, vwap=1.0, trades=1, source="massive", adjusted=True, fetched_ts=None,
        )  # fmt: skip
        history.write_bars(tmp_path, "massive", day, rows)


def test_the_evening_from_stored_bars_a_split_changes_nothing(tmp_path):
    last = dt.date(2026, 12, 23)
    a, b = tmp_path / "a", tmp_path / "b"
    write(a, last)
    write(b, last, split=240)
    plain = second_opinion.evening(a, CFG, last, ["U"], {"U", "D"})["U"]
    split = second_opinion.evening(b, CFG, last, ["U"], {"U", "D"})["U"]
    assert plain["r252"] == pytest.approx(1.01**252 - 1)
    assert plain["spy21"] == pytest.approx(1.001**21 - 1)
    assert plain["breadth"] == 0.5  # U above its 50-day average, D under it, F is no stock
    for k in ("r21", "r252", "d50", "d200", "high", "tight"):
        # the split day's own 1 % opening move is lost, nothing else
        assert split[k] == pytest.approx(plain[k], rel=0.06, abs=0.02), k


def test_no_bars_that_evening_or_no_market_means_not_known(tmp_path):
    last = dt.date(2026, 12, 23)
    write(tmp_path, last, skip={last})
    assert second_opinion.evening(tmp_path, CFG, last, ["U"], {"U", "D"}) == {}
    today = pd.DataFrame({"ticker": ["U"], "open": 100.0, "high": 104.0, "low": 100.0,
                          "close": 100.0, "volume": 1e7})  # fmt: skip
    assert second_opinion.evening(tmp_path, CFG, last, ["U"], {"U", "D"}, today) == {}  # no SPY
    today = second_opinion.with_spy(today, 640.0)
    got = second_opinion.evening(tmp_path, CFG, last, ["U"], {"U", "D"}, today)["U"]
    assert got["spy21"] == pytest.approx(640 / (500 * 1.001**231) - 1)  # 252 less 21 sessions


def test_the_job_adds_spy_from_the_runs_breadth_row(monkeypatch, tmp_path):
    from trading_os import job

    seen = {}

    def fake(results, data_dir, cfg, session, stocks, today=None):
        seen["today"] = today
        return results

    monkeypatch.setattr(second_opinion, "attach", fake)
    monkeypatch.setattr("trading_os.gainers_mark.stocks", lambda d, t: set(t))
    day = dt.date(2026, 12, 23)
    df = pd.DataFrame({"ticker": ["U"], "open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0,
                       "volume": 5.0})  # fmt: skip
    row = pd.DataFrame([{"session_date": pd.Timestamp(day), "spy_close": 734.44,
                         "spy_low": 730.0, "spy_volume": 1e7}])  # fmt: skip
    hits = {"luk_flush": df.assign(opinion_take=pd.array([True], dtype="boolean"))}
    job._with_second_opinion(hits, tmp_path, CFG, day, "eod", df, {"breadth": row})
    spy = seen["today"].set_index("ticker").loc["SPY"]
    assert spy["close"] == 734.44 and spy["session_date"] == day
    job._with_second_opinion(hits, tmp_path, CFG, day, "am", df, {})
    assert seen["today"] is None


def test_attach_uses_the_evening_before_the_buy(monkeypatch, tmp_path):
    asked = []

    def fake(data_dir, cfg, last, tickers, stocks, today=None):
        asked.append((last, sorted(tickers), today is not None))
        return {"X": {"r5": 1.0}, "Y": {"r5": 0.0}}

    monkeypatch.setattr(second_opinion, "evening", fake)
    save(tmp_path, weights(r5=1.0))
    hits = pd.DataFrame({"ticker": ["X", "Y", "Z"], "grade": ["A+", "A", "A"]})
    day, before = dt.date(2026, 12, 24), dt.date(2026, 12, 23)
    out = second_opinion.attach(
        {"ep_am": hits, "ep_ah": hits, "vcp": hits, "luk_flush": hits.assign(carried_from="ah")},
        tmp_path, CFG, day, {"X"}, today=pd.DataFrame({"a": [1]}),
    )  # fmt: skip
    # the EP is bought today, on yesterday's evening; the after-hours EP this evening
    assert sorted(asked) == [(before, ["X", "Y", "Z"], False), (day, ["X", "Y", "Z"], True)]
    got = out["ep_am"]
    assert list(got["opinion_take"][:2]) == [True, False] and pd.isna(got["opinion_take"][2])
    assert got["opinion_note"][0].startswith("✅ Second opinion: TAKE · old trades +0.90R")
    assert got["opinion_note"][1] == "⛔ Second opinion: SKIP · old trades -0.20R, taken +0.90R"
    assert "not known" in got["opinion_note"][2]
    assert "opinion_note" not in out["vcp"] and "opinion_note" not in out["luk_flush"]


def test_no_model_file_no_note_and_a_wrong_model_is_refused(tmp_path):
    hits = {"ep_am": pd.DataFrame({"ticker": ["X"], "grade": ["A"]})}
    out = second_opinion.attach(hits, tmp_path, CFG, dt.date(2026, 12, 24), set())
    assert "opinion_note" not in out["ep_am"]
    save(tmp_path, {**MODEL, "measures": ["r5"]})
    with pytest.raises(ValueError):
        second_opinion.load_model(tmp_path)


def test_only_live_grades_get_the_line():
    assert second_opinion.note(MODEL, "ep_am", "B", True)
    assert second_opinion.note(MODEL, "ep_am", "C", True) is None
    assert second_opinion.note(MODEL, "ep_am", None, True) is None
    assert second_opinion.note(MODEL, "breakout_watch", "A", True) is None


def test_a_setup_where_one_half_went_the_other_way_says_so():
    study = {"ep_am": {"take": 0.64, "skip": 0.29, "both": False}}
    for take in (True, False):
        assert second_opinion.note({"study": study}, "ep_am", "A+", take).endswith("unsure here")


def test_the_note_is_on_top_of_the_push_the_card_and_the_report():
    note = second_opinion.note(MODEL, "ep9m_pace", "A+", True)
    row = {"ticker": "X", "grade": "A+", "gainers_note": "▫️ 1-month gainers: no",
           "opinion_note": note, "opinion_take": True, "close": 10.0, "chg_pct": 5.0,
           "volume": 4e6, "proj_volume": 3e7}  # fmt: skip
    block = notify._block(row, "ep9m_pace", "am")
    assert note in block[1].text and "gainers" in block[2].text
    assert board_data.tags(row)[:2] == [note, row["gainers_note"]]
    lines = board_data.why(row)["lines"]
    assert lines[0].startswith("Second opinion: TAKE")
    assert sum("Second opinion" in x for x in lines) == 1
    skip = {**row, "ticker": "N", "opinion_take": False,
            "opinion_note": second_opinion.note(MODEL, "ep9m_pace", "A+", False)}  # fmt: skip
    frame = pd.DataFrame([skip, row]).astype({"opinion_take": "boolean"})
    lines = second_opinion.report_lines({"ep9m_pace": frame}, report.SCAN_LABELS)
    assert lines[0].startswith("## Second opinion")
    assert "**X**" in lines[2] and "**N**" in lines[3]  # TAKE first
    assert second_opinion.report_lines({"ep9m_pace": pd.DataFrame()}, {}) == []
