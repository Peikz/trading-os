"""GDELT 2.0 news counts and tone per company and day (Emil, 1 Dec 2026).

For one month (or a range of days inside it) the job lists the 15-minute GKG files from the
GDELT master file list, streams each one, reads the organization names and the tone of every
document, keeps the documents that name a listed company and adds them up per (CIK, UTC date):
documents, mean tone, summed positive and negative tone, and the count of strongly negative
(tone <= -5) and strongly positive (tone >= +5) documents. A raw file lives on disk only while
it is parsed. Companies come from the SEC company list (SEC_USER_AGENT secret), matched on the
normalized name, and the output is keyed by CIK, never by ticker. This repo is public: logs
print counts only, and nothing runs through a model.
"""

from __future__ import annotations

import argparse
import datetime as dt
import io
import json
import os
import re
import sys
import tempfile
import time
import zipfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import requests

from trading_os.logsafe import status
from trading_os.store import PARQUET_OPTIONS

MASTER_URL = "https://data.gdeltproject.org/gdeltv2/masterfilelist.txt"
USER_AGENT = "trading-os-research"
WORKERS = 4
RETRIES = 5
MIN_NAME = 4
STRONG = 5.0

# GKG 2.1 columns (tab separated): date, organizations, V2 organizations (name,offset;...), V2 tone
COL_DATE, COL_ORGS, COL_V2ORGS, COL_TONE = 1, 13, 14, 15

SUFFIXES = {
    "inc", "incorporated", "corp", "corporation", "co", "company", "ltd", "limited", "llc",
    "lp", "plc", "holdings", "holding", "group", "the", "sa", "nv", "ag", "de",
}  # fmt: skip
# Words that alone are not a company name, whatever the SEC list says.
STOP_WORDS = {
    "american", "national", "united", "global", "international", "general", "first", "new",
    "bank", "capital", "financial", "energy", "systems", "technologies", "technology",
    "industries", "services", "partners", "trust", "fund", "health", "media", "resources",
    "power", "network", "networks", "communications", "pharmaceuticals", "therapeutics",
    "properties", "realty", "bancorp", "federal", "state", "world", "university", "news",
}  # fmt: skip

COLUMNS = ["cik", "date", "docs", "tone_mean", "pos_sum", "neg_sum", "n_neg5", "n_pos5"]


def normalize(name: str) -> str:
    """Lowercase, punctuation to spaces, leading/trailing company suffixes and 'the' removed."""
    words = re.sub(r"[^a-z0-9]+", " ", name.lower().replace("&", " and ")).split()
    while words and words[-1] in SUFFIXES:
        words.pop()
    while words and words[0] in SUFFIXES:
        words.pop(0)
    return " ".join(words)


def name_map(tickers: dict | list) -> tuple[dict[str, int], int]:
    """({normalized name: CIK}, number of ambiguous or generic names dropped).

    A name is dropped when it is shorter than MIN_NAME characters, is a stop word, or belongs
    to more than one CIK. Share classes of one company share a CIK and are not ambiguous.
    """
    rows = tickers.values() if isinstance(tickers, dict) else tickers
    found: dict[str, set[int]] = defaultdict(set)
    for row in rows:
        key = normalize(str(row.get("title", "")))
        if key:
            found[key].add(int(row["cik_str"]))
    kept, dropped = {}, 0
    for key, ciks in found.items():
        if len(key) < MIN_NAME or key in STOP_WORDS or len(ciks) > 1:
            dropped += 1
        else:
            kept[key] = next(iter(ciks))
    return kept, dropped


def parse_rows(lines, names: dict[str, int]):
    """Yield (UTC date, CIK set, tone, positive, negative) for each document naming a company."""
    for line in lines:
        cols = line.rstrip("\r\n").split("\t")
        if len(cols) <= COL_TONE or len(cols[COL_DATE]) < 8:
            continue
        raw = cols[COL_V2ORGS]
        if raw:
            orgs = (part.rsplit(",", 1)[0] for part in raw.split(";") if part)
        else:
            orgs = (part for part in cols[COL_ORGS].split(";") if part)
        ciks = {names[key] for key in map(normalize, orgs) if key in names}
        if not ciks:
            continue
        try:
            tone, pos, neg = (float(x) for x in cols[COL_TONE].split(",")[:3])
        except ValueError:
            continue
        date = f"{cols[COL_DATE][:4]}-{cols[COL_DATE][4:6]}-{cols[COL_DATE][6:8]}"
        yield date, ciks, tone, pos, neg


class Totals:
    """Running sums per (CIK, date); merge() adds one file's totals."""

    def __init__(self) -> None:
        self.cells: dict[tuple[int, str], list[float]] = defaultdict(lambda: [0.0] * 6)

    def add(self, date: str, ciks, tone: float, pos: float, neg: float) -> None:
        for cik in ciks:
            c = self.cells[(cik, date)]
            c[0] += 1
            c[1] += tone
            c[2] += pos
            c[3] += neg
            c[4] += tone <= -STRONG
            c[5] += tone >= STRONG

    def merge(self, other: Totals) -> None:
        for key, vals in other.cells.items():
            mine = self.cells[key]
            for i, v in enumerate(vals):
                mine[i] += v

    def frame(self) -> pd.DataFrame:
        rows = [
            (cik, date, int(c[0]), c[1] / c[0], c[2], c[3], int(c[4]), int(c[5]))
            for (cik, date), c in sorted(self.cells.items())
        ]
        out = pd.DataFrame(rows, columns=COLUMNS)
        return out.astype({"cik": "int64", "docs": "int32", "n_neg5": "int32", "n_pos5": "int32"})


def aggregate(lines, names: dict[str, int]) -> Totals:
    totals = Totals()
    for date, ciks, tone, pos, neg in parse_rows(lines, names):
        totals.add(date, ciks, tone, pos, neg)
    return totals


def list_files(master_text: str, month: str, days: tuple[int, int] | None = None) -> list[str]:
    """GKG zip URLs of `month` (YYYY-MM), optionally only days first..last, oldest first."""
    stamp = month.replace("-", "")
    urls = set()
    for line in master_text.splitlines():
        parts = line.split()
        if len(parts) != 3 or not parts[2].endswith(".gkg.csv.zip"):
            continue
        name = parts[2].rsplit("/", 1)[-1]
        if not name.startswith(stamp):
            continue
        if days and not days[0] <= int(name[6:8]) <= days[1]:
            continue
        urls.add(parts[2].replace("http://", "https://", 1))
    return sorted(urls)


def fetch_master(session: requests.Session) -> str:
    response = session.get(MASTER_URL, timeout=300)
    response.raise_for_status()
    return response.text


def process_file(url: str, names: dict[str, int], session, tmp: Path, sleep=time.sleep):
    """Download one file to `tmp`, aggregate it, delete it. Returns Totals, or None if the file
    does not exist (404). Raises after RETRIES failed attempts."""
    path = tmp / url.rsplit("/", 1)[-1]
    try:
        for attempt in range(RETRIES):
            try:
                with session.get(url, stream=True, timeout=120) as response:
                    if response.status_code == 404:
                        return None
                    response.raise_for_status()
                    with open(path, "wb") as fh:
                        for chunk in response.iter_content(1 << 20):
                            fh.write(chunk)
                with zipfile.ZipFile(path) as z, z.open(z.namelist()[0]) as member:
                    return aggregate(io.TextIOWrapper(member, "utf-8", errors="replace"), names)
            except (requests.RequestException, zipfile.BadZipFile, OSError):
                if attempt == RETRIES - 1:
                    raise
                sleep(2**attempt)
    finally:
        path.unlink(missing_ok=True)


def run_month(
    month: str,
    names: dict[str, int],
    master_text: str,
    days: tuple[int, int] | None = None,
    *,
    session=None,
    sleep=time.sleep,
    workers: int = WORKERS,
) -> tuple[pd.DataFrame, dict[str, int]]:
    """Totals frame and counts {files, missing, failed} for the month (or its days)."""
    urls = list_files(master_text, month, days)
    counts = {"files": len(urls), "missing": 0, "failed": 0}
    total = Totals()
    http = session or requests.Session()
    http.headers["User-Agent"] = USER_AGENT
    failed = object()
    with tempfile.TemporaryDirectory(prefix="gdelt_") as tmp, ThreadPoolExecutor(workers) as pool:

        def one(url):
            try:
                return process_file(url, names, http, Path(tmp), sleep)
            except Exception:  # noqa: BLE001 - counted, the month then fails as a whole
                return failed

        for done, result in enumerate(pool.map(one, urls), 1):
            if result is failed:
                counts["failed"] += 1
            elif result is None:
                counts["missing"] += 1
            else:
                total.merge(result)
            if done % 250 == 0:
                status(f"GDELT: {done}/{len(urls)} files")
    return total.frame(), counts


def output_name(month: str, days: tuple[int, int] | None = None) -> str:
    if not days:
        return f"gdelt_{month}.parquet"
    return f"gdelt_{month}_d{days[0]:02d}-{days[1]:02d}.parquet"


def month_range(spec: str) -> list[str]:
    """'2016-01..2016-03' -> ['2016-01', '2016-02', '2016-03']; a single month passes through."""
    first, _, last = spec.partition("..")
    start = dt.date.fromisoformat(first + "-01")
    end = dt.date.fromisoformat((last or first) + "-01")
    out = []
    while start <= end:
        out.append(start.strftime("%Y-%m"))
        start = (start.replace(day=28) + dt.timedelta(days=4)).replace(day=1)
    return out


def plan(spec: str, existing: set[str], *, redo: bool = False, halves: bool = False) -> list[dict]:
    """Matrix items {month, days, name} still to build; a month is split in two halves when
    `halves` is set. Items whose output file is already in `existing` are skipped unless redo."""
    items = []
    for month in month_range(spec):
        year, mon = int(month[:4]), int(month[5:])
        last = (dt.date(year + mon // 12, mon % 12 + 1, 1) - dt.timedelta(days=1)).day
        for days in [(1, 15), (16, last)] if halves else [None]:
            name = output_name(month, days)
            if redo or name not in existing:
                label = f"{days[0]}-{days[1]}" if days else ""
                items.append({"month": month, "days": label, "name": name})
    return items


def parse_days(text: str) -> tuple[int, int] | None:
    if not text:
        return None
    first, last = (int(x) for x in text.split("-"))
    return first, last


def check(folder: Path) -> int:
    files = sorted(folder.glob("gdelt_*.parquet"))
    rows = sum(len(pd.read_parquet(f, columns=["cik"])) for f in files)
    status(f"GDELT: {len(files)} files, {rows} rows")
    return 0 if files else 1


def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="GDELT news counts and tone per company and day")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan", help="print the matrix JSON of the months still to build")
    p.add_argument("--months", required=True, help="FIRST..LAST as YYYY-MM")
    p.add_argument("--existing", type=Path, help="text file, one uploaded asset name per line")
    p.add_argument("--redo", action="store_true")
    p.add_argument("--halves", action="store_true", help="two jobs per month (days 1-15, 16-end)")
    b = sub.add_parser("build", help="build one month (or a range of days) into a parquet file")
    b.add_argument("--month", required=True, help="YYYY-MM")
    b.add_argument("--days", default="", help="FIRST-LAST day of the month (default: all)")
    b.add_argument("--out", type=Path, required=True, help="output folder")
    c = sub.add_parser("check", help="count the files and rows in a folder")
    c.add_argument("folder", type=Path)
    args = parser.parse_args(argv)

    if args.cmd == "plan":
        have = set(args.existing.read_text().split()) if args.existing else set()
        items = plan(args.months, have, redo=args.redo, halves=args.halves)
        print(json.dumps({"include": items}))
        # stdout carries only the matrix JSON (the workflow reads it); the count goes to stderr
        print(f"GDELT: {len(items)} files to build, {len(have)} already uploaded", file=sys.stderr)
        return 0
    if args.cmd == "check":
        return check(args.folder)

    from trading_os.config import load_config
    from trading_os.sec import TICKERS_URL, SecClient

    conf = load_config().sec
    agent = os.environ.get("SEC_USER_AGENT") or conf["user_agent"]
    if "@" not in agent:
        status("GDELT: set SEC_USER_AGENT (a name and contact email; SEC requires one)")
        return 1
    names, dropped = name_map(SecClient(agent, conf["requests_per_second"]).get(TICKERS_URL) or {})
    status(f"GDELT: {len(names)} company names matched, {dropped} generic or ambiguous dropped")
    days = parse_days(args.days)
    http = requests.Session()
    http.headers["User-Agent"] = USER_AGENT
    frame, counts = run_month(args.month, names, fetch_master(http), days, session=http)
    status(
        f"GDELT {args.month}: {counts['files']} files, {counts['missing']} missing, "
        f"{counts['failed']} failed, {len(frame)} rows"
    )
    if counts["files"] == 0 or counts["failed"]:
        return 1  # never write a partial month: the upload step would publish it
    args.out.mkdir(parents=True, exist_ok=True)
    frame.to_parquet(args.out / output_name(args.month, days), **PARQUET_OPTIONS)
    return 0


def main(argv: list[str] | None = None) -> int:
    from trading_os.logsafe import run_guarded

    return run_guarded(lambda: _main(argv), None, "GDELT")


if __name__ == "__main__":
    raise SystemExit(main())
