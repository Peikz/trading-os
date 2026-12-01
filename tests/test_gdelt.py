"""GDELT news aggregation on synthetic GKG rows (no network)."""

import io
import zipfile

import pandas as pd
import pytest
import requests

from trading_os import gdelt

TICKERS = {
    "0": {"cik_str": 111, "ticker": "AAA", "title": "Alpha Widgets Inc."},
    "1": {"cik_str": 111, "ticker": "AAA.B", "title": "Alpha Widgets, Inc"},
    "2": {"cik_str": 222, "ticker": "BBB", "title": "The Beta Corp"},
    "3": {"cik_str": 333, "ticker": "CCC", "title": "Gamma Holdings"},
    "4": {"cik_str": 444, "ticker": "DDD", "title": "Gamma Group plc"},
    "5": {"cik_str": 555, "ticker": "EEE", "title": "Zed Co"},
    "6": {"cik_str": 666, "ticker": "FFF", "title": "Energy Inc"},
}


def row(date, orgs, tone, v2=True):
    cols = [""] * 27
    cols[1] = date
    cols[13] = ";".join(o.lower() for o in orgs)
    cols[14] = ";".join(f"{o},{i * 10}" for i, o in enumerate(orgs)) if v2 else ""
    cols[15] = f"{tone},{max(tone, 0) + 2},{max(-tone, 0) + 2},1,2,3,4"
    return "\t".join(cols) + "\n"


def make_zip(rows):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("x.gkg.csv", "".join(rows))
    return buf.getvalue()


@pytest.fixture
def names():
    return gdelt.name_map(TICKERS)[0]


def test_normalize():
    assert gdelt.normalize("The Alpha-Widgets, Inc.") == "alpha widgets"
    assert gdelt.normalize("Gamma Holdings Group PLC") == "gamma"
    assert gdelt.normalize("AT&T Corp") == "at and t"


def test_name_map_drops_short_generic_and_ambiguous():
    names, dropped = gdelt.name_map(TICKERS)
    assert names == {"alpha widgets": 111, "beta": 222}
    # "gamma" (two CIKs), "zed" (too short), "energy" (stop word)
    assert dropped == 3


def test_parse_matches_v2_and_plain_columns(names):
    lines = [
        row("20160105120000", ["Alpha Widgets Inc", "Nobody"], -6.0),
        row("20160105130000", ["alpha widgets"], 1.0, v2=False),
        row("20160105140000", ["Nobody"], 3.0),
        "garbage line\n",
    ]
    out = list(gdelt.parse_rows(lines, names))
    assert [(d, c) for d, c, *_ in out] == [
        ("2016-01-05", {111}),
        ("2016-01-05", {111}),
    ]


def test_aggregate_tone_stats(names):
    lines = [
        row("20160105000000", ["Alpha Widgets"], -6.0),
        row("20160105010000", ["Alpha Widgets", "Beta"], 5.0),
        row("20160105020000", ["Alpha Widgets"], 1.0),
        row("20160106000000", ["Alpha Widgets"], -5.0),
    ]
    frame = gdelt.aggregate(lines, names).frame()
    assert list(frame.columns) == gdelt.COLUMNS
    a = frame[(frame.cik == 111) & (frame.date == "2016-01-05")].iloc[0]
    assert (a.docs, a.n_neg5, a.n_pos5) == (3, 1, 1)
    assert a.tone_mean == pytest.approx(0.0)
    assert a.pos_sum == pytest.approx(7 + 2 + 3)
    assert a.neg_sum == pytest.approx(8 + 2 + 2)
    assert frame[frame.date == "2016-01-06"].iloc[0].n_neg5 == 1  # boundary is inclusive
    assert len(frame[frame.cik == 222]) == 1


def test_merge_equals_single_pass(names):
    lines = [row("20160105000000", ["Alpha Widgets"], t) for t in (-7.0, 2.0, 8.0)]
    one = gdelt.aggregate(lines, names)
    both = gdelt.aggregate(lines[:1], names)
    both.merge(gdelt.aggregate(lines[1:], names))
    pd.testing.assert_frame_equal(one.frame(), both.frame())


MASTER = "\n".join(
    [
        "100 aa http://data.gdeltproject.org/gdeltv2/20160105000000.export.CSV.zip",
        "100 bb http://data.gdeltproject.org/gdeltv2/20160105000000.gkg.csv.zip",
        "100 cc http://data.gdeltproject.org/gdeltv2/20160105001500.gkg.csv.zip",
        "100 dd http://data.gdeltproject.org/gdeltv2/20160120000000.gkg.csv.zip",
        "100 ee http://data.gdeltproject.org/gdeltv2/20160205000000.gkg.csv.zip",
    ]
)


def test_list_files_by_month_and_days():
    assert len(gdelt.list_files(MASTER, "2016-01")) == 3
    assert len(gdelt.list_files(MASTER, "2016-01", (1, 15))) == 2
    assert len(gdelt.list_files(MASTER, "2016-01", (16, 31))) == 1
    assert all(u.startswith("https://") for u in gdelt.list_files(MASTER, "2016-02"))


def test_plan_skips_uploaded_and_splits():
    assert gdelt.month_range("2016-11..2017-02") == ["2016-11", "2016-12", "2017-01", "2017-02"]
    have = {"gdelt_2016-01.parquet"}
    items = gdelt.plan("2016-01..2016-02", have)
    assert [i["name"] for i in items] == ["gdelt_2016-02.parquet"]
    assert len(gdelt.plan("2016-01..2016-02", have, redo=True)) == 2
    halves = gdelt.plan("2016-02", set(), halves=True)
    assert [i["days"] for i in halves] == ["1-15", "16-29"]
    assert halves[1]["name"] == "gdelt_2016-02_d16-29.parquet"
    assert gdelt.plan("2016-02", {halves[0]["name"]}, halves=True) == halves[1:]


class Response:
    def __init__(self, code=200, body=b""):
        self.status_code, self.body = code, body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError()

    def iter_content(self, size):
        yield self.body


class Session:
    def __init__(self, replies):
        self.replies, self.headers, self.calls = replies, {}, []

    def get(self, url, **kwargs):
        self.calls.append(url)
        reply = self.replies[url]
        if isinstance(reply, list):
            reply = reply.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def url(stamp):
    return f"https://data.gdeltproject.org/gdeltv2/{stamp}.gkg.csv.zip"


def test_run_month_end_to_end_leaves_no_raw_file(names, tmp_path, monkeypatch):
    monkeypatch.setattr(gdelt.tempfile, "tempdir", str(tmp_path))
    good = make_zip([row("20160105000000", ["Alpha Widgets"], -6.0)])
    session = Session(
        {
            url("20160105000000"): Response(body=good),
            url("20160105001500"): [
                requests.ConnectionError(),
                Response(body=b"not a zip"),
                Response(body=good),
            ],
            url("20160120000000"): Response(404),
        }
    )
    frame, counts = gdelt.run_month("2016-01", names, MASTER, session=session, sleep=lambda s: None)
    assert counts == {"files": 3, "missing": 1, "failed": 0}
    assert frame.iloc[0].docs == 2
    assert list(tmp_path.iterdir()) == []
    assert session.headers["User-Agent"] == "trading-os-research"


def test_run_month_counts_failed_after_retries(names, tmp_path, monkeypatch):
    monkeypatch.setattr(gdelt.tempfile, "tempdir", str(tmp_path))
    session = Session({url(s): Response(500) for s in ("20160105000000", "20160105001500")})
    session.replies[url("20160120000000")] = Response(404)
    _, counts = gdelt.run_month("2016-01", names, MASTER, session=session, sleep=lambda s: None)
    assert counts["failed"] == 2
    assert session.calls.count(url("20160105000000")) == gdelt.RETRIES
    assert list(tmp_path.iterdir()) == []
