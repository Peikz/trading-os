import math

import pandas as pd

from trading_os import board_data, sales_note


def test_p1_needs_both_quarters_at_the_minimum():
    assert sales_note.p1(45.0, 52.0)  # both over
    assert not sales_note.p1(45.0, 20.0)  # one under
    assert not sales_note.p1(20.0, 45.0)
    assert sales_note.p1(39.0, 39.0)  # the edge counts
    assert not sales_note.p1(38.99, 60.0)
    assert not sales_note.p1(60.0, math.nan)  # a missing quarter
    assert not sales_note.p1(None, 60.0)


def test_attach_stores_the_values_and_the_flag_on_ep_scans_only():
    hits = pd.DataFrame(
        {
            "ticker": ["A", "B", "C"],
            "ctx_rev_growth_q": [40.0, 40.0, 40.0],
            "ctx_rev_growth_q_prev": [39.0, 38.0, None],
        }
    )
    out = sales_note.attach({"ep_am": hits, "ep_ah": hits, "ep9m_pace": hits, "ma_surf": hits})
    got = out["ep_am"]
    assert list(got["magna_p1"]) == [True, False, False]
    assert list(got["rev_yoy_q0"]) == [40.0, 40.0, 40.0]
    assert got["rev_yoy_q1"].iloc[:2].tolist() == [39.0, 38.0] and math.isnan(
        got["rev_yoy_q1"].iloc[2]
    )
    assert "magna_p1" in out["ep_ah"] and "magna_p1" in out["ep9m_pace"]
    assert "magna_p1" not in out["ma_surf"]  # not an EP setup


def test_attach_leaves_frames_without_growth_alone():
    bare = pd.DataFrame({"ticker": ["A"]})
    out = sales_note.attach({"ep_am": bare, "ep_ah": pd.DataFrame()})
    assert "magna_p1" not in out["ep_am"]


def test_card_tag_only_when_p1_and_an_ep_setup():
    assert sales_note.card_tag({"scan": "ep_am", "magna_p1": True}) == sales_note.TAG
    assert sales_note.card_tag({"scan": "ep_am", "magna_p1": False}) is None
    assert sales_note.card_tag({"scan": "ep_am"}) is None
    assert sales_note.card_tag({"scan": "ma_surf", "magna_p1": True}) is None
    assert sales_note.card_tag({"scan": "ep_ah", "magna_p1": float("nan")}) is None
    assert sales_note.TAG in board_data.tags({"scan": "ep9m_pace", "magna_p1": True})
    assert sales_note.TAG not in board_data.tags({"scan": "ep9m_pace", "magna_p1": False})
