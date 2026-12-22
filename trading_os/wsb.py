"""WallStreetBets mention counts per ticker and UTC day from the Reddit monthly dumps.

Source: the Pushshift / Arctic Shift monthly dumps on Academic Torrents (one zstd ndjson file
per month for comments, one for submissions). There is no per-subreddit torrent any more, so a
job downloads ONE monthly file (aria2c, a single file of the torrent), streams it through
`zstd -dc --long=31`, keeps only the lines of the one subreddit, and deletes the file. No text
and no user name is kept: only counts per (ticker, day).

A mention is a $TICKER (any case) or a bare ALL-CAPS word of 2-5 letters that is on the symbol
list and not on the stoplist. A record counts once per ticker, however often it repeats it. A
text that is mostly capitals (shouting) only counts its $-prefixed tickers. Output columns:
ticker, date, comments, submissions, comment_authors, submission_authors, comment_score,
submission_score. Distinct authors are kept per kind because one author set cannot be added
across files without keeping user names.

A second output comes out of the same pass over a submissions file: the submissions whose
link_flair_text is on the flair list (default DD, Due Diligence, Loss, Gain, YOLO;
case-insensitive, whole words), one row per (submission, ticker) with the id, created_utc,
score, num_comments and the flair text (filter on it: the files are no longer DD-only), plus a
per-month count of every flair value that appears. Old dumps may lack link_flair_text: that
counts as no flair.

Optional extra subreddits ride in the same pass (one download, one decompress): each gets its
own mention-count parts (reddit_<sub>_part_<month>_<kind>.parquet) and year files
(reddit_<sub>_counts_<year>.parquet), counts only, same extractor and stoplist. The wsb_* files
keep their meaning.

This repo is public: logs print counts only, and nothing runs through a model.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Iterator
from pathlib import Path

import pandas as pd
import requests

from trading_os.logsafe import status
from trading_os.store import PARQUET_OPTIONS

SUBREDDIT = "wallstreetbets"
# r/wallstreetbets was created on 31 Jan 2012 and was near empty for months: the dumps hold
# no record of it in 2012-01..03 (run 49394409770). Earlier months may be empty and still
# get (empty) part files; from this month on a zero fails the job.
FIRST_FULL_MONTH = "2013-01"
USER_AGENT = "trading-os-research"
DATABASE_URL = "https://academictorrents.com/database.xml"
TORRENT_URL = "https://academictorrents.com/download/{}.torrent"
ALL_TITLE = re.compile(r"^Reddit comments/submissions (\d{4}-\d{2}) to (\d{4}-\d{2})$")
MONTH_TITLE = re.compile(r"^Reddit comments/submissions (\d{4}-\d{2})$")
KINDS = ("comments", "submissions")
PREFIX = {"comments": "RC", "submissions": "RS"}
CHUNK = 1 << 24
SYMBOL_SHAPE = re.compile(r"^[A-Z]{1,5}$")
SUB_SHAPE = re.compile(r"^[a-z0-9_]{2,21}$")
SHOUT_RATIO = 0.7  # share of capitals among the letters above which bare words are ignored
SHOUT_MIN_LETTERS = 20
DAY_SECONDS = 86_400
REMOVED = {"[deleted]", "[removed]", ""}
SKIP_AUTHORS = {"[deleted]", "AutoModerator", ""}

COLUMNS = [
    "ticker",
    "date",
    "comments",
    "submissions",
    "comment_authors",
    "submission_authors",
    "comment_score",
    "submission_score",
]
SUMMED = COLUMNS[2:]

DD_FLAIRS = ("dd", "due diligence")
DEFAULT_FLAIRS = (*DD_FLAIRS, "loss", "gain", "yolo")  # case-insensitive, whole words
NO_FLAIR = "(none)"
FLAIR_COLUMNS = [
    "submission_id",
    "ticker",
    "created_utc",
    "score",
    "num_comments",
    "link_flair_text",
]
FLAIR_SUMMARY_COLUMNS = ["month", "flair", "submissions"]

# Assumed rates for the estimate (not measured): torrent download and zstd + line scan, in
# megabytes of compressed file per second, and the number of jobs the workflow runs at once.
ASSUMED_DOWNLOAD_MBPS = 20.0
ASSUMED_SCAN_MBPS = 40.0
PARALLEL_JOBS = 20
EXTRA_SCAN_COST = 0.25  # assumed extra scan time per extra subreddit (share of the base scan)
MATRIX_LIMIT = 250  # GitHub Actions allows 256 jobs per matrix; run again for the rest

# Words and abbreviations that are not tickers when they stand bare in capitals. A $ in front
# overrides this list (it is the writer's own marker).
_STOP_WORDS = """
A I AM PM AN AS AT BE BY DO GO HE IF IN IS IT ME MY NO OF OK ON OR SO TO UP US WE
ALL AND ANY ARE BUT CAN DAY DID FOR GET GOT HAD HAS HER HIM HIS HOW ITS LET MAY NEW NOT
NOW OLD ONE OUR OUT PUT SAY SEE SHE TOO TWO USE WAS WAY WHO WHY YES YET YOU BIG BAD BUY
CUT END FAR FEW LOT LOW MAN OFF OWN RUN SET SIT TOP TRY WIN WON ASK ADD AGO AIR
BOTH BACK BEEN BEST CALL COME DOWN EACH EVEN FROM GAIN GAVE GOOD HAVE HERE HOLD HOPE INTO
JUST KEEP KNOW LAST LIKE LONG LOOK LOSE LOSS MADE MAKE MANY MORE MOST MUCH MUST NEED NEXT
ONLY OPEN OVER PAST PUMP RISE SAME SELL SOME SUCH SURE TAKE TELL THAN THAT THEM THEN
THEY THIS TIME TURN VERY WANT WELL WENT WERE WHAT WHEN WILL WITH WORK YEAR YOUR
ABOUT AFTER AGAIN AHEAD BELOW COULD EVERY FIRST FUCK GOING GREAT LATER NEVER OTHER
PRICE RIGHT SHORT STILL THEIR THERE THESE THINK THOSE THREE UNTIL WHERE WHICH WHILE
WORLD WOULD
DD YOLO CEO CFO COO CTO CIO USA USD EUR GBP JPY CAD CNY IPO ETF ETFS SEC FDA FED FOMC GDP
CPI PPI PCE PE EPS ATH ATL IV OTM ITM ATM DCA FOMO HODL LOL LMAO ROFL WTF OMG IMO IMHO
TBH EDIT TLDR NSFW FUD EV AI API IRS NYSE NASDAQ OTC SPAC EOD EOW EOM YTD QE QT BTW FYI
ASAP PSA TA FA OP ROI CAGR PT SI DTC FTD OI TOS RH IRA HSA ROTH LEAPS LEAP PUTS
CALLS GUH BRRR TENDIES APES APE GAINS MOASS WSB MOD MODS AMA ELI ELI5 TIL
IIRC AFAIK IDK IDC NGL SMH FFS FML STFU GTFO RIP GG WP LFG LMFAO EU UK UN NATO
OPEC WTO IMF ECB BOE BOJ PBOC BLS DOJ FTC FCC EPA DOD NASA FBI CIA NSA TSA DMV
NYC LA SF DC USPS UPS COVID SARS MERS HIV AIDS ICU ER RN MD PHD MBA CPA CFA LLC INC
LTD PLC CORP NYT WSJ CNBC CNN BBC MSNBC FOX ABC NBC CBS NPR AP AFP PR HR VP SVP
EVP QA QC CS IQ ID PC TV DVD GPS SMS PDF CSV URL HTTP HTTPS WWW HTML CPU GPU RAM SSD
USB OS IOS PS XBOX MMO RPG DLC FPS UFO NASCAR NFL NBA NHL MLB MMA UFC FIFA NCAA MVP
GOAT YOY QOQ MOM WOW OOF YEP NAH HEY YEAH OKAY SORRY PLEASE THANKS NICE COOL FUCKING
SHIT DAMN HELL GOD DUDE BRO FUN WILD FAST SLOW HUGE TINY SAFE RISK HIGH
"""
STOPLIST = frozenset(_STOP_WORDS.split())


# ----------------------------------------------------------------------------------------
# Ticker extraction


_URL = re.compile(r"https?://\S+|www\.\S+")
_DOLLAR = re.compile(r"(?<![A-Za-z0-9$])\$([A-Za-z]{1,5})(?![A-Za-z0-9]|\.[A-Za-z])")
_BARE = re.compile(r"(?<![A-Za-z0-9$.@/#_'’-])([A-Z]{2,5})(?![A-Za-z0-9_'’-]|\.[A-Z])")


def is_shouting(text: str) -> bool:
    """Mostly capitals (a long enough text): bare ALL-CAPS words say nothing there."""
    letters = [c for c in text if c.isalpha()]
    if len(letters) < SHOUT_MIN_LETTERS:
        return False
    return sum(c.isupper() for c in letters) / len(letters) > SHOUT_RATIO


class Extractor:
    """Finds the listed tickers in a text. `symbols` is the upper-case symbol set."""

    def __init__(self, symbols: Iterable[str], stoplist: frozenset[str] = STOPLIST) -> None:
        self.symbols = frozenset(s for s in symbols if SYMBOL_SHAPE.match(s))
        self.stoplist = stoplist

    def tickers(self, text: str) -> set[str]:
        text = _URL.sub(" ", text)
        found = {m.upper() for m in _DOLLAR.findall(text)} & self.symbols
        if not is_shouting(text):
            found |= {
                m for m in _BARE.findall(text) if m in self.symbols and m not in self.stoplist
            }
        return found


def load_symbols(path: Path) -> frozenset[str]:
    """One symbol per line (case and blanks ignored); shapes other than 1-5 letters dropped."""
    lines = (line.strip().upper() for line in path.read_text(encoding="utf-8").splitlines())
    return frozenset(s for s in lines if SYMBOL_SHAPE.match(s))


# ----------------------------------------------------------------------------------------
# Aggregation


def record_text(kind: str, rec: dict) -> str:
    """The text that can name a ticker: a comment's body, a submission's title and body."""
    if kind == "comments":
        body = rec.get("body")
        return body if isinstance(body, str) and body not in REMOVED else ""
    parts = [rec.get("title"), rec.get("selftext")]
    return "\n".join(p for p in parts if isinstance(p, str) and p not in REMOVED)


def flair_matcher(flairs: Iterable[str] = DEFAULT_FLAIRS):
    """A function flair text -> bool: True when any listed flair appears as whole words in the
    text, ignoring case (so ":dd: DD" and "Due Diligence" match, "ADD" does not)."""
    words = [re.escape(f.strip().lower()) for f in flairs if f.strip()]
    if not words:
        return lambda text: False
    pattern = re.compile(r"(?<![a-z0-9])(?:" + "|".join(words) + r")(?![a-z0-9])")
    return lambda text: bool(pattern.search(text.lower()))


def int_or_zero(value) -> int:
    return int(value) if isinstance(value, int | float) and not isinstance(value, bool) else 0


class FlairCollector:
    """Submissions with a listed flair (one row per submission and ticker) and, per UTC month,
    how many submissions carried each flair value. Names and text are never kept."""

    def __init__(self, flairs: Iterable[str] = DEFAULT_FLAIRS) -> None:
        self.is_dd = flair_matcher(flairs)
        self.rows: list[tuple] = []
        self.values: dict[tuple[str, str], int] = {}
        self.posts = 0  # listed-flair submissions with at least one ticker

    def add(self, rec: dict, created: int, tickers: set[str]) -> None:
        flair = rec.get("link_flair_text")
        flair = flair.strip() if isinstance(flair, str) else ""
        month = dt.datetime.fromtimestamp(created, dt.UTC).strftime("%Y-%m")
        key = (month, flair or NO_FLAIR)
        self.values[key] = self.values.get(key, 0) + 1
        if not flair or not self.is_dd(flair) or not tickers:
            return
        post_id = rec.get("id")
        post_id = post_id if isinstance(post_id, str) else ""
        score, comments = int_or_zero(rec.get("score")), int_or_zero(rec.get("num_comments"))
        self.posts += 1
        for ticker in sorted(tickers):
            self.rows.append((post_id, ticker, created, score, comments, flair))

    def frame(self) -> pd.DataFrame:
        out = pd.DataFrame(self.rows, columns=FLAIR_COLUMNS)
        return out.sort_values(["created_utc", "submission_id", "ticker"], ignore_index=True)

    def summary(self) -> pd.DataFrame:
        rows = [(m, f, n) for (m, f), n in sorted(self.values.items())]
        return pd.DataFrame(rows, columns=FLAIR_SUMMARY_COLUMNS)


class Aggregator:
    """Counts per (ticker, UTC day). Author names are interned to integers and never output."""

    def __init__(self, extractor: Extractor, flair: FlairCollector | None = None) -> None:
        self.extractor = extractor
        self.flair = flair
        self.cells: dict[tuple[str, int], list] = {}
        self._authors: dict[str, int] = {}
        self.records = {"comments": 0, "submissions": 0}
        self.mentions = 0

    def add(self, kind: str, rec: dict) -> None:
        """Add one comment or submission record (a parsed dump line)."""
        self.records[kind] += 1
        try:
            created = int(rec["created_utc"])
        except (KeyError, TypeError, ValueError):
            return
        day = created // DAY_SECONDS
        tickers = self.extractor.tickers(record_text(kind, rec))
        if kind == "submissions" and self.flair is not None:
            self.flair.add(rec, created, tickers)
        if not tickers:
            return
        slot = 0 if kind == "comments" else 1
        author = rec.get("author")
        author_id = None
        if isinstance(author, str) and author not in SKIP_AUTHORS:
            author_id = self._authors.setdefault(author, len(self._authors))
        score = rec.get("score")
        score = int(score) if isinstance(score, int | float) else 0
        for ticker in tickers:
            cell = self.cells.get((ticker, day))
            if cell is None:
                cell = self.cells[(ticker, day)] = [0, 0, set(), set(), 0, 0]
            cell[slot] += 1
            cell[4 + slot] += score
            if author_id is not None:
                cell[2 + slot].add(author_id)
            self.mentions += 1

    def frame(self) -> pd.DataFrame:
        rows = [
            (
                ticker,
                dt.date.fromordinal(dt.date(1970, 1, 1).toordinal() + day),
                c[0],
                c[1],
                len(c[2]),
                len(c[3]),
                c[4],
                c[5],
            )
            for (ticker, day), c in sorted(self.cells.items())
        ]
        out = pd.DataFrame(rows, columns=COLUMNS)
        out["date"] = pd.to_datetime(out["date"])
        return out


def combine(frames: Iterable[pd.DataFrame]) -> pd.DataFrame:
    """Add up part files (comments and submissions, several months) per (ticker, date)."""
    frames = [f for f in frames if len(f)]
    if not frames:
        return pd.DataFrame(columns=COLUMNS)
    both = pd.concat(frames, ignore_index=True)
    out = both.groupby(["ticker", "date"], as_index=False)[SUMMED].sum()
    return out.sort_values(["ticker", "date"], ignore_index=True)[COLUMNS]


# ----------------------------------------------------------------------------------------
# Streaming the dump


def _needles(subreddit: str | Iterable[str], variants: bool) -> list[bytes]:
    names = [subreddit] if isinstance(subreddit, str) else list(subreddit)
    if variants:  # dumps are not always consistent in the case of the name
        names = [n for name in names for n in (name, name.lower(), name.capitalize(), name.upper())]
    out: list[bytes] = []
    for name in dict.fromkeys(names):
        out += [b'"subreddit":"' + name.encode() + b'"', b'"subreddit": "' + name.encode() + b'"']
    return out


def subreddit_lines(
    chunks: Iterable[bytes], subreddit: str | Iterable[str] = SUBREDDIT, *, variants: bool = False
) -> Iterator[bytes]:
    """Lines of an ndjson byte stream that carry `"subreddit":"<name>"` or `"subreddit": "<name>"`
    (some dumps are written with a space after the colon) for the name, or for any of several
    names. The search runs on the raw chunks (C speed), so only the matching lines are ever
    split out or parsed. With `variants` the lower, Capitalised and UPPER spellings of each name
    are searched as well."""
    needles = _needles(subreddit, variants)
    carry = b""
    for chunk in chunks:
        buf = carry + chunk
        cut = buf.rfind(b"\n")
        if cut < 0:
            carry = buf
            continue
        body, carry = buf[: cut + 1], buf[cut + 1 :]
        starts = set()
        for needle in needles:
            pos = body.find(needle)
            while pos >= 0:
                start = body.rfind(b"\n", 0, pos) + 1
                starts.add(start)
                pos = body.find(needle, body.find(b"\n", pos))
        for start in sorted(starts):
            yield body[start : body.find(b"\n", start)]
    if carry and any(needle in carry for needle in needles):
        yield carry


def scan(agg: Aggregator, kind: str, chunks: Iterable[bytes], subreddit: str = SUBREDDIT) -> int:
    """Feed the matching records of a byte stream into `agg`; returns the lines matched.
    Malformed lines and records of another case-variant subreddit are skipped."""
    matched = 0
    for line in subreddit_lines(chunks, subreddit):
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if str(rec.get("subreddit", "")).lower() != subreddit.lower():
            continue
        matched += 1
        agg.add(kind, rec)
    return matched


def scan_routes(
    routes: dict[str, Aggregator], kind: str, chunks: Iterable[bytes]
) -> dict[str, int]:
    """One pass, several subreddits: each matching line goes to the aggregator of its subreddit
    (names are compared case-insensitively; `routes` keys are lower-case). Returns the lines
    matched per key. Lines of other subreddits and malformed lines are skipped."""
    matched = dict.fromkeys(routes, 0)
    for line in subreddit_lines(chunks, list(routes), variants=True):
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        key = str(rec.get("subreddit", "")).lower()
        agg = routes.get(key)
        if agg is None:
            continue
        matched[key] += 1
        agg.add(kind, rec)
    return matched


def read_chunks(path: Path) -> Iterator[bytes]:
    """Byte chunks of a dump file: `.zst` through the zstd binary (long window), else plain."""
    if path.suffix != ".zst":
        with path.open("rb") as fh:
            while chunk := fh.read(CHUNK):
                yield chunk
        return
    exe = shutil.which("zstd")
    if exe is None:
        raise RuntimeError("the zstd binary is not installed")
    proc = subprocess.Popen(  # noqa: S603 - fixed arguments, a path we were given
        [exe, "-dc", "--long=31", "-q", str(path)], stdout=subprocess.PIPE
    )
    assert proc.stdout is not None
    try:
        while chunk := proc.stdout.read(CHUNK):
            yield chunk
    finally:
        proc.stdout.close()
        code = proc.wait()
    if code != 0:
        raise RuntimeError(f"zstd failed with exit code {code}")


# ----------------------------------------------------------------------------------------
# Torrents: a tiny bencode reader (to find one file's index) and the plan


def bdecode(data: bytes, i: int = 0):
    """Decode one bencoded value; returns (value, next index). Only what a .torrent needs."""
    c = data[i : i + 1]
    if c == b"i":
        end = data.index(b"e", i)
        return int(data[i + 1 : end]), end + 1
    if c in (b"l", b"d"):
        i += 1
        items = []
        while data[i : i + 1] != b"e":
            value, i = bdecode(data, i)
            items.append(value)
        if c == b"l":
            return items, i + 1
        return dict(zip(items[::2], items[1::2], strict=True)), i + 1
    colon = data.index(b":", i)
    size = int(data[i:colon])
    return data[colon + 1 : colon + 1 + size], colon + 1 + size


def torrent_files(data: bytes) -> list[tuple[str, int]]:
    """[(path inside the torrent, size)] in torrent order (aria2c's file numbers are 1-based
    positions in this list)."""
    info = bdecode(data)[0][b"info"]
    if b"files" not in info:
        return [(info[b"name"].decode(), info[b"length"])]
    return [("/".join(p.decode() for p in f[b"path"]), f[b"length"]) for f in info[b"files"]]


def find_file(files: list[tuple[str, int]], name: str) -> tuple[int, int]:
    """(1-based file number, size) of the file whose base name is `name`."""
    for number, (path, size) in enumerate(files, start=1):
        if path.rsplit("/", 1)[-1] == name:
            return number, size
    raise KeyError("file not in torrent")


def month_range(spec: str) -> list[str]:
    """'2016-01..2016-03' -> ['2016-01', '2016-02', '2016-03']; one month passes through."""
    first, _, last = spec.partition("..")
    start = dt.date.fromisoformat(first + "-01")
    end = dt.date.fromisoformat((last or first) + "-01")
    out = []
    while start <= end:
        out.append(start.strftime("%Y-%m"))
        start = (start.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
    return out


def parse_database(xml_text: str) -> tuple[dict[str, str], tuple[str, str, str] | None]:
    """({month: infohash} of the monthly torrents, (first, last, infohash) of the all-months
    torrent) from the Academic Torrents database listing."""
    monthly: dict[str, str] = {}
    big: tuple[str, str, str] | None = None
    for item in ET.fromstring(xml_text).iter("item"):
        title = (item.findtext("title") or "").strip()
        infohash = (item.findtext("infohash") or "").strip().lower()
        if not infohash:
            continue
        if m := MONTH_TITLE.match(title):
            monthly[m.group(1)] = infohash
        elif (m := ALL_TITLE.match(title)) and (big is None or m.group(2) > big[1]):
            big = (m.group(1), m.group(2), infohash)
    return monthly, big


def all_months_torrents(xml_text: str) -> list[tuple[str, str, str]]:
    """Every all-months torrent (first, last, infohash), the latest last month first. Fallbacks
    when a torrent's file is gone from the site (14 Dec 2026: the 2005-12 to 2025-12 one 404s)."""
    found = []
    for item in ET.fromstring(xml_text).iter("item"):
        title = (item.findtext("title") or "").strip()
        infohash = (item.findtext("infohash") or "").strip().lower()
        if infohash and (m := ALL_TITLE.match(title)):
            found.append((m.group(1), m.group(2), infohash))
    return sorted(found, key=lambda t: (t[1], t[0]), reverse=True)


def torrent_for(month: str, monthly: dict[str, str], big) -> str | None:
    """Infohash holding `month`: its own monthly torrent, else the all-months torrent."""
    if month in monthly:
        return monthly[month]
    if big and big[0] <= month <= big[1]:
        return big[2]
    return None


def sub_prefix(sub: str | None = None) -> str:
    """File name prefix: `wsb` for the main subreddit, `reddit_<name>` for an extra one."""
    return "wsb" if sub is None else f"reddit_{sub.lower()}"


def part_name(month: str, kind: str, sub: str | None = None) -> str:
    return f"{sub_prefix(sub)}_part_{month}_{kind}.parquet"


def year_name(year: int | str, sub: str | None = None) -> str:
    return f"{sub_prefix(sub)}_counts_{year}.parquet"


def parse_extras(text: str | Iterable[str] | None) -> list[str]:
    """Extra subreddit names from a comma-separated text: lower-case, de-duplicated, the main
    subreddit and blanks dropped. A name that is not a plain subreddit name is an error."""
    items = text.split(",") if isinstance(text, str) else list(text or [])
    out: list[str] = []
    for item in items:
        name = item.strip().lower()
        if not name or name == SUBREDDIT or name in out:
            continue
        if not SUB_SHAPE.match(name):
            raise ValueError("not a subreddit name")
        out.append(name)
    return out


def flair_part_name(month: str) -> str:
    return f"wsb_flair_part_{month}.parquet"


def flair_summary_part_name(month: str) -> str:
    return f"wsb_flair_summary_part_{month}.parquet"


def flair_year_name(year: int | str) -> str:
    return f"wsb_flair_{year}.parquet"


def flair_summary_year_name(year: int | str) -> str:
    return f"wsb_flair_summary_{year}.parquet"


# --- releases: wsb_* files live in "wsb-mentions", reddit_<sub>_* files in "reddit-<sub>" ---

MAIN_RELEASE = "wsb-mentions"
ASSET_LIMIT = 1000  # GitHub allows at most this many assets per release
ASSET_GUARD = 950  # plan stops when a release would end up above this
YEAR_FILE_MARGIN = 20  # room kept per release for the year files a run writes
UPLOAD_TRIES = 4
_EXTRA_FILE = re.compile(r"^reddit_([a-z0-9_]+?)_(?:part|counts)_")


def release_for(name: str) -> str:
    """Release tag a file belongs in: `reddit-<sub>` for reddit_<sub>_* files, else the main
    `wsb-mentions` release (wsb_* files and the symbol list)."""
    m = _EXTRA_FILE.match(name)
    return f"reddit-{m.group(1)}" if m else MAIN_RELEASE


def group_by_release(names: Iterable[str]) -> dict[str, list[str]]:
    """{release tag: [file names]} for the given file names."""
    out: dict[str, list[str]] = {}
    for name in names:
        out.setdefault(release_for(name), []).append(name)
    return out


def planned_files(items: list[dict]) -> list[str]:
    """Names of the files the matrix items will upload (parts only, not year files)."""
    names: list[str] = []
    for item in items:
        month, kind = item["month"], item["kind"]
        if item.get("wsb", True):
            if not item.get("flair_only"):
                names.append(part_name(month, kind))
            if kind == "submissions":
                names += [flair_part_name(month), flair_summary_part_name(month)]
        names += [part_name(month, kind, e) for e in parse_extras(item.get("extras", ""))]
    return names


def release_overflow(
    existing: Iterable[str], items: list[dict], guard: int = ASSET_GUARD
) -> dict[str, int]:
    """{release: asset count after the run} for each release that would end above `guard`.
    New files are counted only when not already present (a rebuild replaces its asset); a
    margin covers the year files."""
    have = {r: set(n) for r, n in group_by_release(existing).items()}
    after = {r: len(n) for r, n in have.items()}
    for release, names in group_by_release(planned_files(items)).items():
        new = set(names) - have.get(release, set())
        after[release] = after.get(release, 0) + len(new)
    return {r: c + YEAR_FILE_MARGIN for r, c in after.items() if c + YEAR_FILE_MARGIN > guard}


def _gh(args: list[str], check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["gh", *args], capture_output=True, text=True, check=check)


def release_id(repo: str, tag: str) -> int | None:
    """Id of the release with this tag, None when there is none."""
    res = _gh(["api", f"repos/{repo}/releases/tags/{tag}"], check=False)
    return int(json.loads(res.stdout)["id"]) if res.returncode == 0 else None


def asset_names(repo: str, tag: str) -> list[str]:
    """ALL asset names of a release (paged by 100: `gh release view` caps the list); empty
    when the release does not exist."""
    rid = release_id(repo, tag)
    if rid is None:
        return []
    names: list[str] = []
    page = 1
    while True:
        res = _gh(["api", f"repos/{repo}/releases/{rid}/assets?per_page=100&page={page}"])
        rows = json.loads(res.stdout)
        names += [r["name"] for r in rows]
        if len(rows) < 100:
            return names
        page += 1


def extra_releases(repo: str) -> list[str]:
    """Tags of the existing reddit-<sub> releases."""
    tags: list[str] = []
    page = 1
    while True:
        res = _gh(["api", f"repos/{repo}/releases?per_page=100&page={page}"])
        rows = json.loads(res.stdout)
        tags += [r["tag_name"] for r in rows if r["tag_name"].startswith("reddit-")]
        if len(rows) < 100:
            return sorted(tags)
        page += 1


def ensure_release(repo: str, tag: str) -> None:
    if release_id(repo, tag) is not None:
        return
    sub = tag.removeprefix("reddit-")
    _gh(
        [
            "release",
            "create",
            tag,
            "-R",
            repo,
            "--title",
            f"Mention counts r/{sub}",
            "--notes",
            "Per ticker and UTC day: parts per month and kind, one file per year.",
        ]
    )


def upload_files(
    repo: str, files: list[Path], *, sleep=None, tries: int = UPLOAD_TRIES
) -> dict[str, int]:
    """Upload each file to its own release (created when missing), --clobber, retrying with
    backoff. Fails (counts only) when a release has no room for the new files."""
    import time

    sleep = sleep or time.sleep
    uploaded: dict[str, int] = {}
    for tag, group in group_by_release(f.name for f in files).items():
        ensure_release(repo, tag)
        have = set(asset_names(repo, tag))
        new = len(set(group) - have)
        if len(have) + new > ASSET_LIMIT:
            raise RuntimeError(
                f"release {tag} has {len(have)} assets, {new} new files would pass the "
                f"{ASSET_LIMIT} limit"
            )
        paths = [str(f) for f in files if f.name in set(group)]
        for attempt in range(1, tries + 1):
            res = _gh(["release", "upload", tag, *paths, "-R", repo, "--clobber"], check=False)
            if res.returncode == 0:
                break
            status(f"WSB upload to {tag}: attempt {attempt} of {tries} failed")
            if attempt == tries:
                raise RuntimeError(f"upload of {len(paths)} files to {tag} failed")
            sleep(15 * 2**attempt)
        uploaded[tag] = len(paths)
    return uploaded


def plan(
    spec: str,
    existing: set[str],
    monthly: dict[str, str],
    big,
    *,
    redo: bool = False,
    flair_only: bool = False,
    extras: Iterable[str] = (),
) -> tuple[list[dict], dict[str, int]]:
    """Matrix items {month, kind, infohash, name, flair_only, wsb, extras} still to build, and
    counts of what was left out. A part already uploaded is skipped unless `redo`. An item is
    needed when the wsb part or the part of any extra subreddit is missing; `wsb` says whether
    the main subreddit is built and `extras` (comma separated) which extra ones. With
    `flair_only` only the submissions files of months whose counts part exists but whose flair
    part does not are planned (they are read again for the flair output alone; no extras)."""
    items: list[dict] = []
    left = {"uploaded": 0, "no_torrent": 0}
    extras = list(extras)
    if flair_only:
        for month in month_range(spec):
            infohash = torrent_for(month, monthly, big)
            if infohash is None:
                left["no_torrent"] += 1
            elif part_name(month, "submissions") not in existing:
                left["no_counts"] = left.get("no_counts", 0) + 1
            elif flair_part_name(month) in existing and not redo:
                left["uploaded"] += 1
            else:
                name = part_name(month, "submissions")
                items.append(
                    {
                        "month": month,
                        "kind": "submissions",
                        "infohash": infohash,
                        "name": name,
                        "flair_only": True,
                        "wsb": True,
                        "extras": "",
                    }
                )
        return items, left
    for month in month_range(spec):
        for kind in KINDS:
            name = part_name(month, kind)
            infohash = torrent_for(month, monthly, big)
            if infohash is None:
                left["no_torrent"] += 1
                continue
            need_wsb = redo or name not in existing
            need = [e for e in extras if redo or part_name(month, kind, e) not in existing]
            if not need_wsb and not need:
                left["uploaded"] += 1
                continue
            items.append(
                {
                    "month": month,
                    "kind": kind,
                    "infohash": infohash,
                    "name": name,
                    "flair_only": False,
                    "wsb": need_wsb,
                    "extras": ",".join(need),
                }
            )
    return items, left


def http_session() -> requests.Session:
    session = requests.Session()
    session.headers["User-Agent"] = USER_AGENT
    return session


class TorrentMissing(RuntimeError):
    """The site has no .torrent file for this infohash (HTTP 404)."""


def fetch_torrent(session: requests.Session, infohash: str) -> bytes:
    for attempt in range(1, 4):
        resp = session.get(TORRENT_URL.format(infohash), timeout=120)
        if resp.status_code == 200 and resp.content[:1] == b"d":
            return resp.content
        if resp.status_code == 404:
            raise TorrentMissing("torrent file not available (HTTP 404)")
        if attempt == 3:
            break
    raise RuntimeError(f"torrent file not available (HTTP {resp.status_code})")


def item_sizes(
    items: list[dict],
    session: requests.Session,
    fallbacks: list[tuple[str, str, str]] = (),
    *,
    archive_first: bool = False,
) -> list[int]:
    """Compressed size of each item's file, from the .torrent files (one fetch per torrent).
    If an item's torrent is gone (404) or lacks the file, the first all-months torrent in
    `fallbacks` that covers the month and holds the file is used, and the item's infohash is
    changed to it (so the build job downloads from that one). With `archive_first` the
    all-months torrents are tried before the item's own one (a month whose own torrent is slow:
    2024-11 ran into the job limit at 92 % on 22 Dec 2026)."""
    cache: dict[str, list[tuple[str, int]] | None] = {}

    def files_of(infohash: str) -> list[tuple[str, int]] | None:
        if infohash not in cache:
            try:
                cache[infohash] = torrent_files(fetch_torrent(session, infohash))
            except TorrentMissing:
                cache[infohash] = None
        return cache[infohash]

    sizes = []
    for item in items:
        name = f"{PREFIX[item['kind']]}_{item['month']}.zst"
        archives = [h for first, last, h in fallbacks if first <= item["month"] <= last]
        own = [item["infohash"]]
        candidates = archives + own if archive_first else own + archives
        for infohash in dict.fromkeys(candidates):
            files = files_of(infohash)
            if files is None:
                continue
            try:
                size = find_file(files, name)[1]
            except KeyError:
                continue
            item["infohash"] = infohash
            sizes.append(size)
            break
        else:
            raise TorrentMissing(f"no available torrent holds {name}")
    return sizes


def estimate(items: list[dict], sizes: list[int], extras: int = 0) -> dict:
    """Total size and expected runtime of the planned items. The rates are assumptions (module
    constants), not measurements. Each extra subreddit adds EXTRA_SCAN_COST of the scan time
    (more raw searches and more lines to parse)."""
    per_year: dict[str, int] = {}
    for item, size in zip(items, sizes, strict=True):
        per_year[item["month"][:4]] = per_year.get(item["month"][:4], 0) + size
    scan_cost = 1 + EXTRA_SCAN_COST * extras
    seconds = [
        s / 1e6 / ASSUMED_DOWNLOAD_MBPS + s / 1e6 / ASSUMED_SCAN_MBPS * scan_cost for s in sizes
    ]
    longest = max(seconds, default=0)
    return {
        "files": len(items),
        "total_gb": sum(sizes) / 1e9,
        "per_year_gb": {y: v / 1e9 for y, v in sorted(per_year.items())},
        "longest_job_min": longest / 60,
        "job_hours": sum(seconds) / 3600,
        "wall_hours": max(sum(seconds) / 3600 / PARALLEL_JOBS, longest / 3600),
    }


# ----------------------------------------------------------------------------------------
# One job: download one file, count, delete


def download_file(infohash: str, name: str, dest: Path, session: requests.Session) -> Path:
    """Download only `name` out of the torrent with aria2c into `dest`; returns its path."""
    dest.mkdir(parents=True, exist_ok=True)
    torrent = dest / "t.torrent"
    torrent.write_bytes(fetch_torrent(session, infohash))
    number, size = find_file(torrent_files(torrent.read_bytes()), name)
    status(f"download: file {number} of the torrent, {size / 1e9:.1f} GB")
    cmd = [
        "aria2c",
        "--seed-time=0",
        "--file-allocation=none",
        f"--select-file={number}",
        "--bt-stop-timeout=1800",
        "--summary-interval=300",
        "--console-log-level=error",
        "--enable-dht=true",
        "--max-connection-per-server=1",
        f"--dir={dest}",
        str(torrent),
    ]
    code = subprocess.run(cmd, check=False).returncode  # noqa: S603
    found = [p for p in dest.rglob(name) if p.is_file()]
    if code != 0 or not found or found[0].stat().st_size != size:
        raise RuntimeError(f"download failed (aria2c exit code {code})")
    return found[0]


def write_parquet(frame: pd.DataFrame, out: Path, name: str) -> None:
    out.mkdir(parents=True, exist_ok=True)
    tmp = out / (name + ".tmp")
    frame.to_parquet(tmp, **PARQUET_OPTIONS)
    tmp.replace(out / name)


def build(
    month: str,
    kind: str,
    infohash: str,
    symbols: Path,
    out: Path,
    work: Path,
    *,
    flairs: Iterable[str] = DEFAULT_FLAIRS,
    flair_only: bool = False,
    extras: Iterable[str] = (),
    wsb: bool = True,
) -> int:
    """Build the part files of one month and kind in one pass over the dump. The main subreddit
    (`wsb`) gives the counts part and, for submissions, the flair posts and flair value counts
    of the month; each extra subreddit gives its own counts part only. With `flair_only` the
    counts part is not written. Never writes an empty or partial file for the main subreddit."""
    extras = parse_extras(list(extras))
    extractor = Extractor(load_symbols(symbols))
    status(f"WSB {month} {kind}: {len(extractor.symbols)} symbols, {len(extras)} extra subreddits")
    name = f"{PREFIX[kind]}_{month}.zst"
    path = download_file(infohash, name, work, http_session())
    collector = FlairCollector(flairs) if kind == "submissions" and wsb else None
    agg = Aggregator(extractor, collector)
    extra_aggs = {e: Aggregator(extractor) for e in extras}
    try:
        if not extras:
            matched = {SUBREDDIT: scan(agg, kind, read_chunks(path))}
        else:
            routes = dict(extra_aggs)
            if wsb:
                routes[SUBREDDIT] = agg
            matched = scan_routes(routes, kind, read_chunks(path))
    finally:
        shutil.rmtree(work, ignore_errors=True)  # the raw dump never stays on disk
    for e, extra in extra_aggs.items():
        status(
            f"WSB {month} {kind} extra {e}: {matched.get(e, 0)} records, "
            f"{extra.mentions} mentions, {len(extra.cells)} rows"
        )
    if wsb:
        frame = agg.frame()
        status(
            f"WSB {month} {kind}: {matched[SUBREDDIT]} records of the subreddit, "
            f"{agg.mentions} mentions, {len(frame)} rows"
        )
        if matched[SUBREDDIT] == 0 and month >= FIRST_FULL_MONTH:
            return (
                1  # the subreddit is in every dump from FIRST_FULL_MONTH: a zero means a bad read
            )
    if collector is not None:
        summary = collector.summary()
        named = int((summary["flair"] != NO_FLAIR).sum()) if len(summary) else 0
        status(
            f"WSB {month} flair: {collector.posts} listed-flair posts with a ticker, "
            f"{len(collector.rows)} rows, {len(summary)} flair values ({named} named)"
        )
        write_parquet(collector.frame(), out, flair_part_name(month))
        write_parquet(summary, out, flair_summary_part_name(month))
    if wsb and not flair_only:
        write_parquet(frame, out, part_name(month, kind))
    for e, extra in extra_aggs.items():
        write_parquet(extra.frame(), out, part_name(month, kind, e))
    return 0


# ----------------------------------------------------------------------------------------
# Merge parts into one file per year, symbols, check


_PART_MONTH = re.compile(r"_part_(\d{4}-\d{2})(?:_(?:comments|submissions))?\.parquet$")


_EXTRA_PART = re.compile(
    r"^reddit_([a-z0-9_]+?)_part_\d{4}-\d{2}_(?:comments|submissions)\.parquet$"
)


def months_in_folder(folder: Path, pattern: str) -> set[str]:
    """Months (YYYY-MM) named by the part files of `folder` that match the glob `pattern`."""
    return {m.group(1) for p in folder.glob(pattern) if (m := _PART_MONTH.search(p.name))}


def year_months(spec: str, present: set[str]) -> dict[str, list[str]]:
    """{year: months} for every year the range touches. A year's months are the months of the
    range in it plus every month of that year that has a part file, so a run over one month
    (a redo) still rebuilds the year from all the parts in the release."""
    wanted = set(month_range(spec)) | present
    years = {m[:4] for m in month_range(spec)}
    return {y: sorted(m for m in wanted if m[:4] == y) for y in sorted(years)}


def merge(
    folder: Path, spec: str, out: Path, *, subreddits: Iterable[str] = (), flair: bool = True
) -> int:
    """One wsb_counts_YYYY.parquet (and reddit_<sub>_counts_YYYY.parquet per extra subreddit)
    for every year the range touches, built from ALL the monthly parts of that year in
    `folder`, not only the months of the range. A year is written only when each of its months
    has both parts. Extra subreddits with parts in `folder` are merged too. Year files are always
    rebuilt (cheap, and never stale)."""
    found = {
        m.group(1)
        for p in folder.glob("reddit_*_part_*.parquet")
        if (m := _EXTRA_PART.match(p.name))
    }
    for sub in [None, *parse_extras([*subreddits, *sorted(found)])]:
        merge_counts(folder, spec, out, sub)
    if flair:
        merge_flair(folder, spec, out)
    return 0


def merge_counts(folder: Path, spec: str, out: Path, sub: str | None = None) -> int:
    prefix = sub_prefix(sub)
    present = months_in_folder(folder, f"{prefix}_part_*.parquet")
    label = "WSB" if sub is None else f"WSB extra {sub}"
    written = 0
    for year, months in year_months(spec, present).items():
        wanted = [part_name(m, k, sub) for m in months for k in KINDS]
        missing = [n for n in wanted if not (folder / n).exists()]
        if missing:
            status(f"{label} {year}: {len(missing)} of {len(wanted)} parts missing, no year file")
            continue
        frame = combine(pd.read_parquet(folder / n) for n in wanted)
        out.mkdir(parents=True, exist_ok=True)
        frame.to_parquet(out / year_name(year, sub), **PARQUET_OPTIONS)
        status(f"{label} {year}: {len(wanted)} parts, {len(frame)} rows")
        written += 1
    return written


def merge_flair(folder: Path, spec: str, out: Path) -> None:
    """wsb_flair_YYYY.parquet (+ wsb_flair_summary_YYYY.parquet) for every year the range
    touches, from all the flair parts of that year in `folder`; written only when each month
    has both its flair parts."""
    present = months_in_folder(folder, "wsb_flair_part_*.parquet") | months_in_folder(
        folder, "wsb_flair_summary_part_*.parquet"
    )
    for year, months in year_months(spec, present).items():
        names = [(flair_part_name(m), flair_summary_part_name(m)) for m in months]
        missing = [n for pair in names for n in pair if not (folder / n).exists()]
        if missing:
            status(f"WSB flair {year}: {len(missing)} parts missing, no year file")
            continue
        posts = [pd.read_parquet(folder / a) for a, _ in names]
        posts = [p for p in posts if len(p)]
        if posts:
            frame = pd.concat(posts, ignore_index=True).sort_values(
                ["created_utc", "submission_id", "ticker"], ignore_index=True
            )
        else:
            frame = pd.DataFrame(columns=FLAIR_COLUMNS)
        summary = pd.concat([pd.read_parquet(folder / b) for _, b in names], ignore_index=True)
        summary = summary.groupby(["month", "flair"], as_index=False)["submissions"].sum()
        out.mkdir(parents=True, exist_ok=True)
        frame.to_parquet(out / flair_year_name(year), **PARQUET_OPTIONS)
        summary.to_parquet(out / flair_summary_year_name(year), **PARQUET_OPTIONS)
        status(f"WSB flair {year}: {len(frame)} rows, {len(summary)} flair-month values")


def symbols_from_sources(universe_dir: Path | None) -> list[str]:
    """Every symbol Alpaca knows (listed or delisted) plus the tickers of the private universe
    snapshots, when a folder of them is given."""
    import os

    from trading_os.alpaca import AlpacaClient, stock_symbols

    found: set[str] = set()
    key, secret = (
        os.environ.get("ALPACA_API_KEY_ID", ""),
        os.environ.get("ALPACA_API_SECRET_KEY", ""),
    )
    if key and secret:
        found |= set(stock_symbols(AlpacaClient(key, secret)))
        status(f"WSB symbols: {len(found)} from the broker asset list")
    if universe_dir and universe_dir.exists():
        before = len(found)
        for file in sorted(universe_dir.glob("*/*.parquet")):
            found |= set(pd.read_parquet(file, columns=["ticker"])["ticker"].astype(str))
        status(f"WSB symbols: {len(found) - before} more from the universe snapshots")
    return sorted(s for s in found if SYMBOL_SHAPE.match(s))


def check(folder: Path) -> int:
    files = sorted(folder.glob("wsb_counts_*.parquet"))
    rows = sum(len(pd.read_parquet(f, columns=["ticker"])) for f in files)
    status(f"WSB: {len(files)} year files, {rows} rows")
    flair = sorted(folder.glob("wsb_flair_[0-9]*.parquet"))
    if flair:
        flair_rows = sum(len(pd.read_parquet(f, columns=["ticker"])) for f in flair)
        status(f"WSB flair: {len(flair)} year files, {flair_rows} rows")
    extra = sorted(folder.glob("reddit_*_counts_[0-9]*.parquet"))
    if extra:
        status(f"WSB extra subreddits: {len(extra)} year files")
    return 0 if files or flair or extra else 1


def note(message: str) -> None:
    """Status line on stderr: the plan command keeps stdout for the matrix JSON."""
    print(message, file=sys.stderr, flush=True)


def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="WallStreetBets mention counts per ticker/day")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan", help="print the matrix JSON of the part files still to build")
    p.add_argument("--months", required=True, help="FIRST..LAST as YYYY-MM")
    p.add_argument("--existing", type=Path, help="text file, one uploaded asset name per line")
    p.add_argument("--redo", action="store_true")
    p.add_argument("--max-gb", type=float, default=55.0, help="skip files larger than this")
    p.add_argument("--limit", type=int, default=MATRIX_LIMIT, help="most jobs in one run")
    p.add_argument("--flair-only", action="store_true", help="only the flair output")
    p.add_argument("--extras", default="", help="extra subreddits, comma separated")
    p.add_argument(
        "--archive-first", action="store_true", help="prefer an all-months torrent over the month's"
    )
    p.add_argument("--estimate-only", action="store_true", help="log sizes and runtime, no matrix")
    p.add_argument("--guard", type=int, default=ASSET_GUARD, help="most assets a release may reach")
    a = sub.add_parser("assets", help="write the asset names of all relevant releases")
    a.add_argument("--repo", required=True)
    a.add_argument("--extras", default="", help="extra subreddits (empty: every reddit-* release)")
    a.add_argument("--out", type=Path, required=True)
    d = sub.add_parser("download", help="download parts or year files of all releases")
    d.add_argument("--repo", required=True)
    d.add_argument("--what", choices=["parts", "years"], required=True)
    d.add_argument("--out", type=Path, required=True)
    u = sub.add_parser("upload", help="upload files, each to its own release")
    u.add_argument("--repo", required=True)
    u.add_argument("files", type=Path, nargs="+")
    b = sub.add_parser("build", help="download one monthly file and count it")
    b.add_argument("--month", required=True)
    b.add_argument("--kind", required=True, choices=KINDS)
    b.add_argument("--infohash", required=True)
    b.add_argument("--symbols", type=Path, required=True)
    b.add_argument("--out", type=Path, required=True)
    b.add_argument("--work", type=Path, required=True, help="scratch folder, deleted afterwards")
    b.add_argument("--flair-only", action="store_true", help="skip the counts part")
    b.add_argument("--flairs", default=",".join(DEFAULT_FLAIRS), help="comma-separated flair words")
    b.add_argument("--extras", default="", help="extra subreddits, comma separated")
    b.add_argument("--no-wsb", action="store_true", help="build the extra subreddits only")
    f = sub.add_parser("file", help="count a local dump file (.zst or plain ndjson)")
    f.add_argument("path", type=Path)
    f.add_argument("--kind", required=True, choices=KINDS)
    f.add_argument("--symbols", type=Path, required=True)
    f.add_argument("--out", type=Path, required=True, help="parquet file to write")
    f.add_argument("--flair-out", type=Path, help="submissions only: DD-flair posts parquet")
    f.add_argument("--flairs", default=",".join(DEFAULT_FLAIRS), help="comma-separated flair words")
    m = sub.add_parser("merge", help="combine part files into one file per year")
    m.add_argument("folder", type=Path)
    m.add_argument("--months", required=True)
    m.add_argument("--extras", default="", help="extra subreddits, comma separated")
    m.add_argument("--out", type=Path, required=True)
    s = sub.add_parser("symbols", help="write the symbol list (broker assets + universe)")
    s.add_argument("--universe-dir", type=Path)
    s.add_argument("--out", type=Path, required=True)
    c = sub.add_parser("check", help="count the year files and rows in a folder")
    c.add_argument("folder", type=Path)
    args = parser.parse_args(argv)

    if args.cmd == "plan":
        have = set(args.existing.read_text().split()) if args.existing else set()
        session = http_session()
        resp = session.get(DATABASE_URL, timeout=120)
        resp.raise_for_status()
        monthly, big = parse_database(resp.text)
        extras = parse_extras(args.extras)
        items, left = plan(
            args.months,
            have,
            monthly,
            big,
            redo=args.redo,
            flair_only=args.flair_only,
            extras=extras,
        )
        archives = all_months_torrents(resp.text)
        sizes = item_sizes(items, session, archives, archive_first=args.archive_first)
        too_big = sum(size > args.max_gb * 1e9 for size in sizes)
        kept = [(i, z) for i, z in zip(items, sizes, strict=True) if z <= args.max_gb * 1e9]
        items = [i for i, _ in kept]
        info = estimate(items, [z for _, z in kept], len(extras))
        later = max(len(items) - args.limit, 0)
        items = items[: args.limit]
        note(
            f"WSB plan: {len(items)} files to build, {left['uploaded']} already uploaded, "
            f"{left['no_torrent']} without a torrent, {too_big} over {args.max_gb:g} GB left out, "
            f"{later} left for a next run (at most {args.limit} jobs per run), "
            f"{len(extras)} extra subreddits"
        )
        note(
            f"WSB estimate: {info['total_gb']:.0f} GB to download, longest job "
            f"{info['longest_job_min']:.0f} min, {info['job_hours']:.0f} job hours, about "
            f"{info['wall_hours']:.1f} h wall time on {PARALLEL_JOBS} jobs (assumed "
            f"{ASSUMED_DOWNLOAD_MBPS:g} MB/s download, {ASSUMED_SCAN_MBPS:g} MB/s scan)"
        )
        for year, gb in info["per_year_gb"].items():
            note(f"WSB estimate {year}: {gb:.0f} GB")
        over = release_overflow(have, items, args.guard)
        for tag, count in over.items():
            note(f"WSB guard: release {tag} would reach {count} assets (limit {args.guard})")
        if over and not args.estimate_only:
            return 1
        matrix = {"include": [] if args.estimate_only else items}
        print(json.dumps(matrix))
        return 0
    if args.cmd == "assets":
        tags = [MAIN_RELEASE] + [f"reddit-{e}" for e in parse_extras(args.extras)]
        if not args.extras.strip():
            tags = [MAIN_RELEASE, *extra_releases(args.repo)]
        names: list[str] = []
        for tag in tags:
            found = asset_names(args.repo, tag)
            note(f"WSB release {tag}: {len(found)} assets")
            names += found
        args.out.write_text("\n".join(names) + "\n", encoding="utf-8")
        return 0
    if args.cmd == "download":
        args.out.mkdir(parents=True, exist_ok=True)
        if args.what == "parts":
            main_pats = ["wsb_part_*", "wsb_flair_part_*", "wsb_flair_summary_part_*"]
            sub_pat = "reddit_*_part_*.parquet"
        else:
            main_pats = ["wsb_counts_*.parquet", "wsb_flair_[0-9]*.parquet"]
            sub_pat = "reddit_*_counts_*.parquet"
        for tag in [MAIN_RELEASE, *extra_releases(args.repo)]:
            pats = main_pats if tag == MAIN_RELEASE else [sub_pat]
            flags = [x for pat in pats for x in ("-p", pat)]
            res = _gh(
                ["release", "download", tag, "-R", args.repo, "-D", str(args.out), *flags],
                check=False,
            )
            note(f"WSB download {tag}: {'ok' if res.returncode == 0 else 'nothing'}")
        return 0
    if args.cmd == "upload":
        done = upload_files(args.repo, [f for f in args.files if f.is_file()])
        for tag, count in done.items():
            note(f"WSB uploaded: {count} files to {tag}")
        return 0
    if args.cmd == "build":
        return build(
            args.month,
            args.kind,
            args.infohash,
            args.symbols,
            args.out,
            args.work,
            flairs=args.flairs.split(","),
            flair_only=args.flair_only,
            extras=parse_extras(args.extras),
            wsb=not args.no_wsb,
        )
    if args.cmd == "file":
        collector = (
            FlairCollector(args.flairs.split(","))
            if args.flair_out and args.kind == "submissions"
            else None
        )
        agg = Aggregator(Extractor(load_symbols(args.symbols)), collector)
        matched = scan(agg, args.kind, read_chunks(args.path))
        frame = agg.frame()
        args.out.parent.mkdir(parents=True, exist_ok=True)
        frame.to_parquet(args.out, **PARQUET_OPTIONS)
        if collector is not None:
            collector.frame().to_parquet(args.flair_out, **PARQUET_OPTIONS)
            status(f"WSB file flair: {len(collector.rows)} rows")
        status(f"WSB file: {matched} records, {agg.mentions} mentions, {len(frame)} rows")
        return 0 if matched else 1
    if args.cmd == "merge":
        return merge(args.folder, args.months, args.out, subreddits=parse_extras(args.extras))
    if args.cmd == "symbols":
        symbols = symbols_from_sources(args.universe_dir)
        status(f"WSB symbols: {len(symbols)} in the list")
        if not symbols:
            return 1
        args.out.write_text("\n".join(symbols) + "\n", encoding="utf-8")
        return 0
    return check(args.folder)


def main(argv: list[str] | None = None) -> int:
    from trading_os.logsafe import run_guarded

    return run_guarded(lambda: _main(argv), None, "WSB")


if __name__ == "__main__":
    sys.exit(main())
