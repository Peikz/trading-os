"""The forward archive: parsing by hand on synthetic samples, one file a day (idempotent), a
failing source not stopping the others, and the exit code. No network."""

import datetime as dt
import gzip
import json

import pandas as pd
import pytest
import requests

from trading_os import forward_archive as fa

DAY = dt.date(2026, 12, 8)


def page(results, pages=1, current=1):
    return {"count": len(results), "pages": pages, "current_page": current, "results": results}


ITEM_A = {
    "rank": 1,
    "ticker": "AAA",
    "name": "Alpha Corp",
    "mentions": "120",
    "upvotes": "450",
    "rank_24h_ago": "3",
    "mentions_24h_ago": "80",
}
ITEM_NEW = {"rank": 2, "ticker": "BBB", "name": "Beta Inc", "mentions": "7", "upvotes": "9"}


class FakeResponse:
    def __init__(self, body, status=200):
        self.body, self.status = body, status

    def raise_for_status(self):
        if self.status >= 400:
            raise requests.HTTPError(str(self.status))

    def json(self):
        if isinstance(self.body, Exception):
            raise self.body
        return self.body


class FakeSession:
    """Answers each ApeWisdom URL from a dict; counts the requests."""

    def __init__(self, bodies):
        self.bodies, self.calls, self.headers = bodies, [], {}

    def get(self, url, timeout=None):
        self.calls.append(url)
        body = self.bodies[url]
        return body if isinstance(body, FakeResponse) else FakeResponse(body)


def ape_url(name, n):
    return fa.APEWISDOM_URL.format(filter=name, page=n)


def two_filters():
    return {
        ape_url("all-stocks", 1): page([ITEM_A], pages=2, current=1),
        ape_url("all-stocks", 2): page([ITEM_NEW], pages=2, current=2),
        ape_url("wallstreetbets", 1): page([ITEM_A]),
    }


def test_parse_apewisdom_by_hand():
    pages = [
        {"filter": "all-stocks", "page": 1, "body": page([ITEM_A, ITEM_NEW])},
        {"filter": "wallstreetbets", "page": 1, "body": page([ITEM_A])},
    ]
    now = dt.datetime(2026, 12, 8, 23, 35, 7, tzinfo=dt.UTC)
    df = fa.parse_apewisdom(pages, DAY, now)
    assert list(df.columns) == list(fa.APEWISDOM_COLUMNS)
    assert len(df) == 3
    first = df.iloc[0]
    assert (first["filter"], first["page"], first["rank"], first["ticker"]) == (
        "all-stocks",
        1,
        1,
        "AAA",
    )
    assert (first["mentions"], first["upvotes"]) == (120, 450)  # text in, numbers out
    assert (first["rank_24h_ago"], first["mentions_24h_ago"]) == (3, 80)
    assert first["fetched_utc"] == "2026-12-08T23:35:07Z"
    assert df.iloc[1][["rank_24h_ago", "mentions_24h_ago"]].isna().all()  # a new entry
    assert df.iloc[2]["filter"] == "wallstreetbets"
    assert df["mentions"].dtype == "Int64"


def test_parse_apewisdom_rejects_a_page_without_results():
    with pytest.raises(fa.ArchiveError):
        fa.parse_apewisdom([{"filter": "x", "page": 1, "body": {"error": "limit"}}], DAY)


def test_fetch_pages_through_every_filter_gently():
    session = FakeSession(two_filters())
    pauses = []
    snap = fa.fetch_apewisdom(session, DAY, pauses.append)
    assert session.calls == [
        ape_url("all-stocks", 1),
        ape_url("all-stocks", 2),
        ape_url("wallstreetbets", 1),
    ]
    assert len(snap.frame) == 3
    assert [p["page"] for p in snap.raw] == [1, 2, 1]
    assert len(pauses) == 3 and min(pauses) >= 1.0  # at most one request a second


def test_fetch_retries_once_then_fails_the_source():
    bodies = two_filters()
    bodies[ape_url("all-stocks", 2)] = FakeResponse({}, status=500)
    session = FakeSession(bodies)
    with pytest.raises(fa.ArchiveError):
        fa.fetch_apewisdom(session, DAY, lambda s: None)
    assert session.calls.count(ape_url("all-stocks", 2)) == fa.ATTEMPTS


def test_fetch_bad_json_is_a_failure_not_a_crash():
    bodies = two_filters()
    bodies[ape_url("all-stocks", 1)] = FakeResponse(ValueError("not json"))
    with pytest.raises(fa.ArchiveError):
        fa.fetch_apewisdom(FakeSession(bodies), DAY, lambda s: None)


def test_page_cap_stops_a_runaway_page_count():
    url = ape_url("all-stocks", 1)
    bodies = {
        ape_url(f, n): page([ITEM_A], pages=999) for f in fa.APEWISDOM_FILTERS for n in range(1, 40)
    }
    bodies[url] = page([ITEM_A], pages=999)
    session = FakeSession(bodies)
    fa.fetch_apewisdom(session, DAY, lambda s: None)
    assert len(session.calls) == 2 * fa.APEWISDOM_MAX_PAGES


def test_archive_day_writes_table_and_raw_once(tmp_path):
    sources = {"apewisdom": fa.fetch_apewisdom}
    session = FakeSession(two_filters())
    out = fa.archive_day(tmp_path, DAY, sources=sources, session=session, sleep=lambda s: None)
    assert out == {"apewisdom": "written"}
    parquet, raw = fa.archive_paths(tmp_path, "apewisdom", DAY)
    assert parquet == tmp_path / "data" / "archive" / "apewisdom" / "2026-12-08.parquet"
    df = pd.read_parquet(parquet)
    assert len(df) == 3 and str(df["mentions"].dtype) == "Int64"
    with gzip.open(raw, "rt", encoding="utf-8") as fh:
        saved = json.load(fh)
    assert len(saved) == 3 and saved[0]["body"]["results"][0]["ticker"] == "AAA"
    assert session.headers["User-Agent"] == fa.USER_AGENT
    assert not list(parquet.parent.glob("*.tmp"))

    # Idempotent: a second run saves nothing and asks the site for nothing.
    calls = len(session.calls)
    again = fa.archive_day(tmp_path, DAY, sources=sources, session=session, sleep=lambda s: None)
    assert again == {"apewisdom": "skipped"} and len(session.calls) == calls
    before = parquet.read_bytes()
    # --force rewrites the day
    forced = fa.archive_day(
        tmp_path, DAY, sources=sources, force=True, session=session, sleep=lambda s: None
    )
    assert forced == {"apewisdom": "written"} and len(session.calls) == 2 * calls
    assert parquet.exists() and before


def test_one_failing_source_does_not_stop_the_others(tmp_path, capsys):
    def good(session, day, sleep):
        return fa.Snapshot(pd.DataFrame({"a": [1, 2]}), {"ok": True})

    def bad(session, day, sleep):
        raise ArchiveBoom("secret detail AAA")

    out = fa.archive_day(
        tmp_path,
        DAY,
        sources={"bad": bad, "good": good},
        session=FakeSession({}),
        sleep=lambda s: None,
    )
    assert out == {"bad": "failed", "good": "written"}
    assert fa.archive_paths(tmp_path, "good", DAY)[0].exists()
    assert not fa.archive_paths(tmp_path, "bad", DAY)[0].exists()
    log = capsys.readouterr().out
    assert "bad FAILED (ArchiveBoom)" in log and "good written, 2 rows" in log
    assert "secret detail" not in log  # the log has counts and status, never the content
    assert fa.exit_code(out) == 0


class ArchiveBoom(Exception):
    pass


def test_exit_code_fails_only_when_every_tried_source_failed():
    assert fa.exit_code({"a": "failed", "b": "failed"}) == 1
    assert fa.exit_code({"a": "failed", "b": "written"}) == 0
    assert fa.exit_code({"a": "failed", "b": "skipped"}) == 1
    assert fa.exit_code({"a": "skipped", "b": "skipped"}) == 0
    assert fa.exit_code({}) == 0


def test_a_failed_write_leaves_no_table(tmp_path):
    bad = fa.Snapshot(pd.DataFrame({"a": [1]}), {"x": object()})  # raw is not JSON
    with pytest.raises(TypeError):
        fa.write_snapshot(tmp_path, "s", DAY, bad)
    assert not fa.archive_paths(tmp_path, "s", DAY)[0].exists()


def test_runs_yaml_has_the_archive_run_and_its_workflow():
    from trading_os import timer

    lines = [j for j in timer.load() if j.key == "archive"]
    assert [j.retry for j in lines] == [False, True]
    assert {j.workflow for j in lines} == {"forward-archive.yml"}
    assert fa.SOURCES.keys() == {"apewisdom"}
