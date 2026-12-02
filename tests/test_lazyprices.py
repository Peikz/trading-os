"""Filing text comparison on synthetic filings (no network)."""

import datetime as dt
import math

import numpy as np
import pytest
import requests

from trading_os import lazyprices as lp

RISK = (
    "we depend on a small number of suppliers and any disruption could harm our results. "
    "changes in demand for our products may reduce revenue. we may fail to hire key staff. "
) * 12

BUSINESS = "the company designs and sells widgets to industrial customers across many regions. " * 8


def html_filing(business=BUSINESS, risk=RISK, toc=True):
    contents = (
        "<p>Item 1. Business</p><p>Item 1A. Risk Factors</p><p>Item 1B. Unresolved Staff "
        "Comments</p><p>Item 2. Properties</p>"
        if toc
        else ""
    )
    return (
        "<html><body><style>p {color: red}</style>"
        f"{contents}<p>Item 1. Business</p><p>{business}</p>"
        f"<p>Item 1A. Risk Factors</p><p>{risk}</p>"
        "<p>Item 1B. Unresolved Staff Comments</p><p>None.</p>"
        "<p>Item 2. Properties</p><p>We lease offices in several cities for our staff.</p>"
        "</body></html>"
    )


def submission(body, form="10-K", accepted="20140314163012", period="20131231", extra=True):
    text = (
        f"<SEC-HEADER>\n<ACCEPTANCE-DATETIME>{accepted}\nCONFORMED SUBMISSION TYPE:\t{form}\n"
        f"CONFORMED PERIOD OF REPORT:\t{period}\n</SEC-HEADER>\n"
        f"<DOCUMENT>\n<TYPE>{form}\n<SEQUENCE>1\n<TEXT>\n{body}\n</TEXT>\n</DOCUMENT>\n"
    )
    if extra:
        text += "<DOCUMENT>\n<TYPE>EX-21\n<TEXT>\nsubsidiaries\n</TEXT>\n</DOCUMENT>\n"
    return text.encode()


# --- quarters -------------------------------------------------------------------------------


def test_quarter_range_and_bounds():
    assert lp.quarter_range("2014Q3..2015Q1") == ["2014Q3", "2014Q4", "2015Q1"]
    assert lp.quarter_range("2020Q2") == ["2020Q2"]
    assert lp.quarter_bounds("2014Q4") == (dt.date(2014, 10, 1), dt.date(2014, 12, 31))
    assert lp.quarter_bounds("2014Q1") == (dt.date(2014, 1, 1), dt.date(2014, 3, 31))
    with pytest.raises(ValueError):
        lp.parse_quarter("2014-Q1")


def test_prior_quarters_cover_the_year_earlier_window():
    assert lp.prior_quarters("2015Q1") == ["2013Q4", "2014Q1", "2014Q2"]
    assert lp.prior_quarters("2015Q3") == ["2014Q2", "2014Q3", "2014Q4"]
    for q in ("2014Q1", "2016Q4", "2021Q2"):
        assert q not in lp.prior_quarters(q)


# --- index ----------------------------------------------------------------------------------

INDEX = """Form Type  Company Name  CIK  Date Filed  File Name
---------------------------------------------------------------------------------------------------------
10-K  ALPHA WIDGETS INC  1111  2014-03-14  edgar/data/1111/0001111-14-000001.txt
10-K/A  ALPHA WIDGETS INC  1111  2014-04-02  edgar/data/1111/0001111-14-000009.txt
10-Q  3M CO  66740  20140501  edgar/data/66740/0000066740-14-000020.txt
10-Q  BETA 10-K CORP  2222  2014-05-02  edgar/data/2222/0002222-14-000003.txt
10-Q/A  BETA 10-K CORP  2222  2014-05-20  edgar/data/2222/0002222-14-000004.txt
8-K  GAMMA INC  3333  2014-05-02  edgar/data/3333/0003333-14-000001.txt
10-K405  DELTA INC  4444  2014-05-02  edgar/data/4444/0004444-14-000001.txt
10-Q  BETA 10-K CORP  2222  2014-05-02  edgar/data/2222/0002222-14-000003.txt
"""


def test_parse_index_keeps_10k_and_10q_only_once():
    rows = lp.parse_index(INDEX)
    assert [(r.cik, r.form, r.filed) for r in rows] == [
        (1111, "10-K", "2014-03-14"),
        (66740, "10-Q", "2014-05-01"),
        (2222, "10-Q", "2014-05-02"),
    ]
    assert rows[0].path == "edgar/data/1111/0001111-14-000001.txt"


# --- stripping ------------------------------------------------------------------------------


def test_clean_text_strips_markup_and_hidden_blocks():
    raw = (
        "<html><body><ix:header><ix:hidden>hiddenfact 12345</ix:hidden></ix:header>"
        "<script>var x = 1;</script><p>Revenue &amp; Costs&nbsp;rose</p>"
        "<div>Second   line</div><table><tr><td>Total</td><td>1,234</td></tr></table></body></html>"
    )
    text = lp.clean_text(raw)
    assert "hiddenfact" not in text and "var x" not in text and "<" not in text
    assert "revenue & costs rose" in text
    assert "second line" in text.split("\n")
    assert "1,234" in text
    dropped = lp.clean_text(raw, drop_numbers=True)
    assert "total" not in dropped and "1,234" not in dropped


def test_clean_text_plain_text_joins_wrapped_lines():
    raw = "ITEM 1A.  RISK FACTORS\n\nWe depend on\nsuppliers for parts.\n\nNext paragraph here."
    assert (
        lp.clean_text(raw)
        == "item 1a. risk factors\nwe depend on suppliers for parts.\nnext paragraph here."
    )


def test_words_and_sentences_with_numbers():
    text = "revenue was 1,234.5 in 2014. we don't expect growth. short one."
    assert lp.words(text) == [
        "revenue",
        "was",
        "1,234.5",
        "in",
        "2014",
        "we",
        "don't",
        "expect",
        "growth",
        "short",
        "one",
    ]
    assert "1,234.5" not in lp.words(text, drop_numbers=True)
    # a sentence under four words is dropped; numbers do not count when they are dropped
    assert lp.sentences(text) == ["revenue was 1,234.5 in 2014", "we don't expect growth"]
    assert lp.sentences("sales rose 12 percent. we expect more.", drop_numbers=True) == []


# --- sections -------------------------------------------------------------------------------


def test_find_risk_factors_skips_the_table_of_contents():
    text = lp.clean_text(html_filing())
    section = lp.find_risk_factors(text)
    assert section is not None
    assert section.startswith("item 1a")
    assert "suppliers" in section
    assert "widgets" not in section and "we lease offices" not in section


def test_find_risk_factors_ignores_cross_references_and_short_sections():
    text = lp.clean_text(html_filing(risk="none."))
    assert lp.find_risk_factors(text) is None
    mid_sentence = "<p>" + BUSINESS + " see item 1a. risk factors for details.</p>"
    assert lp.find_risk_factors(lp.clean_text(mid_sentence)) is None


def test_find_risk_factors_in_a_quarterly_report():
    body = (
        "<p>Item 1. Legal Proceedings</p><p>none.</p>"
        f"<p>Item 1A. Risk Factors</p><p>{RISK}</p>"
        "<p>Item 2. Unregistered Sales of Equity Securities</p><p>none.</p>"
    )
    assert "suppliers" in lp.find_risk_factors(lp.clean_text(body))


# --- similarity math ------------------------------------------------------------------------


def arrays(counted):
    ordered = sorted(counted)
    return np.array(ordered, dtype=np.uint32), np.array(
        [counted[k] for k in ordered], dtype=np.uint16
    )


def test_cosine_jaccard_overlap_by_hand():
    wa, ca = arrays({1: 1, 2: 1})
    wb, cb = arrays({2: 1, 3: 1})
    assert lp.cosine(wa, ca, wb, cb) == pytest.approx(0.5)
    assert lp.jaccard(wa, wb) == pytest.approx(1 / 3)
    sa, sb = np.array([1, 2, 3], dtype=np.uint32), np.array([2, 3, 4, 5], dtype=np.uint32)
    assert lp.overlap(sa, sb) == pytest.approx(2 * 2 / 7)
    assert lp.cosine(wa, ca, wa, ca) == pytest.approx(1.0)
    assert lp.jaccard(wa, wa) == 1.0 and lp.overlap(sa, sa) == 1.0
    assert math.isnan(lp.cosine(wa, ca, *arrays({})))
    assert math.isnan(lp.overlap(sa, np.empty(0, dtype=np.uint32)))


def test_similarity_of_identical_and_changed_filings():
    base = lp.fingerprint(lp.clean_text(html_filing()))
    same = lp.fingerprint(lp.clean_text(html_filing()))
    out = lp.similarities(same, base)
    assert all(v == pytest.approx(1.0) for v in out.values())

    changed_risk = RISK + "a new pandemic could close our factories and stop all shipments. " * 3
    changed = lp.fingerprint(lp.clean_text(html_filing(risk=changed_risk)))
    out = lp.similarities(changed, base)
    assert out["sim_cos_1a"] < 1 and out["sim_jac_1a"] < 1 and out["sim_sent_1a"] < 1
    assert out["sim_cos"] > out["sim_cos_1a"]  # the business text did not change

    no_risk = lp.fingerprint(lp.clean_text(html_filing(risk="none.")))
    out = lp.similarities(no_risk, base)
    assert not no_risk.found_1a
    assert math.isnan(out["sim_cos_1a"]) and not math.isnan(out["sim_cos"])


# --- one filing -----------------------------------------------------------------------------


def test_read_submission_stops_after_the_primary_document():
    data = submission("<p>body</p>", extra=True)
    read = []

    def chunks():
        for i in range(0, len(data), 40):
            read.append(i)
            yield data[i : i + 40]

    got = lp.read_submission(chunks())
    assert got is not None and b"</DOCUMENT>" in got
    assert len(got) < len(data) and len(read) < len(data) // 40 + 1


def test_read_submission_none_when_no_main_document_or_too_large():
    other = submission("x", form="8-K")
    assert lp.read_submission([other]) is None
    assert lp.read_submission([submission(html_filing())], limit=100) is None


def test_analyze_reads_header_and_document():
    header, result = lp.analyze(submission(html_filing()))
    assert header == {"accepted": "2014-03-14", "period": "2013-12-31"}
    assert result.found_1a and result.n_words > 200
    assert lp.analyze(submission("<p>cover page only</p>")) is None
    assert lp.analyze(submission("x", form="8-K")) is None


def test_drop_numbers_changes_the_word_count():
    body = html_filing(business=BUSINESS + " revenue was 1,200 and 3,400 in 2014. " * 6)
    keep = lp.analyze(submission(body))[1]
    drop = lp.analyze(submission(body), drop_numbers=True)[1]
    assert drop.n_words < keep.n_words


# --- fingerprints on disk, priors -----------------------------------------------------------


def test_priors_pick_the_filing_closest_to_a_year_earlier(tmp_path):
    base = lp.fingerprint(lp.clean_text(html_filing()))
    rows = [
        (7, "10-Q", "2013-05-01", "2013-03-31", base),
        (7, "10-Q", "2013-08-02", "2013-06-30", lp.Print()),
        (7, "10-K", "2013-03-01", "2012-12-31", lp.Print()),
    ]
    path = tmp_path / lp.vector_name("2013Q2")
    import pyarrow.parquet as pq

    pq.write_table(lp.vector_frame(rows), path)
    priors = lp.Priors()
    assert priors.add_file(path) == 3
    found = priors.find(7, "10-Q", dt.date(2014, 5, 2))
    assert found is not None and found[0] == dt.date(2013, 5, 1)
    assert np.array_equal(found[1].words, base.words) and found[1].found_1a
    assert priors.find(7, "10-Q", dt.date(2014, 11, 1)) is None  # 455 days back
    assert priors.find(7, "10-K", dt.date(2014, 3, 3)) is not None
    assert priors.find(7, "10-K", dt.date(2013, 12, 1)) is None  # too recent
    assert priors.find(8, "10-Q", dt.date(2014, 5, 2)) is None


def test_load_priors_counts_missing_files(tmp_path):
    import pyarrow.parquet as pq

    pq.write_table(lp.vector_frame([]), tmp_path / lp.vector_name("2014Q1"))
    _, loaded, missing = lp.load_priors(tmp_path, "2015Q1", drop_numbers=False)
    assert (loaded, missing) == (1, 2)
    _, loaded, missing = lp.load_priors(tmp_path, "2015Q1", drop_numbers=True)
    assert (loaded, missing) == (0, 3)


# --- a quarter ------------------------------------------------------------------------------


def filings():
    return [
        lp.Filing(1, "10-K", "2014-03-14", "edgar/data/1/a.txt"),
        lp.Filing(2, "10-K", "2014-03-15", "edgar/data/2/b.txt"),
        lp.Filing(3, "10-Q", "2014-03-16", "edgar/data/3/c.txt"),
        lp.Filing(4, "10-Q", "2014-03-17", "edgar/data/4/d.txt"),
    ]


def test_build_quarter_compares_and_counts():
    old = lp.fingerprint(lp.clean_text(html_filing()))
    priors = lp.Priors()
    priors.by_key[(1, "10-K")].append((dt.date(2013, 3, 14), old))
    priors.by_key[(3, "10-Q")].append((dt.date(2013, 3, 15), old))
    new_body = html_filing(risk=RISK + "cyber attacks may expose our data to thieves. " * 4)
    docs = {
        "edgar/data/1/a.txt": submission(new_body),
        "edgar/data/2/b.txt": submission(html_filing()),
        "edgar/data/3/c.txt": submission(html_filing(), form="10-Q", accepted="20140316170000"),
    }

    def fetch(item):
        if item.cik == 4:
            raise requests.ConnectionError("down")
        return docs[item.path]

    frame, vectors, counts = lp.build_quarter(filings(), fetch, priors, threads=2)
    assert counts == {"filings": 4, "no_text": 0, "failed": 1, "compared": 2}
    assert list(frame.columns) == lp.COLUMNS
    assert frame["cik"].tolist() == [1, 2, 3]
    by_cik = frame.set_index("cik")
    assert by_cik.loc[1, "prior_filed"] == "2013-03-14"
    assert 0 < by_cik.loc[1, "sim_cos_1a"] < 1
    assert by_cik.loc[3, "sim_cos"] == pytest.approx(1.0)
    assert by_cik.loc[3, "filed"] == "2014-03-16" and by_cik.loc[3, "period"] == "2013-12-31"
    assert math.isnan(by_cik.loc[2, "sim_cos"]) and by_cik.loc[2, "prior_filed"] == ""
    assert by_cik["found_1a"].all()
    assert vectors.num_rows == 3


def test_build_quarter_without_priors_and_with_missing_documents():
    docs = {"edgar/data/1/a.txt": submission(html_filing())}
    frame, vectors, counts = lp.build_quarter(
        filings()[:2], lambda item: docs.get(item.path), None, threads=1
    )
    assert counts["no_text"] == 1 and counts["compared"] == 0 and counts["failed"] == 0
    assert frame["sim_cos"].isna().all() and vectors.num_rows == 1


def test_fetcher_retries_then_gives_up():
    class Response:
        def __init__(self, code, body=b""):
            self.status_code, self.body = code, body

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def raise_for_status(self):
            if self.status_code >= 400:
                raise requests.HTTPError("bad")

        def iter_content(self, size):
            yield self.body

    class Session:
        def __init__(self, codes):
            self.codes, self.calls = list(codes), 0

        def get(self, url, **kwargs):
            self.calls += 1
            code = self.codes.pop(0)
            return Response(code, submission(html_filing()) if code == 200 else b"")

    naps = []
    limiter = lp.RateLimiter(1000)
    ok = lp.Fetcher(Session([429, 200]), limiter, sleep=naps.append)
    assert ok.filing(lp.Filing(1, "10-K", "2014-01-01", "edgar/x.txt")) is not None
    assert naps == [5]
    missing = lp.Fetcher(Session([404]), limiter, sleep=naps.append)
    assert missing.filing(lp.Filing(1, "10-K", "2014-01-01", "edgar/x.txt")) is None
    broken = Session([503] * lp.RETRIES)
    with pytest.raises(requests.HTTPError):
        lp.Fetcher(broken, limiter, sleep=naps.append).filing(
            lp.Filing(1, "10-K", "2014-01-01", "edgar/x.txt")
        )
    assert broken.calls == lp.RETRIES


def test_rate_limiter_spaces_calls():
    now, naps = [0.0], []

    def sleep(seconds):
        naps.append(seconds)
        now[0] += seconds

    limiter = lp.RateLimiter(4, clock=lambda: now[0], sleep=sleep)
    for _ in range(3):
        limiter.wait()
    assert naps == [pytest.approx(0.25), pytest.approx(0.25)]


# --- planning and skip logic ----------------------------------------------------------------


def test_plan_groups_quarters_by_year_and_skips_uploaded():
    spec = "2014Q3..2015Q2"
    assert lp.plan(spec, set()) == [
        {"year": 2014, "quarters": "2014Q3 2014Q4"},
        {"year": 2015, "quarters": "2015Q1 2015Q2"},
    ]
    have = {"lazy_2014Q3.parquet", "lazy_2014Q4.parquet", "lazy_2015Q1.parquet"}
    assert lp.plan(spec, have) == [{"year": 2015, "quarters": "2015Q2"}]
    assert lp.plan(spec, have, redo=True)[0]["quarters"] == "2014Q3 2014Q4"
    # vector files alone do not count as built; the drop-numbers variant has its own names
    assert len(lp.plan("2014Q1", {"lazyvec_2014Q1.parquet"})) == 1
    assert lp.plan("2014Q1", {"lazy_2014Q1.parquet"}, drop_numbers=True) == [
        {"year": 2014, "quarters": "2014Q1"}
    ]
    assert lp.plan("2014Q1", {"lazy_2014Q1_dn.parquet"}, drop_numbers=True) == []


def test_estimate_counts_requests_and_minutes():
    est = lp.estimate({"10-K": 3000, "10-Q": 5999}, rate=8)
    assert est["filings"] == 8999 and est["requests"] == 9000
    assert est["minutes"] == pytest.approx(18.75)


def test_plan_cli_prints_only_the_matrix(tmp_path, capsys):
    existing = tmp_path / "existing.txt"
    existing.write_text("lazy_2014Q1.parquet\n")
    assert lp.main(["plan", "--quarters", "2014Q1..2014Q2", "--existing", str(existing)]) == 0
    out = capsys.readouterr().out
    assert out.strip() == '{"include": [{"year": 2014, "quarters": "2014Q2"}]}'
    assert lp.main(["priors", "--quarter", "2015Q1"]) == 0
    assert capsys.readouterr().out.split() == ["2013Q4", "2014Q1", "2014Q2"]
