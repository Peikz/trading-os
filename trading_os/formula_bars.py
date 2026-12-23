"""The bars a formula reads (Emil, 23 Dec 2026): two years of daily bars of every stock in the
Screener, as arrays, and a formula's newest value per stock.

The compact `bars-2y` files are refreshed in the morning, so the EOD snapshots saved since then
are added after them. Nothing after the Screener's own session is used.
"""

from __future__ import annotations

import contextlib
import datetime as dt
from collections.abc import Iterable, Mapping
from pathlib import Path

import numpy as np
import pandas as pd

from trading_os import formulas

PRICES = ["open", "high", "low", "close"]
COLUMNS = ["ticker", "session_date", *PRICES, "volume"]
SPLIT_GAP = 0.2  # prior close this far off the file's last close: the stock split that day
CHUNK = 400  # stocks worked out at a time, so a long formula stays small in memory


def files(data_dir: Path) -> list[Path]:
    """The newest bars file of every first letter, downloaded when missing (about 130 MB a day)."""
    from trading_os import remote_data
    from trading_os.bars_pack import PREFIX

    with contextlib.suppress(Exception):  # offline or gh missing: use what the cache has
        remote_data.fetch(remote_data.repo_of(Path(data_dir)), "bars-2y", f"{PREFIX}*.parquet")
    newest: dict[str, Path] = {}
    for path in sorted((remote_data.CACHE / "bars-2y").glob(f"{PREFIX}*.parquet")):
        newest[path.stem.rsplit("_", 1)[1]] = path  # sorted by date: the last one wins
    return list(newest.values())


def read(paths: Iterable[Path], tickers: Iterable[str]) -> pd.DataFrame:
    """The bars of `tickers` from the compact files."""
    import pyarrow.dataset as ds

    paths = [str(p) for p in paths]
    if not paths:
        return pd.DataFrame(columns=COLUMNS)
    wanted = ds.field("ticker").isin(list(tickers))
    out = ds.dataset(paths, format="parquet").to_table(columns=COLUMNS, filter=wanted).to_pandas()
    out["session_date"] = pd.to_datetime(out["session_date"])
    return out


def add_snapshots(
    bars: pd.DataFrame, snapshots: Mapping[dt.date, pd.DataFrame], upto: dt.date
) -> pd.DataFrame:
    """`bars` up to `upto`, plus each newer EOD snapshot as one more bar per stock. When a
    snapshot's prior close is far off the stock's last close, the stock split: its older bars are
    rescaled to the new share count first."""
    bars = bars[bars["session_date"] <= pd.Timestamp(upto)]
    newest = bars["session_date"].max() if len(bars) else pd.Timestamp.min
    for day in sorted(snapshots):
        snap, when = snapshots[day], pd.Timestamp(day)
        if not newest < when <= pd.Timestamp(upto) or not set(COLUMNS[2:]) <= set(snap.columns):
            continue
        snap = snap.drop_duplicates("ticker")
        if "prev_close" in snap and len(bars):
            before = bars[bars["session_date"] == newest].set_index("ticker")["close"]
            ratio = snap.set_index("ticker")["prev_close"] / before
            split = ratio[(ratio > 0) & np.isfinite(ratio) & ((ratio - 1).abs() > SPLIT_GAP)]
            if len(split):
                bars = bars.copy()
                factor = bars["ticker"].map(split).fillna(1.0).astype(float)
                for column in PRICES:
                    bars[column] = bars[column].astype(float) * factor
                bars["volume"] = bars["volume"].astype(float) / factor
        new = snap[["ticker", *COLUMNS[2:]]].assign(session_date=when)
        new = new[new["close"].notna()]
        bars = pd.concat([bars, new[COLUMNS]], ignore_index=True) if len(bars) else new[COLUMNS]
        newest = when
    return bars


def panel(bars: pd.DataFrame) -> formulas.Panel:
    """Long bars as arrays, each stock's newest bar in the last row. A stock without a bar on the
    newest session (halted, delisted) is left out: its "today" would be another day."""
    bars = bars.drop_duplicates(["ticker", "session_date"], keep="first")
    bars = bars.sort_values(["ticker", "session_date"])
    codes, names = pd.factorize(bars["ticker"])
    if not len(names):
        return formulas.Panel([], {k: np.empty((0, 0)) for k in formulas.FIELDS.values()})
    counts = np.bincount(codes)
    ends = np.cumsum(counts)
    row = counts.max() - (ends[codes] - np.arange(len(codes)))
    current = (bars["session_date"].to_numpy()[ends - 1]) == bars["session_date"].max()
    data = {}
    for k in formulas.FIELDS.values():
        values = np.full((counts.max(), len(names)), np.nan)
        values[row, codes] = bars[k].to_numpy(dtype=float)
        data[k] = values[:, current]
    return formulas.Panel([str(t) for t in names[current]], data)


def newest(node: formulas.Node, p: formulas.Panel) -> pd.Series:
    """The formula's value at the newest bar, by ticker (NaN = not enough history)."""
    parts = []
    for k in range(0, len(p.tickers), CHUNK):
        some = formulas.Panel(
            p.tickers[k : k + CHUNK], {f: v[:, k : k + CHUNK] for f, v in p.data.items()}
        )
        parts.append(np.array(formulas.evaluate(node, some)[-1]))
    values = np.concatenate(parts) if parts else np.empty(0)
    return pd.Series(values, index=p.tickers, dtype=float)


def on_chart(node: formulas.Node, bars: pd.DataFrame) -> np.ndarray:
    """The formula's value on every bar of one stock, in the bars' own order."""
    data = {k: bars[k].to_numpy(dtype=float)[:, None] for k in formulas.FIELDS.values()}
    return np.array(formulas.evaluate(node, formulas.Panel(["x"], data))[:, 0])
