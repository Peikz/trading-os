"""The Chart's replay: the chart as it was at a past day's close, with nothing later in it."""

import datetime as dt
import json

import pandas as pd
import pytest

pytest.importorskip("fastapi")

from tests.test_api import A  # noqa: E402
from tests.test_api import data as base_data  # noqa: E402, F401
from tests.test_api_2b import client, config  # noqa: E402, F401
from tests.test_api_pages import data  # noqa: E402, F401
from trading_os import chart_view  # noqa: E402

D = dt.date


def bars(days) -> pd.DataFrame:
    n = range(1, len(days) + 1)
    return pd.DataFrame(
        {
            "session_date": list(days),
            "open": [10.0 + i for i in n],
            "high": [11.0 + i for i in n],
            "low": [9.0 + i for i in n],
            "close": [10.5 + i for i in n],
            "volume": [100.0 * i for i in n],
        }
    )


# Mon 1 June - Fri 12 June 2026, without Wed 10 (a day off)
TWO_WEEKS = [D(2026, 6, d) for d in (1, 2, 3, 4, 5, 8, 9, 11, 12)]


def test_a_daily_step_is_a_session():
    cut, at = chart_view.replay_at(bars(TWO_WEEKS), D(2026, 6, 9))
    assert list(cut["session_date"]) == TWO_WEEKS[:7]
    assert at == {"day": "2026-06-09", "prev": "2026-06-08", "next": "2026-06-11", "left": 2,
                  "days": None}  # fmt: skip


def test_a_day_without_trading_gives_the_session_before():
    assert chart_view.replay_at(bars(TWO_WEEKS), D(2026, 6, 10))[1]["day"] == "2026-06-09"


def test_a_weekly_step_goes_to_the_weeks_last_session():
    cut, at = chart_view.replay_at(bars(TWO_WEEKS), D(2026, 6, 5), "Weekly")
    assert (at["prev"], at["next"], at["left"]) == (None, "2026-06-12", 4)
    assert [d["time"] for d in at["days"]] == [str(d) for d in TWO_WEEKS[:5]]
    # From the middle of a week: first the rest of it, back to the end of the week before
    _, mid = chart_view.replay_at(bars(TWO_WEEKS), D(2026, 6, 8), "Weekly")
    assert (mid["prev"], mid["next"]) == ("2026-06-05", "2026-06-12")


def test_a_monthly_step_and_both_ends():
    days = [D(2026, 5, 28), D(2026, 5, 29), D(2026, 6, 1), D(2026, 6, 30), D(2026, 7, 1)]
    _, at = chart_view.replay_at(bars(days), D(2026, 5, 29), "Monthly")
    assert (at["prev"], at["next"]) == (None, "2026-06-30")
    _, end = chart_view.replay_at(bars(days), D(2027, 1, 1))
    assert (end["day"], end["next"], end["left"]) == ("2026-07-01", None, 0)
    with pytest.raises(ValueError):
        chart_view.replay_at(bars(days), D(2020, 1, 1))


def test_nothing_after_the_day_is_in_the_answer(client):  # noqa: F811
    for date, side in (("2026-06-10", "buy"), ("2026-06-24", "sell")):
        fill = {"date": date, "ticker": A, "side": side, "shares": 10, "price": 11.0}
        client.post("/api/journal/fills", json=fill)
    client.post(f"/api/chart/{A}/anchors", json={"day": "2026-06-03", "label": "early"})
    client.post(f"/api/chart/{A}/anchors", json={"day": "2026-06-25", "label": "late"})
    url = f"/api/chart/{A}?lines=MA10&pane=rsi&formula=C%3E1&anchors=highest%20high,lowest%20low"
    full = client.get(url).json()
    assert full["replay"] is None
    for timeframe in ("Daily", "Weekly", "Monthly"):
        out = client.get(f"{url}&timeframe={timeframe}&until=2026-06-17").json()
        assert out["replay"]["day"] == "2026-06-17"
        next_day = out["replay"].pop("next")
        assert next_day > "2026-06-17"
        days = [x for x in json.dumps(out).replace('"', " ").split() if x.startswith("2026-")]
        assert days and max(days) <= "2026-06-17"
        assert out["levels"] == [] and "late" not in json.dumps(out)
        assert [m["text"] for m in out["markers"] if "11.00" in m["text"]] == ["buy 11.00"]
    # The lines are the ones of that day: the same as on the whole chart up to it
    daily = client.get(f"{url}&until=2026-06-17").json()
    n = len(daily["candles"])
    assert daily["candles"] == full["candles"][:n]
    assert daily["lines"][0]["pts"] == full["lines"][0]["pts"][: len(daily["lines"][0]["pts"])]
    assert daily["panes"][0]["values"] == full["panes"][0]["values"][:n]


def test_steps_read_the_bars_once(client, monkeypatch):  # noqa: F811
    asked = []
    real = chart_view.bars
    monkeypatch.setattr(chart_view, "bars", lambda *a, **k: asked.append(a) or real(*a, **k))
    for day in ("2026-06-16", "2026-06-17", "2026-06-18"):
        assert client.get(f"/api/chart/{A}?until={day}").status_code == 200
    assert len(asked) == 1
    client.get(f"/api/chart/{A}")  # outside a replay the bars are read again, with today's
    assert len(asked) == 2


def test_too_far_back_says_so(client):  # noqa: F811
    r = client.get(f"/api/chart/{A}?until=2001-01-01")
    assert r.status_code == 400 and "far back" in r.json()["detail"]
