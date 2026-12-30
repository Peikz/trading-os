"""The breadth history and the jobs' lists are read once and again only when a file changes."""

import datetime as dt

import pandas as pd

from trading_os import dashboard


def _breadth(root, day: str, value: int) -> None:
    path = root / "data" / "breadth" / day[:4] / f"{day}.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"session_date": [day], "scan_count": [value]}).to_parquet(path)


def _event(root, day: str, status: str) -> None:
    path = root / "data" / "watchlists" / day[:4] / f"{day}.parquet"
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(
        {"ticker": ["AAA"], "list": ["ep_watch"], "status": [status], "status_date": [day],
         "added_date": ["2026-01-05"], "reason": ["x"], "run_ts": [f"{day}T22:00"]}
    ).to_parquet(path)  # fmt: skip


def test_breadth_is_read_once_and_a_new_file_is_seen(tmp_path, monkeypatch):
    _breadth(tmp_path, "2026-01-05", 10)
    first = dashboard.breadth_history(tmp_path)
    reads = []
    real = pd.read_parquet
    monkeypatch.setattr(pd, "read_parquet", lambda *a, **k: reads.append(1) or real(*a, **k))
    first.loc[0, "scan_count"] = 999  # a caller's change stays the caller's
    assert dashboard.breadth_history(tmp_path)["scan_count"].tolist() == [10]
    assert reads == []
    _breadth(tmp_path, "2026-01-06", 20)
    seen = dashboard.breadth_history(tmp_path)
    assert seen["scan_count"].tolist() == [10, 20]
    assert seen["session_date"].tolist() == [dt.date(2026, 1, 5), dt.date(2026, 1, 6)]


def test_the_jobs_lists_see_a_new_event(tmp_path):
    assert dashboard.watchlist_state(tmp_path).empty
    _event(tmp_path, "2026-01-05", "active")
    assert dashboard.watchlist_state(tmp_path)["status"].tolist() == ["active"]
    _event(tmp_path, "2026-01-06", "ended")
    assert dashboard.watchlist_state(tmp_path)["status"].tolist() == ["ended"]
