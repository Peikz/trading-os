"""Saved chart marks: trend lines and AVWAP anchors per ticker (synthetic data only)."""

import datetime as dt

import pytest

from trading_os import chart_marks

A = "".join(["C", "H", "Q"])


def test_saved_marks_follow_add_and_remove(tmp_path):
    line = chart_marks.add_line(tmp_path, A, dt.date(2026, 1, 5), 10, dt.date(2026, 1, 9), 11)
    chart_marks.add_anchor(tmp_path, A, dt.date(2026, 1, 6), "gap")
    marks = chart_marks.current(tmp_path, A)
    assert sorted(marks["kind"]) == ["anchor", "line"]
    chart_marks.remove(tmp_path, line)
    assert chart_marks.current(tmp_path, A)["kind"].tolist() == ["anchor"]
    assert chart_marks.current(tmp_path, "OTHER").empty


def pts(x0, y0, x1, y1, mark_id=None, past_end=False):
    return {"id": mark_id, "x0": x0, "y0": y0, "x1": x1, "y1": y1, "past_end": past_end}


def test_drawn_changes_find_new_moved_and_erased_lines():
    rendered = {
        "keep": pts("2026-01-05", 10, "2026-01-09", 11),
        "move": pts("2026-01-05", 12, "2026-01-09", 13),
        "gone": pts("2026-01-06", 9, "2026-01-08", 9.5),
    }
    shapes = [
        pts("2026-01-05", 10.00001, "2026-01-09", 11, "keep"),  # float noise: not a move
        pts("2026-01-06", 12, "2026-01-09", 13, "move"),
        pts("2026-01-05", 8, "2026-01-07", 8.5),  # new
        pts("2026-01-07", 8, "2026-01-07", 9),  # both ends on one day: no slope, ignored
    ]
    new, erased, moved = chart_marks.drawn_changes(rendered, shapes)
    assert [s["x1"] for s in new] == ["2026-01-07"]
    assert erased == ["gone"] and list(moved) == ["move"]


def test_apply_drawn_saves_once_per_change_and_keeps_name_and_extension(tmp_path):
    kept = chart_marks.add_line(tmp_path, A, "2026-01-05", 10, "2026-01-09", 11, "base", True)
    gone = chart_marks.add_line(tmp_path, A, "2026-01-06", 9, "2026-01-08", 9.5)
    saved = chart_marks.current(tmp_path, A)
    report = {
        "ticker": A.lower(),
        "rendered": {
            kept: pts("2026-01-05", 10, "2026-01-12", 12.75),  # drawn extended to today
            gone: pts("2026-01-06", 9, "2026-01-08", 9.5),
        },
        "shapes": [
            pts("2026-01-05", 10.5, "2026-01-12", 13, kept),  # moved
            pts("2026-01-06", 8, "2026-01-12", 9, past_end=True),  # drawn into the future
        ],
    }
    other = dict(report, ticker="OTHER")
    assert chart_marks.apply_drawn(tmp_path, A, other, saved) == {
        "added": 0,
        "removed": 0,
        "moved": 0,
    }
    done = chart_marks.apply_drawn(tmp_path, A, report, saved)
    assert done == {"added": 1, "removed": 1, "moved": 1}
    now = chart_marks.current(tmp_path, A).sort_values("y0")
    assert len(now) == 2 and kept not in set(now["mark_id"]) and gone not in set(now["mark_id"])
    drawn, moved = now.iloc[0], now.iloc[1]
    assert bool(drawn["extend"]) and drawn["label"] == ""
    assert moved["label"] == "base" and bool(moved["extend"]) and moved["y0"] == 10.5


def test_a_level_is_a_flat_line_that_persists_and_draws(tmp_path):
    import pandas as pd
    import pytest

    pytest.importorskip("plotly")  # the chart needs the app dependency group
    from trading_os import interactive_chart as ichart

    days = [d.date() for d in pd.bdate_range("2026-01-05", periods=30)]
    chart_marks.add_level(tmp_path, A, 12.5, days[5], days[20])
    chart_marks.add_line(tmp_path, A, days[5], 10, days[20], 11)
    marks = chart_marks.current(tmp_path, A)
    flat = [chart_marks.is_level(m) for m in marks.to_dict("records")]
    assert sorted(flat) == [False, True]
    level = marks[[chart_marks.is_level(m) for m in marks.to_dict("records")]].iloc[0]
    assert chart_marks.describe(level) == "Level 12.50"
    assert level["extend"]  # extended to the last bar
    labels = [d.isoformat() for d in days]
    shapes = ichart.line_shapes(days, labels, [level.to_dict()])
    assert len(shapes) == 1 and shapes[0]["y0"] == shapes[0]["y1"] == 12.5
    assert shapes[0]["x1"] == labels[-1]  # reaches the newest bar
    chart_marks.remove(tmp_path, level["mark_id"])  # and goes away like any line
    assert len(chart_marks.current(tmp_path, A)) == 1
    with pytest.raises(ValueError):
        chart_marks.add_level(tmp_path, A, 0, days[0], days[1])
    with pytest.raises(ValueError):
        chart_marks.add_level(tmp_path, A, 5, days[0], days[0])


D0, D1, D2 = dt.date(2026, 1, 5), dt.date(2026, 1, 9), dt.date(2026, 1, 12)
ID = "0123456789"


def test_a_drawing_is_saved_changed_deleted_and_brought_back_under_one_id(tmp_path):
    chart_marks.save_drawing(tmp_path, A, ID, "rect", [(D0, 10), (D1, 12)], "#26a69a")
    [d] = chart_marks.drawings(tmp_path, A)
    assert d["id"] == ID and d["tool"] == "rect" and d["colour"] == "#26a69a"
    assert d["points"] == [{"time": "2026-01-05", "price": 10.0}, {"time": "2026-01-09", "price": 12.0}]  # fmt: skip  # noqa: E501
    chart_marks.save_drawing(tmp_path, A, ID, "rect", [(D0, 10), (D2, 13)])
    [d] = chart_marks.drawings(tmp_path, A)
    assert d["points"][1] == {"time": "2026-01-12", "price": 13.0} and d["colour"] is None
    chart_marks.remove(tmp_path, ID)
    assert chart_marks.drawings(tmp_path, A) == []
    chart_marks.save_drawing(tmp_path, A, ID, "rect", [(D0, 10), (D2, 13)])
    assert len(chart_marks.drawings(tmp_path, A)) == 1
    assert len(list(chart_marks.folder(tmp_path).glob("*.parquet"))) == 4  # append-only


def test_a_trend_line_stays_a_line_and_old_lines_are_drawings(tmp_path):
    old = chart_marks.add_line(tmp_path, A, D0, 10, D1, 11, "base")
    chart_marks.add_anchor(tmp_path, A, D0)
    chart_marks.save_drawing(tmp_path, A, ID, "line", [(D0, 9), (D1, 10)], "#ef5350")
    marks = chart_marks.current(tmp_path, A)
    assert sorted(marks["kind"]) == ["anchor", "line", "line"]
    got = {d["id"]: d for d in chart_marks.drawings(tmp_path, A)}
    assert set(got) == {old, ID}
    assert got[old]["extend"] and got[old]["label"] == "base" and got[old]["colour"] is None
    assert not got[ID]["extend"] and got[ID]["colour"] == "#ef5350"


@pytest.mark.parametrize(
    ("mark_id", "tool", "points", "colour"),
    [
        (ID, "brush", [(D0, 10)], None),
        ("x", "hline", [(D0, 10)], None),
        (ID, "hline", [(D0, 10), (D1, 10)], None),
        (ID, "hline", [(D0, 0)], None),
        (ID, "hline", [(D0, float("nan"))], None),
        (ID, "ray", [(D0, 10), (D0, 11)], None),
        (ID, "hline", [(D0, 10)], "red"),
    ],
)
def test_a_drawing_that_is_not_whole_is_refused(tmp_path, mark_id, tool, points, colour):
    with pytest.raises(ValueError):
        chart_marks.save_drawing(tmp_path, A, mark_id, tool, points, colour)
    assert not chart_marks.folder(tmp_path).exists()


def test_an_id_belongs_to_one_stock_and_a_shape_is_named_in_the_list(tmp_path):
    chart_marks.save_drawing(tmp_path, A, ID, "hline", [(D0, 10)])
    with pytest.raises(ValueError, match="another stock"):
        chart_marks.save_drawing(tmp_path, "OTHER", ID, "hline", [(D0, 10)])
    chart_marks.save_drawing(tmp_path, A, "a" * 10, "fib", [(D0, 10), (D1, 12)])
    chart_marks.save_drawing(tmp_path, A, "b" * 10, "vline", [(D1, 12)])
    texts = [chart_marks.describe(m) for m in chart_marks.current(tmp_path, A).to_dict("records")]
    assert sorted(texts) == [
        "Fib retracement 2026-01-05 10.00 → 12.00",
        "Horizontal line 10.00",
        "Vertical line 2026-01-09",
    ]
