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

from trading_os import alert_conditions, clock
from trading_os.manage import HOLD_SETUPS
from trading_os.store import unique_stamp, write_whole

# An edit is the same alert_id added again: its newest row counts. Files from before 25 Dec 2026
# have no conditions, repeat or until; before 27 Dec 2026 no `line`: a sloping line's alert, as
# JSON {"id": the drawing's, "points": [[day, price], [day, price]], "log": bool}.
COLUMNS = [
    "alert_id", "ticker", "level", "direction", "note", "action", "saved_ts",
    "conditions", "repeat", "until", "line",
]  # fmt: skip
SHOWN = [
    "alert_id", "ticker", "level", "direction", "note", "conditions", "repeat", "until", "line",
]  # fmt: skip
DIRECTIONS = ("above", "below")
REPEATS = ("once", "daily")
PIVOT_SCANS = {"breakout_watch": "BO-Watch", "ma_surf": "MA-surf"}
ITEM_COLUMNS = [
    "key", "kind", "ticker", "level", "direction", "note", "plan_stop", "conditions", "repeat",
    "line",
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
    write_whole(frame, out / f"{stamp:%Y%m%dT%H%M%S%f}.parquet")


def line_level(line: dict, schedule, session: dt.date) -> float | None:
    """Where a sloping line is on `session`. The chart has a bar per session, so a weekend takes
    no room: the line climbs per session, not per day. On a log chart it climbs by the same
    percentage. None when it has fallen to 0."""
    (d0, y0), (d1, y1) = line["points"]
    d0, d1 = dt.date.fromisoformat(d0), dt.date.fromisoformat(d1)

    def bars(to: dt.date) -> int:
        """Sessions from the first point to `to`, minus when it is before."""
        first, last = min(d0, to), max(d0, to)
        n = len(clock.sessions_between(schedule, first + dt.timedelta(days=1), last))
        return n if to >= d0 else -n

    share = bars(session) / bars(d1)
    if line.get("log"):
        return float(y0 * (y1 / y0) ** share)
    level = y0 + (y1 - y0) * share
    return float(level) if level > 0 else None


def clean_line(line: dict | None, schedule) -> dict | None:
    """A sloping line as it is stored; ValueError when no alert can sit on it."""
    if line is None:
        return None
    points = [[str(day), float(price)] for day, price in line["points"]]
    if len(points) != 2 or any(len(day) != 10 for day, _ in points):
        raise ValueError("an alert needs a line drawn on daily bars")
    if not all(0 < price < math.inf for _, price in points):
        raise ValueError("the line needs prices above 0")
    first, last = sorted(dt.date.fromisoformat(day) for day, _ in points)
    if len(clock.sessions_between(schedule, first + dt.timedelta(days=1), last)) == 0:
        raise ValueError("the line needs two different trading days")
    return {"id": str(line.get("id") or ""), "points": points, "log": bool(line.get("log"))}


def load_line(stored: object) -> dict | None:
    return json.loads(stored) if isinstance(stored, str) and stored else None


def on_session(mine: pd.DataFrame, schedule, session: dt.date) -> pd.DataFrame:
    """Your alerts with the price their sloping line has on `session`. One whose line has fallen
    to 0 is left out: without a price its conditions alone would fire it."""
    if mine.empty:
        return mine
    rows = []
    for r in mine.to_dict("records"):
        line = load_line(r.get("line"))
        if line:
            r["level"] = line_level(line, schedule, session)
            if r["level"] is None:
                continue
        rows.append(r)
    return pd.DataFrame(rows, columns=mine.columns)


def side_of(level: float, last: float | None, now: str) -> str:
    """Which way an alert waits: up to a level over the last price, down to one under it."""
    return now if last is None else "above" if level >= last else "below"


def follow(
    data_dir: Path, mark_id: str, points: list | None, schedule, session: dt.date,
    last: float | None = None,
) -> int:  # fmt: skip
    """The alerts on drawing `mark_id` go where it went (`points`), or end with it (None).
    Returns how many. Moved past the price they wait the other way, unless they have conditions:
    then the side is what you chose."""
    n = 0
    for r in current(data_dir).to_dict("records"):
        line = load_line(r["line"])
        if not line or line["id"] != mark_id:
            continue
        n += 1
        if points is None:
            end(data_dir, r["alert_id"])
            continue
        if [[d, float(p)] for d, p in points] == line["points"]:
            continue  # only its colour or name changed
        try:
            line = clean_line(line | {"points": points}, schedule)
        except ValueError:
            end(data_dir, r["alert_id"])  # no line an alert can sit on any more
            continue
        level = line_level(line, schedule, session) or r["level"]
        side = r["direction"] if r["conditions"] else side_of(level, last, r["direction"])
        until = dt.date.fromisoformat(r["until"]) if r["until"] else None
        add(
            data_dir, r["ticker"], level, side, r["note"] or "",
            alert_conditions.load(r["conditions"]), r["repeat"], until, r["alert_id"], line,
        )  # fmt: skip
    return n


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
    line: dict | None = None,
) -> str:
    """A new alert (or, with `alert_id`, that alert changed); returns its id. Without a price
    (`level` None) it needs a condition other than the time. `line`: a sloping line from
    `clean_line`; `level` is then where it is today, and `on_session` moves it each day."""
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
        "line": json.dumps(line) if line else "",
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
        line=live["line"].astype(object).fillna(""),
    )
    if today is not None:
        live = live[(live["until"] == "") | (live["until"] >= today.isoformat())]
    return live[SHOWN].sort_values("ticker", kind="stable").reset_index(drop=True)


def text(row: dict) -> str:
    """When an alert fires, in words: `above 12.50 · RVOL ≥ 2`."""
    level = row.get("level")
    where = "your line, now " if load_line(row.get("line")) else ""
    has = level is not None and not pd.isna(level)
    parts = [f"{row['direction']} {where}{level:.2f}"] if has else []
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
                "line": r.get("line") or "",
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
        where = "your line at " if load_line(hit.get("line")) else ""
        what = seen.pop(0) if pd.isna(level) and seen else f"{word} {where}{level:.2f}"
        title = f"🔔 {t} {what}"
        body = "\n".join([f"Now {price:.2f} · {when}", *seen, *filter(None, [hit.get("note")])])
    return title, body
