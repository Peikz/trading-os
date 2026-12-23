"""The second minute-bar job: made-up stocks, a made-up Alpaca, no network."""

import datetime as dt
from pathlib import Path

import pandas as pd
import pytest
import yaml

from tests.test_delisted_minutes import Http, Release, client, names_frame
from tests.workflow_steps import make_releases, needs_bash, run_step
from trading_os import delisted_minutes as dm
from trading_os import intraday_study as study
from trading_os import second_minutes as sm
from trading_os.config import load_config

D = dt.date
ROOT = Path(__file__).resolve().parents[1]
GONE = D(2020, 4, 16)
FLOW = "alpaca-second-minutes.yml"


class ManyHttp(Http):
    """Answers for every symbol of a request, not only for a single one."""

    def get(self, url, params, headers, timeout):
        answer = super().get(url, params, headers, timeout)
        if answer.ok and self.with_bars:
            (rows,) = answer._body["bars"].values()
            answer._body = {"bars": {s: rows for s in params["symbols"].split(",")}}
        return answer


def list_frame():
    rows = [
        ("QZGONE", D(2020, 2, 4), "day", GONE),
        ("QZGONE", D(2020, 2, 5), "day", GONE),
        ("QZHELDA", D(2020, 2, 4), "day", None),
        ("QZHELDB", D(2020, 2, 4), "day", None),
        ("QZHELDA", D(2020, 3, 10), "evening", None),
        ("QZHELDA", D(2020, 3, 10), "day5", None),
        ("QZHELDB", D(2020, 3, 11), "evening_of", None),
    ]
    return pd.DataFrame(rows, columns=sm.COLUMNS)


def saved(tmp_path, frame=None):
    ask, names = tmp_path / "ask.parquet", tmp_path / "names.parquet"
    (list_frame() if frame is None else frame).to_parquet(ask)
    names_frame().to_parquet(names)
    return ask, names


def plan(tmp_path, out=None):
    ask, keys = sm.read_list(*saved(tmp_path))
    return sm.make_plan(ask, keys, load_config(), study.asked(out or tmp_path / "none"))


def test_the_plan_by_hand(tmp_path, capsys):
    made = plan(tmp_path)
    assert [month for month, _, _ in made] == ["2020-03", "2020-02"]
    (_, march, _), (_, february, days) = made
    assert [r["kind"] for r in march] == ["day5", "evening", "evening_of"]
    ny = [pd.Timestamp(march[2][k]).tz_convert("America/New_York") for k in ("start", "end")]
    assert [f"{t:%m-%d %H:%M}" for t in ny] == ["03-11 16:00", "03-11 20:00"]
    # Two held stocks of one day share a request; the delisted one has its own for both days.
    assert [r.get("symbols") for r in february] == [["QZHELDA", "QZHELDB"], None]
    assert february[1]["key"] == "QZGONE" and len(february[1]["days"]) == 2
    assert len(days) == 4
    assert dm.count(made, sm.NAME) == {"stock_days": 7, "requests": 5, "pages": 5}
    assert capsys.readouterr().out.startswith("Second minutes: left to fetch 7 stock-days")


@pytest.mark.parametrize(
    "row",
    [
        ("QZHELDA", D(2020, 2, 4), "day", None),  # twice
        ("QZHELDC", D(2020, 2, 4), "night", None),  # an unknown kind
        ("QZGONE", D(2020, 3, 4), "day", None),  # delisted, marked as held
        ("QZGONE", D(2020, 3, 4), "day", D(2020, 4, 17)),  # another delisting day
        ("QZHELD", D(2020, 3, 4), "day", D(2021, 1, 5)),  # held, marked as delisted
        ("QZTWO@2020-03-20", D(2020, 3, 4), "day", None),  # a key without its day
    ],
)
def test_a_list_that_does_not_fit_is_refused(tmp_path, row):
    frame = pd.concat([list_frame(), pd.DataFrame([row], columns=sm.COLUMNS)])
    with pytest.raises(ValueError):
        sm.read_list(*saved(tmp_path, frame))


def test_a_full_batch_counts_all_its_stocks():
    window = {"timeframe": "1Min", "session_date": D(2020, 2, 4), "kind": "day"}
    start, end = (
        pd.Timestamp(f"2020-02-04 {t}", tz="America/New_York") for t in ("04:00", "16:00")
    )
    tickers = [f"QZ{k}" for k in range(120)]
    windows = pd.DataFrame(
        [{**window, "month": "2020-02", "tickers": tickers, "start": start, "end": end}]
    )
    ((requests_, done),) = sm.held_requests(windows, {(D(2020, 2, 4), "QZ0", "day")}).values()
    assert [len(r["symbols"]) for r in requests_] == [50, 50, 19] and len(done) == 119
    # 721 minutes a stock: 36,050 bars = 4 pages, twice, and 13,699 = 2 pages.
    assert dm.count([("2020-02", requests_, done)])["pages"] == 10


def test_a_strange_stock_in_the_answer_is_refused():
    class Keyed:
        def bars(self, *_):
            return pd.DataFrame({"ticker": ["QZOTHER"]})

    request = {"symbols": ["QZHELDA"], "timeframe": "1Min", "start": None, "end": None}
    with pytest.raises(ValueError, match="not asked for"):
        sm.ask_any(Keyed(), request)


def run_main(tmp_path, monkeypatch, mode, check=lambda: None):
    monkeypatch.setenv("ALPACA_API_KEY_ID", "k")
    monkeypatch.setenv("ALPACA_API_SECRET_KEY", "s")
    release, http, tags = Release(), ManyHttp(), []
    monkeypatch.setattr(
        "trading_os.headlines.gh_upload", lambda repo, tag: tags.append(tag) or release
    )
    monkeypatch.setattr(dm, "stopper", lambda minutes: check)
    monkeypatch.setattr(dm, "StoppingClient", lambda key, secret, stop: client(http, stop))
    ask, names = saved(tmp_path)
    args = [mode, "--ask", ask, "--names", names, "--out", tmp_path / "out", "--repo", "o/data"]
    code = sm.main([str(a) for a in args])
    assert set(tags) <= {sm.RELEASE}
    return code, release, http


def test_fetch_to_the_end_and_again(tmp_path, monkeypatch, capsys):
    code, release, http = run_main(tmp_path, monkeypatch, "fetch")
    assert code == 0 and len(http.calls) == 5
    assert release.names[-1] == sm.DONE and len(release.names) == 5  # two months, two files each
    assert all(n.startswith("second_") for n in release.names)
    bars = pd.concat(f for n, f in release.rows.items() if "ask" not in n and n != sm.DONE)
    got = set(bars[["ticker", "session_date", "kind"]].itertuples(index=False, name=None))
    assert ("QZGONE", D(2020, 2, 5), "day") in got and ("QZHELDB", D(2020, 2, 4), "day") in got
    # Only the delisted stock is asked for as it was named then.
    asof = {c["symbols"]: c.get("asof") for c in http.calls}
    assert asof["QZGONE"] == "2020-04-15" and asof["QZHELDA,QZHELDB"] is None
    assert release.rows[sm.DONE]["stock_days"].tolist() == [7]
    code, release, http = run_main(tmp_path, monkeypatch, "fetch")
    assert code == 0 and http.calls == [] and release.names == [sm.DONE]
    out = capsys.readouterr().out
    assert "Second minutes: everything is fetched" in out
    assert not any(word in out for word in ("QZ", "2020-0", "http", "7.5"))


def test_the_daily_pause_stops_it_without_a_request(tmp_path, monkeypatch, capsys):
    def paused():
        raise dm.Stop("paused")

    code, release, http = run_main(tmp_path, monkeypatch, "fetch", paused)
    assert code == 0 and http.calls == [] and release.names == []
    assert "7 stock-days left" in capsys.readouterr().out


def test_count_asks_and_uploads_nothing(tmp_path, monkeypatch):
    code, release, http = run_main(tmp_path, monkeypatch, "count")
    assert code == 0 and http.calls == [] and release.names == []


def test_the_workflow_starts_by_hand_only():
    flow = yaml.safe_load((ROOT / ".github/workflows" / FLOW).read_text(encoding="utf-8"))
    assert list(flow[True]) == ["workflow_dispatch"]
    assert flow["concurrency"] == {"group": "alpaca-raw", "cancel-in-progress": False}
    assert flow["jobs"]["minutes"]["env"]["RELEASE"] == sm.RELEASE
    assert sm.RELEASE not in ("intraday-minutes", dm.RELEASE)
    assert "alpaca-second-minutes" not in (ROOT / "config/runs.yaml").read_text(encoding="utf-8")


@needs_bash
def test_the_first_step(tmp_path):
    def step(mode):
        env = {"REPO": "owner/data", "RELEASE": sm.RELEASE, "MODE": mode}
        return run_step(FLOW, "Stock-days wanted", tmp_path, env)

    root = make_releases(
        tmp_path,
        {
            "research-inputs": {"second_fetch.parquet": b"list"},
            "bars-alpaca-delisted": {"names.parquet": b"names"},
            dm.RELEASE: {"delisted_2020-01_1.parquet": b"x"},
        },
    )
    assert step("count").returncode == 0
    done = step("fetch")  # the big fetch has no end mark yet
    assert done.returncode == 1 and "not finished" in done.stdout
    assert not (root / sm.RELEASE).exists()
    (root / dm.RELEASE / dm.DONE).write_bytes(b"d")
    assert step("fetch").returncode == 0 and (root / sm.RELEASE).is_dir()
    for name in ("second_2020-01_1.parquet", "second_2020-01_1.asked.parquet"):
        (root / sm.RELEASE / name).write_bytes(b"x")
    done = step("fetch")
    assert done.returncode == 0 and "already there: 1" in done.stdout
    (root / "public").touch()
    done = step("fetch")
    assert done.returncode == 1 and "not private" in done.stdout
