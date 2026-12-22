"""Rule check (`trading_os/rule_check.py`) on made-up trades. Tickers are built from letters so no
real symbol appears here."""

import datetime as dt

import pandas as pd
import pytest

from trading_os import clock, journal, rule_check
from trading_os.config import load_config

A = "".join(["Q", "Z", "Q"])
CFG = load_config()
DAYS = clock.sessions_between(CFG.schedule, dt.date(2026, 3, 2), dt.date(2026, 6, 30))
SIGNAL_DAY = DAYS[40]  # plan: buy the next session
ENTRY, OUT = DAYS[41], DAYS[62]  # 21 sessions after the entry
TODAY = DAYS[75]


def signal(**change):
    row = {
        "signal_id": "s1", "ticker": A, "scan": "luk_flush", "session_date": SIGNAL_DAY,
        "pushed": True, "grade": "A", "grade_strategy": "luk_avwap_flush",
        "grade_entry_rule": "next_1030", "grade_hold_sessions": 21.0, "grade_stop": 9.0,
        "plan_entry": 10.0, "plan_stop": 9.0, "plan_risk_usd": 200.0,
    }  # fmt: skip
    return row | change


def trade(**change):
    row = {
        "trade_id": "t1", "ticker": A, "direction": "long", "entry_date": ENTRY,
        "exit_date": OUT, "first_exit_date": OUT, "entry_avg": 10.0, "quantity": 200.0,
    }  # fmt: skip
    return row | change


def bars(lows=None, closes=None):
    rows = []
    for d in DAYS[:70]:
        close = (closes or {}).get(d, 11.0 if d > SIGNAL_DAY else 10.0)
        low = (lows or {}).get(d, 9.8)
        rows.append({"session_date": d, "open": 10.2, "high": 12.0, "low": low, "close": close})
    return pd.DataFrame(rows)


def run(t=None, s=None, b=None, own=9.0, today=TODAY, **kw):
    items = rule_check.check(
        t or trade(), signal() if s is None else s, CFG.grading, DAYS,
        bars() if b is None else b, own, today, **kw,
    )  # fmt: skip
    return {i["item"]: i for i in items} | {"proposed": rule_check.propose(items)}


def status(result, *names):
    return [result[n]["status"] for n in names]


def test_a_trade_by_the_plan_is_proposed_yes_though_the_time_is_unknown():
    out = run()
    assert status(out, "signal", "grade", "entry_day", "stop", "size", "exit") == ["ok"] * 6
    assert out["entry_time"]["status"] == "unknown"
    assert out["proposed"] == "yes"


def test_signal_missing_is_unclear_not_broken():
    items = rule_check.check(trade(), None, CFG.grading, DAYS, bars(), 9.0, TODAY)
    assert {i["status"] for i in items} == {"unknown"}
    assert "No signal found" in items[0]["reason"]
    assert rule_check.propose(items) == "unclear"


def test_signal_match_takes_side_lookback_and_the_entry_days_plan():
    rows = pd.DataFrame(
        [
            signal(signal_id="old", session_date=DAYS[30]),
            signal(signal_id="c", session_date=ENTRY, grade="C", grade_entry_rule=""),
            signal(),
        ]
    )
    found = rule_check.match_signal(trade(), rows, DAYS, 5)
    assert found["signal_id"] == "s1"
    assert rule_check.match_signal(trade(direction="short"), rows, DAYS, 5) is None
    assert rule_check.match_signal(trade(), rows.iloc[:1], DAYS, 5) is None


def test_grade_c_differs_and_leaves_the_plan_unchecked():
    out = run(s=signal(grade="C"))
    assert status(out, "grade", "size", "exit") == ["differs", "unknown", "unknown"]
    assert out["proposed"] == "no"
    assert run(s=signal(grade=None))["grade"]["status"] == "unknown"


def test_entry_day():
    out = run(trade(entry_date=DAYS[43]))
    assert out["entry_day"]["status"] == "differs"
    assert run(s=signal(grade_entry_rule=""))["entry_day"]["status"] == "unknown"


def test_stop():
    assert run(own=None)["stop"]["status"] == "unknown"
    assert run(own=None)["size"]["status"] == "unknown"
    assert "wider" in run(own=8.5)["stop"]["reason"]  # 1.5 against 1.0
    assert "tighter" in run(own=9.5)["stop"]["reason"]
    assert run(own=10.5)["stop"]["status"] == "differs"


def test_size_ratio_by_hand():
    # (10.40 - 9.00) x 250 shares = 350 USD against 200 planned = 1.75 x
    out = run(trade(entry_avg=10.4, quantity=250.0))
    assert out["size"]["status"] == "differs"
    assert "1.75 x" in out["size"]["reason"]
    assert run(trade(quantity=220.0))["size"]["status"] == "ok"  # 1.10 x
    assert run(trade(quantity=100.0))["size"]["status"] == "differs"  # 0.50 x
    assert run(s=signal(plan_risk_usd=None))["size"]["status"] == "unknown"


def test_exit_hold_rule():
    assert run(trade(exit_date=DAYS[50], first_exit_date=DAYS[50]))["exit"]["status"] == "differs"
    late = run(trade(exit_date=DAYS[65], first_exit_date=DAYS[65]))
    assert "Held to" in late["exit"]["reason"]
    part = run(trade(first_exit_date=DAYS[45]))
    assert part["exit"]["status"] == "differs"


def test_exit_at_the_stop_and_on_the_entry_day():
    hit = bars(lows={DAYS[45]: 8.9})
    assert run(trade(exit_date=DAYS[45], first_exit_date=DAYS[45]), b=hit)["exit"]["status"] == "ok"
    assert "Held to" in run(b=hit)["exit"]["reason"]
    same = trade(exit_date=ENTRY, first_exit_date=ENTRY)
    assert run(same)["exit"]["status"] == "differs"
    assert run(same, b=bars(lows={ENTRY: 8.9}))["exit"]["status"] == "unknown"


def test_exit_trail_allows_the_day_after_the_close_under_the_ma():
    s = signal(grade_strategy="qm_surf")
    b = bars(closes={DAYS[50]: 9.5})
    for day, want in ((DAYS[50], "ok"), (DAYS[51], "ok"), (DAYS[53], "differs")):
        out = run(trade(exit_date=day, first_exit_date=day), s=s, b=b)
        assert out["exit"]["status"] == want, day


def test_exit_cannot_be_checked_without_bars():
    assert run(b=pd.DataFrame())["exit"]["status"] == "unknown"
    assert run(b=bars().iloc[:50])["exit"]["status"] == "unknown"  # end before the exit
    gap = bars().drop(index=50)
    assert run(b=gap)["exit"]["status"] == "unknown"


def test_open_trade_knows_only_so_far():
    open_trade = trade(exit_date=None, first_exit_date=None)
    early = run(open_trade, b=bars().iloc[:50], today=DAYS[49], is_open=True)
    assert early["exit"]["status"] == "ok" and "Nothing due" in early["exit"]["reason"]
    overdue = run(open_trade, is_open=True)
    assert overdue["exit"]["status"] == "differs"


def test_answers_are_appended_and_the_latest_counts(tmp_path):
    t = trade()
    with pytest.raises(ValueError):
        rule_check.save_answer(tmp_path, t, False)
    first = rule_check.save_answer(tmp_path, t, False, "size", "too big")
    before = first.read_bytes()
    rule_check.save_answer(tmp_path, t, True)
    saved = rule_check.load_answers(tmp_path)
    assert len(saved) == 2 and first.read_bytes() == before
    assert rule_check.answers_for([t], saved)["t1"]["reason"] == "plan"
    renamed = trade(trade_id="t2")  # a broker fill replaced the hand-logged one
    assert rule_check.answers_for([renamed], saved)["t2"]["followed"]
    assert rule_check.answers_for([renamed, trade(trade_id="t3")], saved) == {}


def row(followed, r, is_open=False, proposed="yes"):
    answer = None if followed is None else {"followed": followed}
    return {"open": is_open, "answer": answer, "r": r, "proposed": proposed}


def test_summary_splits_results_only_with_20_on_each_side():
    rows = [row(True, 1.0)] * 20 + [row(False, -1.0)] * 19 + [row(None, 0.0, proposed="no")]
    s = rule_check.summary([*rows, row(None, 0.0, is_open=True)])
    assert (s["closed"], s["followed"], s["not_followed"], s["unanswered"]) == (40, 20, 19, 1)
    assert s["proposed"]["no"] == 1 and s["split"] is None
    s = rule_check.summary([*rows, row(False, 2.0)])
    assert s["split"]["followed"] == {"with_r": 20, "mean_r": 1.0, "win_pct": 100.0}
    assert s["split"]["not_followed"]["mean_r"] == pytest.approx(-0.85)  # (19 x -1 + 2) / 20
    assert "-0.85R" in "\n".join(rule_check.report_lines(s))


def test_checks_reads_the_journal_and_your_logged_stop(tmp_path):
    for hour, (day, side) in enumerate(((ENTRY, "buy"), (OUT, "sell"))):
        fill = journal.manual_fill(day, A, side, 200, 10.0)
        journal.write_fills(tmp_path, fill, dt.datetime(2026, 6, 1, hour, tzinfo=dt.UTC))
    journal.save_stop(tmp_path, A, ENTRY, 9.0)
    journal.rebuild(tmp_path, CFG, dt.datetime(2026, 6, 2, tzinfo=dt.UTC))
    cands = pd.DataFrame([signal()])
    cands_bars = bars()
    out = rule_check.checks(tmp_path, CFG, lambda t: cands_bars, TODAY, candidates=cands)
    assert len(out) == 1 and out[0]["proposed"] == "yes" and out[0]["answer"] is None
