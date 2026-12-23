"""Daily bars for the delisted stocks that are missing in the "bars-alpaca" release.

The yearly history asks Alpaca for `stock_symbols`: names whose exchange is OTC or empty are left
out. Alpaca seems to give a stock that exchange once it is delisted, so most delisted stocks fell
out. `count` tests that with counts only; `fetch` gets the missing names into a new release and
never touches the old files.

Which company a ticker means: Massive's list names the last company that held a delisted ticker
and the day it was delisted. Bars are asked for with Alpaca's `asof` on the last weekday before
that day, so Alpaca follows that company and not a later holder. Every bar from the delisting day
on is cut. A name goes to `unclear.parquet`, never into the year files, when the answer is in doubt
(see `REASONS`). Names we already hold under a newer ticker are left out.

This repo is public: counts only in the log, never a ticker or a price.
"""

from __future__ import annotations

import datetime as dt
import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from trading_os.alpaca import (
    BAR_KEY,
    RAW_COLUMNS,
    SYMBOL_SHAPE,
    YEAR_BATCH,
    AlpacaClient,
    raw_table,
)
from trading_os.logsafe import status

TYPES = ("CS", "ADRC")  # common stock and ADRs, as in the studies
FIRST_DAY = dt.date(2015, 1, 1)
# Data checks, not trading rules.
NEAR_DAYS = 45  # bars must reach this close to the delisting day (a halt can last weeks)
HOLE_DAYS = 60  # no bar for longer than this: what came before may be another company
JUMP = 10.0  # adjusted close moving more than this many times in a session: a data fault
SAME, SOME = 0.5, 0.02  # share of days equal to another series: the same company / in doubt
MIN_SAME = 3  # fewer equal days than this are chance (thin names print the same close and volume)
MIN_VOLUME = 100  # smaller days are too alike to compare
MIN_COMPARE = 5  # fewer comparable days than this: cannot tell whether we already hold it
CONTROLS, CONTROL_MIN = 100, 0.9  # known names fetched first; this share must come out equal
LIST_STALE_DAYS = 45  # a name without a date that still traded this near the list's date
PER_MINUTE = 180  # AlpacaClient's own pace
CHECK_PER_MINUTE = 100  # `check` may run beside the price alerts
KINDS = ["equal", "other_ticker", "volume_1pct", "volume", "price", "not_ours"]
BAR_COLUMNS = ["session_date", "ticker", "open", "high", "low", "close", "volume", "vwap", "trades"]
REASONS = {
    "no_bars": "Alpaca sent nothing",
    "ends_early": "the last bar is long before the delisting",
    "still_trading": "no delisting date and bars up to the list's date",
    "partly_held": "some of its days are in our files or in another new name",
    "ticker_taken": "our files hold other bars under this ticker on the same days",
    "too_short": "too few days with volume to compare with our files",
    "no_adjusted": "adjusted bars do not cover the raw days",
    "jump": "a price jump no split explains",
}


# --------------------------------------------------------------------------- names


def delisted_names(massive: pd.DataFrame) -> pd.DataFrame:
    """Massive's inactive common stocks and ADRs: ticker, cik, name, type, delisted (date or
    NaT). Its list holds one row a ticker, the last holder."""
    m = massive[~massive["active"].astype(bool) & massive["type"].isin(TYPES)]
    out = m[["ticker", "cik", "name", "type"]].copy()
    day = pd.to_datetime(m["delisted_utc"], errors="coerce", utc=True)
    out["delisted"] = day.dt.tz_localize(None).dt.normalize()
    if out["ticker"].duplicated().any():
        raise ValueError("a ticker appears twice in the delisted list")
    return out.sort_values("ticker").reset_index(drop=True)


def last_bar_before(bars_dir: Path, names: pd.DataFrame) -> pd.Series:
    """Per ticker the last session we hold before its delisting day (missing: none)."""
    day = names.set_index("ticker")["delisted"].dropna()
    parts = []
    for path in sorted(Path(bars_dir).glob("[0-9][0-9][0-9][0-9].parquet")):
        b = pd.read_parquet(path, columns=["ticker", "session_date"])
        b = b[b["ticker"].isin(day.index)]
        b = b.assign(session_date=pd.to_datetime(b["session_date"]))
        b = b[b["session_date"] < b["ticker"].map(day)]
        parts.append(b.groupby("ticker")["session_date"].max())
    if not parts:
        raise FileNotFoundError("no daily bar files")
    return pd.concat(parts).groupby(level=0).max()


def with_state(names: pd.DataFrame, last_held: pd.Series) -> pd.DataFrame:
    """Adds state: held, missing, no_date, too_old (before FIRST_DAY) or odd_shape (a ticker the
    history never asks for, such as one with a class letter Alpaca writes differently)."""
    out = names.copy()
    last = out["ticker"].map(last_held)
    held = last.notna() & ((out["delisted"] - last).dt.days <= NEAR_DAYS)
    odd = ~out["ticker"].str.match(SYMBOL_SHAPE)
    out["state"] = np.select(
        [out["delisted"] < pd.Timestamp(FIRST_DAY), held, odd, out["delisted"].isna()],
        ["too_old", "held", "odd_shape", "no_date"],
        "missing",
    )
    return out


def asof_day(delisted: pd.Timestamp) -> pd.Timestamp:
    """The last weekday before the delisting day: the ticker still named this company."""
    return pd.Timestamp(delisted) - pd.offsets.BDay(1)


# --------------------------------------------------------------------------- the count step


def exchange_counts(assets: list[dict]) -> Counter:
    return Counter(str(a.get("exchange") or "(empty)") for a in assets)


def count(client: AlpacaClient, massive: pd.DataFrame, bars_dir: Path) -> dict:
    """What Alpaca's inactive list holds per exchange value, and where Massive's delisted stocks
    are in it. If the exchange filter is the cause, the held names sit on real exchanges and the
    missing ones on OTC or (empty). Logs and returns counts."""
    inactive, active = client.assets("inactive"), client.assets("active")
    shaped = [a for a in inactive if SYMBOL_SHAPE.match(a.get("symbol") or "")]
    names = with_state(delisted_names(massive), last_bar_before(bars_dir, delisted_names(massive)))
    active_symbols = {a.get("symbol") for a in active}
    where: dict[str, set[str]] = {}
    for a in shaped:
        where.setdefault(a["symbol"], set()).add(str(a.get("exchange") or "(empty)"))

    def place(ticker: str) -> str:
        if ticker in where:
            return "+".join(sorted(where[ticker]))
        return "active list only" if ticker in active_symbols else "not on Alpaca's lists"

    names["place"] = names["ticker"].map(place)
    listed_now = set(massive.loc[massive["active"].astype(bool), "ticker"])
    known = set(massive["ticker"])
    untyped = massive[~massive["active"].astype(bool) & massive["type"].isna()]
    untyped_day = pd.to_datetime(untyped["delisted_utc"], errors="coerce", utc=True)
    result = {
        "inactive": len(inactive),
        "inactive_by_exchange": dict(exchange_counts(inactive).most_common()),
        "stock_shape_by_exchange": dict(exchange_counts(shaped).most_common()),
        "states": names["state"].value_counts().to_dict(),
        "place_by_state": {
            s: names.loc[names["state"] == s, "place"].value_counts().to_dict()
            for s in ("held", "missing", "no_date")
        },
        "by_year": {
            int(y): g["state"].value_counts().to_dict()
            for y, g in names[names["state"].isin(["held", "missing"])].groupby(
                names["delisted"].dt.year
            )
        },
        # an older company's ticker that another company holds today: Massive's list hides it
        "inactive_but_listed_today": len(set(where) & listed_now),
        "inactive_unknown_to_massive": len(set(where) - known),
        "untyped_since_first_day": int((untyped_day.dt.date >= FIRST_DAY).sum()),
        "requests": estimate_requests(names),
    }
    status(f"Delisted count: Alpaca inactive {len(inactive)}, active {len(active)}")
    for key in list(result)[1:]:
        status(f"Delisted count: {key}: {result[key]}")
    minutes = result["requests"] / PER_MINUTE
    status(f"Delisted count: fetch at least {minutes:.0f} minutes at {PER_MINUTE} requests/min")
    return result


def estimate_requests(names: pd.DataFrame) -> int:
    """Requests for raw and adjusted bars: one per delisting day, plus a page per 10,000 bars
    (an upper bound: every name counted as trading since Alpaca's first year, 2016)."""
    todo = names[names["state"] == "missing"]
    days = (todo["delisted"] - pd.Timestamp("2016-01-04")).dt.days.clip(lower=0)
    undated = int((names["state"] == "no_date").sum())
    bars = days.sum() * 252 / 365 + undated * 2500
    batches = todo.groupby("delisted").size().floordiv(YEAR_BATCH).add(1).sum()
    return int(2 * (batches + undated) + 2 * bars / 10_000 + CONTROLS)


# --------------------------------------------------------------------------- fetching


def fetch_bars(
    client: AlpacaClient,
    tickers: list[str],
    end: pd.Timestamp,
    adjustment: str,
    asof: str,
    sleep: Callable[[float], None] = time.sleep,
) -> pd.DataFrame:
    """Daily bars FIRST_DAY to `end` (left out), SIP only. The client waits on 429; a dropped
    connection or a server error is tried three times."""
    start = dt.datetime.combine(FIRST_DAY, dt.time(), dt.UTC)
    stop = pd.Timestamp(end).to_pydatetime().replace(tzinfo=dt.UTC)
    for attempt in (1, 2, 3):
        try:
            bars = client.bars(tickers, "1Day", start, stop, adjustment=adjustment, asof=asof)
            break
        except (requests.ConnectionError, requests.Timeout, requests.HTTPError) as exc:
            code = getattr(exc.response, "status_code", None)
            if attempt == 3 or (code is not None and code < 500):
                raise
            sleep(30)
    if client.feed != "sip":
        raise RuntimeError("SIP feed refused")  # IEX has a sliver of the volume
    if not bars["ticker"].isin(tickers).all():
        raise RuntimeError("bars under a ticker that was not asked for")
    day = bars["ts"].dt.tz_convert("America/New_York").dt.tz_localize(None).dt.normalize()
    bars = bars.assign(session_date=day)[BAR_COLUMNS]
    return bars[bars["session_date"] < pd.Timestamp(end)].drop_duplicates(BAR_KEY, keep="last")


def fetch_names(client: AlpacaClient, names: pd.DataFrame, adjustment: str) -> pd.DataFrame:
    """Bars for names with a delisting day, one request group per day (`asof` holds for the
    whole request)."""
    frames = []
    for delisted, group in names.groupby("delisted"):
        tickers = sorted(group["ticker"])
        asof = f"{asof_day(delisted):%Y-%m-%d}"
        for k in range(0, len(tickers), YEAR_BATCH):
            bars = fetch_bars(client, tickers[k : k + YEAR_BATCH], delisted, adjustment, asof)
            if len(bars):
                frames.append(bars)
    if not frames:
        return pd.DataFrame(columns=BAR_COLUMNS)
    return pd.concat(frames, ignore_index=True).sort_values(BAR_KEY).reset_index(drop=True)


def find_dates(client: AlpacaClient, names: pd.DataFrame, list_day: pd.Timestamp) -> pd.Series:
    """Delisting day for names Massive has no date for: the day after the last bar under that
    ticker up to the list's date (Massive says nobody holds the ticker, so the last bars are
    its last holder's). Names with bars up to near the list's date are left out."""
    found: dict[str, pd.Timestamp] = {}
    tickers = sorted(names["ticker"])
    for k in range(0, len(tickers), YEAR_BATCH):
        bars = fetch_bars(client, tickers[k : k + YEAR_BATCH], list_day, "raw", "-")
        found |= bars.groupby("ticker")["session_date"].max().to_dict()
    return pd.Series(found, dtype="datetime64[ns]") + pd.Timedelta(days=1)


def last_stretch(raw: pd.DataFrame) -> pd.DataFrame:
    """Only the bars after the last hole of more than HOLE_DAYS, per ticker."""
    raw = raw.sort_values(BAR_KEY)
    hole = raw.groupby("ticker")["session_date"].diff().dt.days > HOLE_DAYS
    part = hole.groupby(raw["ticker"]).cumsum()
    return raw[part == part.groupby(raw["ticker"]).transform("max")].reset_index(drop=True)


# --------------------------------------------------------------------------- do we hold it already?


def _prints(bars: pd.DataFrame, close: str, volume: str) -> pd.DataFrame:
    """A stock-day's fingerprint: date, real close and real volume (float32, as in the files)."""
    out = pd.DataFrame(
        {
            "ticker": bars["ticker"].astype(str),
            "session_date": pd.to_datetime(bars["session_date"]).astype("datetime64[ns]"),
            "c": bars[close].astype("float32"),
            "v": bars[volume].astype("float32"),
        }
    )
    return out[out["v"] >= MIN_VOLUME]


def compare_held(raw: pd.DataFrame, raw_dir: Path) -> pd.DataFrame:
    """Per new ticker: days (comparable days), same (days equal to one other series in the
    bars-alpaca-raw files, the best one) and taken (days our files hold different bars under the
    same ticker)."""
    new = _prints(raw, "close", "volume")
    pairs, taken = [], []
    for year, part in new.groupby(new["session_date"].dt.year):
        path = Path(raw_dir) / f"raw_{year}.parquet"
        if not path.exists():
            if year >= 2016:
                raise FileNotFoundError("a raw year file is missing")
            continue
        old = pd.read_parquet(path, columns=[*BAR_KEY, "raw_close", "raw_volume"])
        old = _prints(old, "raw_close", "raw_volume")
        hit = part.merge(old, on=["session_date", "c", "v"], suffixes=("", "_old"))
        pairs.append(hit.groupby(["ticker", "ticker_old"]).size())
        own = part.merge(old, on=["ticker", "session_date"], suffixes=("", "_old"))
        differs = (own["c"] != own["c_old"]) | (own["v"] != own["v_old"])
        taken.append(own[differs].groupby("ticker").size())
    out = pd.DataFrame({"days": new.groupby("ticker").size()})
    empty = pd.Series(dtype=int)
    same = pd.concat(pairs).groupby(level=[0, 1]).sum() if pairs else empty
    same = same[same >= MIN_SAME]
    out["same"] = same.groupby(level=0).max() if len(same) else 0
    out["taken"] = pd.concat(taken).groupby(level=0).sum() if taken else 0
    return out.fillna(0).astype(int)


def compare_new(raw: pd.DataFrame) -> pd.Series:
    """Share of a new name's days equal to a new name that ended later: a rename leaves the same
    company twice in Massive's delisted list, and the later ticker keeps it."""
    new = _prints(raw, "close", "volume")
    end = raw.groupby("ticker")["session_date"].max()
    pair = new.merge(new, on=["session_date", "c", "v"], suffixes=("", "_other"))
    pair = pair[pair["ticker"] != pair["ticker_other"]]
    mine, other = pair["ticker"].map(end), pair["ticker_other"].map(end)
    pair = pair[(other > mine) | ((other == mine) & (pair["ticker_other"] > pair["ticker"]))]
    size = pair.groupby(["ticker", "ticker_other"]).size()
    best = size[size >= MIN_SAME].groupby(level=0).max()
    days = new.groupby("ticker").size()
    return (best / days).reindex(days.index).fillna(0.0)


def control_share(client: AlpacaClient, held: pd.DataFrame, raw_dir: Path) -> tuple[int, float]:
    """Names we already hold, fetched the new way: how many were tried, and the share whose days
    and prices come out as in our files. Shows that `asof`, the cut and the comparison work."""
    step = max(1, len(held) // CONTROLS)
    sample = held.sort_values("ticker").iloc[::step].head(CONTROLS)
    if sample.empty:
        return 0, 0.0
    c = compare_held(last_stretch(fetch_names(client, sample, "raw")), raw_dir)
    good = (c["same"] >= 0.95 * c["days"]) & (c["days"] > 0)
    return len(sample), float(good.sum() / len(sample))


def day_kinds(raw: pd.DataFrame, files_dir: Path) -> pd.DataFrame:
    """Per ticker, its comparable days by what our files hold: equal; equal under another ticker;
    same close but the volume within 1 % or further off; another close; no bar at all."""
    new, parts = _prints(raw, "close", "volume"), []
    for year, part in new.groupby(new["session_date"].dt.year):
        paths = sorted(Path(files_dir).glob(f"raw*_{year}.parquet"))
        if not paths:
            continue  # before Alpaca's first year
        columns = [*BAR_KEY, "raw_close", "raw_volume"]
        old = pd.concat([pd.read_parquet(p, columns=columns) for p in paths], ignore_index=True)
        old = _prints(old, "raw_close", "raw_volume")
        anywhere = old[["session_date", "c", "v"]].drop_duplicates().assign(seen=True)
        part = part.merge(anywhere, on=["session_date", "c", "v"], how="left")
        own = old.drop_duplicates(BAR_KEY)
        part = part.merge(own, on=BAR_KEY, how="left", suffixes=("", "_own"))
        off = (part["v"] / part["v_own"] - 1).abs()
        same_close = part["c"] == part["c_own"]
        part["kind"] = np.select(
            [
                same_close & (off == 0),
                part["seen"].notna(),
                same_close & (off <= 0.01),
                same_close,
                part["c_own"].notna(),
            ],
            KINDS[:-1],
            KINDS[-1],
        )
        parts.append(part[["ticker", "kind"]])
    if not parts:
        return pd.DataFrame(columns=KINDS, dtype=int)
    days = pd.concat(parts, ignore_index=True)
    return pd.crosstab(days["ticker"], days["kind"]).reindex(columns=KINDS, fill_value=0)


def check(client: AlpacaClient, names: pd.DataFrame, files_dir: Path) -> dict[str, dict]:
    """Asks again for the names we hold and for those `fetch` left out as doubles, and logs why
    they differ from our files (`files_dir`: old and new raw files). Counts only, saves nothing."""
    groups = {
        "held": names[names["state"] == "held"],
        **{v: names[names["verdict"] == v] for v in ("already_held", "renamed_new")},
    }
    result = {}
    for label, group in groups.items():
        kinds = day_kinds(last_stretch(fetch_names(client, group, "raw")), files_dir)
        days = kinds.sum(axis=1)
        covered = (kinds["equal"] + kinds["other_ticker"]) / days
        odd = kinds[(kinds["equal"] < 0.95 * days) if label == "held" else (covered < 0.95)]
        result[label] = {
            "names": len(group),
            "without_bars": len(group) - len(kinds),
            "days": kinds.sum().to_dict(),
            "names_covered_95": int((covered >= 0.95).sum()),
            "names_that_differ": len(odd),
            "main_reason": odd.drop(columns="equal").idxmax(axis=1).value_counts().to_dict(),
        }
        status(f"Delisted check: {label}: {result[label]}")
    return result


# --------------------------------------------------------------------------- the fetch step


def judge(names: pd.DataFrame, raw: pd.DataFrame, raw_dir: Path) -> pd.Series:
    """ticker -> new, already_held, renamed_new or one of REASONS, from the raw bars alone."""
    verdict = pd.Series("no_bars", index=names["ticker"])
    if raw.empty:
        return verdict
    last = raw.groupby("ticker")["session_date"].max()
    day = names.set_index("ticker")["delisted"]
    verdict[last.index] = "new"
    late = (day.reindex(last.index) - last).dt.days > NEAR_DAYS
    held = compare_held(raw, raw_dir).reindex(last.index, fill_value=0)
    share = held["same"] / held["days"].clip(lower=1)
    twin = compare_new(raw).reindex(last.index, fill_value=0.0)
    # The first that fits stands.
    rules = [
        (share >= SAME, "already_held"),
        (twin >= SAME, "renamed_new"),
        (late, "ends_early"),
        (held["days"] < MIN_COMPARE, "too_short"),
        (held["taken"] > 0, "ticker_taken"),
        ((share > SOME) | (twin > SOME), "partly_held"),
    ]
    for hit, reason in reversed(rules):
        verdict[hit.index[hit]] = reason
    return verdict


def adjusted_faults(raw: pd.DataFrame, adjusted: pd.DataFrame) -> pd.Series:
    """ticker -> no_adjusted or jump, for names whose adjusted bars cannot be trusted."""
    both = raw[BAR_KEY].merge(adjusted[[*BAR_KEY, "close"]], on=BAR_KEY, how="left")
    both = both.sort_values(BAR_KEY)
    gone = both["close"].isna() | (both["close"] <= 0)
    ratio = both["close"] / both.groupby("ticker")["close"].shift(1)
    jump = (ratio > JUMP) | (ratio < 1 / JUMP)
    out = pd.Series("jump", index=both.loc[jump, "ticker"].unique(), dtype=object)
    for ticker in both.loc[gone, "ticker"].unique():
        out[ticker] = "no_adjusted"
    return out


def series_id(ticker: pd.Series, delisted: pd.Series) -> pd.Series:
    """TICKER@YYYY-MM-DD: a ticker alone can name two companies once these bars join the rest."""
    return ticker + "@" + pd.to_datetime(delisted).dt.strftime("%Y-%m-%d")


def _write(frame: pd.DataFrame, path: Path) -> None:
    from trading_os.store import PARQUET_OPTIONS

    if path.exists():
        raise FileExistsError("output file exists")  # never overwrite
    tmp = path.with_name(path.name + ".tmp")
    frame.to_parquet(tmp, **PARQUET_OPTIONS)
    tmp.replace(path)


def fetch(
    client: AlpacaClient, massive: pd.DataFrame, bars_dir: Path, raw_dir: Path, out_dir: Path
) -> dict[str, int]:
    """Writes into `out_dir`: delisted_YYYY.parquet (the bars-alpaca columns plus series_id),
    raw_delisted_YYYY.parquet (the bars-alpaca-raw columns plus series_id), names.parquet (every
    delisted name with its verdict) and unclear.parquet (raw bars of the names in doubt)."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    names = delisted_names(massive)
    names = with_state(names, last_bar_before(bars_dir, names))
    names["date_source"] = np.where(names["delisted"].notna(), "massive", "")
    status(f"Delisted fetch: {names['state'].value_counts().to_dict()}")

    tried, good = control_share(client, names[names["state"] == "held"], raw_dir)
    status(f"Delisted fetch: control: {tried} names we hold, {good:.0%} equal")
    if good < CONTROL_MIN:
        raise RuntimeError("control names do not match the files")

    names["verdict"] = ""
    updated = pd.to_datetime(massive["last_updated_utc"], errors="coerce", utc=True, format="mixed")
    list_day = updated.max().tz_localize(None).normalize()
    undated = names[names["state"] == "no_date"]
    if len(undated):
        found = names["ticker"].map(find_dates(client, undated, list_day))
        is_undated = names["state"] == "no_date"
        near = found > list_day - pd.Timedelta(days=LIST_STALE_DAYS)
        names.loc[is_undated & found.isna(), "verdict"] = "no_bars"
        names.loc[is_undated & near, "verdict"] = "still_trading"
        use = is_undated & found.notna() & ~near
        names.loc[use, "delisted"] = found[use]
        names.loc[use, "date_source"] = "last bar"

    wanted = names["state"].isin(["missing", "no_date"]) & (names["verdict"] == "")
    todo = names[wanted]
    status(f"Delisted fetch: {len(todo)} names to ask for on {todo['delisted'].nunique()} days")
    raw_all = fetch_names(client, todo, "raw")
    raw = last_stretch(raw_all)
    status(f"Delisted fetch: raw {len(raw)} stock-days, {len(raw_all) - len(raw)} before a hole")
    verdict = judge(todo, raw, raw_dir)
    keep = todo[todo["ticker"].map(verdict) == "new"]
    adjusted = fetch_names(client, keep, "all")
    kept_raw = raw[raw["ticker"].isin(keep["ticker"])]
    faults = adjusted_faults(kept_raw, adjusted)
    verdict[faults.index] = faults
    names.loc[wanted, "verdict"] = todo["ticker"].map(verdict)

    fine = set(verdict.index[verdict == "new"])
    kept_raw = kept_raw[kept_raw["ticker"].isin(fine)]
    adjusted = kept_raw[BAR_KEY].merge(adjusted, on=BAR_KEY, how="inner")
    adjusted = adjusted[BAR_COLUMNS].assign(source="alpaca", feed="sip")
    names["series_id"] = series_id(names["ticker"], names["delisted"])
    ids = names.set_index("ticker")["series_id"]
    table = raw_table(kept_raw, adjusted)
    for frame, prefix in ((adjusted, "delisted_"), (table[RAW_COLUMNS], "raw_delisted_")):
        frame = frame.assign(series_id=frame["ticker"].map(ids))
        for year, part in frame.groupby(frame["session_date"].dt.year):
            part = part.assign(session_date=part["session_date"].dt.date)
            _write(part.reset_index(drop=True), out_dir / f"{prefix}{year}.parquet")
    span = raw.groupby("ticker")["session_date"].agg(["min", "max", "size"])
    names["first_bar"] = names["ticker"].map(span["min"])
    names["last_bar"] = names["ticker"].map(span["max"])
    names["bars"] = names["ticker"].map(span["size"]).fillna(0).astype(int)
    doubt = set(verdict.index[verdict.isin(list(REASONS))])
    _write(raw[raw["ticker"].isin(doubt)].reset_index(drop=True), out_dir / "unclear.parquet")
    _write(names, out_dir / "names.parquet")

    counts = names.loc[names["verdict"] != "", "verdict"].value_counts().to_dict()
    status(f"Delisted fetch: verdicts {counts}")
    per_year = names[names["verdict"] != ""].groupby([names["delisted"].dt.year, "verdict"]).size()
    for year, row in per_year.unstack(fill_value=0).iterrows():
        status(f"Delisted fetch: delisted {int(year)}: {row[row > 0].to_dict()}")
    status(f"Delisted fetch: {len(adjusted)} stock-days, {adjusted['ticker'].nunique()} stocks")
    if not counts.get("new"):
        raise RuntimeError("nothing new")
    return counts


# --------------------------------------------------------------------------- entry point


def main(argv: list[str] | None = None) -> int:
    import argparse
    import os

    from trading_os.logsafe import run_guarded

    parser = argparse.ArgumentParser(description="Missing delisted stocks (daily bars)")
    parser.add_argument("mode", choices=["count", "fetch", "check"])
    parser.add_argument("--tickers", type=Path, required=True, help="Massive's ticker list")
    parser.add_argument("--bars", type=Path, required=True, help="the bars-alpaca files")
    parser.add_argument("--raw-dir", type=Path, help="the bars-alpaca-raw files (fetch)")
    parser.add_argument("--out", type=Path, help="folder for the new files (fetch)")
    parser.add_argument("--names", type=Path, help="names.parquet of an earlier fetch (check)")
    args = parser.parse_args(argv)
    if args.mode == "check" and not (args.raw_dir and args.names):
        parser.error("check needs --raw-dir and --names")
    if args.mode == "fetch" and not (args.raw_dir and args.out):
        parser.error("fetch needs --raw-dir and --out")

    def run() -> int:
        key = os.environ.get("ALPACA_API_KEY_ID", "")
        secret = os.environ.get("ALPACA_API_SECRET_KEY", "")
        if not key or not secret:
            status("Delisted: ALPACA_API_KEY_ID / ALPACA_API_SECRET_KEY not set")
            return 1
        if args.mode == "check":
            client = AlpacaClient(key, secret, CHECK_PER_MINUTE)
            check(client, pd.read_parquet(args.names), args.raw_dir)
            return 0
        client = AlpacaClient(key, secret, PER_MINUTE)
        massive = pd.read_parquet(args.tickers)
        if args.mode == "count":
            count(client, massive, args.bars)
        else:
            fetch(client, massive, args.bars, args.raw_dir, args.out)
        return 0

    return run_guarded(run, None, "Delisted")


if __name__ == "__main__":
    raise SystemExit(main())
