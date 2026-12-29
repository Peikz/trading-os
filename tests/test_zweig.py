"""The Zweig breadth thrust note (`zweig`)."""

import datetime as dt

import pandas as pd
import pytest

from trading_os import board_data, clock, history, job, zweig
from trading_os.config import load_config

SESSION = dt.date(2026, 12, 24)


def test_average_is_a_ten_day_exponential_average():
    # alpha 2/11: 0.5, then 0.5 + (0.61 - 0.5) * 2/11 = 0.52; the hole is skipped
    avg = zweig.average(pd.Series([0.5, float("nan"), 0.61]))
    assert list(avg) == pytest.approx([0.5, 0.52])


def test_share_needs_enough_issues():
    assert zweig.share(600, 400) == pytest.approx(0.6)
    assert zweig.share(300, 100) != zweig.share(300, 100)  # NaN


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ([0.5, 0.39, *[0.5] * 9, 0.62], ("signal", 0, None)),  # the 10th session after: in time
        ([0.5, 0.39, *[0.5] * 10, 0.62], ("quiet", None, None)),  # the 11th: too late
        ([0.5, 0.39, 0.5, 0.615], ("watching", None, 8)),  # on the line is not over it
        ([0.5, 0.39, 0.62, 0.63, 0.6], ("signal", 2, None)),  # counted from the first close over
        ([0.5, 0.39], ("watching", None, 10)),
        ([0.5, 0.39, *[0.5] * 10], ("quiet", None, None)),
        ([0.39, 0.62, *[0.5] * 63], ("signal", 63, None)),
        ([0.39, 0.62, *[0.5] * 64], ("quiet", None, None)),
    ],
)
def test_state(values, expected):
    out = zweig.state(pd.Series(values))
    assert (out["zweig_state"], out["zweig_day"], out["zweig_left"]) == expected


def _repo(tmp_path, cfg, rising):
    """A data repo with 1,000 NYSE issues; rising(i) of them rise on day i, the rest fall."""
    names = [f"N{i}" for i in range(1000)]
    listed = pd.DataFrame({"ticker": [*names, "QQQQ"]})
    listed["primary_exchange"] = ["XNYS"] * 1000 + ["XNAS"]
    path = tmp_path / zweig.TICKERS
    path.parent.mkdir(parents=True)
    listed.to_parquet(path)
    close = pd.Series(100.0, index=names)
    days = clock.sessions_back(cfg.schedule, SESSION, zweig.AFTER + zweig.WARM_UP + 2)
    for i, day in enumerate(days[:-1]):
        up = rising(len(days) - 1 - i)
        close = close + [1.0 if k < up else -0.5 for k in range(1000)]
        bars = pd.DataFrame({"ticker": [*names, "QQQQ"], "close": [*close, 1.0 + i]})
        file = history.bars_path(tmp_path, "massive", day)
        file.parent.mkdir(parents=True, exist_ok=True)
        bars.to_parquet(file)
    return days


def test_today_from_bars_and_the_two_counts(tmp_path):
    cfg = load_config()
    # falling hard up to 4 sessions ago, then rising: the average is under 40 % 4 sessions ago
    _repo(tmp_path, cfg, lambda ago: 300 if ago >= 4 else 600)
    row = zweig.today(tmp_path, cfg, SESSION, 1200, 800)
    # 0.3 for long, then four days at 0.6: 0.6 - 0.3 * (9/11)^n; under 0.4 after two of them
    assert row["zweig_avg"] == pytest.approx(0.6 - 0.3 * (9 / 11) ** 4)
    assert (row["zweig_state"], row["zweig_left"]) == ("watching", 8)
    assert row["zweig_until"] == dt.date(2027, 1, 7)  # Christmas and New Year's Day are closed
    assert zweig.short_line(row) == ["📈 Zweig 46.6 %, needs 61.5 % by 7 Jan"]
    assert zweig.reason(row)["level"] == "amber"


def test_missing_bars_leave_it_out(tmp_path):
    cfg = load_config()
    days = _repo(tmp_path, cfg, lambda ago: 500)
    for day in days[-6:-3]:
        history.bars_path(tmp_path, "massive", day).unlink()
    with pytest.raises(ValueError, match="bars missing"):
        zweig.today(tmp_path, cfg, SESSION, 1200, 800)


def test_job_goes_on_without_the_count(monkeypatch, tmp_path):
    def broken(rising):
        raise OSError

    monkeypatch.setattr(job.tv, "count_nyse", broken)
    assert job._zweig(tmp_path, load_config(), SESSION) == {}


SIGNAL = {"zweig_avg": 0.62, "zweig_state": "signal", "zweig_day": 12.0, "zweig_until": None}
QUIET = {"zweig_avg": 0.5, "zweig_state": "quiet", "zweig_day": float("nan")}


def test_words_in_the_push_and_on_the_dashboard():
    assert "day 12 of 63" in zweig.short_line(SIGNAL)[0]
    assert "a note only" in zweig.short_line(SIGNAL)[0]
    assert zweig.short_line(QUIET) == zweig.short_line({}) == zweig.short_line(None) == []
    assert ("Zweig thrust", "50.0 %, quiet", None) in board_data.tiles(QUIET, None, None)
    assert all(t[0] != "Zweig thrust" for t in board_data.tiles({}, None, None))  # an old row
    mood = board_data.market_mood({**SIGNAL, "qqq_light": "RED"}, None, None)
    plain = board_data.market_mood({"qqq_light": "RED"}, None, None)
    assert mood["reasons"][-1]["level"] == "green"
    assert (mood["word"], mood["level"]) == (plain["word"], plain["level"])  # never the word


def test_the_mark_on_our_setups_only():
    hits = pd.DataFrame({"ticker": ["AAA", "BBB"]})
    out = zweig.attach({"ep_am": hits, "mb_up": hits}, SIGNAL)
    assert out["ep_am"]["zweig_day"].tolist() == [12, 12]
    assert "zweig_day" not in out["mb_up"]
    assert zweig.attach({"ep_am": hits}, QUIET)["ep_am"]["zweig_day"].isna().all()
    assert "zweig_day" not in zweig.attach({"ep_am": hits}, None)["ep_am"]
