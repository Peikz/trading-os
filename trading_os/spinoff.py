"""Spin-off forward log, a log-only forward test (H5, Emil, 1 Dec 2026). Not traded, never
pushed, graded C: the live scan only saves its hits and the plan, so a record builds up.

The rule uses only data known at the close of the signal day D:

- SpinCo list: companies (filer CIK) with a Form 10-12B / 10-12B/A on EDGAR in the last
  `form10_lookback_days` calendar days; a 10-12G / 10-12G/A only when the filing text speaks of
  a spin-off or a distribution of shares by a parent. SIC 6770 (blank check) and fund SICs
  are left out. The list is cached under `data/spinoff/` and refreshed at most once a day.
- Ticker: the CIK's `tickers` in the SEC submissions JSON. First regular session = the first
  daily bar on or after the latest Form 10 filing date.
- D = session number `signal_session` (the first session is 1). On D's close: raw close at
  least `price_min`, 20-day average dollar volume at least `avg_dollar_volume_20d_min`, an
  ordinary stock ticker. A hit is logged only then.

Plan (stored, never placed): buy D's close; two tracked exits at the close of session D + 126
and D + 252, no stop. `walk` plays both holds out on daily bars net of the grading study's
costs and reports the return and the excess over SPY across the same window.

EDGAR access goes through `sec_bulk.BulkClient` (the SEC_USER_AGENT secret, at most
`requests_per_second` requests a second); without a contact the list is not refreshed and the
cached one is used.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from trading_os import audit, clock, grading_analysis, history
from trading_os import history_metrics as hm
from trading_os.enrich import todays_bars
from trading_os.logsafe import status

SPY = "SPY"
COLUMNS = ["sp_cik", "sp_form10_date", "sp_first_session", "sp_dollar_volume_20d", "sp_spy_close"]
HIT_COLUMNS = ["session_date", "ticker", "strategy", *COLUMNS]
PLAN_COLUMNS = ("status", "exit", "pnl_pct", "cost_pct", "net_pct", "spy_pct", "excess_pct")
BLANK_CHECK_SIC = 6770
FUND_SICS = frozenset({6221, 6722, 6726})
FORMS_B = ("10-12B", "10-12B/A")
FORMS_G = ("10-12G", "10-12G/A")
INDEX_URL = "https://www.sec.gov/Archives/edgar/full-index/{year}/QTR{quarter}/form.idx"
ARCHIVE_URL = "https://www.sec.gov/Archives/{name}"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
CACHE_FILE = Path("data") / "spinoff" / "spincos.json"
SPIN_TEXT = re.compile(
    r"spin-?off|distribution\s+of\s+(?:all\s+|substantially\s+all\s+)?(?:of\s+)?[^.]{0,120}"
    r"shares[^.]{0,160}\bparent\b",
    re.IGNORECASE,
)
TEXT_LIMIT = 600_000  # characters of a filing read for the spin-off wording
INDEX_LINE = re.compile(
    r"^(?P<form>\S+)\s+(?P<name>.+?)\s+(?P<cik>\d{3,10})\s+(?P<date>\d{4}-\d{2}-\d{2})\s+"
    r"(?P<file>edgar/\S+)\s*$"
)
SPIN_SESSIONS = (
    70  # live look-back: signal session + the sessions that prove "first" (no earlier bar)
)


# --------------------------------------------------------------------------- the SpinCo list


def parse_form_index(text: str) -> list[dict[str, Any]]:
    """Form 10 rows of one EDGAR `form.idx` (quarterly form index): form, name, cik, date, file."""
    rows = []
    for line in text.splitlines():
        m = INDEX_LINE.match(line.strip())
        if m and m["form"] in FORMS_B + FORMS_G:
            rows.append(
                {
                    "form": m["form"],
                    "name": m["name"].strip(),
                    "cik": int(m["cik"]),
                    "date": m["date"],
                    "file": m["file"],
                }
            )
    return rows


def _quarters(since: dt.date, until: dt.date) -> list[tuple[int, int]]:
    out, year, q = [], since.year, (since.month - 1) // 3 + 1
    while (year, q) <= (until.year, (until.month - 1) // 3 + 1):
        out.append((year, q))
        year, q = (year + 1, 1) if q == 4 else (year, q + 1)
    return out


def has_spin_text(text: str) -> bool:
    """A 10-12G counts only when its text speaks of a spin-off or of a parent's distribution."""
    return bool(SPIN_TEXT.search(text[:TEXT_LIMIT]))


def _load_cache(data_dir: Path) -> dict[str, Any]:
    path = Path(data_dir) / CACHE_FILE
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_cache(data_dir: Path, cache: dict[str, Any]) -> None:
    path = Path(data_dir) / CACHE_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cache, indent=1, sort_keys=True), encoding="utf-8")


def build_list(client, conf: Mapping[str, Any], today: dt.date, cache: dict[str, Any]) -> dict:
    """The cache dict refreshed from EDGAR through `client` (`text(url)` / `json(url)`).

    `cache["filings"]` holds each Form 10 filing's decision (10-12G text checked once),
    `cache["companies"]` each CIK's SIC and tickers; a CIK without a ticker is looked up again."""
    since = today - dt.timedelta(days=int(conf["form10_lookback_days"]))
    filings: dict[str, dict] = dict(cache.get("filings", {}))
    for year, quarter in _quarters(since, today):
        body = client.text(INDEX_URL.format(year=year, quarter=quarter))
        for row in parse_form_index(body or ""):
            if dt.date.fromisoformat(row["date"]) < since:
                continue
            key = row["file"]
            if key not in filings:
                keep = row["form"] in FORMS_B
                if not keep:
                    keep = has_spin_text(client.text(ARCHIVE_URL.format(name=row["file"])) or "")
                filings[key] = {"cik": row["cik"], "date": row["date"], "keep": keep}
    filings = {k: v for k, v in filings.items() if dt.date.fromisoformat(v["date"]) >= since}
    companies: dict[str, dict] = dict(cache.get("companies", {}))
    for cik in sorted({v["cik"] for v in filings.values() if v["keep"]}):
        known = companies.get(str(cik))
        if known and known.get("tickers"):
            continue
        body = client.json(SUBMISSIONS_URL.format(cik=cik)) or {}
        sic = str(body.get("sic") or "").strip()
        companies[str(cik)] = {
            "sic": int(sic) if sic.isdigit() else None,
            "tickers": [str(t).upper() for t in body.get("tickers") or []],
        }
    return {"fetched_on": today.isoformat(), "filings": filings, "companies": companies}


def spincos_from(cache: Mapping[str, Any]) -> pd.DataFrame:
    """ticker, cik, form10_date (the latest Form 10 filing of the CIK) from a cache dict."""
    latest: dict[int, str] = {}
    for filing in cache.get("filings", {}).values():
        if filing["keep"]:
            latest[filing["cik"]] = max(filing["date"], latest.get(filing["cik"], ""))
    rows = []
    for cik, date in latest.items():
        info = cache.get("companies", {}).get(str(cik)) or {}
        if info.get("sic") in (BLANK_CHECK_SIC, *FUND_SICS) or not info.get("tickers"):
            continue
        rows.append({"ticker": info["tickers"][0], "cik": cik, "form10_date": date})
    return pd.DataFrame(rows, columns=["ticker", "cik", "form10_date"])


def load_spincos(
    data_dir: Path, today: dt.date, conf: Mapping[str, Any], client=None
) -> pd.DataFrame:
    """The SpinCo list, refreshed from EDGAR at most once a day; the cached one when the
    refresh is not possible (no contact in SEC_USER_AGENT, EDGAR down)."""
    cache = _load_cache(data_dir)
    if cache.get("fetched_on") != today.isoformat():
        try:
            if client is None:
                from trading_os.sec_bulk import BulkClient

                agent = os.environ.get("SEC_USER_AGENT", "")
                client = BulkClient(agent, float(conf["requests_per_second"]))
            cache = build_list(client, conf, today, cache)
            _save_cache(data_dir, cache)
        except Exception as exc:  # noqa: BLE001 - the cached list still serves
            status(f"Spin-off: list refresh FAILED ({type(exc).__name__}), cached list used")
    return spincos_from(cache)


# --------------------------------------------------------------------------- the rule


def find(
    g: Mapping[str, np.ndarray],
    tickers: pd.Index,
    sessions: list[dt.date],
    conf: Mapping[str, Any],
    spincos: pd.DataFrame,
) -> pd.DataFrame:
    """Every signal day in the grids (sessions x tickers), one row per SpinCo ticker.

    A row uses only bars up to its own session, so a session's hit never changes when later
    bars arrive. The first session is the first bar on or after the Form 10 date; a first bar
    on the grid's first row is skipped when the filing is older than the grid (the real first
    session may be before it)."""
    c, v = g["close"], g["volume"]
    with np.errstate(divide="ignore", invalid="ignore"):
        dvol = hm.rolling_mean(c * v, hm.AVG_DAYS)
    col = {t: j for j, t in enumerate(tickers)}
    spy = c[:, col[SPY]] if SPY in col else None
    n = int(conf["signal_session"])
    rows = []
    for rec in spincos.itertuples():
        j = col.get(rec.ticker)
        if j is None or not audit.ordinary_ticker(rec.ticker):
            continue
        filed = dt.date.fromisoformat(str(rec.form10_date))
        valid = [i for i, s in enumerate(sessions) if s >= filed and not np.isnan(c[i, j])]
        if not valid:
            continue
        first = valid[0]
        if first == 0 and filed < sessions[0]:
            continue  # the grid starts after the filing: the real first session is unknown
        d = first + n - 1
        if d >= len(sessions) or np.isnan(c[d, j]):
            continue
        if not (c[d, j] >= conf["price_min"] and dvol[d, j] >= conf["avg_dollar_volume_20d_min"]):
            continue
        rows.append(
            {
                "session_date": sessions[d],
                "ticker": rec.ticker,
                "strategy": "spinoff",
                "sp_cik": str(rec.cik),
                "sp_form10_date": filed.isoformat(),
                "sp_first_session": sessions[first].isoformat(),
                "sp_dollar_volume_20d": float(dvol[d, j]),
                "sp_spy_close": float(spy[d]) if spy is not None else np.nan,
            }
        )
    return pd.DataFrame(rows, columns=HIT_COLUMNS)


def attach(df: pd.DataFrame, data_dir: Path, cfg, session: dt.date, spincos=None) -> pd.DataFrame:
    """`df` plus `spinoff` (bool) and the plan's fields, for today's close."""
    conf = cfg.scans["spinoff"]
    out = df.assign(spinoff=False, **dict.fromkeys(COLUMNS, np.nan))
    for column in COLUMNS:
        out[column] = out[column].astype(object)
    if spincos is None:
        spincos = load_spincos(data_dir, session, conf.params)
    names = set(spincos["ticker"]) if len(spincos) else set()
    near = df[df["ticker"].astype(str).isin(names | {SPY})] if "ticker" in df else df.iloc[0:0]
    if not names or near.empty:
        return out
    sessions = clock.sessions_back(cfg.schedule, session, SPIN_SESSIONS)
    past = history.load_bars(data_dir, sessions[:-1])
    past = past[past["ticker"].astype(str).isin(names | {SPY})]
    bars = pd.concat([past, todays_bars(near, session)], ignore_index=True)
    bars["ticker"] = bars["ticker"].astype(str)
    g, tickers = hm.grids(bars, sessions)
    found = find(g, tickers, sessions, conf.params, spincos)
    found = found[found["session_date"] == session].drop_duplicates("ticker")
    if found.empty:
        return out
    levels = found.set_index("ticker")[COLUMNS]
    key = out["ticker"].astype(str)
    out["spinoff"] = key.isin(levels.index)
    for column in COLUMNS:
        out[column] = key.map(levels[column])
    return out


def walk(
    c: np.ndarray,
    v: np.ndarray,
    t: int,
    spy: np.ndarray | None,
    conf: Mapping[str, Any],
    costs: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Both holds played out on one ticker's closes for the signal day at row `t`.

    Entry at row t's close, exits at the close of rows t + `hold_1` and t + `hold_2`, no stop.
    A hold is "open" until its exit bar exists (and is not NaN). Net = gross minus the study's
    costs: commission both ways and slippage each way (fills at the close, no open multiple).
    SPY is the same window's price change, gross; excess = net minus SPY."""
    costs = {**grading_analysis.COSTS, **(costs or {})}
    out: dict[str, Any] = {}
    n, entry = len(c), float(c[t])
    window = slice(max(0, t - hm.AVG_DAYS + 1), t + 1)
    dvol = float(np.nanmean(c[window] * v[window]))
    slip = float(grading_analysis.slippage_pct(np.array([dvol]), np.array([entry]), costs)[0])
    cost = 2 * costs["commission_pct"] + 2 * slip
    for hold in (int(conf["hold_1"]), int(conf["hold_2"])):
        end, key = t + hold, f"spin_exit_{hold}"
        if end >= n or np.isnan(c[end]):
            out.update({f"{key}_{k}": ("open" if k == "status" else np.nan) for k in PLAN_COLUMNS})
            continue
        gross = (float(c[end]) / entry - 1) * 100
        bench = np.nan
        if spy is not None and not (np.isnan(spy[t]) or np.isnan(spy[end])) and spy[t] > 0:
            bench = (float(spy[end]) / float(spy[t]) - 1) * 100
        out |= {
            f"{key}_status": "closed",
            f"{key}_exit": float(c[end]),
            f"{key}_pnl_pct": gross,
            f"{key}_cost_pct": cost,
            f"{key}_net_pct": gross - cost,
            f"{key}_spy_pct": bench,
            f"{key}_excess_pct": gross - cost - bench,
        }
    return out


def plan_summary(table: pd.DataFrame) -> dict[str, Any]:
    """Per hold: how many plans are closed, the mean net return and the mean excess over SPY."""
    out: dict[str, Any] = {"signals": len(table)}
    for hold in (126, 252):
        status_col = table.get(f"spin_exit_{hold}_status", pd.Series("", index=table.index))
        closed = table[status_col == "closed"]
        out[f"closed_{hold}"] = len(closed)
        if len(closed):
            out[f"mean_net_{hold}"] = float(closed[f"spin_exit_{hold}_net_pct"].mean())
            out[f"mean_excess_{hold}"] = float(closed[f"spin_exit_{hold}_excess_pct"].mean())
    return out
