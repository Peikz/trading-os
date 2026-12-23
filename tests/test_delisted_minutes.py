"""The minute-bar job of the delisted stocks: made-up stocks, a made-up Alpaca, no network."""

import datetime as dt
from pathlib import Path

import pandas as pd
import pytest
import requests
import yaml

from tests.workflow_steps import make_releases, needs_bash, run_step, tar_gz
from trading_os import delisted_minutes as dm
from trading_os import intraday_study as study
from trading_os.config import load_config
from trading_os.keyed_bars import plan_months

D = dt.date
CLIENT = dm.StoppingClient  # tests of `main` put another one in its place
ROOT = Path(__file__).resolve().parents[1]
KEYS = {"QZGONE": D(2020, 4, 16), "QZTWO@2020-03-20": D(2020, 3, 20)}
SECRETS = ("QZ", "2020-0", "http", "key", "7.5")  # never in the public log
DAYS = [D(2020, 2, 4), D(2020, 2, 5), D(2020, 3, 10), D(2020, 4, 14)]


class Answer:
    def __init__(self, body=None, code=200):
        self._body, self.status_code, self.ok = body, code, code < 400

    def json(self):
        return self._body


class Http:
    """One bar at 09:30 New York on every asked weekday. `faults`: call number -> what happens."""

    def __init__(self, faults=None, bars=True):
        self.calls, self.faults, self.with_bars = [], faults or {}, bars

    def get(self, url, params, headers, timeout):
        self.calls.append(dict(params))
        fault = self.faults.get(len(self.calls))
        if isinstance(fault, Exception):
            raise fault
        if fault:
            return Answer(code=fault)
        days = pd.bdate_range(params["start"][:10], params["end"][:10])
        times = [(d + pd.Timedelta("9h30min")).tz_localize("America/New_York") for d in days]
        rows = [
            {"t": t.tz_convert("UTC").isoformat(), "o": 7.5, "h": 8, "l": 7, "c": 7.5, "v": 10}
            for t in times
        ]
        return Answer({"bars": {params["symbols"]: rows} if self.with_bars else {}})


def ask_frame():
    rows = [(k, d, "gap") for k, gone in KEYS.items() for d in DAYS if d < gone]
    rows.append(("QZGONE", D(2020, 3, 11), "next_day"))
    return pd.DataFrame(rows, columns=["ticker", "session_date", "group"])


def names_frame():
    rows = [
        ("QZGONE@2020-04-16", "QZGONE", "2020-04-16", "new"),
        ("QZTWO@2020-03-20", "QZTWO", "2020-03-20", "new"),
        ("QZTWO@2024-01-05", "QZTWO", "2024-01-05", "new"),
        ("QZHELD@2021-01-05", "QZHELD", "2021-01-05", "already_held"),
    ]
    return pd.DataFrame(rows, columns=["series_id", "ticker", "delisted", "verdict"])


def plan(out, ask=None):
    windows = dm.windows_of(ask_frame() if ask is None else ask, load_config())
    return list(plan_months(windows, KEYS, study.asked(out)))


def client(http, check=lambda: None, waits=None):
    sleep = (waits if waits is not None else []).append
    return CLIENT("k", "s", check, session=http, sleep=sleep, clock=lambda: 0.0)


class Release:
    def __init__(self):
        self.names, self.rows = [], {}

    def __call__(self, path):
        self.names.append(path.name)
        self.rows[path.name] = pd.read_parquet(path)


def at(text):
    return lambda: pd.Timestamp(text, tz="Europe/Copenhagen").to_pydatetime()


@pytest.mark.parametrize(
    ("moment", "paused"),
    [
        ("2026-12-28 12:59:59", False),
        ("2026-12-28 13:00", True),
        ("2026-12-28 21:59:59", True),
        ("2026-12-28 22:00", False),
        ("2026-07-06 13:00", True),  # summer time: 11:00 UTC
        ("2026-07-06 12:59", False),
    ],
)
def test_the_daily_pause_is_danish_time(moment, paused):
    check = dm.stopper(300, at(moment))
    if paused:
        with pytest.raises(dm.Stop, match="13:00 to 22:00"):
            check()
    else:
        check()


def test_the_time_limit():
    now = [100.0]
    check = dm.stopper(5, at("2026-12-28 02:00"), lambda: now[0])
    now[0] = 399.0
    check()
    now[0] = 400.0
    with pytest.raises(dm.Stop, match="time limit"):
        check()


def test_eighty_requests_a_minute():
    waits = []
    c = client(Http(), waits=waits)
    for _ in range(3):
        c.bars(["QZGONE"], "1Min", dt.datetime(2020, 2, 4), dt.datetime(2020, 2, 5))
    assert waits == [0.75, 0.75]


def test_fetch_writes_only_delisted_files_and_resumes(tmp_path, capsys):
    held = tmp_path / "2020-03_20261020101010.parquet"
    held.write_bytes(b"held stocks")
    http, release = Http(), Release()
    assert dm.fetch(client(http), plan(tmp_path), KEYS, tmp_path, release) == 0
    assert len(release.names) == 6 and all(n.startswith("delisted_2020-0") for n in release.names)
    # Newest month first, and each month's bars before the list that says they are there.
    months = ["2020-04", "2020-03", "2020-02"]
    assert [n[9:16] for n in release.names[::2]] == months == [n[9:16] for n in release.names[1::2]]
    assert [n.endswith(".asked.parquet") for n in release.names] == [False, True] * 3
    assert held.read_bytes() == b"held stocks"
    asofs = {(c["symbols"], c["asof"]) for c in http.calls}
    assert asofs == {("QZGONE", "2020-04-15"), ("QZTWO", "2020-03-19")}
    bars = pd.concat(f for n, f in release.rows.items() if not n.endswith(".asked.parquet"))
    assert set(bars["ticker"]) == set(KEYS)
    log = capsys.readouterr().out
    assert "3 of 3" in log and not any(word in log for word in SECRETS)
    # Only the lists stay on disk; a second run finds nothing to do.
    assert plan(tmp_path) == []


def test_a_stop_drops_the_month_in_progress_and_the_next_run_goes_on(tmp_path, capsys):
    calls = []

    def check():
        calls.append(1)
        if len(calls) > 2:
            raise dm.Stop("paused from 13:00 to 22:00 Danish time, start the job again after 22:00")

    http, release = Http(), Release()
    assert dm.fetch(client(http, check), plan(tmp_path), KEYS, tmp_path, release) == 0
    assert len(http.calls) == 2  # April is one request; March stopped after its first
    assert [n[9:16] for n in release.names] == ["2020-04"] * 2
    log = capsys.readouterr().out
    assert "::warning::Delisted minutes: 7 stock-days left: paused from 13:00" in log
    assert [month for month, _, _ in plan(tmp_path)] == ["2020-03", "2020-02"]


def test_no_request_at_all_inside_the_pause(tmp_path):
    http, release = Http(), Release()
    c = client(http, dm.stopper(300, at("2026-12-28 15:30")))
    assert dm.fetch(c, plan(tmp_path), KEYS, tmp_path, release) == 0
    assert http.calls == [] and release.names == []


def test_a_server_error_is_tried_again(tmp_path):
    waits = []
    http = Http({1: 502, 2: requests.ConnectionError("http://secret")})
    c = client(http, waits=waits)
    assert dm.fetch(c, plan(tmp_path), KEYS, tmp_path, Release()) == 0
    assert 15 in waits and 30 in waits


def test_iex_bars_are_never_saved(tmp_path, capsys):
    http, release = Http({1: 403}), Release()
    assert dm.fetch(client(http), plan(tmp_path), KEYS, tmp_path, release) == 1
    assert release.names == [] and all(c["feed"] == "sip" for c in http.calls)
    log = capsys.readouterr().out
    assert "stopped at 1 of 3 (SipRefused)" in log and "8 stock-days left" in log


def test_an_upload_that_fails_stops_the_run(tmp_path, capsys):
    def upload(path):
        raise RuntimeError("secret text")

    assert dm.fetch(client(Http()), plan(tmp_path), KEYS, tmp_path, upload) == 1
    log = capsys.readouterr().out
    assert "RuntimeError" in log and "secret text" not in log


def test_a_month_without_any_bars_is_a_fault(tmp_path, monkeypatch):
    release = Release()
    assert dm.fetch(client(Http(bars=False)), plan(tmp_path), KEYS, tmp_path, release) == 0
    assert len(release.names) == 6  # a few thin names may well have none
    monkeypatch.setattr(dm, "SILENT", 1)
    empty = tmp_path / "again"
    empty.mkdir()
    again = Release()
    assert dm.fetch(client(Http(bars=False)), plan(empty), KEYS, empty, again) == 1
    assert again.names == []


def test_keys_come_from_the_new_names_only(tmp_path):
    names = tmp_path / "names.parquet"
    names_frame().to_parquet(names)
    assert dm.keys_of(ask_frame(), names) == KEYS
    for bad in ("QZHELD", "QZTWO", "QZNONE", "QZTWO@2020-03-21"):  # held, two companies, unknown
        with pytest.raises(ValueError):
            dm.keys_of(pd.DataFrame({"ticker": [bad]}), names)


def test_an_unknown_group_is_refused(tmp_path):
    path = tmp_path / "ask.parquet"
    ask_frame().assign(group="other").to_parquet(path)
    with pytest.raises(ValueError):
        dm.read_ask(path)


def test_count_by_hand(tmp_path, capsys):
    # QZGONE: 5 days, of which 10 and 11 March are 1- and 5-minute bars, so 4 requests in three
    # months; QZTWO: 3 days in 2 requests. 4 and 5 February: 20:00-04:00 apart, one request.
    got = dm.count(plan(tmp_path))
    assert got == {"stock_days": 8, "requests": 6, "pages": 6}
    log = capsys.readouterr().out
    assert "8 stock-days in 3 months: 6 requests, at most 6" in log


def run_main(tmp_path, monkeypatch, mode):
    monkeypatch.setenv("ALPACA_API_KEY_ID", "k")
    monkeypatch.setenv("ALPACA_API_SECRET_KEY", "s")
    release, http = Release(), Http()
    monkeypatch.setattr(dm, "gh_upload", lambda repo, tag: release if tag == dm.RELEASE else None)
    monkeypatch.setattr(dm, "stopper", lambda minutes: lambda: None)
    c = client(http)
    monkeypatch.setattr(dm, "StoppingClient", lambda key, secret, check: c)
    ask_frame().to_parquet(tmp_path / "ask.parquet")
    names_frame().to_parquet(tmp_path / "names.parquet")
    files = ["--ask", tmp_path / "ask.parquet", "--names", tmp_path / "names.parquet"]
    args = [mode, *files, "--out", tmp_path / "out", "--repo", "owner/data"]
    return dm.main([str(a) for a in args]), release, http


def test_main_marks_a_finished_fetch(tmp_path, monkeypatch, capsys):
    code, release, http = run_main(tmp_path, monkeypatch, "fetch")
    assert code == 0 and http.calls and release.names[-1] == dm.DONE
    assert release.rows[dm.DONE]["stock_days"].tolist() == [8]
    # Started again, it only writes the mark once more.
    code, release, http = run_main(tmp_path, monkeypatch, "fetch")
    assert code == 0 and http.calls == [] and release.names == [dm.DONE]
    assert not any(word in capsys.readouterr().out for word in SECRETS)


def test_main_leaves_no_mark_after_a_stop(tmp_path, monkeypatch):
    monkeypatch.setattr(dm, "fetch", lambda *a: 0)
    code, release, _ = run_main(tmp_path, monkeypatch, "fetch")
    assert code == 0 and release.names == []


def test_count_asks_and_uploads_nothing(tmp_path, monkeypatch):
    code, release, http = run_main(tmp_path, monkeypatch, "count")
    assert code == 0 and release.names == [] and http.calls == []


def test_the_workflow_starts_by_hand_only():
    text = (ROOT / ".github/workflows/alpaca-delisted-minutes.yml").read_text(encoding="utf-8")
    flow = yaml.safe_load(text)
    assert list(flow[True]) == ["workflow_dispatch"]  # YAML reads the key `on` as true
    assert flow["concurrency"] == {"group": "alpaca-raw", "cancel-in-progress": False}
    env = flow["jobs"]["minutes"]["env"]
    assert env["RELEASE"] == dm.RELEASE != "intraday-minutes"
    runs = (ROOT / "config/runs.yaml").read_text(encoding="utf-8")
    assert "alpaca-delisted-minutes" not in runs


# --------------------------------------------------- the workflow's own first step, on a fake gh


def first_step(tmp_path, mode="fetch", ask_run=""):
    env = {"REPO": "owner/data", "RELEASE": dm.RELEASE, "MODE": mode, "ASK_RUN": ask_run}
    return run_step("alpaca-delisted-minutes.yml", "Stock-days wanted", tmp_path, env)


def ask_archives():
    return {
        f"rebuild-daily-{n}.tar.gz": tar_gz({"./ask-new/ask_minutes.parquet": f"ask {n}".encode()})
        for n in (111111111, 222222222)
    } | {"rebuild-table-333333333.tar.gz": b"other"}


@needs_bash
def test_the_first_run_makes_a_private_release_of_its_own(tmp_path):
    daily = {"names.parquet": b"names"}
    root = make_releases(tmp_path, {"research-runs": ask_archives(), "bars-alpaca-delisted": daily})
    assert first_step(tmp_path, "count").returncode == 0
    assert not (root / dm.RELEASE).exists()  # counting changes nothing
    done = first_step(tmp_path)
    assert done.returncode == 0, done.stderr
    assert (root / dm.RELEASE).is_dir() and "already there: 0" in done.stdout
    ask = tmp_path / "work" / "ask"
    assert (ask / "ask-new" / "ask_minutes.parquet").read_bytes() == b"ask 222222222"  # newest
    assert (ask / "names.parquet").read_bytes() == b"names"
    assert first_step(tmp_path, ask_run="111111111").returncode == 0
    assert (ask / "ask-new" / "ask_minutes.parquet").read_bytes() == b"ask 111111111"


@needs_bash
def test_a_later_run_loads_the_lists_of_the_finished_months(tmp_path):
    there = {f"delisted_2020-0{k}_1{e}.parquet": b"x" for k in (1, 2) for e in ("", ".asked")}
    make_releases(
        tmp_path,
        {
            "research-runs": ask_archives(),
            "bars-alpaca-delisted": {"names.parquet": b"names"},
            dm.RELEASE: there,
        },
    )
    done = first_step(tmp_path)
    assert done.returncode == 0 and "already there: 2" in done.stdout
    got = {p.name for p in (tmp_path / "work" / "minutes").iterdir()}
    assert got == {"delisted_2020-01_1.asked.parquet", "delisted_2020-02_1.asked.parquet"}


@needs_bash
def test_nothing_starts_without_a_list_or_on_a_public_repo(tmp_path):
    root = make_releases(tmp_path, {"research-runs": {}, "bars-alpaca-delisted": {}})
    done = first_step(tmp_path)
    assert done.returncode == 1 and "run the research plan rebuild-daily first" in done.stdout
    (root / "public").touch()
    done = first_step(tmp_path)
    assert done.returncode == 1 and "not private" in done.stdout
