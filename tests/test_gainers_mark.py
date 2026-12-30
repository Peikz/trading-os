"""The 1-month gainers note (`gainers_mark`): the list, split guard, mark and where it shows."""

import datetime as dt

import numpy as np
import pandas as pd

from trading_os import board_data, clock, gainers_mark, history, notify, report
from trading_os.config import load_config

CFG = load_config()
DAYS = clock.sessions_between(CFG.schedule, dt.date(2026, 11, 2), dt.date(2026, 12, 24))[-22:]


def bars(ticker, close, volume=2e6, rng=0.06):
    close = np.broadcast_to(np.asarray(close, float), (len(DAYS),))
    volume = np.broadcast_to(np.asarray(volume, float), (len(DAYS),))
    return pd.DataFrame(
        {"session_date": DAYS, "ticker": ticker, "open": close, "high": close * (1 + rng),
         "low": close, "close": close, "volume": volume}
    )  # fmt: skip


def flat(n):
    calm = np.linspace(20, 20.4, len(DAYS))  # +2 %, ADR 3 %: ranked, never on the list
    return [bars(f"F{i}", calm, rng=0.03) for i in range(n)]


def on(*frames):
    b = pd.concat(frames, ignore_index=True)
    return gainers_mark.on_list(b, DAYS, set(b["ticker"]))


def test_looks_are_every_fifth_session_from_the_studys_first():
    got = gainers_mark.looks(CFG.schedule, dt.date(2027, 1, 12))
    assert len(got) == 13
    assert got[-4:] == [
        dt.date(2026, 12, 17), dt.date(2026, 12, 24), dt.date(2027, 1, 4), dt.date(2027, 1, 11)
    ]  # fmt: skip


def test_top_two_percent_by_gain_from_the_22_session_low():
    up = np.linspace(20, 30, len(DAYS))  # +50 % from its low
    assert on(bars("UP", up), *flat(60)) == {"UP"}


def test_price_volume_adr_and_listing_limits():
    up = np.linspace(20, 30, len(DAYS))
    assert "CHEAP" not in on(bars("CHEAP", up / 10, volume=2e7), *flat(60))
    assert "THIN" not in on(bars("THIN", up, volume=1e5), *flat(60))
    assert "CALM" not in on(bars("CALM", up, rng=0.03), *flat(60))  # ADR 3 %
    b = pd.concat([bars("NEW", up), *flat(60)], ignore_index=True)
    assert "NEW" not in gainers_mark.on_list(b, DAYS, set(b["ticker"]) - {"NEW"})


def test_a_reverse_split_is_not_a_gain_but_a_big_gap_is():
    price = np.where(np.arange(len(DAYS)) < 12, 6.0, 60.0)  # 1:10 on session 12
    split = np.where(np.arange(len(DAYS)) < 12, 1e7, 1e6)  # a tenth of the shares trade
    assert "RS" not in on(bars("RS", price, split), *flat(60))
    gap = np.where(np.arange(len(DAYS)) < 12, 10.0, 20.0)
    real = np.where(np.arange(len(DAYS)) < 12, 2e6, 2e7)
    assert on(bars("GAP", gap, real), *flat(60)) == {"GAP"}


def test_a_forward_split_keeps_the_gain():
    x = np.linspace(40, 60, len(DAYS))  # +50 %
    price = np.where(np.arange(len(DAYS)) < 12, x, x / 2)  # 2:1 on session 12
    assert on(bars("FS", price, 4e6), *flat(60)) == {"FS"}


def test_a_halted_day_does_not_drop_the_stock():
    b = bars("UP", np.linspace(20, 30, len(DAYS)))
    assert on(b.drop(index=15), *flat(60)) == {"UP"}


def test_mark_yes_no_and_unknown():
    a, b = dt.date(2026, 12, 17), dt.date(2026, 12, 24)
    assert gainers_mark.mark({a: {"X"}, b: None}, "X") is True
    assert gainers_mark.mark({a: set(), b: {"Y"}}, "X") is False
    assert gainers_mark.mark({a: set(), b: None}, "X") is None


def test_note_has_the_result_first_and_only_on_live_grades():
    yes = gainers_mark.note("ep9m_pace", "A+", True)
    assert yes == "🏆 1-month gainers: YES · old trades +1.12R, not on it +0.53R"
    no = gainers_mark.note("ma_surf", "A", False)
    assert no == "▫️ 1-month gainers: no · old trades -0.15R, on it +0.81R"
    assert gainers_mark.note("ep_am", "A++", True).endswith("no help here")
    assert "not known" in gainers_mark.note("ep_ah", "A+", None)
    assert gainers_mark.note("ep9m_pace", "C", True) is None
    assert gainers_mark.note("breakout_watch", "A", True) is None


def test_attach_reads_the_evening_before_the_buy(monkeypatch, tmp_path):
    asked = []

    def fake(data_dir, cfg, last, names, today=None):
        asked.append((last, today is not None))
        return {last: {"X"}}

    monkeypatch.setattr(gainers_mark, "lists", fake)
    hits = pd.DataFrame({"ticker": ["X", "Z"], "grade": ["A+", "C"]})
    day, before = dt.date(2026, 12, 24), dt.date(2026, 12, 23)
    out = gainers_mark.attach(
        {"ep_am": hits, "ma_surf": hits, "vcp": hits, "ep_ah": hits.assign(carried_from="ah")},
        tmp_path, CFG, day, {"X"}, today=pd.DataFrame({"a": [1]}),
    )  # fmt: skip
    assert asked == [(before, False), (day, True)]  # the EP: yesterday; bought tomorrow: today
    assert list(out["ep_am"]["gainers_1m"]) == [True, False]
    assert "gainers_note" not in out["ep_am"]  # the notes come after the grades
    out = gainers_mark.with_notes(out)
    assert out["ep_am"]["gainers_note"].iloc[0].startswith("🏆")
    assert out["ep_am"]["gainers_note"].isna().iloc[1]
    assert "gainers_1m" not in out["vcp"] and "gainers_1m" not in out["ep_ah"]


def test_an_a_the_list_took_to_c_keeps_its_note():
    hits = pd.DataFrame(
        {
            "ticker": ["X", "Z"],
            "grade": ["C", "C"],
            "grade_before_gainers": ["A", "C"],
            "gainers_1m": pd.array([False, False], dtype="boolean"),
        }
    )
    notes = gainers_mark.with_notes({"ma_surf": hits})["ma_surf"]["gainers_note"]
    assert notes.iloc[0].startswith("▫️ 1-month gainers: no") and pd.isna(notes.iloc[1])


def test_lists_from_stored_bars(tmp_path):
    last = dt.date(2026, 12, 24)
    looks = gainers_mark.looks(CFG.schedule, last)
    span = clock.sessions_back(CFG.schedule, looks[0], 131) + clock.sessions_between(
        CFG.schedule, looks[0] + dt.timedelta(days=1), last
    )
    for i, s in enumerate(span):
        if s == looks[3]:
            continue  # a missing day at a look: not known there
        up = 20 + max(0, i - len(span) + 15)  # rises over the last 15 sessions
        rows = [bars(f"F{k}", 20 + i / 1000, rng=0.03).iloc[:1] for k in range(60)] + [
            bars("UP", float(up)).iloc[:1]
        ]
        day = pd.concat(rows, ignore_index=True).assign(
            session_date=s, vwap=1.0, trades=1, source="massive", adjusted=True, fetched_ts=None
        )
        history.write_bars(tmp_path, "massive", s, day)
    names = {f"F{k}" for k in range(60)} | {"UP"}
    got = gainers_mark.lists(tmp_path, CFG, last, names)
    assert list(got) == looks and got[looks[3]] is None
    assert got[last] == {"UP"} and got[looks[0]] == set()
    assert gainers_mark.lists(tmp_path, CFG, last, names - {"UP"})[last] == set()  # a fund


def test_the_note_is_on_top_of_the_push_the_card_and_the_report():
    note = gainers_mark.note("ep9m_pace", "A+", True)
    row = {"ticker": "X", "grade": "A+", "gainers_note": note, "gainers_1m": True,
           "heat_tag": "🔥 heat", "close": 10.0, "chg_pct": 5.0,
           "volume": 4e6, "proj_volume": 3e7}  # fmt: skip
    block = notify._block(row, "ep9m_pace", "am")
    assert note in block[1].text
    assert board_data.tags(row)[0] == note
    lines = board_data.why(row)["lines"]
    assert lines[0].startswith("1-month gainers: YES")
    assert sum("1-month gainers" in x for x in lines) == 1
    lines = gainers_mark.report_lines(
        {"ep9m_pace": pd.DataFrame([{**row, "ticker": "N", "gainers_1m": False,
                                     "gainers_note": gainers_mark.note("ep9m_pace", "A+", False)},
                                    row])},
        report.SCAN_LABELS,
    )  # fmt: skip
    assert lines[0].startswith("## 1-month gainers")
    assert "**X**" in lines[2] and "**N**" in lines[3]  # those on the list first
    assert gainers_mark.report_lines({"ep9m_pace": pd.DataFrame()}, {}) == []
