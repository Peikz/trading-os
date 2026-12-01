"""Year-on-year text change of 10-K and 10-Q filings (Emil, 2 Dec 2026).

For one calendar quarter (YYYYQn) the job reads the EDGAR full index (form.idx), keeps the
10-K and 10-Q filings (amendments are not kept), fetches each filing's primary document,
strips the markup, normalises the text and compares it with the same company's previous filing
of the same form: the one filed about a year earlier (a 10-Q against the 10-Q of the same
quarter a year before, a 10-K against the previous 10-K). The comparison is three numbers on
the whole text and the same three on the Risk Factors section (Item 1A) when it is found:

- cosine similarity of the word counts,
- Jaccard similarity of the word sets,
- sentence overlap: twice the number of identical sentences over the sentences of both
  filings (a cheap stand-in for a minimum-edit ratio: an edited sentence counts as one change).

Only a fingerprint of each filing is kept, never its text: hashed word counts, the set of
hashed sentences, and the same for Item 1A. The fingerprints of a quarter are written next to
the results (`lazyvec_*.parquet`), so a later quarter can compare against them without
fetching the old filings again. A quarter whose fingerprints are missing is primed first (same
fetch, no comparison). SEC access follows sec.py: the User-Agent comes from the SEC_USER_AGENT
secret and requests stay under 8 a second. This repo is public: logs print counts only, and
nothing runs through a model.
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import math
import os
import re
import sys
import threading
import time
import zlib
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import requests

from trading_os.logsafe import status
from trading_os.store import PARQUET_OPTIONS

INDEX_URL = "https://www.sec.gov/Archives/edgar/full-index/{year}/QTR{q}/form.idx"
ARCHIVE_URL = "https://www.sec.gov/Archives/{path}"
FORMS = ("10-K", "10-Q")
REQUESTS_PER_SECOND = 8.0
FETCH_THREADS = 12
RETRIES = 4
CHUNK = 1 << 18
MAX_BYTES = 60 << 20  # a primary document larger than this is skipped
MIN_WORDS = 200  # fewer words than this is not a filing text (cover page only, empty exhibit)
MIN_SENTENCE_WORDS = 4
MIN_1A_WORDS = 100
PRIOR_MIN_DAYS, PRIOR_MAX_DAYS = 330, 400  # the filing "a year earlier" is found in this window
FAIL_SHARE = 0.005  # more fetch failures than this share of a quarter: the quarter fails

COLUMNS = [
    "cik", "form", "filed", "period", "prior_filed",
    "sim_cos", "sim_jac", "sim_sent", "sim_cos_1a", "sim_jac_1a", "sim_sent_1a",
    "n_words", "found_1a",
]  # fmt: skip
VEC_COLUMNS = ["cik", "form", "filed", "period"]
ARRAYS = {
    "words": pa.uint32(), "counts": pa.uint16(), "sents": pa.uint32(),
    "words_1a": pa.uint32(), "counts_1a": pa.uint16(), "sents_1a": pa.uint32(),
}  # fmt: skip


# --- quarters -------------------------------------------------------------------------------


def parse_quarter(text: str) -> tuple[int, int]:
    match = re.fullmatch(r"(\d{4})Q([1-4])", text.strip())
    if not match:
        raise ValueError(f"not a quarter: {text!r} (use YYYYQn)")
    return int(match[1]), int(match[2])


def quarter_range(spec: str) -> list[str]:
    """'2014Q3..2015Q1' -> ['2014Q3', '2014Q4', '2015Q1']; a single quarter passes through."""
    first, _, last = spec.partition("..")
    year, q = parse_quarter(first)
    end = parse_quarter(last or first)
    out = []
    while (year, q) <= end:
        out.append(f"{year}Q{q}")
        year, q = (year + 1, 1) if q == 4 else (year, q + 1)
    return out


def quarter_bounds(quarter: str) -> tuple[dt.date, dt.date]:
    year, q = parse_quarter(quarter)
    start = dt.date(year, 3 * q - 2, 1)
    nxt = dt.date(year + (q == 4), 1 if q == 4 else 3 * q + 1, 1)
    return start, nxt - dt.timedelta(days=1)


def quarter_of(day: dt.date) -> str:
    return f"{day.year}Q{(day.month - 1) // 3 + 1}"


def prior_quarters(quarter: str) -> list[str]:
    """Quarters whose filings can be "a year earlier" than a filing of `quarter`."""
    start, end = quarter_bounds(quarter)
    lo = quarter_of(start - dt.timedelta(days=PRIOR_MAX_DAYS))
    hi = quarter_of(end - dt.timedelta(days=PRIOR_MIN_DAYS))
    return quarter_range(f"{lo}..{hi}")


def suffix(drop_numbers: bool) -> str:
    return "_dn" if drop_numbers else ""


def result_name(quarter: str, drop_numbers: bool = False) -> str:
    return f"lazy_{quarter}{suffix(drop_numbers)}.parquet"


def vector_name(quarter: str, drop_numbers: bool = False) -> str:
    return f"lazyvec_{quarter}{suffix(drop_numbers)}.parquet"


# --- the index ------------------------------------------------------------------------------

INDEX_LINE = re.compile(
    r"^(10-K|10-Q)\s+(?:.*?)\s+(\d{1,10})\s+(\d{4}-\d{2}-\d{2}|\d{8})\s+(edgar/\S+)\s*$"
)


@dataclass(frozen=True)
class Filing:
    cik: int
    form: str
    filed: str  # date in the index, YYYY-MM-DD
    path: str


def parse_index(text: str) -> list[Filing]:
    """10-K and 10-Q rows of a form.idx (amendments never match), one per file name."""
    out, seen = [], set()
    for line in text.splitlines():
        match = INDEX_LINE.match(line)
        if not match or match[4] in seen:
            continue
        seen.add(match[4])
        filed = match[3] if "-" in match[3] else f"{match[3][:4]}-{match[3][4:6]}-{match[3][6:]}"
        out.append(Filing(int(match[2]), match[1], filed, match[4]))
    return out


# --- text -----------------------------------------------------------------------------------

IX_HEADER = re.compile(r"<ix:header>.*?</ix:header>", re.I | re.S)
SCRIPT_STYLE = re.compile(r"<(script|style)\b.*?</\1\s*>", re.I | re.S)
TABLE = re.compile(r"<table\b.*?</table\s*>", re.I | re.S)
BREAK_TAG = re.compile(r"</?(?:p|div|br|tr|li|ul|ol|h[1-6]|table|center|hr|title)\b[^<>]*>", re.I)
TAG = re.compile(r"<[^<>]{0,2000}>")
LOOKS_HTML = re.compile(r"<(?:html|body|p|div|br|table)\b", re.I)
WORD = re.compile(r"[a-z]+(?:'[a-z]+)?|\d+(?:[.,]\d+)*")
SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+|\n")

DASH = "-–—"
RISK_START = re.compile(rf"^[ \t]*item\s*1a\s*[.:{DASH}]*\s*risk\s+factors", re.M)
RISK_END = re.compile(
    rf"^[ \t]*item\s*(?:1b|1c|2|3)\s*[.:{DASH}]*\s*"
    r"(?:unresolved\s+staff|cybersecurity|properties|legal\s+proceedings|unregistered\s+sales"
    r"|mine\s+safety|defaults)",
    re.M,
)


def clean_text(raw: str, drop_numbers: bool = False) -> str:
    """Markup stripped, entities decoded, lowercased, whitespace collapsed. Block tags and (in a
    plain-text filing) blank lines become line breaks, so headings stay on their own line.
    `drop_numbers` also removes tables, and the number words are dropped by `words`."""
    html_like = bool(LOOKS_HTML.search(raw[:200_000]))
    text = IX_HEADER.sub(" ", raw)
    text = SCRIPT_STYLE.sub(" ", text)
    if drop_numbers:
        text = TABLE.sub(" ", text)
    text = TAG.sub(" ", BREAK_TAG.sub("\n", text))
    text = html.unescape(text).replace("\xa0", " ").lower()
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    if not html_like:  # hard-wrapped text: a blank line is a paragraph, a single break is not
        text = re.sub(r"\n ?\n[\n ]*", "\x00", text).replace("\n", " ").replace("\x00", "\n")
    return re.sub(r" ?\n[ \n]*", "\n", text).strip()


def find_risk_factors(text: str) -> str | None:
    """Item 1A of a cleaned text: from its heading to the next item heading. Table-of-contents
    entries produce tiny spans, so the longest span is the section."""
    ends = [m.start() for m in RISK_END.finditer(text)]
    best = None
    for start in (m.start() for m in RISK_START.finditer(text)):
        end = next((e for e in ends if e > start), None)
        if end is not None and (best is None or end - start > best[1] - best[0]):
            best = (start, end)
    if best is None:
        return None
    section = text[best[0] : best[1]]
    return section if len(WORD.findall(section)) >= MIN_1A_WORDS else None


def words(text: str, drop_numbers: bool = False) -> list[str]:
    found = WORD.findall(text)
    return [w for w in found if not w[0].isdigit()] if drop_numbers else found


def hash_text(token: str) -> int:
    return zlib.crc32(token.encode("utf-8"))


def sentences(text: str, drop_numbers: bool = False) -> list[str]:
    out = []
    for raw in SENTENCE_SPLIT.split(text):
        tokens = words(raw, drop_numbers)
        if len(tokens) >= MIN_SENTENCE_WORDS:
            out.append(" ".join(tokens))
    return out


def empty(dtype) -> np.ndarray:
    return np.empty(0, dtype=dtype)


@dataclass
class Print:
    """What is kept of a filing: sorted hashed words with counts, sorted unique hashed
    sentences, the same for Item 1A (empty when not found), and the word count."""

    words: np.ndarray = field(default_factory=lambda: empty(np.uint32))
    counts: np.ndarray = field(default_factory=lambda: empty(np.uint16))
    sents: np.ndarray = field(default_factory=lambda: empty(np.uint32))
    words_1a: np.ndarray = field(default_factory=lambda: empty(np.uint32))
    counts_1a: np.ndarray = field(default_factory=lambda: empty(np.uint16))
    sents_1a: np.ndarray = field(default_factory=lambda: empty(np.uint32))
    n_words: int = 0
    found_1a: bool = False


def vectorize(tokens: list[str], sents: list[str]):
    counted = Counter(tokens)
    by_hash: dict[int, int] = defaultdict(int)
    for token, n in counted.items():
        by_hash[hash_text(token)] += n
    order = sorted(by_hash)
    w = np.array(order, dtype=np.uint32)
    c = np.minimum([by_hash[h] for h in order], np.iinfo(np.uint16).max).astype(np.uint16)
    s = np.unique(np.array([hash_text(x) for x in sents], dtype=np.uint32))
    return w, c, s


def fingerprint(text: str, drop_numbers: bool = False) -> Print:
    tokens = words(text, drop_numbers)
    out = Print(n_words=len(tokens))
    out.words, out.counts, out.sents = vectorize(tokens, sentences(text, drop_numbers))
    section = find_risk_factors(text)
    if section is not None:
        out.found_1a = True
        out.words_1a, out.counts_1a, out.sents_1a = vectorize(
            words(section, drop_numbers), sentences(section, drop_numbers)
        )
    return out


# --- similarity -----------------------------------------------------------------------------


def cosine(wa, ca, wb, cb) -> float:
    if not len(wa) or not len(wb):
        return math.nan
    _, ia, ib = np.intersect1d(wa, wb, assume_unique=True, return_indices=True)
    dot = float(np.dot(ca[ia].astype(np.float64), cb[ib].astype(np.float64)))
    norm = math.sqrt(float(np.dot(ca.astype(np.float64), ca))) * math.sqrt(
        float(np.dot(cb.astype(np.float64), cb))
    )
    return dot / norm


def jaccard(wa, wb) -> float:
    if not len(wa) or not len(wb):
        return math.nan
    both = len(np.intersect1d(wa, wb, assume_unique=True))
    return both / (len(wa) + len(wb) - both)


def overlap(sa, sb) -> float:
    """Dice overlap of two sentence sets: 1 when every sentence is unchanged."""
    if not len(sa) or not len(sb):
        return math.nan
    both = len(np.intersect1d(sa, sb, assume_unique=True))
    return 2 * both / (len(sa) + len(sb))


def similarities(cur: Print, prev: Print) -> dict[str, float]:
    out = {
        "sim_cos": cosine(cur.words, cur.counts, prev.words, prev.counts),
        "sim_jac": jaccard(cur.words, prev.words),
        "sim_sent": overlap(cur.sents, prev.sents),
    }
    both_1a = cur.found_1a and prev.found_1a
    out["sim_cos_1a"] = (
        cosine(cur.words_1a, cur.counts_1a, prev.words_1a, prev.counts_1a) if both_1a else math.nan
    )
    out["sim_jac_1a"] = jaccard(cur.words_1a, prev.words_1a) if both_1a else math.nan
    out["sim_sent_1a"] = overlap(cur.sents_1a, prev.sents_1a) if both_1a else math.nan
    return out


# --- one filing -----------------------------------------------------------------------------

DOCUMENT = re.compile(rb"<DOCUMENT>\s*<TYPE>([^\r\n<]*)(.*?)</DOCUMENT>", re.S)
MAIN_TYPE = re.compile(rb"<TYPE>(?:10-K|10-Q)\s")


def read_submission(chunks: Iterable[bytes], limit: int = MAX_BYTES) -> bytes | None:
    """Bytes of a submission text up to the end of its primary 10-K/10-Q document, or None when
    there is none or it is larger than `limit`. Stops reading as soon as the document ends."""
    buf, type_end = bytearray(), -1
    for chunk in chunks:
        buf += chunk
        if len(buf) > limit:
            return None
        if type_end < 0:
            found = MAIN_TYPE.search(buf)
            type_end = found.end() if found else -1
        if type_end >= 0 and buf.find(b"</DOCUMENT>", type_end) >= 0:
            return bytes(buf)
    return None


def split_submission(data: bytes) -> tuple[dict[str, str], str | None]:
    """({'accepted': date, 'period': date}, primary document text) of a submission text."""
    head = data[:20000].decode("latin-1")
    header = {}
    match = re.search(r"<ACCEPTANCE-DATETIME>(\d{8})", head)
    if match:
        header["accepted"] = f"{match[1][:4]}-{match[1][4:6]}-{match[1][6:]}"
    match = re.search(r"CONFORMED PERIOD OF REPORT:\s*(\d{8})", head)
    if match:
        header["period"] = f"{match[1][:4]}-{match[1][4:6]}-{match[1][6:]}"
    for doc in DOCUMENT.finditer(data):
        if doc[1].strip() in (b"10-K", b"10-Q"):
            body = doc[2]
            start = body.find(b"<TEXT>")
            end = body.rfind(b"</TEXT>")
            body = body[start + 6 : end if end > start else len(body)] if start >= 0 else body
            return header, body.decode("utf-8", errors="replace")
    return header, None


def analyze(data: bytes, drop_numbers: bool = False) -> tuple[dict[str, str], Print] | None:
    """Header fields and fingerprint of a submission, or None when it has no usable text."""
    header, raw = split_submission(data)
    if raw is None:
        return None
    result = fingerprint(clean_text(raw, drop_numbers), drop_numbers)
    return (header, result) if result.n_words >= MIN_WORDS else None


class RateLimiter:
    """At most `per_second` calls a second across all threads."""

    def __init__(self, per_second: float, clock=time.monotonic, sleep=time.sleep) -> None:
        self._gap, self._clock, self._sleep = 1 / per_second, clock, sleep
        self._next = 0.0
        self._lock = threading.Lock()

    def wait(self) -> None:
        with self._lock:
            now = self._clock()
            slot = max(now, self._next)
            self._next = slot + self._gap
        if slot > now:
            self._sleep(slot - now)


class Fetcher:
    def __init__(self, session, limiter: RateLimiter, sleep=time.sleep) -> None:
        self.http, self.limiter, self.sleep = session, limiter, sleep

    def _get(self, url: str, read: Callable):
        for attempt in range(RETRIES):
            self.limiter.wait()
            try:
                with self.http.get(url, stream=True, timeout=(30, 120)) as response:
                    if response.status_code == 404:
                        return None
                    if response.status_code in (429, 503):
                        raise requests.HTTPError("throttled")
                    response.raise_for_status()
                    return read(response)
            except (requests.RequestException, OSError):
                if attempt == RETRIES - 1:
                    raise
                self.sleep(5 * 2**attempt)
        return None

    def index(self, quarter: str) -> list[Filing]:
        year, q = parse_quarter(quarter)
        url = INDEX_URL.format(year=year, q=q)
        text = self._get(url, lambda r: r.content.decode("latin-1"))
        return parse_index(text or "")

    def filing(self, item: Filing) -> bytes | None:
        url = ARCHIVE_URL.format(path=item.path)
        return self._get(url, lambda r: read_submission(r.iter_content(CHUNK)))


def make_session(user_agent: str) -> requests.Session:
    http = requests.Session()
    http.headers.update({"User-Agent": user_agent, "Accept-Encoding": "gzip, deflate"})
    return http


# --- fingerprints of earlier filings --------------------------------------------------------


def vector_frame(rows: list[tuple]) -> pa.Table:
    """Arrow table of (cik, form, filed, period, Print) rows."""
    data = {name: [r[i] for r in rows] for i, name in enumerate(VEC_COLUMNS)}
    table = {
        "cik": pa.array(data["cik"], pa.int64()),
        "form": pa.array(data["form"], pa.string()),
        "filed": pa.array(data["filed"], pa.string()),
        "period": pa.array(data["period"], pa.string()),
        "n_words": pa.array([r[4].n_words for r in rows], pa.int64()),
        "found_1a": pa.array([r[4].found_1a for r in rows], pa.bool_()),
    }
    for name, kind in ARRAYS.items():
        table[name] = pa.array([getattr(r[4], name) for r in rows], pa.list_(kind))
    return pa.table(table)


class Priors:
    """Earlier fingerprints by (CIK, form); `find` returns the filing about a year before."""

    def __init__(self) -> None:
        self.by_key: dict[tuple[int, str], list[tuple[dt.date, Print]]] = defaultdict(list)

    def add_file(self, path: Path) -> int:
        frame = pq.read_table(path).to_pandas()
        for row in frame.itertuples(index=False):
            result = Print(
                words=row.words, counts=row.counts, sents=row.sents,
                words_1a=row.words_1a, counts_1a=row.counts_1a, sents_1a=row.sents_1a,
                n_words=int(row.n_words), found_1a=bool(row.found_1a),
            )  # fmt: skip
            self.by_key[(int(row.cik), row.form)].append((dt.date.fromisoformat(row.filed), result))
        return len(frame)

    def find(self, cik: int, form: str, filed: dt.date) -> tuple[dt.date, Print] | None:
        best = None
        for day, result in self.by_key.get((cik, form), ()):
            gap = (filed - day).days
            if PRIOR_MIN_DAYS <= gap <= PRIOR_MAX_DAYS and (
                best is None or abs(gap - 365) < abs((filed - best[0]).days - 365)
            ):
                best = (day, result)
        return best


def load_priors(folder: Path, quarter: str, drop_numbers: bool) -> tuple[Priors, int, int]:
    """Priors from the vector files of `prior_quarters(quarter)` found in `folder`:
    (priors, files loaded, files missing)."""
    priors, loaded, missing = Priors(), 0, 0
    for prior in prior_quarters(quarter):
        path = folder / vector_name(prior, drop_numbers)
        if path.exists():
            priors.add_file(path)
            loaded += 1
        else:
            missing += 1
    return priors, loaded, missing


# --- one quarter ----------------------------------------------------------------------------

NO_TEXT = object()
FAILED = object()


def build_quarter(
    filings: list[Filing],
    fetch: Callable[[Filing], bytes | None],
    priors: Priors | None,
    *,
    drop_numbers: bool = False,
    executor=None,
    threads: int = FETCH_THREADS,
) -> tuple[pd.DataFrame, pa.Table, dict[str, int]]:
    """(results, fingerprints, counts {filings, no_text, failed, compared}). Without `priors`
    the results carry no similarities (priming run). `executor` runs the CPU work (a process
    pool in the job); without one it runs inline."""
    counts = {"filings": len(filings), "no_text": 0, "failed": 0, "compared": 0}

    def one(item: Filing):
        try:
            data = fetch(item)
            if data is None:
                return NO_TEXT
            if executor is None:
                found = analyze(data, drop_numbers)
            else:
                found = executor.submit(analyze, data, drop_numbers).result()
            return found if found is not None else NO_TEXT
        except Exception:  # noqa: BLE001 - counted; the quarter fails when there are too many
            return FAILED

    rows, vectors = [], []
    nan = {name: math.nan for name in COLUMNS if name.startswith("sim_")}
    with ThreadPoolExecutor(threads) as pool:
        for done, (item, found) in enumerate(zip(filings, pool.map(one, filings), strict=True), 1):
            if found is FAILED:
                counts["failed"] += 1
            elif found is NO_TEXT:
                counts["no_text"] += 1
            else:
                header, result = found
                filed = header.get("accepted", item.filed)
                period = header.get("period", "")
                sims, prior_filed = dict(nan), ""
                prior = priors and priors.find(item.cik, item.form, dt.date.fromisoformat(filed))
                if prior is not None:
                    prior_filed = prior[0].isoformat()
                    sims = similarities(result, prior[1])
                    counts["compared"] += 1
                rows.append(
                    {
                        "cik": item.cik,
                        "form": item.form,
                        "filed": filed,
                        "period": period,
                        "prior_filed": prior_filed,
                        **sims,
                        "n_words": result.n_words,
                        "found_1a": result.found_1a,
                    }  # fmt: skip
                )
                vectors.append((item.cik, item.form, filed, period, result))
            if done % 1000 == 0:
                status(f"lazyprices: {done}/{len(filings)} filings")
    frame = pd.DataFrame(rows, columns=COLUMNS)
    frame = frame.astype({"cik": "int64", "n_words": "int64", "found_1a": "bool"})
    return frame, vector_frame(vectors), counts


# --- planning -------------------------------------------------------------------------------


def plan(
    spec: str, existing: set[str], *, redo: bool = False, drop_numbers: bool = False
) -> list[dict]:
    """Matrix items {year, quarters} still to build, one item per year: its quarters run one
    after the other (a later quarter can use the fingerprints an earlier one just wrote) and
    the years run in parallel. A quarter whose result file is in `existing` is skipped unless
    `redo`; a year with nothing left is left out."""
    by_year: dict[int, list[str]] = defaultdict(list)
    for quarter in quarter_range(spec):
        if redo or result_name(quarter, drop_numbers) not in existing:
            by_year[parse_quarter(quarter)[0]].append(quarter)
    return [{"year": y, "quarters": " ".join(qs)} for y, qs in sorted(by_year.items())]


def estimate(counts: dict[str, int], rate: float = REQUESTS_PER_SECOND) -> dict[str, float]:
    """Requests (index + one per filing) and minutes at `rate` for one quarter's counts."""
    filings = sum(counts.values())
    return {"filings": filings, "requests": filings + 1, "minutes": (filings + 1) / rate / 60}


def check(folder: Path) -> int:
    files = sorted(folder.glob("lazy_*.parquet"))
    rows = sum(len(pd.read_parquet(f, columns=["cik"])) for f in files)
    status(f"lazyprices: {len(files)} files, {rows} rows")
    return 0 if files else 1


def user_agent() -> str | None:
    from trading_os.config import load_config

    agent = os.environ.get("SEC_USER_AGENT") or load_config().sec["user_agent"]
    if "@" not in agent:
        status("lazyprices: set SEC_USER_AGENT (a name and contact email; SEC requires one)")
        return None
    return agent


def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Year-on-year text change of 10-K/10-Q filings")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan", help="print the matrix JSON of the years still to build")
    p.add_argument("--quarters", required=True, help="FIRST..LAST as YYYYQn")
    p.add_argument("--existing", type=Path, help="text file, one uploaded asset name per line")
    p.add_argument("--redo", action="store_true")
    p.add_argument("--drop-numbers", action="store_true")
    r = sub.add_parser("priors", help="print the earlier quarters a quarter compares against")
    r.add_argument("--quarter", required=True)
    b = sub.add_parser("build", help="build one quarter into a results and a fingerprint file")
    b.add_argument("--quarter", required=True, help="YYYYQn")
    b.add_argument("--out", type=Path, help="folder for the results file")
    b.add_argument(
        "--vec-dir", type=Path, required=True, help="fingerprint files, read and written"
    )
    b.add_argument("--vectors-only", action="store_true", help="prime: write fingerprints only")
    b.add_argument("--drop-numbers", action="store_true", help="no tables, no number words")
    e = sub.add_parser("estimate", help="filings and requests per quarter (counts only)")
    e.add_argument("--quarters", required=True)
    c = sub.add_parser("check", help="count the files and rows in a folder")
    c.add_argument("folder", type=Path)
    args = parser.parse_args(argv)

    if args.cmd == "plan":
        have = set(args.existing.read_text().split()) if args.existing else set()
        items = plan(args.quarters, have, redo=args.redo, drop_numbers=args.drop_numbers)
        print(json.dumps({"include": items}))  # stdout carries only the matrix JSON
        n = sum(len(i["quarters"].split()) for i in items)
        print(f"lazyprices: {n} quarters to build in {len(items)} years", file=sys.stderr)
        return 0
    if args.cmd == "priors":
        print(" ".join(prior_quarters(args.quarter)))
        return 0
    if args.cmd == "check":
        return check(args.folder)

    agent = user_agent()
    if agent is None:
        return 1
    fetcher = Fetcher(make_session(agent), RateLimiter(REQUESTS_PER_SECOND))
    if args.cmd == "estimate":
        total = 0
        for quarter in quarter_range(args.quarters):
            found = Counter(f.form for f in fetcher.index(quarter))
            est = estimate(dict(found))
            total += est["requests"]
            status(
                f"lazyprices {quarter}: {found['10-K']} 10-K, {found['10-Q']} 10-Q, "
                f"{est['requests']:.0f} requests, {est['minutes']:.0f} min at "
                f"{REQUESTS_PER_SECOND:.0f}/s"
            )
        status(f"lazyprices: {total:.0f} requests in total")
        return 0

    drop = args.drop_numbers
    args.vec_dir.mkdir(parents=True, exist_ok=True)
    if args.vectors_only:
        priors = None
    else:
        priors, loaded, missing = load_priors(args.vec_dir, args.quarter, drop)
        status(f"lazyprices {args.quarter}: {loaded} fingerprint files loaded, {missing} missing")
    filings = fetcher.index(args.quarter)
    status(f"lazyprices {args.quarter}: {len(filings)} 10-K/10-Q filings in the index")
    with ProcessPoolExecutor(max_workers=os.cpu_count() or 2) as executor:
        frame, vectors, counts = build_quarter(
            filings, fetcher.filing, priors, drop_numbers=drop, executor=executor
        )
    status(
        f"lazyprices {args.quarter}: {len(frame)} rows, {counts['compared']} compared, "
        f"{counts['no_text']} without text, {counts['failed']} failed"
    )
    if not filings or counts["failed"] > FAIL_SHARE * len(filings):
        return 1  # never write a partial quarter: the upload step would publish it
    pq.write_table(
        vectors, args.vec_dir / vector_name(args.quarter, drop),
        compression="zstd", compression_level=9,
    )  # fmt: skip
    if not args.vectors_only:
        if args.out is None:
            parser.error("--out is required unless --vectors-only")
        args.out.mkdir(parents=True, exist_ok=True)
        frame.to_parquet(args.out / result_name(args.quarter, drop), **PARQUET_OPTIONS)
    return 0


def main(argv: list[str] | None = None) -> int:
    from trading_os.logsafe import run_guarded

    return run_guarded(lambda: _main(argv), None, "lazyprices")


if __name__ == "__main__":
    raise SystemExit(main())
