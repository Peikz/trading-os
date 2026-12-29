"""Results kept until their files change (`trading_os.memo`), and that the lists built on it see a
new or rewritten file at once."""

import datetime as dt
import os
import threading
import time

import pandas as pd
import pytest

from trading_os import board_data, config, dashboard, ibd, memo, outcomes


def touch_later(path):
    """The file's write time moves on, also where the clock of the disk is coarse."""
    s = path.stat()
    os.utime(path, ns=(s.st_atime_ns, s.st_mtime_ns + 1_000_000_000))


def test_made_once_until_the_key_changes_and_the_oldest_goes():
    made = []
    m = memo.Memo(keep=2)
    for key in ("a", "a", "b", "a", "c", "a", "b"):
        assert m.get(key, lambda key=key: made.append(key) or key) == key
    assert made == ["a", "b", "c", "b"]  # "a" was used last, so "b" went when "c" came


def test_two_requests_at_once_make_it_once():
    made = []
    m = memo.Memo()

    def slow():
        time.sleep(0.05)
        made.append(1)
        return 7

    got = []
    threads = [threading.Thread(target=lambda: got.append(m.get("k", slow))) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert got == [7] * 5 and made == [1]


def test_a_failure_is_not_kept():
    m = memo.Memo()
    with pytest.raises(ZeroDivisionError):
        m.get("k", lambda: 1 / 0)
    assert m.get("k", lambda: 2) == 2


def test_version_of_a_file_and_of_none(tmp_path):
    f = tmp_path / "x"
    assert memo.version(f) == memo.version(None) == (0, 0)
    f.write_text("ab")
    before = memo.version(f)
    f.write_text("abc")
    assert memo.version(f) != before


def run_file(root, stem, grade="A"):
    path = root / "data" / "candidates" / "2026" / f"{stem}.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(
        {"scan": ["ep_day"], "ticker": ["ZZTA"], "tier": ["alert"], "grade": [grade]}
    ).to_parquet(path)
    return path


def test_a_new_run_and_its_late_files_are_listed_at_once(tmp_path):
    run_file(tmp_path, "2026-10-20_eod")
    assert len(dashboard.runs_now(tmp_path)) == 1
    run_file(tmp_path, "2026-10-21_eod")
    found = dashboard.runs_now(tmp_path)
    assert len(found) == 2 and found[0].report is None
    report = tmp_path / "reports" / "2026" / "2026-10-21_eod.md"
    report.parent.mkdir(parents=True)
    report.write_text("x")
    assert dashboard.runs_now(tmp_path)[0].report == report
    manual = tmp_path / "data" / "manual" / "2026-10-22_eod_101500"
    manual.mkdir(parents=True)
    assert len(dashboard.runs_now(tmp_path)) == 2  # the folder is there, its hits not yet
    pd.DataFrame({"ticker": ["ZZTA"]}).to_parquet(manual / "candidates.parquet")
    assert len(dashboard.runs_now(tmp_path)) == 3
    assert len(dashboard.runs_now(tmp_path, include_manual=False)) == 2
    found.clear()
    assert len(dashboard.runs_now(tmp_path, include_manual=False)) == 2  # a copy each time


def test_the_settings_are_read_again_when_the_file_changes(tmp_path):
    f = tmp_path / "scans.yaml"
    text = config.DEFAULT_PATH.read_text(encoding="utf-8")
    f.write_text(text, encoding="utf-8")
    first = config.current(f)
    assert config.current(f) is first
    f.write_text(text + "\n# more\n", encoding="utf-8")
    assert config.current(f) is not first


def test_a_rewritten_run_is_collected_again(tmp_path):
    cfg = config.current()
    path = run_file(tmp_path, "2026-10-20_eod", "A")
    runs = dashboard.list_runs(tmp_path)
    read = board_data.scan_frames

    def grade():
        out = board_data.collect_kept(runs, cfg, read, everything=True)
        out["mine"] = 1  # the caller's own copy
        return list(out["grade"])

    assert grade() == ["A"]
    run_file(tmp_path, "2026-10-20_eod", "B")
    touch_later(path)
    assert grade() == ["B"]
    assert "mine" not in board_data.collect_kept(runs, cfg, read, everything=True)


def test_the_breadth_rows_are_read_again_when_rewritten(tmp_path):
    path = tmp_path / "data" / "breadth" / "2026" / "2026-10-20_eod.parquet"
    path.parent.mkdir(parents=True)

    def close(value):
        row = {"session_date": ["2026-10-20"], "spy_close": [value], "spy_low": [1.0]}
        pd.DataFrame(row | {"spy_volume": [5.0]}).to_parquet(path)
        touch_later(path)
        return ibd.spy_daily(tmp_path, dt.date(2026, 10, 21))["close"].iloc[-1]

    first = close(500.0)
    s = path.stat()
    assert first == 500.0
    pd.DataFrame(
        {"session_date": ["2026-10-20"], "spy_close": [510.0], "spy_low": [1.0], "spy_volume": [5]}
    ).to_parquet(path)
    os.utime(path, ns=(s.st_atime_ns, s.st_mtime_ns + 2_000_000_000))
    assert ibd.spy_daily(tmp_path, dt.date(2026, 10, 21))["close"].iloc[-1] == 510.0


def test_past_hits_are_read_again_when_a_run_is_added(tmp_path):
    def hit(stem, ticker):
        path = tmp_path / "data" / "candidates" / "2026" / f"{stem}.parquet"
        path.parent.mkdir(parents=True, exist_ok=True)
        pd.DataFrame({"ticker": [ticker], "session_date": [stem[:10]]}).to_parquet(path)

    hit("2026-10-20_eod", "ZZTA")
    first = outcomes.candidates_kept(tmp_path)
    first["mine"] = 1
    assert "mine" not in outcomes.candidates_kept(tmp_path)
    hit("2026-10-21_eod", "ZZTB")
    assert list(outcomes.candidates_kept(tmp_path)["ticker"]) == ["ZZTA", "ZZTB"]
