"""The Chart's group view (Emil, 27 Dec 2026): how a stock stands in its industry, and the
industry as a line under the chart, to see whether the whole group moves or only this stock.
Facts, not advice: nothing here grades, filters or picks a stock.

- `table`: the industry's stocks by RS from the last close's snapshot, the stock's place among
  them, and the median moves of the industry and the sector.
- `line`: the average of the industry's biggest other stocks, 100 on the first day. Today's
  members, so further back it leaves out the ones that were delisted since.
"""

from __future__ import annotations

import contextlib
import threading
from pathlib import Path

import pandas as pd

from trading_os import board_data, remote_data
from trading_os.bars_pack import shard_of

SHOWN = 15  # stocks in the table; the stock itself is always there
BIGGEST = 30  # stocks behind the line
FEWEST = 3  # fewer others than this is no group
BARS = "bars_2y_*.parquet"
LETTER = len("bars_2y_2026-12-24")  # after it: _A.parquet

PRICES = ["open", "high", "low", "close"]
KEEP = 20

_lines: dict[tuple, pd.DataFrame] = {}
_fetching: set[str] = set()
_lock = threading.Lock()


class Waiting(Exception):
    """The group's bars are on their way."""


def _num(v) -> float | None:
    return None if v is None or pd.isna(v) else float(v)


def _row(universe: pd.DataFrame, ticker: str) -> dict | None:
    mine = universe[universe["ticker"] == ticker]
    return mine.iloc[0].to_dict() if len(mine) else None


def _named(row: dict | None, column: str) -> str | None:
    value = (row or {}).get(column)
    return value if isinstance(value, str) and value.strip() else None


def _medians(stocks: pd.DataFrame) -> dict:
    out: dict = {"stocks": int(len(stocks))}
    for column in ("chg_pct", "ret_22", "ret_63"):
        out[column] = _num(stocks[column].median()) if column in stocks else None
    return out


def table(universe: pd.DataFrame, ticker: str) -> dict:
    """The stock's industry: its rank, its medians next to the sector's, and its stocks, the
    strongest (RS) first. `place` is the stock's own among those with an RS."""
    row = _row(universe, ticker)
    industry, sector = _named(row, "industry"), _named(row, "sector")
    out: dict = {"ticker": ticker, "industry": industry, "sector": sector, "session": None,
                 "rank": None, "rank_of": None, "place": None, "place_of": None,
                 "industry_moves": None, "sector_moves": None, "rows": []}  # fmt: skip
    if row is None or industry is None:
        return out
    session = pd.to_datetime(row.get("session_date"))
    out["session"] = f"{session:%Y-%m-%d}" if pd.notna(session) else None
    out["rank"], out["rank_of"] = _num(row.get("industry_rank")), _num(row.get("industry_of"))
    stocks = universe[universe["industry"] == industry]
    out["industry_moves"] = _medians(stocks)
    if sector:
        out["sector_moves"] = _medians(universe[universe["sector"] == sector])
    if "rs_pct" not in stocks:
        return out
    ranked = stocks[stocks["rs_pct"].notna()].sort_values(
        ["rs_pct", "ticker"], ascending=[False, True]
    )
    ranked = ranked.assign(place=range(1, len(ranked) + 1))
    mine = ranked[ranked["ticker"] == ticker]
    if len(mine):
        out["place"], out["place_of"] = int(mine["place"].iloc[0]), int(len(ranked))
    top = ranked.head(SHOWN)
    if len(mine) and ticker not in set(top["ticker"]):
        top = pd.concat([top, mine])
    out["rows"] = [
        {
            "ticker": r["ticker"],
            "place": int(r["place"]),
            **{k: _num(r.get(k)) for k in ("rs_pct", "chg_pct", "ret_22", "ret_63")},
        }
        for r in top.to_dict("records")
    ]
    return out


def others(universe: pd.DataFrame, ticker: str) -> tuple[str | None, list[str]]:
    """The group's name and its biggest other stocks: the industry, or the sector when the
    industry has too few."""
    row = _row(universe, ticker)
    for column in ("industry", "sector"):
        name = _named(row, column)
        if name is None:
            continue
        rest = universe[(universe[column] == name) & (universe["ticker"] != ticker)]
        if len(rest) >= FEWEST:
            return name, rest.nlargest(BIGGEST, "market_cap")["ticker"].tolist()
    return None, []


def average(closes: pd.DataFrame) -> pd.Series:
    """The average day of the stocks (a column each, oldest day first), run on from 100. A stock
    without a close on a day, or on the day before, isn't in that day's average."""
    moves = closes.astype(float).pct_change(fill_method=None)
    return 100 * (1 + moves.mean(axis=1).fillna(0)).cumprod()


def _shards(data_dir: Path, tickers: list[str]) -> list[Path]:
    """The bars files these stocks are in. All of them are 130 MB, new every morning: missing
    ones are fetched in the background, and `Waiting` says so."""
    folder = remote_data.CACHE / "bars-2y"
    ends = {f"_{shard_of(t)}.parquet" for t in tickers}
    repo, names = "", []
    with contextlib.suppress(Exception):  # offline: what the cache has
        repo = remote_data.repo_of(Path(data_dir))
        names = remote_data.names(repo, "bars-2y", BARS)
    if any(n[LETTER:] in ends and not (folder / n).exists() for n in names):
        _fetch_later(repo)
        raise Waiting
    newest = {path.name[LETTER:]: path for path in sorted(folder.glob(BARS))}
    return [p for end, p in newest.items() if end in ends]


def _fetch_later(repo: str) -> None:
    with _lock:
        if repo in _fetching:
            return
        _fetching.add(repo)

    def go() -> None:
        try:
            with contextlib.suppress(Exception):  # asked again at the next look
                remote_data.fetch(repo, "bars-2y", BARS)
        finally:
            with _lock:
                _fetching.discard(repo)

    threading.Thread(target=go, daemon=True).start()


def line(data_dir: Path, universe: pd.DataFrame, ticker: str) -> tuple[str | None, pd.DataFrame]:
    """The group's name and its average as daily bars (its close in all four prices,
    so that weeks and months are made like a stock's)."""
    name, tickers = others(universe, ticker)
    empty = pd.DataFrame(columns=["session_date", *PRICES, "volume"])
    if not tickers:
        return name, empty
    paths = _shards(data_dir, tickers)
    key = (tuple(tickers), tuple(paths))
    if key in _lines:
        return name, _lines[key]
    frames = []
    for path in paths:
        here = [t for t in tickers if path.name[LETTER:] == f"_{shard_of(t)}.parquet"]
        frames += [
            b[["session_date", "close"]].assign(ticker=t)
            for t, b in board_data.tickers_bars(path, here).items()
            if len(b)
        ]
    if len(frames) < FEWEST:
        return name, empty
    closes = pd.concat(frames).pivot(index="session_date", columns="ticker", values="close")
    index = average(closes.sort_index())
    out = pd.DataFrame({"session_date": index.index, "volume": 0.0})
    out[PRICES] = index.to_numpy()[:, None].repeat(len(PRICES), axis=1)
    with _lock:
        _lines[key] = out
        for old in list(_lines)[:-KEEP]:
            _lines.pop(old, None)
    return name, out
