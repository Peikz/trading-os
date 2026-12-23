"""News headlines for all US stocks from Alpaca's news history (Benzinga), a manual job.

`check` asks for a few weekdays in several ways (whole market at once, newest first, by ticker
in groups) and logs how many items each way returns: it shows whether the plain request is
complete. `count` reads sample days spread over the whole period and logs totals and an
estimate. Both save nothing. `fetch` writes one file per calendar month (UTC) and hands each one
to `upload` as soon as the month is complete, so a stopped run loses at most the month it was
in; months already in the release are skipped. The current month, up to yesterday, gets the name
`headlines_YYYY-MM_part.parquet`: it never counts as finished and is fetched again by the next
run.

Kept per item: id, created_at, updated_at, headline, source, symbols. No article text, summary,
author or images: those fields never leave the response. Two things for whoever reads the files:
- Alpaca serves the latest version only. A headline with a later `updated_at` may have read
  differently at `created_at`.
- Alpaca sorts by update time and does not document which time its window follows (`count` logs
  it). An item updated between two runs can be in two months: drop duplicates on `id`.

Private, non-commercial research. This repo is public: the log gets counts only, no month names
next to them, no headlines, no tickers, no response bodies, no URLs.
"""

from __future__ import annotations

import datetime as dt
import math
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

import pandas as pd
import requests

from trading_os.alpaca import AlpacaClient
from trading_os.logsafe import status
from trading_os.research_extra import NEWS_URL

COLUMNS = ["id", "created_at", "updated_at", "headline", "source", "symbols"]
FIRST_MONTH = "2015-12"
PER_MINUTE = 80  # Alpaca documents 200 a minute for the free plan; the live jobs share the key
PAGE = 50  # the most items Alpaca returns per call
SAMPLE_STEP = 257  # days between sample days; 257 = 5 mod 7, so all weekdays take turns
CHECK_DAYS = ("2018-01-10", "2020-11-03", "2023-08-28", "2025-10-07")  # ordinary weekdays
GROUP = 100  # tickers per request in `check`
PROBE = ("AAPL", "2020-10-31", "2020-11-03")  # a company that is in the news every day
TRIES = 4  # per page, for server and connection errors (the client itself waits out a 429)


def yesterday(now: dt.datetime) -> dt.date:
    """The last whole UTC day, an hour after it ended (the free plan lags 15 minutes)."""
    return (now.astimezone(dt.UTC) - dt.timedelta(hours=1)).date() - dt.timedelta(days=1)


def months(first: str, last: str, until: dt.date) -> list[tuple[str, dt.date, dt.date]]:
    """(file name, first day, last day) of every month in FIRST..LAST (YYYY-MM), cut at `until`."""
    out = []
    for month in pd.period_range(first, last or f"{until:%Y-%m}", freq="M"):
        start, end = month.start_time.date(), month.end_time.date()
        if start <= until:
            part = "_part" if end > until else ""
            out.append((f"headlines_{month}{part}.parquet", start, min(end, until)))
    return out


def _page(client: AlpacaClient, params: dict, sleep: Callable[[float], None]) -> dict:
    for attempt in range(1, TRIES + 1):
        try:
            body = client._get(NEWS_URL, params)
        except requests.RequestException as exc:
            code = exc.response.status_code if exc.response is not None else None
            refused = isinstance(exc, requests.HTTPError) and (code is None or code < 500)
            if refused or attempt == TRIES:
                raise
            sleep(15 * 2 ** (attempt - 1))
            continue
        if not isinstance(body, dict) or not isinstance(body.get("news"), list):
            raise ValueError("no news list in the answer")
        return body
    raise AssertionError("unreachable")


def window(
    client: AlpacaClient,
    first: dt.date,
    last: dt.date,
    sleep: Callable[[float], None] = time.sleep,
    **extra: str,
) -> tuple[pd.DataFrame, int, int]:
    """Every item of the UTC days first..last, all pages: (items, duplicates dropped, calls).
    Raises when a page is missing, so a short window is never returned."""
    params = {
        "start": f"{first}T00:00:00Z",
        "end": f"{last}T23:59:59Z",  # inclusive; item times are whole seconds
        "limit": PAGE,
        "sort": "asc",
        "include_content": "false",
    } | extra
    rows, tokens = [], set()
    while True:
        body = _page(client, params, sleep)
        for item in body["news"]:
            row = {name: item.get(name) for name in COLUMNS}
            rows.append(row | {"symbols": ",".join(item.get("symbols") or [])})
        token = body.get("next_page_token")
        if not token:
            break
        if token in tokens:
            raise ValueError("the page token repeats")
        tokens.add(token)
        params["page_token"] = token
    frame = pd.DataFrame(rows, columns=COLUMNS)
    for name in ("created_at", "updated_at"):
        frame[name] = pd.to_datetime(frame[name], utc=True, format="ISO8601")
    if frame[["id", "created_at", "updated_at"]].isna().any(axis=None):
        raise ValueError("an item without id or time")
    unique = frame.drop_duplicates("id", keep="last").reset_index(drop=True)
    return unique, len(frame) - len(unique), len(tokens) + 1


def inside(times: pd.Series, first: dt.date, last: dt.date) -> pd.Series:
    return times.dt.date.between(first, last)


def empty_weekdays(items: pd.DataFrame, first: dt.date, last: dt.date) -> int:
    """Weekdays (UTC) on which no item was created or updated; market holidays count too."""
    seen = set(items["created_at"].dt.date) | set(items["updated_at"].dt.date)
    return sum(day.date() not in seen for day in pd.bdate_range(first, last))


def count(
    client: AlpacaClient,
    until: dt.date,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> dict:
    """Sample days over the whole period: totals and an estimate for the log. Saves nothing."""
    begin = dt.date.fromisoformat(f"{FIRST_MONTH}-01")
    days = [day.date() for day in pd.date_range(begin, until, freq=f"{SAMPLE_STEP}D")]
    started, frames, repeats, calls, by_update, by_creation = clock(), [], 0, 0, 0, 0
    for day in days:
        items, twice, used = window(client, day, day, sleep)
        frames.append(items)
        repeats, calls = repeats + twice, calls + used
        by_update += int(inside(items["updated_at"], day, day).sum())
        by_creation += int(inside(items["created_at"], day, day).sum())
    per_call = max((clock() - started) / calls, 60 / PER_MINUTE)
    items = pd.concat(frames, ignore_index=True)
    total = len(items)
    status(f"Headlines count: {len(days)} sample days, {total} items, {repeats} duplicates")
    if not total:
        raise RuntimeError("no items on the sample days")
    later = items["updated_at"] - items["created_at"]
    many = items["symbols"].str.count(",") >= 5
    status(f"Headlines count: update time differs {(later != pd.Timedelta(0)).mean():.1%}")
    status(
        f"Headlines count: updated over 1 minute later {(later > pd.Timedelta('1min')).mean():.1%}"
    )
    status(f"Headlines count: more than 5 tickers {many.mean():.1%}")
    status(f"Headlines count: in the asked day by update {by_update}, by creation {by_creation}")
    hours = items["created_at"].dt.tz_convert("America/New_York").dt.hour.value_counts()
    listed = ", ".join(f"{hour:02d}h {hours.get(hour, 0)}" for hour in range(24))
    status(f"Headlines count: created per hour (New York): {listed}")
    all_days = (until - begin).days + 1
    pages = math.ceil(total / len(days) * all_days / PAGE)
    estimate = pages + len(months(FIRST_MONTH, "", until))  # each month's last page is not full
    minutes = math.ceil(estimate * per_call / 60)
    status(f"Headlines count: full fetch about {estimate} calls, {minutes} minutes")
    return {"items": total, "calls": calls, "estimate": estimate, "minutes": minutes}


def probe(client: AlpacaClient, sleep: Callable[[float], None] = time.sleep) -> dict[str, int]:
    """Items on the first page of one request in the form that worked in October 2026 (one ticker,
    four days, whole seconds, newest first), and with one thing changed at a time."""
    ticker, first, last = PROBE
    october = {
        "symbols": ticker,
        "start": f"{first}T00:00:00Z",
        "end": f"{last}T23:59:59Z",
        "limit": PAGE,
        "sort": "desc",
        "include_content": "false",
    }
    changes = {
        "October form": {},
        "end with fractions": {"end": f"{last}T23:59:59.999999Z"},
        "oldest first": {"sort": "asc"},
        "one day": {"start": f"{last}T00:00:00Z"},
        "whole market": {"symbols": None},
    }
    found = {}
    for name, change in changes.items():
        params = {k: v for k, v in (october | change).items() if v is not None}
        found[name] = len(_page(client, params, sleep)["news"])
    status(f"Headlines check: first page, at most {PAGE} items: {found}")
    return found


def check(
    client: AlpacaClient,
    symbols: list[str],
    days: tuple[str, ...] = CHECK_DAYS,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """The same days asked for in several ways. 0 = the plain request misses nothing, 1 = it does.
    Logs counts only and saves nothing."""
    if not probe(client, sleep)["October form"]:
        status("Headlines check: the request of October finds nothing now: stopped")
        return 1
    groups = [",".join(symbols[k : k + GROUP]) for k in range(0, len(symbols), GROUP)]
    missed = 0
    for k, text in enumerate(days, 1):
        day = dt.date.fromisoformat(text)
        plain, _, pages = window(client, day, day, sleep)
        newest, _, _ = window(client, day, day, sleep, sort="desc")
        parts = [window(client, day, day, sleep, symbols=group)[0] for group in groups]
        by_ticker = set().union(*(set(part["id"]) for part in parts))
        have = set(plain["id"])
        untagged = int((plain["symbols"] == "").sum())
        lost = len(by_ticker - have)
        missed += lost
        status(
            f"Headlines check: day {k} of {len(days)}: plain {len(have)} ({pages} pages, "
            f"{untagged} without a ticker), newest first {len(newest)}, by ticker "
            f"{len(by_ticker)}, of these not in plain {lost}"
        )
    return 1 if missed else 0


def fetch(
    client: AlpacaClient,
    todo: list[tuple[str, dt.date, dt.date]],
    out: Path,
    upload: Callable[[Path], None],
    budget_minutes: float,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> int:
    """Fetch and upload month after month. 0 = nothing left, 1 = stopped by an error or an empty
    month. Out of time is no error: the rest is logged and the next run goes on there."""
    out.mkdir(parents=True, exist_ok=True)
    started, saved, empty = clock(), 0, 0
    for k, (name, first, last) in enumerate(todo, 1):
        if clock() - started > budget_minutes * 60:
            status(f"Headlines: time is up, {len(todo) - k + 1} months left: start the job again")
            break
        try:
            items, twice, calls = window(client, first, last, sleep)
            if items.empty:
                empty += 1
                status(f"Headlines: {k} of {len(todo)}: no items, not saved")
                continue
            path = out / name
            items.to_parquet(path, index=False)
            upload(path)
            path.unlink()
        except (requests.RequestException, ValueError, RuntimeError) as exc:
            # Type and HTTP code only: the message could hold a URL.
            answer = getattr(exc, "response", None)
            code = f", HTTP {answer.status_code}" if answer is not None else ""
            status(f"Headlines: stopped at {k} of {len(todo)} ({type(exc).__name__}{code})")
            status(f"Headlines: {saved} months uploaded in this run")
            return 1
        saved += 1
        in_window = inside(items["updated_at"], first, last) | inside(
            items["created_at"], first, last
        )
        status(
            f"Headlines: {k} of {len(todo)}: {len(items)} items, {calls} calls, "
            f"{twice} duplicates dropped, {empty_weekdays(items, first, last)} weekdays without "
            f"items, {int((~in_window).sum())} outside the month"
        )
    status(f"Headlines: {saved} months uploaded in this run, {empty} empty")
    return 1 if empty else 0


def gh_upload(repo: str, release: str, sleep: Callable[[float], None] = time.sleep):
    """Upload one file to a release with the gh CLI; its output never reaches the log."""

    def upload(path: Path) -> None:
        command = ["gh", "release", "upload", release, str(path), "-R", repo, "--clobber"]
        for attempt in (1, 2, 3):
            if subprocess.run(command, capture_output=True).returncode == 0:
                return
            if attempt < 3:
                sleep(20 * attempt)
        raise RuntimeError("upload failed three times")

    return upload


def main(argv: list[str] | None = None) -> int:
    import argparse
    import os

    from trading_os.logsafe import run_guarded

    parser = argparse.ArgumentParser(description="News headlines for all US stocks (Alpaca)")
    parser.add_argument("mode", choices=["check", "count", "fetch"])
    parser.add_argument("--first", default=FIRST_MONTH, help="first month, YYYY-MM")
    parser.add_argument("--last", default="", help="last month, YYYY-MM (empty: up to yesterday)")
    parser.add_argument("--existing", type=Path, help="fetch: file names already in the release")
    parser.add_argument("--repo", help="fetch: the private data repo, OWNER/NAME")
    parser.add_argument("--release", default="headlines")
    parser.add_argument("--out", type=Path, default=Path("out"))
    parser.add_argument("--minutes", type=float, default=300, help="start no month after this")
    args = parser.parse_args(argv)
    if args.mode == "fetch" and not (args.existing and args.repo):
        parser.error("fetch needs --existing and --repo")

    def run() -> int:
        key = os.environ.get("ALPACA_API_KEY_ID", "")
        secret = os.environ.get("ALPACA_API_SECRET_KEY", "")
        if not key or not secret:
            status("Headlines: ALPACA_API_KEY_ID / ALPACA_API_SECRET_KEY not set")
            return 1
        client = AlpacaClient(key, secret, PER_MINUTE)
        until = yesterday(dt.datetime.now(dt.UTC))
        if args.mode == "check":
            found = {a["symbol"] for a in client.assets("active") if a.get("tradable")}
            symbols = sorted(s for s in found if s.isalpha())
            status(f"Headlines check: {len(symbols)} tickers")
            check(client, symbols)
            return 0
        if args.mode == "count":
            count(client, until)
            return 0
        done = set(args.existing.read_text(encoding="utf-8").split())
        wanted = months(args.first, args.last, until)
        todo = [m for m in wanted if m[0].endswith("_part.parquet") or m[0] not in done]
        status(f"Headlines: {len(wanted)} months asked for, {len(todo)} to fetch")
        return fetch(client, todo, args.out, gh_upload(args.repo, args.release), args.minutes)

    return run_guarded(run, None, "Headlines")


if __name__ == "__main__":
    raise SystemExit(main())
