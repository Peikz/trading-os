"""Forward archive (Emil, 8 Dec 2026): free data that has no downloadable history, saved every
trading day so later tests (about 2028) have it.

One table per source and day in the private data repo, written once and never rewritten
(unless forced), next to the raw responses, gzipped, for audit:

  data/archive/<source>/YYYY-MM-DD.parquet
  data/archive/<source>/YYYY-MM-DD.raw.json.gz

Sources kept (each checked by hand on 8 Dec 2026: free, public documented API, nothing in the
site's robots.txt against it, no history on offer):
  apewisdom   Reddit mention counts per ticker (all-stocks and wallstreetbets filters)

Sources looked at and left out, so nobody re-checks them: Nasdaq trading halts (the site has a
halt search by date range, so history can be downloaded later), ARK fund holdings files (the
host's robots.txt disallows automated fetching).

A source that fails never stops the others; the job fails only when every source it tried
failed. This repo is public and so are its logs: counts and status only, never what was saved.
"""

from __future__ import annotations

import argparse
import datetime as dt
import gzip
import json
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pandas as pd
import requests

from trading_os import clock, timer
from trading_os.config import load_config
from trading_os.logsafe import run_guarded, status
from trading_os.store import PARQUET_OPTIONS

USER_AGENT = "Mozilla/5.0 (compatible; data-archive-bot)"
TIMEOUT = 30
APEWISDOM_URL = "https://apewisdom.io/api/v1.0/filter/{filter}/page/{page}"
APEWISDOM_FILTERS = ("all-stocks", "wallstreetbets")
APEWISDOM_MAX_PAGES = 30  # a safety stop; the filters have about 6 to 8 pages
REQUEST_GAP_SECONDS = 1.1  # at most one request a second
ATTEMPTS = 2

Sleep = Callable[[float], None]


class ArchiveError(RuntimeError):
    """A source's response was not what the parser expects."""


@dataclass(frozen=True)
class Snapshot:
    """What one source gave today: the table, and the raw responses to keep for audit."""

    frame: pd.DataFrame
    raw: object  # JSON-serialisable


# --------------------------------------------------------------------------- paths


def archive_paths(data_dir: Path, source: str, day: dt.date) -> tuple[Path, Path]:
    base = Path(data_dir) / "data" / "archive" / source
    return base / f"{day.isoformat()}.parquet", base / f"{day.isoformat()}.raw.json.gz"


def write_snapshot(
    data_dir: Path, source: str, day: dt.date, snap: Snapshot, force: bool = False
) -> bool:
    """Write the day once. False (nothing written) when it exists and `force` is off."""
    parquet, raw_path = archive_paths(data_dir, source, day)
    if parquet.exists() and not force:
        return False
    parquet.parent.mkdir(parents=True, exist_ok=True)
    tmp = raw_path.with_name(raw_path.name + ".tmp")
    with gzip.open(tmp, "wt", encoding="utf-8") as fh:
        json.dump(snap.raw, fh, separators=(",", ":"))
    tmp.replace(raw_path)
    tmp = parquet.with_name(parquet.name + ".tmp")
    snap.frame.to_parquet(tmp, **PARQUET_OPTIONS)
    tmp.replace(parquet)  # last, so a day with a table always has its raw file
    return True


# --------------------------------------------------------------------------- apewisdom

APEWISDOM_COLUMNS = {
    "archive_date": "object",
    "fetched_utc": "string",
    "filter": "string",
    "page": "Int64",
    "rank": "Int64",
    "ticker": "string",
    "name": "string",
    "mentions": "Int64",
    "upvotes": "Int64",
    "rank_24h_ago": "Int64",
    "mentions_24h_ago": "Int64",
}
_APE_NUMBERS = ("rank", "mentions", "upvotes", "rank_24h_ago", "mentions_24h_ago")


def parse_apewisdom(
    pages: list[dict], day: dt.date, fetched: dt.datetime | None = None
) -> pd.DataFrame:
    """One row per ticker and filter from the raw page responses (`{"filter", "page", "body"}`).
    The API sends its numbers as text and leaves a 24h value empty for a new entry; those become
    nulls. A page without a `results` list is an error, not an empty page."""
    stamp = (fetched or dt.datetime.now(dt.UTC)).strftime("%Y-%m-%dT%H:%M:%SZ")
    rows = []
    for page in pages:
        results = page["body"].get("results") if isinstance(page["body"], dict) else None
        if not isinstance(results, list):
            raise ArchiveError("response has no results list")
        for item in results:
            rows.append(
                {
                    "archive_date": day,
                    "fetched_utc": stamp,
                    "filter": page["filter"],
                    "page": page["page"],
                    **{k: item.get(k) for k in ("ticker", "name", *_APE_NUMBERS)},
                }
            )
    df = pd.DataFrame(rows, columns=list(APEWISDOM_COLUMNS))
    for col in ("page", *_APE_NUMBERS):
        df[col] = pd.to_numeric(df[col], errors="coerce").round().astype("Int64")
    for col in ("fetched_utc", "filter", "ticker", "name"):
        df[col] = df[col].astype("string")
    return df


def _get_json(session: requests.Session, url: str, sleep: Sleep) -> dict:
    last: Exception | None = None
    for attempt in range(ATTEMPTS):
        try:
            resp = session.get(url, timeout=TIMEOUT)
            resp.raise_for_status()
            return resp.json()
        except (requests.RequestException, ValueError) as exc:
            last = exc
            sleep(REQUEST_GAP_SECONDS * (attempt + 2))
    raise ArchiveError(f"request failed ({type(last).__name__})")


def fetch_apewisdom(session: requests.Session, day: dt.date, sleep: Sleep) -> Snapshot:
    """Every page of every filter, one request a second. All or nothing: a missing page would
    make a day look like a thinner day, so one failed page fails the source."""
    pages: list[dict] = []
    for name in APEWISDOM_FILTERS:
        page, total = 1, 1
        while page <= min(total, APEWISDOM_MAX_PAGES):
            body = _get_json(session, APEWISDOM_URL.format(filter=name, page=page), sleep)
            if not isinstance(body, dict) or not isinstance(body.get("results"), list):
                raise ArchiveError("response has no results list")
            pages.append({"filter": name, "page": page, "body": body})
            total = int(body.get("pages") or 1)
            page += 1
            sleep(REQUEST_GAP_SECONDS)
    return Snapshot(parse_apewisdom(pages, day), pages)


SOURCES: dict[str, Callable[[requests.Session, dt.date, Sleep], Snapshot]] = {
    "apewisdom": fetch_apewisdom,
}


# --------------------------------------------------------------------------- run


def archive_day(
    data_dir: Path,
    day: dt.date,
    *,
    sources: dict | None = None,
    force: bool = False,
    session: requests.Session | None = None,
    sleep: Sleep = time.sleep,
) -> dict[str, str]:
    """Save `day` for each source: "written", "skipped" (already there) or "failed". A failing
    source never stops the others."""
    session = session or requests.Session()
    session.headers["User-Agent"] = USER_AGENT
    result: dict[str, str] = {}
    for name, fetch in (SOURCES if sources is None else sources).items():
        if archive_paths(data_dir, name, day)[0].exists() and not force:
            result[name] = "skipped"
            status(f"Forward archive: {name} already saved, skipped")
            continue
        try:
            snap = fetch(session, day, sleep)
            write_snapshot(data_dir, name, day, snap, force)
        except Exception as exc:  # noqa: BLE001 - one source's failure must not stop the others
            result[name] = "failed"
            status(f"Forward archive: {name} FAILED ({type(exc).__name__})")
            continue
        result[name] = "written"
        status(f"Forward archive: {name} written, {len(snap.frame)} rows")
    return result


def exit_code(result: dict[str, str]) -> int:
    """1 only when every source that was tried failed."""
    tried = [v for v in result.values() if v != "skipped"]
    return 1 if tried and all(v == "failed" for v in tried) else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Forward archive: data with no history")
    parser.add_argument("--data-dir", type=Path, default=os.environ.get("DATA_DIR"))
    parser.add_argument("--force", action="store_true", help="skip the guard, rewrite the day")
    args = parser.parse_args(argv)
    if args.data_dir is None:
        parser.error("--data-dir or DATA_DIR is required")
    if not args.force and timer.skip("archive", "Forward archive"):
        return 0
    return run_guarded(lambda: _run(args), Path(args.data_dir) / "logs", "Forward archive")


def _run(args: argparse.Namespace) -> int:
    cfg = load_config()
    now = dt.datetime.now(dt.UTC)
    today = clock.ny_time(cfg.schedule, now).date()
    if not args.force and not (
        clock.is_session(cfg.schedule, today) and clock.session_close(cfg.schedule, today) <= now
    ):
        status(
            "Forward archive: today's session hasn't closed or isn't a trading day, nothing to do"
        )
        return 0
    result = archive_day(args.data_dir, today, force=args.force)
    counts = {k: sum(v == k for v in result.values()) for k in ("written", "skipped", "failed")}
    status(
        f"Forward archive: {counts['written']} written, {counts['skipped']} skipped, "
        f"{counts['failed']} failed"
    )
    return exit_code(result)
