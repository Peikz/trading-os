"""Your saved chart drawings (Emil, 20 Oct 2026): trend lines and anchored-VWAP anchors per
ticker, kept in the private data repo (data/chart_marks/) as an append-only event log: every
add and remove is a new row; a mark is current while its latest event is an add, and looks as
that event says (a drawing that was changed is added again under its own id).

The Chart's other drawing tools (24 Dec 2026) are marks of kind "shape": the tool's name and its
points as JSON. A trend line stays a mark of kind "line", so everything that reads lines works;
one drawn on minute bars (27 Dec 2026) has times as well as days, so it is a shape too.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import pandas as pd

from trading_os.journal import normalize_ticker
from trading_os.store import unique_stamp, write_whole

COLUMNS = [
    "mark_id",
    "action",
    "kind",
    "ticker",
    "label",
    "x0",
    "y0",
    "x1",
    "y1",
    "extend",
    "anchor",
    "saved_ts",
    "tool",
    "points",
    "colour",
]

# The drawing tools: name -> (what it is called in a list, how many points it has)
TOOLS: dict[str, tuple[str, int]] = {
    "line": ("Line", 2),
    "ray": ("Ray", 2),
    "hline": ("Horizontal line", 1),
    "hray": ("Horizontal ray", 1),
    "vline": ("Vertical line", 1),
    "channel": ("Parallel channel", 3),
    "rect": ("Rectangle", 2),
    "fib": ("Fib retracement", 2),
    "position": ("Position", 3),  # entry, stop, target
}
NEED_TWO_DAYS = ("line", "ray", "channel", "fib")


def folder(data_dir: Path) -> Path:
    return Path(data_dir) / "data" / "chart_marks"


def _write(data_dir: Path, row: dict) -> None:
    out = folder(data_dir)
    out.mkdir(parents=True, exist_ok=True)
    frame = pd.DataFrame([row], columns=COLUMNS)
    write_whole(frame, out / f"{row['saved_ts']:%Y%m%dT%H%M%S%f}.parquet")


def _new_id(*parts) -> str:
    return hashlib.sha1("|".join(map(str, parts)).encode()).hexdigest()[:10]


def add_line(data_dir, ticker, x0, y0: float, x1, y1: float, label="", extend=True) -> str:
    """Save a trend line through two (date, price) points; returns its id."""
    stamp = unique_stamp()
    ticker = normalize_ticker(ticker)
    mark_id = _new_id("line", ticker, x0, y0, x1, y1, stamp.isoformat())
    _write(
        data_dir,
        {
            "mark_id": mark_id,
            "action": "add",
            "kind": "line",
            "ticker": ticker,
            "label": label,
            "x0": pd.Timestamp(x0).date(),
            "y0": float(y0),
            "x1": pd.Timestamp(x1).date(),
            "y1": float(y1),
            "extend": bool(extend),
            "saved_ts": stamp,
        },
    )
    return mark_id


def add_anchor(data_dir, ticker, anchor, label="") -> str:
    """Save an anchored-VWAP anchor date; returns its id."""
    stamp = unique_stamp()
    ticker = normalize_ticker(ticker)
    mark_id = _new_id("anchor", ticker, anchor, stamp.isoformat())
    _write(
        data_dir,
        {
            "mark_id": mark_id,
            "action": "add",
            "kind": "anchor",
            "ticker": ticker,
            "label": label,
            "anchor": pd.Timestamp(anchor).date(),
            "saved_ts": stamp,
        },
    )
    return mark_id


def remove(data_dir, mark_id: str) -> None:
    _write(data_dir, {"mark_id": mark_id, "action": "remove", "saved_ts": unique_stamp()})


def _events(data_dir) -> pd.DataFrame:
    files = sorted(folder(data_dir).glob("*.parquet"))
    if not files:
        return pd.DataFrame(columns=COLUMNS)
    return pd.concat([pd.read_parquet(f) for f in files], ignore_index=True)


def current(data_dir, ticker: str) -> pd.DataFrame:
    """The ticker's marks whose latest event is an add."""
    events = _events(data_dir)
    latest = events.sort_values("saved_ts").drop_duplicates("mark_id", keep="last")
    out = latest[(latest["action"] == "add") & (latest["ticker"] == normalize_ticker(ticker))]
    return out.reindex(columns=COLUMNS).reset_index(drop=True)


def save_drawing(
    data_dir,
    ticker: str,
    mark_id: str,
    tool: str,
    points: list[tuple[str, float]],
    colour: str | None = None,
    extend: bool = False,
    label: str = "",
) -> None:
    """Save a drawing under `mark_id` (10 hex digits, made by the chart): a new one, a changed
    one, or one brought back after a delete. ValueError when it is not a whole drawing or the id
    is another stock's."""
    if tool not in TOOLS:
        raise ValueError("Not a drawing tool.")
    if not re.fullmatch(r"[0-9a-f]{10}", mark_id):
        raise ValueError("Not a drawing's id.")
    if len(points) != TOOLS[tool][1]:
        raise ValueError(f"A {TOOLS[tool][0].lower()} has {TOOLS[tool][1]} point(s).")
    if not all(0 < float(price) < float("inf") for _, price in points):
        raise ValueError("A drawing needs prices above 0.")
    if tool in NEED_TWO_DAYS and points[0][0] == points[1][0]:
        raise ValueError(f"A {TOOLS[tool][0].lower()} needs two different bars.")
    if colour is not None and not re.fullmatch(r"#[0-9a-f]{6}", colour):
        raise ValueError("Not a colour.")
    ticker = normalize_ticker(ticker)
    events = _events(data_dir)
    owner = events.loc[events["mark_id"] == mark_id, "ticker"].dropna()
    if len(owner) and set(owner) != {ticker}:
        raise ValueError("That drawing is on another stock.")
    row = {
        "mark_id": mark_id,
        "action": "add",
        "ticker": ticker,
        "label": label,
        "extend": bool(extend),
        "colour": colour,
        "saved_ts": unique_stamp(),
    }
    if tool == "line" and all(len(f"{day}") == 10 for day, _ in points):
        (x0, y0), (x1, y1) = points
        x0, x1 = pd.Timestamp(x0).date(), pd.Timestamp(x1).date()
        row |= {"kind": "line", "x0": x0, "y0": float(y0), "x1": x1, "y1": float(y1)}
    else:
        row |= {
            "kind": "shape",
            "tool": tool,
            "points": json.dumps([[f"{day}", float(price)] for day, price in points]),
        }
    _write(data_dir, row)


def _text(x) -> str:
    return x if isinstance(x, str) else ""


def drawings(data_dir, ticker: str) -> list[dict]:
    """The stock's drawings (lines and shapes, not AVWAP anchors) as the Chart draws them."""
    out = []
    for m in current(data_dir, ticker).to_dict("records"):
        if m["kind"] == "line":
            tool = "line"
            points = [[f"{m['x0']}", float(m["y0"])], [f"{m['x1']}", float(m["y1"])]]
        elif m["kind"] == "shape" and m["tool"] in TOOLS:
            tool, points = m["tool"], json.loads(m["points"])
        else:
            continue
        out.append(
            {
                "id": str(m["mark_id"]),
                "tool": tool,
                "points": [{"time": day, "price": price} for day, price in points],
                "colour": _text(m["colour"]) or None,
                "extend": bool(m["extend"] == 1),
                "label": _text(m["label"]),
            }
        )
    return out


def _same(a: dict, b: dict, tol: float = 1e-4) -> bool:
    return (
        str(a["x0"]) == str(b["x0"])
        and str(a["x1"]) == str(b["x1"])
        and abs(float(a["y0"]) - float(b["y0"])) <= tol * max(1.0, abs(float(b["y0"])))
        and abs(float(a["y1"]) - float(b["y1"])) <= tol * max(1.0, abs(float(b["y1"])))
    )


def drawn_changes(rendered: dict, shapes: list[dict]):
    """What you changed with the chart's pen. `rendered`: saved line id -> its points as the
    chart drew them; `shapes`: the chart's lines now ({id or None, x0, y0, x1, y1, past_end}).
    Returns (new lines, erased ids, moved: id -> new points). A line with both ends on one day
    has no slope and is left out."""
    shapes = [s for s in shapes if str(s["x0"]) != str(s["x1"])]
    new = [s for s in shapes if not s.get("id")]
    now = {s["id"]: s for s in shapes if s.get("id")}
    erased = [i for i in rendered if i not in now]
    moved = {i: s for i, s in now.items() if i in rendered and not _same(s, rendered[i])}
    return new, erased, moved


def move(data_dir, ticker, mark_id: str, points, old=None, past_end: bool = False) -> str:
    """Move a saved line to new `points` (x0, y0, x1, y1): the old one is removed and a new one
    added, keeping its name and extension (`past_end`: drawn past the last bar, so extended).
    Returns the new id."""
    old = {} if old is None else old
    label = old.get("label") if isinstance(old.get("label"), str) else ""
    extend = bool(old.get("extend") == 1) or past_end  # NaN/None: not extended
    remove(data_dir, mark_id)
    return add_line(
        data_dir, ticker, points["x0"], points["y0"], points["x1"], points["y1"], label, extend
    )


def apply_drawn(data_dir, ticker: str, report: dict, saved: pd.DataFrame) -> dict[str, int]:
    """Save the chart's report (see `drawn_changes`): new lines are added (extended to today
    when drawn past the last bar), erased ones removed, moved ones replaced keeping their name
    and extension. `saved`: the ticker's current marks. Returns counts."""
    if normalize_ticker(report.get("ticker", "")) != normalize_ticker(ticker):
        return {"added": 0, "removed": 0, "moved": 0}
    new, erased, moved = drawn_changes(report.get("rendered") or {}, report.get("shapes") or [])
    known = saved.set_index("mark_id") if len(saved) else pd.DataFrame()
    for s in new:
        add_line(data_dir, ticker, s["x0"], s["y0"], s["x1"], s["y1"], "", bool(s["past_end"]))
    for mark_id in erased:
        remove(data_dir, mark_id)
    for mark_id, s in moved.items():
        old = known.loc[mark_id] if mark_id in known.index else {}
        move(data_dir, ticker, mark_id, s, old, bool(s["past_end"]))
    return {"added": len(new), "removed": len(erased), "moved": len(moved)}


def add_level(data_dir, ticker, price: float, start, end, label: str = "") -> str:
    """Save a horizontal line at `price` (a trend line with no slope, extended to today), from
    day `start` to day `end`; a phone-sized way to mark a level. Returns its id."""
    if not float(price) > 0:
        raise ValueError("a level needs a price above 0")
    if pd.Timestamp(start).date() == pd.Timestamp(end).date():
        raise ValueError("a level needs two different days")
    return add_line(data_dir, ticker, start, price, end, price, label or f"{float(price):g}", True)


def is_level(mark) -> bool:
    """A saved line with no slope (both ends at one price)."""
    return mark["kind"] == "line" and abs(float(mark["y0"]) - float(mark["y1"])) < 1e-9


def describe(mark) -> str:
    """One line for a saved mark in a list: a level's price, a trend line's two ends, or an
    anchor's day, then its name."""
    if mark["kind"] == "anchor":
        text = f"AVWAP from {mark['anchor']}"
    elif mark["kind"] == "shape":
        points = json.loads(mark["points"])
        prices = "" if mark["tool"] == "vline" else " → ".join(f"{p:.2f}" for _, p in points[:2])
        days = "" if mark["tool"] == "hline" else points[0][0]
        name = TOOLS[mark["tool"]][0]
        return " ".join(x for x in (name, days, prices) if x)
    elif is_level(mark):
        text = f"Level {float(mark['y0']):.2f}"
    else:
        text = f"Line {mark['x0']} {float(mark['y0']):.2f} → {mark['x1']} {float(mark['y1']):.2f}"
    label = mark.get("label")
    named = isinstance(label, str) and label and label != f"{float(mark['y0']):g}"
    return f"{text} · {label}" if named else text
