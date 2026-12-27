"""The Chart's group view, by hand on a small made-up industry."""

import datetime as dt

import pandas as pd
import pytest

from trading_os import groups, remote_data

A, B, C, D, E = ("".join([x, "Z", "Q", x]) for x in "WXYVU")


def universe():
    return pd.DataFrame(
        {
            "ticker": [A, B, C, D, E],
            "industry": ["Chips", "Chips", "Chips", "Chips", "Banks"],
            "sector": ["Tech", "Tech", "Tech", "Tech", "Finance"],
            "session_date": dt.date(2026, 12, 24),
            "industry_rank": [4.0] * 4 + [float("nan")],
            "industry_of": [112.0] * 5,
            "rs_pct": [80.0, 95.0, 60.0, float("nan"), 50.0],
            "chg_pct": [1.0, 3.0, -1.0, 2.0, 0.0],
            "ret_22": [10.0, 20.0, 0.0, 30.0, 1.0],
            "ret_63": [5.0, 5.0, 5.0, 9.0, 1.0],
            "market_cap": [9e9, 2e9, 3e9, 1e9, 5e9],
        }
    )


def test_the_table_ranks_the_industry_and_gives_its_medians():
    out = groups.table(universe(), A)
    assert (out["industry"], out["sector"], out["session"]) == ("Chips", "Tech", "2026-12-24")
    assert (out["rank"], out["rank_of"]) == (4, 112)
    assert (out["place"], out["place_of"]) == (2, 3)  # the one without an RS has no place
    assert [r["ticker"] for r in out["rows"]] == [B, A, C]
    assert out["industry_moves"] == {"stocks": 4, "chg_pct": 1.5, "ret_22": 15.0, "ret_63": 5.0}


def test_a_stock_outside_the_top_is_still_in_the_table(monkeypatch):
    monkeypatch.setattr(groups, "SHOWN", 1)
    assert [(r["ticker"], r["place"]) for r in groups.table(universe(), C)["rows"]] == [
        (B, 1),
        (C, 3),
    ]


def test_no_group_is_said_and_not_an_error():
    out = groups.table(universe(), "QZZQ")
    assert out["industry"] is None and out["rows"] == []
    assert groups.table(pd.DataFrame(columns=["ticker"]), A)["rows"] == []
    assert groups.others(universe(), E) == (None, [])  # alone in its industry and its sector


def test_the_line_is_of_the_other_stocks_the_biggest_first():
    assert groups.others(universe(), A) == ("Chips", [C, B, D])


def test_the_average_day_by_hand():
    closes = pd.DataFrame({A: [10, 11, 11], B: [20, 20, None], C: [None, 5, 6.0]})
    # Day 2: +10 % and 0 % is +5 %. Day 3: 0 % and +20 % is +10 %; B has no close
    assert groups.average(closes).tolist() == pytest.approx([100, 105, 115.5])


@pytest.fixture
def bars(tmp_path, monkeypatch):
    """The three other stocks' bars in the cache, and nothing to ask GitHub."""
    folder = tmp_path / "bars-2y"
    folder.mkdir()
    days = [dt.date(2026, 12, 22), dt.date(2026, 12, 23)]
    for t, last in ((B, 22.0), (C, 11.0), (D, 13.0)):
        one = pd.DataFrame({"ticker": t, "session_date": days, "close": [last / 1.1, last]})
        one.to_parquet(folder / f"bars_2y_2026-12-24_{t[0]}.parquet")
    monkeypatch.setattr(remote_data, "CACHE", tmp_path)
    monkeypatch.setattr(remote_data, "names", lambda *a: [])
    groups._lines.clear()
    return tmp_path


def test_the_line_reads_the_bars_it_has(bars):
    name, line = groups.line(bars, universe(), A)
    assert name == "Chips"
    assert line["close"].tolist() == pytest.approx([100, 110])
    assert (line["open"] == line["close"]).all()


def test_a_new_mornings_bars_are_fetched_in_the_background(bars, monkeypatch):
    asked = []
    names = [f"bars_2y_2026-12-25_{t[0]}.parquet" for t in (B, C, D)]
    monkeypatch.setattr(remote_data, "names", lambda *a: names)
    monkeypatch.setattr(remote_data, "repo_of", lambda d: "someone/data")
    monkeypatch.setattr(groups, "_fetch_later", asked.append)
    with pytest.raises(groups.Waiting):
        groups.line(bars, universe(), A)
    assert asked == ["someone/data"]
