"""WallStreetBets mention counting on synthetic records (no network, no real tickers)."""

import datetime as dt
import json
import shutil

import pandas as pd
import pytest

from trading_os import wsb

SYMBOLS = {"AAAA", "BBB", "CCCC", "DD", "YOLO", "ALL", "ZZ", "QQQQQ"}
DAY1 = int(dt.datetime(2021, 3, 1, 12, tzinfo=dt.UTC).timestamp())
DAY1_LATE = int(dt.datetime(2021, 3, 1, 23, 59, 59, tzinfo=dt.UTC).timestamp())
DAY2 = int(dt.datetime(2021, 3, 2, 0, 0, 0, tzinfo=dt.UTC).timestamp())


@pytest.fixture
def extractor():
    return wsb.Extractor(SYMBOLS)


def comment(body, ts=DAY1, author="u1", score=1, sub=wsb.SUBREDDIT):
    return {"subreddit": sub, "body": body, "created_utc": ts, "author": author, "score": score}


def submission(title, selftext="", ts=DAY1, author="u1", score=1):
    return {
        "subreddit": wsb.SUBREDDIT,
        "title": title,
        "selftext": selftext,
        "created_utc": ts,
        "author": author,
        "score": score,
    }


class TestExtraction:
    def test_bare_all_caps_symbol(self, extractor):
        assert extractor.tickers("I think AAAA will moon, also BBB.") == {"AAAA", "BBB"}

    def test_unknown_and_lower_case_words_are_ignored(self, extractor):
        assert extractor.tickers("aaaa and Bbb and XYZW and Aaaa") == set()

    def test_dollar_prefix_any_case(self, extractor):
        assert extractor.tickers("loading $aaaa and $BBB today") == {"AAAA", "BBB"}

    def test_dollar_prefix_overrides_the_stoplist(self, extractor):
        assert "ALL" in wsb.STOPLIST
        assert extractor.tickers("this is ALL for now") == set()
        assert extractor.tickers("this is $ALL for now") == {"ALL"}

    def test_stoplist_words_and_acronyms(self, extractor):
        assert extractor.tickers("DD says YOLO on this one") == set()

    def test_prices_are_not_tickers(self, extractor):
        assert extractor.tickers("bought at $5 and $12.50, sold $CCCC1") == set()

    def test_longer_words_do_not_match_inside(self, extractor):
        assert extractor.tickers("AAAAA BBBB CCCCS XAAAA") == set()

    def test_urls_and_handles_are_dropped(self, extractor):
        text = "see https://example.com/AAAA/BBB and @CCCC and #ZZ and u/ZZ"
        assert extractor.tickers(text) == set()

    def test_single_letters_and_class_shares_are_not_bare_matches(self):
        ex = wsb.Extractor({"A", "BBB"})
        assert ex.tickers("A BBB.B") == set()
        assert ex.tickers("$A is up") == {"A"}

    def test_a_ticker_counts_once_per_text(self, extractor):
        assert extractor.tickers("AAAA AAAA $AAAA aaaa") == {"AAAA"}

    def test_shouting_keeps_only_dollar_tickers(self, extractor):
        text = "BUY AAAA NOW AND HOLD BBB UNTIL THE MOON $CCCC"
        assert wsb.is_shouting(text)
        assert extractor.tickers(text) == {"CCCC"}

    def test_short_capital_text_is_not_shouting(self, extractor):
        assert not wsb.is_shouting("AAAA")
        assert extractor.tickers("AAAA") == {"AAAA"}

    def test_symbol_shapes(self):
        ex = wsb.Extractor({"AAA", "BRK.B", "toolong", "ABCDEF", ""})
        assert ex.symbols == {"AAA"}

    def test_load_symbols(self, tmp_path):
        path = tmp_path / "s.txt"
        path.write_text("aaaa\n\n BBB \nBRK.B\nTOOLONGX\n", encoding="utf-8")
        assert wsb.load_symbols(path) == {"AAAA", "BBB"}


class TestAggregation:
    def test_counts_authors_and_scores_per_ticker_and_day(self, extractor):
        agg = wsb.Aggregator(extractor)
        agg.add("comments", comment("AAAA is it", author="u1", score=5))
        agg.add("comments", comment("AAAA again", author="u1", score=-2))
        agg.add("comments", comment("$AAAA and BBB", author="u2", score=3))
        agg.add("submissions", submission("AAAA thread", author="u3", score=100))
        frame = agg.frame().set_index("ticker")
        a, b = frame.loc["AAAA"], frame.loc["BBB"]
        assert (a.comments, a.submissions) == (3, 1)
        assert (a.comment_authors, a.submission_authors) == (2, 1)
        assert (a.comment_score, a.submission_score) == (6, 100)
        assert (b.comments, b.submissions, b.comment_authors, b.comment_score) == (1, 0, 1, 3)

    def test_day_bucketing_is_utc(self, extractor):
        agg = wsb.Aggregator(extractor)
        agg.add("comments", comment("AAAA", ts=DAY1))
        agg.add("comments", comment("AAAA", ts=DAY1_LATE))
        agg.add("comments", comment("AAAA", ts=DAY2))
        frame = agg.frame()
        assert list(frame["date"]) == [pd.Timestamp("2021-03-01"), pd.Timestamp("2021-03-02")]
        assert list(frame["comments"]) == [2, 1]

    def test_string_timestamps_are_read(self, extractor):
        agg = wsb.Aggregator(extractor)
        agg.add("comments", comment("AAAA", ts=str(DAY1)))
        assert len(agg.frame()) == 1

    def test_submission_text_is_title_plus_body(self, extractor):
        agg = wsb.Aggregator(extractor)
        agg.add("submissions", submission("nothing here", selftext="BBB inside"))
        agg.add("submissions", submission("AAAA", selftext="[removed]"))
        frame = agg.frame().set_index("ticker")
        assert set(frame.index) == {"AAAA", "BBB"}

    def test_removed_bodies_and_deleted_authors(self, extractor):
        agg = wsb.Aggregator(extractor)
        agg.add("comments", comment("[deleted]"))
        agg.add("comments", comment("[removed]"))
        agg.add("comments", comment("AAAA", author="[deleted]"))
        agg.add("comments", comment("AAAA", author="AutoModerator"))
        frame = agg.frame()
        assert list(frame["comments"]) == [2]
        assert list(frame["comment_authors"]) == [0]
        assert agg.records["comments"] == 4

    def test_bad_records_do_not_break_the_run(self, extractor):
        agg = wsb.Aggregator(extractor)
        agg.add("comments", {"body": "AAAA"})  # no timestamp
        agg.add("comments", {"body": "AAAA", "created_utc": "x"})
        agg.add("comments", {"body": 5, "created_utc": DAY1})
        agg.add("comments", {"body": "AAAA", "created_utc": DAY1, "score": None, "author": None})
        frame = agg.frame()
        assert list(frame["comments"]) == [1]
        assert list(frame["comment_score"]) == [0]

    def test_no_text_or_user_names_in_the_output(self, extractor):
        agg = wsb.Aggregator(extractor)
        agg.add("comments", comment("AAAA secret words", author="someuser"))
        frame = agg.frame()
        assert list(frame.columns) == wsb.COLUMNS
        assert "someuser" not in frame.to_csv()
        assert "secret" not in frame.to_csv()

    def test_empty_frame_has_the_columns(self, extractor):
        frame = wsb.Aggregator(extractor).frame()
        assert list(frame.columns) == wsb.COLUMNS
        assert len(frame) == 0

    def test_combine_adds_parts(self, extractor):
        one, two = wsb.Aggregator(extractor), wsb.Aggregator(extractor)
        one.add("comments", comment("AAAA", score=2))
        two.add("submissions", submission("AAAA", score=7))
        two.add("comments", comment("BBB"))
        both = wsb.combine([one.frame(), two.frame(), pd.DataFrame(columns=wsb.COLUMNS)])
        a = both.set_index("ticker").loc["AAAA"]
        assert (a.comments, a.submissions, a.comment_score, a.submission_score) == (1, 1, 2, 7)
        assert list(both["ticker"]) == ["AAAA", "BBB"]
        assert len(wsb.combine([])) == 0


def lines(*records, other=()):
    out = [json.dumps(r, separators=(",", ":")) for r in records]
    out += [json.dumps(r, separators=(",", ":")) for r in other]
    return "\n".join(out).encode() + b"\n"


class TestStreaming:
    def test_only_the_subreddit_lines_are_returned(self):
        data = lines(
            comment("AAAA"),
            comment("BBB", sub="other"),
            comment("CCCC"),
        )
        got = [json.loads(x)["body"] for x in wsb.subreddit_lines([data])]
        assert got == ["AAAA", "CCCC"]

    def test_lines_split_across_chunks(self):
        data = lines(comment("AAAA one"), comment("BBB two"), comment("CCCC three"))
        for size in (1, 7, 50, len(data)):
            chunks = [data[i : i + size] for i in range(0, len(data), size)]
            got = [json.loads(x)["body"] for x in wsb.subreddit_lines(chunks)]
            assert got == ["AAAA one", "BBB two", "CCCC three"], size

    def test_last_line_without_newline(self):
        data = lines(comment("AAAA")).rstrip(b"\n")
        assert len(list(wsb.subreddit_lines([data]))) == 1

    def test_spaced_and_compact_json(self):
        spaced = json.dumps({"subreddit": "wallstreetbets", "body": "AAAA"}).encode()
        plain = json.dumps({"subreddit": "wallstreetbets", "body": "CCCC"}, separators=(",", ":"))
        plain = plain.encode()
        other = json.dumps({"subreddit": "wallstreetbetsELITE", "body": "BBB"}).encode()
        data = b"\n".join([spaced, other, plain]) + b"\n"
        assert b'": "' in spaced
        got = [json.loads(x)["body"] for x in wsb.subreddit_lines([data])]
        assert got == ["AAAA", "CCCC"]

    def test_scan_skips_malformed_lines_and_foreign_mentions(self, extractor):
        foreign = comment("AAAA", sub="other")
        foreign["body"] = 'quote "subreddit":"wallstreetbets" AAAA'
        data = lines(comment("AAAA ok"), foreign) + b'{"subreddit":"wallstreetbets" broken\n'
        agg = wsb.Aggregator(extractor)
        assert wsb.scan(agg, "comments", [data]) == 1
        assert list(agg.frame()["comments"]) == [1]

    def test_scan_uses_the_kind(self, extractor):
        data = lines(submission("AAAA", "BBB"))
        agg = wsb.Aggregator(extractor)
        wsb.scan(agg, "submissions", [data])
        assert agg.records == {"comments": 0, "submissions": 1}
        assert set(agg.frame()["ticker"]) == {"AAAA", "BBB"}

    def test_read_plain_file(self, tmp_path):
        path = tmp_path / "x.ndjson"
        path.write_bytes(lines(comment("AAAA")))
        assert b"AAAA" in b"".join(wsb.read_chunks(path))

    @pytest.mark.skipif(shutil.which("zstd") is None, reason="zstd binary not installed")
    def test_read_zst_file(self, tmp_path):
        import subprocess

        raw = tmp_path / "x.ndjson"
        raw.write_bytes(lines(comment("AAAA")))
        subprocess.run(
            ["zstd", "-q", "--long=27", str(raw), "-o", str(tmp_path / "x.zst")], check=True
        )
        assert b"AAAA" in b"".join(wsb.read_chunks(tmp_path / "x.zst"))


def bencode(value) -> bytes:
    if isinstance(value, int):
        return b"i%de" % value
    if isinstance(value, bytes):
        return b"%d:%s" % (len(value), value)
    if isinstance(value, str):
        return bencode(value.encode())
    if isinstance(value, list):
        return b"l" + b"".join(bencode(v) for v in value) + b"e"
    items = sorted((k.encode(), v) for k, v in value.items())
    return b"d" + b"".join(bencode(k) + bencode(v) for k, v in items) + b"e"


class TestTorrent:
    def torrent(self):
        files = [
            {"length": 10, "path": ["comments", "RC_2012-01.zst"]},
            {"length": 20, "path": ["comments", "RC_2012-02.zst"]},
            {"length": 30, "path": ["submissions", "RS_2012-02.zst"]},
        ]
        return bencode({"announce": "x", "info": {"name": "reddit", "files": files}})

    def test_files_and_lookup(self):
        files = wsb.torrent_files(self.torrent())
        assert files[0] == ("comments/RC_2012-01.zst", 10)
        assert wsb.find_file(files, "RS_2012-02.zst") == (3, 30)
        assert wsb.find_file(files, "RC_2012-02.zst") == (2, 20)
        with pytest.raises(KeyError):
            wsb.find_file(files, "RC_2012-03.zst")

    def test_single_file_torrent(self):
        data = bencode({"info": {"name": "a.zst", "length": 5}})
        assert wsb.torrent_files(data) == [("a.zst", 5)]

    def test_database_listing(self):
        xml = """<rss><channel>
        <item><title>Reddit comments/submissions 2005-06 to 2024-12</title>
        <infohash>AAA</infohash></item>
        <item><title>Reddit comments/submissions 2025-01</title><infohash>bbb</infohash></item>
        <item><title>Reddit comments/submissions 2024-04</title><infohash>ccc</infohash></item>
        <item><title>Reddit subreddits metadata 2024-01</title><infohash>ddd</infohash></item>
        <item><title>Something else</title><infohash>eee</infohash></item>
        </channel></rss>"""
        monthly, big = wsb.parse_database(xml)
        assert monthly == {"2025-01": "bbb", "2024-04": "ccc"}
        assert big == ("2005-06", "2024-12", "aaa")
        assert wsb.torrent_for("2025-01", monthly, big) == "bbb"
        assert wsb.torrent_for("2024-04", monthly, big) == "ccc"
        assert wsb.torrent_for("2016-05", monthly, big) == "aaa"
        assert wsb.torrent_for("2025-06", monthly, big) is None
        assert wsb.torrent_for("2004-01", monthly, big) is None


class TestPlan:
    monthly = {"2025-01": "bbb"}
    big = ("2005-06", "2024-12", "aaa")

    def test_month_range(self):
        assert wsb.month_range("2020-11..2021-02") == ["2020-11", "2020-12", "2021-01", "2021-02"]
        assert wsb.month_range("2021-05") == ["2021-05"]

    def test_plan_lists_both_kinds_and_skips_uploaded(self):
        existing = {wsb.part_name("2024-12", "comments")}
        items, left = wsb.plan("2024-12..2025-01", existing, self.monthly, self.big)
        assert [(i["month"], i["kind"], i["infohash"]) for i in items] == [
            ("2024-12", "submissions", "aaa"),
            ("2025-01", "comments", "bbb"),
            ("2025-01", "submissions", "bbb"),
        ]
        assert left == {"uploaded": 1, "no_torrent": 0}
        assert items[0]["name"] == "wsb_part_2024-12_submissions.parquet"

    def test_redo_and_missing_torrent(self):
        existing = {wsb.part_name("2024-12", "comments")}
        items, left = wsb.plan("2024-12..2025-02", existing, self.monthly, self.big, redo=True)
        assert len(items) == 4
        assert left == {"uploaded": 0, "no_torrent": 2}

    def test_estimate(self):
        items = [
            {"month": "2020-01", "kind": "comments"},
            {"month": "2020-02", "kind": "comments"},
            {"month": "2021-01", "kind": "comments"},
        ]
        info = wsb.estimate(items, [10**9, 2 * 10**9, 3 * 10**9])
        assert info["files"] == 3
        assert info["total_gb"] == pytest.approx(6.0)
        assert info["per_year_gb"] == {"2020": pytest.approx(3.0), "2021": pytest.approx(3.0)}
        assert info["longest_job_min"] > 0
        assert wsb.estimate([], [])["wall_hours"] == 0


class TestMerge:
    def part(self, folder, month, kind, ticker="AAAA"):
        agg = wsb.Aggregator(wsb.Extractor(SYMBOLS))
        ts = int(dt.datetime.fromisoformat(month + "-05T12:00:00+00:00").timestamp())
        rec = comment(ticker, ts=ts) if kind == "comments" else submission(ticker, ts=ts)
        agg.add(kind, rec)
        agg.frame().to_parquet(folder / wsb.part_name(month, kind))

    def test_year_file_needs_every_part(self, tmp_path):
        parts, out = tmp_path / "parts", tmp_path / "out"
        parts.mkdir()
        for month in ("2021-01", "2021-02"):
            for kind in wsb.KINDS:
                self.part(parts, month, kind)
        self.part(parts, "2022-01", "comments")  # the submissions part of 2022 is missing
        assert wsb.merge(parts, "2021-01..2021-02", out, flair=False) == 0
        assert wsb.merge(parts, "2022-01", out, flair=False) == 0
        frame = pd.read_parquet(out / "wsb_counts_2021.parquet")
        assert len(frame) == 2
        assert list(frame["comments"]) == [1, 1] and list(frame["submissions"]) == [1, 1]
        assert not (out / "wsb_counts_2022.parquet").exists()

    def test_year_file_uses_all_parts_not_only_the_run_months(self, tmp_path):
        parts, out = tmp_path / "parts", tmp_path / "out"
        parts.mkdir()
        for month in ("2020-05", "2020-06", "2020-07"):
            for kind in wsb.KINDS:
                self.part(parts, month, kind)
        wsb.merge(parts, "2020-06", out, flair=False)  # a redo of one month
        frame = pd.read_parquet(out / "wsb_counts_2020.parquet")
        assert sorted(frame["date"].dt.strftime("%Y-%m")) == ["2020-05", "2020-06", "2020-07"]
        assert frame["comments"].sum() == 3 and frame["submissions"].sum() == 3

    def test_year_file_is_rebuilt_when_a_part_changes(self, tmp_path):
        parts, out = tmp_path / "parts", tmp_path / "out"
        parts.mkdir()
        for kind in wsb.KINDS:
            self.part(parts, "2021-03", kind)
        wsb.merge(parts, "2021-03", out, flair=False)
        self.part(parts, "2021-03", "comments", ticker="BBB")
        wsb.merge(parts, "2021-03", out, flair=False)
        assert set(pd.read_parquet(out / "wsb_counts_2021.parquet")["ticker"]) == {"AAAA", "BBB"}
        assert wsb.check(out) == 0
        assert wsb.check(tmp_path / "none") == 1

    def test_flair_year_uses_all_flair_parts(self, tmp_path):
        parts, out = tmp_path / "parts", tmp_path / "out"
        parts.mkdir()
        for month in ("2020-05", "2020-06"):
            posts = pd.DataFrame([(month, "AAAA", 1, 1, 1, "DD")], columns=wsb.FLAIR_COLUMNS)
            posts.to_parquet(parts / wsb.flair_part_name(month))
            summary = pd.DataFrame([(month, "DD", 1)], columns=wsb.FLAIR_SUMMARY_COLUMNS)
            summary.to_parquet(parts / wsb.flair_summary_part_name(month))
        wsb.merge(parts, "2020-06", out)
        assert len(pd.read_parquet(out / "wsb_flair_2020.parquet")) == 2
        (parts / wsb.flair_part_name("2020-05")).unlink()  # a gap: no year file
        (out / "wsb_flair_2020.parquet").unlink()
        wsb.merge(parts, "2020-06", out)
        assert not (out / "wsb_flair_2020.parquet").exists()

    def test_extra_subreddit_year_files(self, tmp_path):
        parts, out = tmp_path / "parts", tmp_path / "out"
        parts.mkdir()
        for month in ("2021-01", "2021-02"):
            for kind in wsb.KINDS:
                self.part(parts, month, kind)
                frame = wsb.Aggregator(wsb.Extractor(SYMBOLS))
                frame.add(kind, {"created_utc": DAY1, "body": "CCCC", "title": "CCCC"})
                frame.frame().to_parquet(parts / wsb.part_name(month, kind, "stocks"))
        wsb.merge(parts, "2021-01..2021-02", out, flair=False)  # stocks found in the folder
        assert set(p.name for p in out.glob("*.parquet")) == {
            "wsb_counts_2021.parquet",
            "reddit_stocks_counts_2021.parquet",
        }
        got = pd.read_parquet(out / "reddit_stocks_counts_2021.parquet")
        assert set(got["ticker"]) == {"CCCC"} and got["comments"].sum() == 2
        assert wsb.check(out) == 0


def test_file_command_round_trip(tmp_path):
    symbols = tmp_path / "s.txt"
    symbols.write_text("AAAA\nBBB\n", encoding="utf-8")
    dump = tmp_path / "RC_2021-03.ndjson"
    dump.write_bytes(lines(comment("AAAA and $BBB", ts=DAY1), comment("nothing", ts=DAY2)))
    out = tmp_path / "o" / "part.parquet"
    assert (
        wsb.main(
            ["file", str(dump), "--kind", "comments", "--symbols", str(symbols), "--out", str(out)]
        )
        == 0
    )
    frame = pd.read_parquet(out)
    assert sorted(frame["ticker"]) == ["AAAA", "BBB"]
    empty = tmp_path / "empty.ndjson"
    empty.write_bytes(lines(comment("x", sub="other")))
    assert (
        wsb.main(
            ["file", str(empty), "--kind", "comments", "--symbols", str(symbols), "--out", str(out)]
        )
        == 1
    )


def flair_post(title, flair, post_id="p1", ts=DAY1, score=7, comments=3, **extra):
    rec = {
        "subreddit": wsb.SUBREDDIT,
        "id": post_id,
        "title": title,
        "created_utc": ts,
        "author": "u1",
        "score": score,
        "num_comments": comments,
    }
    if flair is not None:
        rec["link_flair_text"] = flair
    return rec | extra


class TestFlair:
    def agg(self, flairs=wsb.DD_FLAIRS):
        collector = wsb.FlairCollector(flairs)
        return wsb.Aggregator(wsb.Extractor(SYMBOLS), collector), collector

    def test_matcher(self):
        match = wsb.flair_matcher()
        assert match("DD") and match("dd") and match("Due Diligence") and match(":dd: DD")
        assert not match("ADD") and not match("Discussion") and not match("")
        assert wsb.flair_matcher(["yolo"])("YOLO") and not wsb.flair_matcher(["yolo"])("DD")
        assert not wsb.flair_matcher([])("DD")

    def test_dd_post_row_has_all_fields(self):
        agg, fl = self.agg()
        agg.add(
            "submissions", flair_post("$AAAA and BBB thesis", "DD", "abc", score=42, comments=9)
        )
        out = fl.frame()
        assert list(out.columns) == wsb.FLAIR_COLUMNS
        cols = ["submission_id", "ticker", "created_utc", "score", "num_comments"]
        assert out[cols].values.tolist() == [
            ["abc", "AAAA", DAY1, 42, 9],
            ["abc", "BBB", DAY1, 42, 9],
        ]
        assert set(out["link_flair_text"]) == {"DD"}

    def test_other_flairs_and_missing_flair_are_not_kept(self):
        agg, fl = self.agg()
        agg.add("submissions", flair_post("AAAA gains", "Gain", "a"))
        agg.add("submissions", flair_post("AAAA early dump", None, "b"))
        agg.add("submissions", flair_post("AAAA null flair", None, "c", link_flair_text=None))
        agg.add("submissions", flair_post("AAAA due", "Due Diligence", "d"))
        assert fl.frame()["submission_id"].tolist() == ["d"]
        assert fl.posts == 1

    def test_dd_post_without_ticker_is_counted_in_summary_only(self):
        agg, fl = self.agg()
        agg.add("submissions", flair_post("nothing listed here", "DD"))
        assert len(fl.frame()) == 0 and fl.posts == 0
        assert fl.summary().values.tolist() == [["2021-03", "DD", 1]]

    def test_summary_counts_every_flair_value_per_month(self):
        agg, fl = self.agg()
        feb = int(dt.datetime(2021, 2, 10, tzinfo=dt.UTC).timestamp())
        agg.add("submissions", flair_post("x", "Gain"))
        agg.add("submissions", flair_post("x", "Gain", "p2"))
        agg.add("submissions", flair_post("x", None, "p3"))
        agg.add("submissions", flair_post("x", "DD", "p4", ts=feb))
        assert fl.summary().values.tolist() == [
            ["2021-02", "DD", 1],
            ["2021-03", "(none)", 1],
            ["2021-03", "Gain", 2],
        ]

    def test_missing_or_bad_score_and_comment_fields(self):
        agg, fl = self.agg()
        rec = flair_post("AAAA", "DD", score="x")
        del rec["num_comments"]
        agg.add("submissions", rec)
        assert fl.frame()[["score", "num_comments"]].values.tolist() == [[0, 0]]

    def test_comments_and_the_counts_output_are_unchanged(self):
        with_flair, fl = self.agg()
        plain = wsb.Aggregator(wsb.Extractor(SYMBOLS))
        for a in (with_flair, plain):
            a.add("submissions", flair_post("AAAA", "DD"))
            a.add("comments", comment("AAAA"))
        pd.testing.assert_frame_equal(with_flair.frame(), plain.frame())
        assert list(plain.frame().columns) == wsb.COLUMNS
        assert fl.values == {("2021-03", "DD"): 1}

    def test_configurable_flair_list(self):
        agg, fl = self.agg(["Catalyst"])
        agg.add("submissions", flair_post("AAAA", "DD", "a"))
        agg.add("submissions", flair_post("AAAA", "catalyst", "b"))
        assert fl.frame()["submission_id"].tolist() == ["b"]

    def test_plan_flair_only_needs_counts_part_and_no_flair_part(self):
        monthly, big = {"2025-01": "bbb"}, ("2005-06", "2024-12", "aaa")
        existing = {
            wsb.part_name("2024-11", "submissions"),
            wsb.part_name("2024-12", "submissions"),
            wsb.flair_part_name("2024-12"),
        }
        items, left = wsb.plan("2024-11..2025-01", existing, monthly, big, flair_only=True)
        assert [(i["month"], i["kind"], i["flair_only"]) for i in items] == [
            ("2024-11", "submissions", True)
        ]
        assert left == {"uploaded": 1, "no_torrent": 0, "no_counts": 1}
        redo, _ = wsb.plan("2024-12", existing, monthly, big, flair_only=True, redo=True)
        assert len(redo) == 1
        full, _ = wsb.plan("2024-12", set(), monthly, big)
        assert all(not i["flair_only"] for i in full)

    def test_scan_and_year_merge(self, tmp_path):
        agg, fl = self.agg()
        recs = [flair_post("AAAA", "DD", "a"), flair_post("BBB", "Gain", "b")]
        wsb.scan(agg, "submissions", [lines(*recs)])
        parts = tmp_path / "parts"
        wsb.write_parquet(fl.frame(), parts, wsb.flair_part_name("2021-03"))
        wsb.write_parquet(fl.summary(), parts, wsb.flair_summary_part_name("2021-03"))
        out = tmp_path / "out"
        wsb.merge_flair(parts, "2021-03", out)
        year = pd.read_parquet(out / wsb.flair_year_name(2021))
        assert year["submission_id"].tolist() == ["a"]
        summ = pd.read_parquet(out / wsb.flair_summary_year_name(2021))
        assert summ["submissions"].sum() == 2
        wsb.merge_flair(parts, "2021-03..2021-04", tmp_path / "none")
        assert not (tmp_path / "none").exists()  # April's parts are missing


class TestTorrentFallback:
    xml = """<rss><channel>
    <item><title>Reddit comments/submissions 2005-12 to 2025-12</title>
    <infohash>NEW</infohash></item>
    <item><title>Reddit comments/submissions 2005-06 to 2024-12</title>
    <infohash>old</infohash></item>
    <item><title>Reddit comments/submissions 2025-01</title><infohash>m25</infohash></item>
    </channel></rss>"""

    def test_all_months_listing(self):
        assert wsb.all_months_torrents(self.xml) == [
            ("2005-12", "2025-12", "new"),
            ("2005-06", "2024-12", "old"),
        ]

    def run(self, monkeypatch, items, have, **options):
        """`have` = {infohash: [file names]}; any other infohash is a 404."""

        def fake_fetch(session, infohash):
            if infohash not in have:
                raise wsb.TorrentMissing("gone")
            return infohash

        monkeypatch.setattr(wsb, "fetch_torrent", fake_fetch)
        monkeypatch.setattr(wsb, "torrent_files", lambda h: [(f"x/{n}", 7) for n in have[h]])
        return wsb.item_sizes(items, None, wsb.all_months_torrents(self.xml), **options)

    def test_missing_torrent_falls_back(self, monkeypatch):
        items = [
            {"month": "2016-05", "kind": "comments", "infohash": "new"},
            {"month": "2025-01", "kind": "submissions", "infohash": "m25"},
        ]
        sizes = self.run(monkeypatch, items, {"old": ["RC_2016-05.zst"], "m25": ["RS_2025-01.zst"]})
        assert sizes == [7, 7]
        assert [i["infohash"] for i in items] == ["old", "m25"]

    def test_file_not_in_torrent_falls_back(self, monkeypatch):
        items = [{"month": "2016-05", "kind": "comments", "infohash": "new"}]
        self.run(monkeypatch, items, {"new": ["RC_2016-04.zst"], "old": ["RC_2016-05.zst"]})
        assert items[0]["infohash"] == "old"

    def test_archive_first_prefers_the_all_months_torrent(self, monkeypatch):
        have = {"m24": ["RS_2024-11.zst"], "old": ["RS_2024-11.zst"], "m25": ["RS_2025-01.zst"]}

        def items():
            return [
                {"month": "2024-11", "kind": "submissions", "infohash": "m24"},
                {"month": "2025-01", "kind": "submissions", "infohash": "m25"},
            ]

        default, first = items(), items()
        self.run(monkeypatch, default, have)
        self.run(monkeypatch, first, have, archive_first=True)
        assert [i["infohash"] for i in default] == ["m24", "m25"]
        assert [i["infohash"] for i in first] == ["old", "m25"]  # no archive holds 2025-01

    def test_no_cover_raises(self, monkeypatch):
        items = [{"month": "2025-06", "kind": "comments", "infohash": "new"}]
        with pytest.raises(wsb.TorrentMissing):
            self.run(monkeypatch, items, {"old": ["RC_2016-05.zst"]})


class TestBuildEmptyMonth:
    def run(self, monkeypatch, tmp_path, month):
        symbols = tmp_path / "symbols.txt"
        symbols.write_text("AAPL\n")
        monkeypatch.setattr(wsb, "download_file", lambda *a, **k: tmp_path / "x.zst")
        monkeypatch.setattr(wsb, "read_chunks", lambda path: iter([]))
        out = tmp_path / "out"
        code = wsb.build(month, "submissions", "h", symbols, out, tmp_path / "work")
        return code, sorted(p.name for p in out.glob("*.parquet")) if out.exists() else []

    def test_early_month_may_be_empty(self, monkeypatch, tmp_path):
        code, files = self.run(monkeypatch, tmp_path, "2012-02")
        assert code == 0
        assert files == [
            "wsb_flair_part_2012-02.parquet",
            "wsb_flair_summary_part_2012-02.parquet",
            "wsb_part_2012-02_submissions.parquet",
        ]

    def test_later_empty_month_fails(self, monkeypatch, tmp_path):
        code, files = self.run(monkeypatch, tmp_path, "2016-05")
        assert code == 1
        assert files == []


class TestFlairList:
    def test_default_flairs(self):
        match = wsb.flair_matcher(wsb.DEFAULT_FLAIRS)
        for flair in ("DD", "Due Diligence", "Loss", "LOSS", "gain", "YOLO", ":dd: DD", "Gain 🚀"):
            assert match(flair), flair
        for flair in ("ADD", "Discussion", "Gains", "Yolos", "News", ""):
            assert not match(flair), flair

    def test_collector_keeps_rows_with_the_flair_text(self):
        col = wsb.FlairCollector()
        for flair in ("Loss", "YOLO", "Gain", "DD", "Meme"):
            col.add({"id": flair, "link_flair_text": flair}, DAY1, {"AAAA"})
        assert [r[5] for r in col.rows] == ["Loss", "YOLO", "Gain", "DD"]
        assert {f for (_, f) in col.values} == {"Loss", "YOLO", "Gain", "DD", "Meme"}

    def test_dd_only_list_still_works(self):
        col = wsb.FlairCollector(wsb.DD_FLAIRS)
        col.add({"id": "a", "link_flair_text": "Loss"}, DAY1, {"AAAA"})
        col.add({"id": "b", "link_flair_text": "DD"}, DAY1, {"AAAA"})
        assert [r[5] for r in col.rows] == ["DD"]


class TestExtraSubreddits:
    def test_parse_extras(self):
        assert wsb.parse_extras("Stocks, investing,,wallstreetbets,stocks") == [
            "stocks",
            "investing",
        ]
        assert wsb.parse_extras("") == [] and wsb.parse_extras(None) == []
        with pytest.raises(ValueError):
            wsb.parse_extras("bad name")

    def test_names(self):
        assert wsb.part_name("2021-03", "comments") == "wsb_part_2021-03_comments.parquet"
        assert (
            wsb.part_name("2021-03", "comments", "Stocks")
            == "reddit_stocks_part_2021-03_comments.parquet"
        )
        assert wsb.year_name(2021, "options") == "reddit_options_counts_2021.parquet"
        assert wsb.year_name(2021) == "wsb_counts_2021.parquet"

    def test_lines_of_several_subreddits(self):
        data = lines(
            comment("AAAA", sub="stocks"),
            comment("BBB", sub="other"),
            comment("CCCC", sub="Investing"),
            comment("AAAA", sub="wallstreetbets"),
        )
        names = ["stocks", "investing"]
        got = [json.loads(x)["body"] for x in wsb.subreddit_lines([data], names, variants=True)]
        assert got == ["AAAA", "CCCC"]
        got = [json.loads(x)["body"] for x in wsb.subreddit_lines([data], names)]
        assert got == ["AAAA"]  # without variants only the given spelling is searched

    def test_routing(self, extractor):
        data = (
            lines(
                comment("AAAA", sub="stocks"),
                comment("BBB", sub="STOCKS"),
                comment("CCCC", sub="Options"),
                comment("AAAA", sub="wallstreetbets"),
                comment("AAAA", sub="notwanted"),
                comment("AAAA", sub="stocksandmore"),
            )
            + b'{"subreddit":"stocks" broken\n'
        )
        routes = {k: wsb.Aggregator(extractor) for k in ("wallstreetbets", "stocks", "options")}
        for size in (13, len(data)):
            chunks = [data[i : i + size] for i in range(0, len(data), size)]
            for agg in routes.values():
                agg.cells.clear()
            matched = wsb.scan_routes(routes, "comments", chunks)
            assert matched == {"wallstreetbets": 1, "stocks": 2, "options": 1}
        assert set(routes["stocks"].frame()["ticker"]) == {"AAAA", "BBB"}
        assert set(routes["options"].frame()["ticker"]) == {"CCCC"}
        assert set(routes["wallstreetbets"].frame()["ticker"]) == {"AAAA"}

    def test_plan_with_extras(self):
        monthly = {"2021-03": "h"}
        have = {wsb.part_name("2021-03", k) for k in wsb.KINDS}
        items, left = wsb.plan("2021-03", have, monthly, None, extras=["stocks"])
        assert [(i["kind"], i["wsb"], i["extras"]) for i in items] == [
            ("comments", False, "stocks"),
            ("submissions", False, "stocks"),
        ]
        have |= {wsb.part_name("2021-03", "comments", "stocks")}
        items, left = wsb.plan("2021-03", have, monthly, None, extras=["stocks"])
        assert [i["kind"] for i in items] == ["submissions"] and left["uploaded"] == 1
        items, _ = wsb.plan("2021-03", have, monthly, None, redo=True, extras=["stocks"])
        assert [(i["wsb"], i["extras"]) for i in items] == [(True, "stocks")] * 2
        items, _ = wsb.plan("2021-03", set(), monthly, None)
        assert [(i["wsb"], i["extras"]) for i in items] == [(True, "")] * 2

    def test_estimate_grows_with_extras(self):
        items = [{"month": "2021-03"}]
        base = wsb.estimate(items, [10**10])
        more = wsb.estimate(items, [10**10], extras=4)
        assert more["longest_job_min"] > base["longest_job_min"]
        assert base["total_gb"] == more["total_gb"] == 10

    def test_build_writes_extra_parts(self, monkeypatch, tmp_path):
        symbols = tmp_path / "symbols.txt"
        symbols.write_text("AAAA\nBBB\n")
        data = lines(
            submission("AAAA"),
            {**submission("BBB"), "subreddit": "Stocks"},
            {**submission("BBB"), "subreddit": "other"},
        )
        monkeypatch.setattr(wsb, "download_file", lambda *a, **k: tmp_path / "x.zst")
        monkeypatch.setattr(wsb, "read_chunks", lambda path: iter([data]))
        out = tmp_path / "out"
        code = wsb.build(
            "2021-03", "submissions", "h", symbols, out, tmp_path / "work", extras=["stocks"]
        )
        assert code == 0
        names = sorted(p.name for p in out.glob("*.parquet"))
        assert names == [
            "reddit_stocks_part_2021-03_submissions.parquet",
            "wsb_flair_part_2021-03.parquet",
            "wsb_flair_summary_part_2021-03.parquet",
            "wsb_part_2021-03_submissions.parquet",
        ]
        stocks = pd.read_parquet(out / names[0])
        assert list(stocks["ticker"]) == ["BBB"]
        main = pd.read_parquet(out / "wsb_part_2021-03_submissions.parquet")
        assert list(main["ticker"]) == ["AAAA"]

    def test_build_extras_only(self, monkeypatch, tmp_path):
        symbols = tmp_path / "symbols.txt"
        symbols.write_text("AAAA\n")
        data = lines({**submission("AAAA"), "subreddit": "stocks"})
        monkeypatch.setattr(wsb, "download_file", lambda *a, **k: tmp_path / "x.zst")
        monkeypatch.setattr(wsb, "read_chunks", lambda path: iter([data]))
        out = tmp_path / "out"
        code = wsb.build(
            "2021-03",
            "submissions",
            "h",
            symbols,
            out,
            tmp_path / "w",
            extras=["stocks"],
            wsb=False,
        )
        assert code == 0  # no wallstreetbets line is not an error when it is not asked for
        assert [p.name for p in out.glob("*.parquet")] == [
            "reddit_stocks_part_2021-03_submissions.parquet"
        ]


def test_release_routing() -> None:
    assert wsb.release_for("wsb_part_2020-01_comments.parquet") == "wsb-mentions"
    assert wsb.release_for("wsb_symbols.txt") == "wsb-mentions"
    assert wsb.release_for("wsb_flair_2020.parquet") == "wsb-mentions"
    assert wsb.release_for("reddit_stocks_part_2020-01_comments.parquet") == "reddit-stocks"
    assert wsb.release_for("reddit_stocks_counts_2020.parquet") == "reddit-stocks"
    assert wsb.release_for("reddit_penny_stocks_counts_2020.parquet") == "reddit-penny_stocks"
    grouped = wsb.group_by_release(
        ["wsb_part_2020-01_comments.parquet", "reddit_options_counts_2020.parquet"]
    )
    assert grouped == {
        "wsb-mentions": ["wsb_part_2020-01_comments.parquet"],
        "reddit-options": ["reddit_options_counts_2020.parquet"],
    }


def test_planned_files_and_overflow_guard() -> None:
    items = [
        {"month": "2020-01", "kind": "submissions", "wsb": True, "extras": "stocks,options"},
        {"month": "2020-01", "kind": "comments", "wsb": False, "extras": "stocks"},
    ]
    assert sorted(wsb.planned_files(items)) == sorted(
        [
            "wsb_part_2020-01_submissions.parquet",
            "wsb_flair_part_2020-01.parquet",
            "wsb_flair_summary_part_2020-01.parquet",
            "reddit_stocks_part_2020-01_submissions.parquet",
            "reddit_options_part_2020-01_submissions.parquet",
            "reddit_stocks_part_2020-01_comments.parquet",
        ]
    )
    existing = [f"reddit_stocks_part_2019-{i}.parquet" for i in range(1, 931)]
    over = wsb.release_overflow(existing, items, guard=950)
    assert over == {"reddit-stocks": 930 + 2 + wsb.YEAR_FILE_MARGIN}
    assert wsb.release_overflow(existing[:100], items, guard=950) == {}
    # a part already in the release is replaced, not added
    again = wsb.release_overflow(["reddit_stocks_part_2020-01_comments.parquet"], items, guard=21)
    assert again["reddit-stocks"] == 2 + wsb.YEAR_FILE_MARGIN


def test_asset_names_pages_through_all_assets(monkeypatch: pytest.MonkeyPatch) -> None:
    pages = {1: 100, 2: 100, 3: 37}

    def fake_gh(args, check=True):
        url = args[1]
        if url.endswith("/releases/tags/reddit-x"):
            out = json.dumps({"id": 7})
        else:
            page = int(url.rsplit("page=", 1)[1])
            out = json.dumps([{"name": f"f{page}_{i}"} for i in range(pages[page])])
        return type("R", (), {"returncode": 0, "stdout": out})()

    monkeypatch.setattr(wsb, "_gh", fake_gh)
    assert len(wsb.asset_names("o/r", "reddit-x")) == 237


def test_asset_names_missing_release(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(wsb, "_gh", lambda a, check=True: type("R", (), {"returncode": 1})())
    assert wsb.asset_names("o/r", "reddit-none") == []


def test_upload_retries_and_routes(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    calls: list[list[str]] = []
    state = {"fails": 2}

    def fake_gh(args, check=True):
        calls.append(args)
        rc = 0
        if args[:2] == ["release", "upload"] and state["fails"]:
            state["fails"] -= 1
            rc = 1
        return type("R", (), {"returncode": rc, "stdout": ""})()

    monkeypatch.setattr(wsb, "_gh", fake_gh)
    monkeypatch.setattr(wsb, "release_id", lambda r, t: 1)
    monkeypatch.setattr(wsb, "asset_names", lambda r, t: [])
    files = [tmp_path / "wsb_part_2020-01_comments.parquet"]
    files += [tmp_path / "reddit_stocks_part_2020-01_comments.parquet"]
    sleeps: list[int] = []
    done = wsb.upload_files("o/r", files, sleep=sleeps.append)
    assert done == {"wsb-mentions": 1, "reddit-stocks": 1}
    assert sleeps == [30, 60]
    tags = [c[2] for c in calls if c[:2] == ["release", "upload"]]
    assert tags == ["wsb-mentions", "wsb-mentions", "wsb-mentions", "reddit-stocks"]


def test_upload_refuses_full_release(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    monkeypatch.setattr(wsb, "release_id", lambda r, t: 1)
    monkeypatch.setattr(wsb, "asset_names", lambda r, t: [f"a{i}" for i in range(1000)])
    with pytest.raises(RuntimeError, match="1000 limit"):
        wsb.upload_files("o/r", [tmp_path / "wsb_part_2020-01_comments.parquet"])
