"""The Chart's stock panel (Emil, 23 Dec 2026): what we already know about any stock, whether a scan
found it or not, and its last quarters. Facts, not advice: nothing here grades or picks a stock.

- `facts`: the last close's universe snapshot, plus days to cover from FINRA's newest file.
- `quarters`: EPS and sales as filed with SEC (`sec_bulk`), each against the same quarter a year
  earlier. Read from the release `sec-latest` when there is one, else the studies' `sec-10y`.
"""

from __future__ import annotations

import datetime as dt
import threading
import time
from pathlib import Path
from typing import Any

import pandas as pd

from trading_os import chart_view

# group -> rows of (label, column, kind). Kinds as in `screens.FIELDS`, plus "date".
GROUPS: list[tuple[str, list[tuple[str, str, str]]]] = [
    ("Growth", [
        ("Sales, last quarter vs a year ago", "rev_growth_q", "pct"),
        ("EPS, last quarter vs a year ago", "eps_growth_q", "pct"),
        ("Sales, last 12 months", "revenue_ttm", "money"),
    ]),
    ("Earnings", [
        ("Next report", "earnings_date_next", "date"),
        ("Trading days until then", "earnings_in_sessions", "num"),
        ("Last report", "earnings_date_last", "date"),
    ]),
    ("Strength", [
        ("RS (1-99)", "rs_pct", "num"),
        ("1 month", "ret_22", "pct"),
        ("3 months", "ret_63", "pct"),
        ("6 months", "ret_126", "pct"),
        ("From the 52-week high", "pct_from_52w_high", "pct"),
        ("Industry", "industry", "text"),
        ("Industry rank", "industry_rank", "rank"),
    ]),
    ("Trading", [
        ("Average daily range (ADR)", "adr20_pct", "share"),
        ("Relative volume", "rvol50", "num"),
        ("Average $ volume a day", "avg_dollar_volume_20d", "money"),
    ]),
    ("Size and owners", [
        ("Market cap", "market_cap", "money"),
        ("Float, shares", "float_shares", "num"),
        ("Days to cover (shorts)", "dtc", "num"),
        ("Funds holding it", "fund_holders", "num"),
        ("Held by funds", "fund_own", "share"),
    ]),
]  # fmt: skip
SEC_RELEASES = ("sec-latest", "sec-10y")
SEC_TTL_S = 6 * 3600
QUARTERS = 8

_sec: dict[str, tuple[float, tuple[pd.DataFrame, pd.DataFrame]]] = {}
_lock = threading.Lock()


def _known(v: Any) -> bool:
    return v is not None and not pd.isna(v) and v != ""


def _day(v: Any) -> str | None:
    return pd.Timestamp(v).strftime("%Y-%m-%d") if _known(v) else None


def days_to_cover(data_dir: Path, ticker: str) -> tuple[float | None, str | None]:
    """FINRA's newest saved days to cover for one stock, and its settlement date."""
    files = sorted((Path(data_dir) / "data" / "short_interest").glob("20*.parquet"))
    if not files:
        return None, None
    table = pd.read_parquet(files[-1])
    mine = table[table["ticker"] == ticker]
    if not len(mine) or not _known(mine["dtc"].iloc[0]):
        return None, None
    return float(mine["dtc"].iloc[0]), _day(mine["si_date"].iloc[0])


def facts(data_dir: Path, universe: pd.DataFrame, ticker: str) -> dict:
    """The stock's facts in groups; a value we don't have is None. `known` is False when the stock
    is not in the snapshot (too small, a fund, or a new ticker)."""
    mine = universe[universe["ticker"] == ticker]
    row = mine.iloc[0].to_dict() if len(mine) else {}
    row["dtc"], dtc_date = days_to_cover(data_dir, ticker)
    if _known(row.get("fund_own")):
        row["fund_own"] = float(row["fund_own"]) * 100
    groups = []
    for title, rows in GROUPS:
        out = []
        for label, column, kind in rows:
            v, note = row.get(column), None
            if not _known(v):
                value: Any = None
            elif kind == "date":
                value = _day(v)
            elif kind == "text":
                value = str(v)
            else:
                value = float(v)
            if value is not None and kind == "rank" and _known(row.get("industry_of")):
                note = f"of {int(row['industry_of'])}"
            elif value is not None and column == "dtc":
                note = dtc_date
            elif value is not None and column == "fund_own":
                note = _day(row.get("fund_period"))
            out.append({"label": label, "value": value, "kind": kind, "note": note})
        groups.append({"title": title, "rows": out})
    session = _day(row.get("session_date"))
    return {"ticker": ticker, "known": bool(len(mine)), "session": session, "groups": groups}


def _tables(data_dir: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(quarters, ticker -> CIK) from the freshest SEC release, kept in memory for some hours."""
    key = str(data_dir)
    with _lock:
        kept = _sec.get(key)
        if kept and time.monotonic() - kept[0] < SEC_TTL_S:
            return kept[1]
        tables = (pd.DataFrame(), pd.DataFrame())
        for tag in SEC_RELEASES:
            paths = [
                chart_view.release(data_dir, tag, name) / name
                for name in ("quarterly.parquet", "ticker_cik.parquet")
            ]
            if all(p.exists() for p in paths):
                columns = ["cik", "fiscal_year", "fiscal_quarter", "period_end", "filed",
                           "eps", "eps_prior", "revenue", "revenue_prior"]  # fmt: skip
                tables = (pd.read_parquet(paths[0], columns=columns), pd.read_parquet(paths[1]))
                _sec[key] = (time.monotonic(), tables)
                break
        return tables


def growth(now: Any, before: Any) -> float | None:
    """Change in % against a year earlier; None when the year-earlier figure was zero or a loss
    (a percentage would mislead)."""
    if not _known(now) or not _known(before) or float(before) <= 0:
        return None
    return round((float(now) / float(before) - 1) * 100, 1)


def quarters(data_dir: Path, ticker: str, n: int = QUARTERS) -> dict:
    """The last `n` quarters, newest first, and the day of the newest filing in the table."""
    table, ciks = _tables(data_dir)
    empty = {"ticker": ticker, "rows": [], "filed_to": None}
    if table.empty:
        return empty
    filed_to = _day(pd.to_datetime(table["filed"]).max())
    names = ciks[(ciks["ticker"] == ticker) & ciks["cik"].notna()]
    today = dt.date.today()
    ends = pd.to_datetime(names["valid_to"])
    names = names[ends.isna() | (ends >= pd.Timestamp(today) - pd.Timedelta(days=90))]
    if names.empty:
        return empty | {"filed_to": filed_to}
    starts = pd.to_datetime(names["valid_from"])
    cik = int(names.assign(start=starts).sort_values("start", na_position="first")["cik"].iloc[-1])
    mine = table[table["cik"] == cik].sort_values("period_end").tail(n)

    def number(v: Any) -> float | None:
        return float(v) if _known(v) else None

    rows = [
        {
            "quarter": f"Q{int(r['fiscal_quarter'])} {int(r['fiscal_year'])}",
            "period_end": _day(r["period_end"]),
            "eps": number(r["eps"]),
            "eps_growth": growth(r["eps"], r["eps_prior"]),
            "sales": number(r["revenue"]),
            "sales_growth": growth(r["revenue"], r["revenue_prior"]),
        }
        for r in mine.to_dict("records")
    ]
    return {"ticker": ticker, "rows": rows[::-1], "filed_to": filed_to}
