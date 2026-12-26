"""Price alerts during the session (Emil, 22 Oct 2026: "alerts when it hits something
specific"). Facts only: nothing here places an order.

Every minute of the regular session the watcher (`scripts/alert_watch.py`) reads live prices for
a short list and pushes one ntfy message per event, once:
- pivot: last close's BO-Watch and MA-surf names (alert tier) trading over their pivot, with
  the plan's stop;
- stop: an open position from the journal trading at or through its stop;
- yours: alerts added on the dashboard (ticker, a price above or below, other conditions such
  as RVOL (`trading_os/alert_conditions.py`), note), kept as append-only events in the data repo
  under `data/my_alerts/`. They fire once and then end, or once a day until you remove them or
  their last day is over;
- add (switched off, Emil 23 Dec 2026: `ADD_ALERT`): an open hold-plan long (EP, EP9M, Luk
  flush ...) 2R up in sessions 1-10 after the entry, from 15:45 New York: the add rule from the
  10 Nov 2026 study (trading-os-data docs/research/2026-11-10-exits-adds-reentries.md): buy the
  same shares at the close, move the stop of all shares to the entry, sell all with the first
  shares. Once per position.

Prices: Alpaca's free real-time IEX feed (the latest trade), one request per 100 symbols.
IEX volume is a small slice of the market, so the volume conditions use the consolidated bars,
about 15 minutes behind.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import re
from pathlib import Path

import pandas as pd

from trading_os import alert_conditions
from trading_os.manage import HOLD_SETUPS
from trading_os.store import PARQUET_OPTIONS, unique_stamp

# An edit is the same alert_id added again: its newest row counts. Files from before 25 Dec 2026
# have no conditions, repeat or until.
COLUMNS = [
    "alert_id", "ticker", "level", "direction", "note", "action", "saved_ts",
    "conditions", "repeat", "until",
]  # fmt: skip
SHOWN = ["alert_id", "ticker", "level", "direction", "note", "conditions", "repeat", "until"]
DIRECTIONS = ("above", "below")
REPEATS = ("once", "daily")
PIVOT_SCANS = {"breakout_watch": "BO-Watch", "ma_surf": "MA-surf"}
ITEM_COLUMNS = [
    "key", "kind", "ticker", "level", "direction", "note", "plan_stop", "conditions", "repeat",
]  # fmt: skip
ADD_ALERT = False  # off since 23 Dec 2026 (Emil); True brings the +2R add push back
ADD_R = 2.0  # the add trigger, in R over the entry (Emil OK 10 Nov 2026)
ADD_SESSIONS = 10  # sessions 1-10 after the entry session
ADD_FROM = dt.time(15, 45)  # New York: the study adds at the close
TICKER = re.compile(r"^[A-Z][A-Z0-9.\-]{0,9}$")


def folder(data_dir: Path) -> Path:
    return Path(data_dir) / "data" / "my_alerts"


# ---------------------------------------------------------------- your own alerts


def _write(data_dir: Path, rows: list[dict]) -> None:
    out = folder(data_dir)
    out.mkdir(parents=True, exist_ok=True)
    stamp = rows[0]["saved_ts"]
    frame = pd.DataFrame(rows, columns=COLUMNS)
    frame.to_parquet(out / f"{stamp:%Y%m%dT%H%M%S%f}.parquet", **PARQUET_OPTIONS)


def add(
    data_dir: Path,
    ticker: str,
    level: float | None,
    direction: str = "above",
    note: str = "",
    conditions: list[dict] | None = None,
    repeat: str = "once",
    until: dt.date | None = None,
    alert_id: str | None = None,
) -> str:
    """A new alert (or, with `alert_id`, that alert changed); returns its id. Without a price
    (`level` None) it needs a condition other than the time."""
    ticker = ticker.strip().upper()
    if not TICKER.match(ticker):
        raise ValueError(f"not a ticker: {ticker!r}")
    if direction not in DIRECTIONS:
        raise ValueError(f"direction must be one of {DIRECTIONS}")
    if repeat not in REPEATS:
        raise ValueError(f"repeat must be one of {REPEATS}")
    conditions = alert_conditions.clean(conditions)
    if level is not None and not 0 < level < math.inf:
        raise ValueError("the price must be above 0")
    if level is None and all(c["kind"] == "time" for c in conditions):
        raise ValueError("give a price or a condition")
    stamp = unique_stamp()
    alert_id = alert_id or f"{stamp:%Y%m%dT%H%M%S%f}"
    row = {
        "alert_id": alert_id,
        "ticker": ticker,
        "level": math.nan if level is None else float(level),
        "direction": direction,
        "note": note.strip(),
        "action": "add",
        "saved_ts": stamp,
        "conditions": alert_conditions.dump(conditions),
        "repeat": repeat,
        "until": until.isoformat() if until else "",
    }
    _write(data_dir, [row])
    return alert_id


def end(data_dir: Path, alert_id: str, action: str = "remove") -> None:
    """Ends an alert: removed by you, or `fired` by the watcher."""
    row = dict.fromkeys(COLUMNS) | {"alert_id": alert_id, "action": action}
    _write(data_dir, [row | {"saved_ts": unique_stamp()}])


def events(data_dir: Path) -> pd.DataFrame:
    files = sorted(folder(data_dir).glob("*.parquet"))
    if not files:
        return pd.DataFrame(columns=COLUMNS)
    return pd.concat([pd.read_parquet(f) for f in files], ignore_index=True)


def current(data_dir: Path, today: dt.date | None = None) -> pd.DataFrame:
    """Your alerts that are still on: added, not removed or fired, and (with `today`) not past
    their last day."""
    ev = events(data_dir)
    if ev.empty:
        return pd.DataFrame(columns=SHOWN)
    ended = set(ev.loc[ev["action"] != "add", "alert_id"])
    live = ev[(ev["action"] == "add") & ~ev["alert_id"].isin(ended)].reindex(columns=COLUMNS)
    live = live.sort_values("saved_ts", kind="stable").drop_duplicates("alert_id", keep="last")
    # object: a column that old files don't have is a number column, even with no alert left
    live = live.assign(
        level=pd.to_numeric(live["level"]),
        conditions=live["conditions"].astype(object).fillna(""),
        repeat=live["repeat"].astype(object).fillna("once"),
        until=live["until"].astype(object).fillna(""),
    )
    if today is not None:
        live = live[(live["until"] == "") | (live["until"] >= today.isoformat())]
    return live[SHOWN].sort_values("ticker", kind="stable").reset_index(drop=True)


def text(row: dict) -> str:
    """When an alert fires, in words: `above 12.50 · RVOL ≥ 2`."""
    level = row.get("level")
    parts = [] if level is None or pd.isna(level) else [f"{row['direction']} {level:.2f}"]
    parts += [alert_conditions.text(c) for c in alert_conditions.load(row.get("conditions"))]
    return " · ".join(parts)


# ---------------------------------------------------------------- what fired today


def fired_path(data_dir: Path, session: dt.date) -> Path:
    return folder(data_dir) / "fired" / f"{session.isoformat()}.jsonl"


def fired(data_dir: Path, session: dt.date) -> list[dict]:
    path = fired_path(data_dir, session)
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def fired_keys(data_dir: Path, session: dt.date, days: int = 21) -> set[str]:
    """The keys fired on `session` and the `days` calendar days before (the add alert is once
    per position, not once per day)."""
    out = set()
    for back in range(days + 1):
        out |= {h["key"] for h in fired(data_dir, session - dt.timedelta(days=back))}
    return out


def record(data_dir: Path, session: dt.date, hit: dict) -> None:
    path = fired_path(data_dir, session)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(hit, default=str) + "\n")


# ---------------------------------------------------------------- the watch list


def pivot_items(candidates: pd.DataFrame, session: dt.date) -> pd.DataFrame:
    """Last close's BO-Watch and MA-surf hits (alert tier): over the pivot."""
    if candidates.empty or "scan" not in candidates:
        return pd.DataFrame(columns=ITEM_COLUMNS)
    rows = candidates[candidates["scan"].isin(PIVOT_SCANS)]
    if "tier" in rows:
        rows = rows[rows["tier"] == "alert"]
    rows = rows[rows["pivot"].notna()] if "pivot" in rows else rows.iloc[0:0]
    out = []
    for r in rows.to_dict("records"):
        stop = r.get("order_stop")
        out.append(
            {
                "key": f"pivot:{r['scan']}:{r['ticker']}:{session}",
                "kind": "pivot",
                "ticker": r["ticker"],
                "level": float(r["pivot"]),
                "direction": "above",
                "note": PIVOT_SCANS[r["scan"]],
                "plan_stop": float(stop) if stop is not None and not pd.isna(stop) else None,
            }
        )
    return pd.DataFrame(out, columns=ITEM_COLUMNS).drop_duplicates("key")


def stop_items(positions: pd.DataFrame, session: dt.date) -> pd.DataFrame:
    """Open positions at or through their stop (long: below it; short: above it)."""
    if positions.empty or "order_stop" not in positions:
        return pd.DataFrame(columns=ITEM_COLUMNS)
    out = []
    for r in positions.dropna(subset=["order_stop"]).to_dict("records"):
        short = str(r.get("direction", "long")).lower() in ("short", "-1")
        out.append(
            {
                "key": f"stop:{r['ticker']}:{r.get('entry_date')}:{session}",
                "kind": "stop",
                "ticker": r["ticker"],
                "level": float(r["order_stop"]),
                "direction": "above" if short else "below",
                "note": "your stop",
                "plan_stop": None,
            }
        )
    return pd.DataFrame(out, columns=ITEM_COLUMNS)


def add_items(positions: pd.DataFrame, session: dt.date, sessions: list[dt.date]) -> pd.DataFrame:
    """Open hold-plan longs in sessions 1-10 after the entry, bought in one fill: their +2R level.
    `sessions`: trading days covering the entries up to `session`."""
    need = {"entry_avg", "order_stop", "entry_date"}
    if positions.empty or not need <= set(positions.columns):
        return pd.DataFrame(columns=ITEM_COLUMNS)
    out = []
    for r in positions.to_dict("records"):
        setup = r.get("setup") or r.get("signal_scan")
        if setup not in HOLD_SETUPS or str(r.get("direction", "long")).lower() != "long":
            continue
        if int(r.get("fills") or 1) > 1:  # added to already, or bought in pieces
            continue
        entry, stop = pd.to_numeric(r["entry_avg"]), pd.to_numeric(r["order_stop"])
        if pd.isna(entry) or pd.isna(stop) or not entry > stop:
            continue
        entered = pd.Timestamp(r["entry_date"]).date()
        held = sum(1 for d in sessions if entered < d <= session)
        if not 1 <= held <= ADD_SESSIONS:
            continue
        out.append(
            {
                "key": f"add:{r['ticker']}:{entered}",
                "kind": "add",
                "ticker": r["ticker"],
                "level": float(entry + ADD_R * (entry - stop)),
                "direction": "above",
                "note": f"day {held}/{ADD_SESSIONS}",
                "plan_stop": float(entry),
            }
        )
    return pd.DataFrame(out, columns=ITEM_COLUMNS)


def own_items(mine: pd.DataFrame, session: dt.date | None = None) -> pd.DataFrame:
    """Your alerts; one that repeats has the session in its key, so it fires once each day."""
    out = []
    for r in mine.to_dict("records"):
        daily = r.get("repeat") == "daily" and session is not None
        out.append(
            {
                "key": f"mine:{r['alert_id']}" + (f":{session}" if daily else ""),
                "kind": "mine",
                "ticker": r["ticker"],
                "level": float(r["level"]),
                "direction": r["direction"],
                "note": r.get("note") or "",
                "plan_stop": None,
                "conditions": r.get("conditions") or "",
                "repeat": r.get("repeat") or "once",
            }
        )
    return pd.DataFrame(out, columns=ITEM_COLUMNS)


def hits(items: pd.DataFrame, prices: dict[str, float], done: set[str]) -> pd.DataFrame:
    """The items whose price crossed their level and haven't fired yet, with the price. One of
    yours without a level passes with any price: its conditions decide."""
    if items.empty:
        return items.assign(price=pd.Series(dtype=float))
    price = items["ticker"].map(prices)
    above = (items["direction"] == "above") & (price >= items["level"])
    below = (items["direction"] == "below") & (price <= items["level"])
    free = (items["kind"] == "mine") & items["level"].isna() & price.notna()
    out = items[(above | below | free) & ~items["key"].isin(done)]
    return out.assign(price=price[out.index])


def message(hit: dict, when: str) -> tuple[str, str]:
    """(title, body) of one push."""
    t, level, price = hit["ticker"], hit["level"], hit["price"]
    if hit["kind"] == "pivot":
        title = f"🎯 {t} over its {hit['note']} pivot {level:.2f}"
        body = f"Now {price:.2f} · {when}"
        if hit.get("plan_stop"):
            body += f"\nPlan: buy · stop {hit['plan_stop']:.2f} (C, no grade)"
    elif hit["kind"] == "add":
        title = f"➕ {t} is {ADD_R:g}R up ({level:.2f})"
        body = (
            f"Now {price:.2f} · {hit['note']} · {when}\n"
            f"Add rule: buy the same shares near the close; stop of all shares to the entry "
            f"{hit['plan_stop']:.2f}; sell all with the first shares on the plan's day.\n"
            "Study rule 2016-26, not confirmed on 2010-15."
        )
    elif hit["kind"] == "stop":
        title = f"🛑 {t} at your stop {level:.2f}"
        body = f"Now {price:.2f} · {when}"
    else:
        seen = list(hit.get("seen") or [])
        word = "over" if hit["direction"] == "above" else "under"
        what = seen.pop(0) if pd.isna(level) and seen else f"{word} {level:.2f}"
        title = f"🔔 {t} {what}"
        body = "\n".join([f"Now {price:.2f} · {when}", *seen, *filter(None, [hit.get("note")])])
    return title, body
