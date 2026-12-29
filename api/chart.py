"""Phase 2b routes: the Chart page (`trading_os.chart_view`): any stock's daily or weekly bars
with MA/EMA lines, the scans' past hits, your fills, pivot / stops / plan entry, anchored VWAPs,
your trend lines (draw, move, delete, or type one in), the stock's notes, and minute bars with
live prices (`trading_os.live_chart`) when Alpaca's keys are set on the server; without them one
day of the minute study.

Writes go through the package: drawings to `data/chart_marks/` (`chart_marks`), notes to
`data/journal/stock_notes/` (`stock_notes`); both are append-only event logs.
"""

from __future__ import annotations

import contextlib
import datetime as dt
import re
import time
from pathlib import Path
from typing import Annotated

import pandas as pd
import requests
from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, Field, field_validator

from api.pages import Context, _frame
from api.serialize import scalar
from trading_os import (
    alerts,
    board_data,
    chart_marks,
    chart_view,
    clock,
    daily_notes,
    groups,
    live_chart,
    my_watchlists,
    stock_facts,
    stock_notes,
)

CHART_NOTE = (
    "Drag to pan, scroll or pinch to zoom. On the daily bars, pick a drawing tool beside the "
    "chart and click its points; it is saved at once, for this stock. Click a drawing to move, "
    "colour or delete it. "
    "Triangles: amber = a scan's hit, green/red = your buys/sells."
)


class LineIn(BaseModel):
    x0: dt.date
    y0: float
    x1: dt.date
    y1: float
    label: str = ""
    extend: bool = True


class PointIn(BaseModel):
    time: str  # YYYY-MM-DD, or YYYY-MM-DDTHH:MM (New York) when drawn on minute bars
    price: float

    @field_validator("time")
    @classmethod
    def a_time(cls, v: str) -> str:
        if not re.fullmatch(r"\d{4}-\d\d-\d\d(T\d\d:\d\d)?", v):
            raise ValueError("not a day or a minute")
        dt.datetime.fromisoformat(v)
        return v


class DrawingIn(BaseModel):
    tool: str
    points: list[PointIn] = Field(max_length=3)
    colour: str | None = None
    extend: bool = False
    label: str = Field("", max_length=200)
    last: float | None = None  # the last price: which side an alert on this line waits on


class AnchorIn(BaseModel):
    day: dt.date
    label: str = ""


class NoteIn(BaseModel):
    text: str
    day: dt.date | None = None
    price: float | None = Field(None, gt=0)  # a comment on the chart sits at a price


def _ticker(raw: str) -> str:
    t = my_watchlists.parse_tickers(raw)
    if not t:
        raise HTTPException(400, "Not a ticker.")
    return t[0]


REPLAY_TTL_S = 900
REPLAY_KEEP = 10  # frames kept: a stock, QQQ and one to compare with, and the stock before


@contextlib.contextmanager
def alpaca_errors():
    """What went wrong at Alpaca in words, never its address (it has the stock in it)."""
    try:
        yield
    except requests.HTTPError as exc:
        code = exc.response.status_code if exc.response is not None else None
        why = "refused the keys" if code in (401, 403) else f"didn't answer ({exc})"
        raise HTTPException(502, f"Alpaca {why}.") from exc
    except requests.RequestException as exc:
        raise HTTPException(502, f"Alpaca didn't answer ({type(exc).__name__}).") from exc


def register(app: FastAPI, ctx: Context) -> None:
    live = live_chart.Live()

    def read(path: str) -> pd.DataFrame:
        return ctx.table(Path(path))

    kept: dict[tuple, tuple[float, pd.DataFrame]] = {}

    def replay_frame(kind: str, ticker: str, period: str) -> pd.DataFrame:
        """A stock's bars or hits, kept in memory while a replay steps through them or a live
        chart asks again: reading them takes a second or two, a step should not."""
        key = (str(ctx.root()), kind, ticker, period)
        found = kept.get(key)
        if found is None or time.monotonic() - found[0] > REPLAY_TTL_S:
            if kind == "bars":
                frame = chart_view.bars(ctx.root(), ticker, period)
            elif kind == "eod":  # without today
                frame = chart_view.bars(ctx.root(), ticker, period, live=False)
            else:
                frame = chart_view.hits_for(chart_view.hits_kept(ctx.root(), period), ticker)
            found = (time.monotonic(), frame)
            kept.pop(key, None)
            kept[key] = found
            for old in list(kept)[:-REPLAY_KEEP]:
                kept.pop(old, None)
        return found[1]

    @app.get("/api/chart/picks")
    def chart_picks() -> list[dict]:
        """Today's alert-tier hits (pushed first), your watchlists and open positions."""
        where = chart_view.picks(ctx.root(), ctx.runs(), read)
        return [{"ticker": t, "where": w} for t, w in where.items()]

    @app.get("/api/chart/{ticker}")
    def chart(
        ticker: str,
        period: str = Query("2y", pattern="^(2y|10y)$"),
        timeframe: str = Query("Daily", pattern="^(Daily|Weekly|Monthly|1m|5m|15m|30m|1h)$"),
        span: str = Query("1Y", pattern="^(3M|6M|1Y|2Y|All)$"),
        lines: str = "MA10,MA20,MA50",
        hits: bool = True,
        fills: bool = True,
        levels: bool = True,
        anchors: str = "",
        formula: str = "",
        pane: Annotated[list[str] | None, Query(max_length=chart_view.MAX_PANES)] = None,
        until: dt.date | None = None,
        live_bar: bool = False,
        again: bool = False,
        ext: bool = True,
        day: dt.date | None = None,
        compare: str = "",
    ) -> dict:
        """One stock's chart (`chart_view.payload`), the anchors to choose from, the notes.
        `live_bar`: with today's candle from Alpaca, when its keys are set; `again`: a repeat
        while the page is open, from the bars in memory. `compare`: another stock's closes.
        Minute bars: `ext` with pre-market and after hours, `day` the last day shown.
        `until`: the replay, the chart as it was at that day's close; nothing later is sent
        (no levels either: the pivot, stops and plan are today's)."""
        t = _ticker(ticker)
        marks = chart_marks.current(ctx.root(), t)
        with_bench = "rs" in (pane or [])
        other = my_watchlists.parse_tickers(compare)[:1]
        if timeframe in live_chart.FRAMES:
            if until:
                raise HTTPException(400, "The replay goes by day, week or month.")
            body, state = minute_chart(
                t, timeframe, ext, day, [x for x in lines.split(",") if x], levels, formula,
                pane or [], other[0] if other else None,
            )  # fmt: skip
            return answer(t, period, timeframe, body, marks, {}, None, state)
        with_live = live_bar and until is None and live.on
        replay = None
        if until:
            try:
                daily, replay = chart_view.replay_at(
                    replay_frame("bars", t, period), until, timeframe
                )
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
            past = chart_view.up_to(replay_frame("hits", t, period), until)
            marks = marks[marks["kind"] == "anchor"]
            marks = marks[pd.to_datetime(marks["anchor"]) <= pd.Timestamp(until)]
            bench = (
                chart_view.up_to(replay_frame("bars", "QQQ", period), until) if with_bench else None
            )
            levels = False
        elif with_live:
            daily, state = live_daily(t, period, again)
            past = (
                replay_frame("hits", t, period)
                if again
                else (chart_view.hits_for(chart_view.hits_kept(ctx.root(), period), t))
            )
            bench = live_daily("QQQ", period, True)[0] if with_bench else None
        else:
            daily = chart_view.bars(ctx.root(), t, period)
            past = chart_view.hits_for(chart_view.hits_kept(ctx.root(), period), t)
            bench = chart_view.bars(ctx.root(), "QQQ", period) if with_bench else None
        my_fills = chart_view.fills_for(ctx.root(), t) if fills else None
        if until:
            my_fills = chart_view.up_to(my_fills, until)
        choices = chart_view.anchors_for(daily, past, marks)
        picked = {k: v for k, v in choices["quick"].items() if k in anchors.split(",")}
        line_marks = marks[marks["kind"] == "line"].to_dict("records") if len(marks) else []
        body = chart_view.payload(
            daily,
            timeframe=timeframe,
            lines=[x for x in lines.split(",") if x],
            sessions=chart_view.SPANS[span],
            hits=past if hits else None,
            fills=my_fills,
            levels=chart_view.levels_for(ctx.root(), ctx.runs(), ctx.cfg(), t, read)
            if levels
            else None,
            anchors=picked | choices["saved"],
            marks=line_marks,
            formula=formula,
            panes=pane or [],
            bench=bench,
        )
        if other:
            if with_live:
                frame = live_daily(other[0], period, True)[0]
            else:
                frame = replay_frame("bars", other[0], period)
                frame = chart_view.up_to(frame, until) if until else frame
            add_compare(body, other[0], frame, timeframe)
        add_group(body, t, timeframe, until)
        return answer(
            t, period, timeframe, body, marks, choices["quick"], replay,
            state if with_live else idle_state(),
        )  # fmt: skip

    def idle_state(note: str | None = None) -> dict:
        return {"keys": live.on, "state": None, "at": None, "poll": None, "note": note}

    def live_state(note: str | None = None) -> dict:
        """Whether there is trading, New York's time, and when the page should ask again."""
        schedule = ctx.cfg().schedule
        state = live_chart.session_state(schedule, live.now())
        poll = live_chart.IDLE_S if state == "closed" else live_chart.POLL_S
        at = f"{clock.ny_time(schedule, live.now()):%H:%M}"
        return {"keys": True, "state": state, "at": at, "poll": poll, "note": note}

    def live_daily(t: str, period: str, again: bool) -> tuple[pd.DataFrame, dict]:
        """The daily bars with today's candle so far. Alpaca not answering is a note: the bars
        up to the last close still show."""
        if again:
            daily = replay_frame("eod", t, period)
        else:
            daily = chart_view.bars(ctx.root(), t, period, live=False)
        try:
            with alpaca_errors():
                bar = live.today(ctx.cfg().schedule, t)
        except HTTPException as exc:
            return daily, live_state(f"No live prices: {exc.detail}")
        return live_chart.with_today(daily, bar), live_state()

    def add_compare(body: dict, ticker: str, frame: pd.DataFrame, timeframe: str) -> None:
        times = [c["time"] for c in body["candles"]]
        points = chart_view.compare_points(times, frame, timeframe)
        body["compare"] = {"ticker": ticker, "pts": points}

    def snapshot() -> pd.DataFrame:
        """The last close's universe."""
        eod = next((r for r in ctx.runs() if r.slot == "eod" and r.universe.exists()), None)
        return read(str(eod.universe)) if eod else pd.DataFrame(columns=["ticker"])

    def add_group(body: dict, t: str, timeframe: str, until: dt.date | None) -> None:
        """The industry under the price, on the bars shown."""
        pane = next((p for p in body["panes"] if p["id"] == "grp"), None)
        if pane is None:
            return
        try:
            name, frame = groups.line(ctx.root(), snapshot(), t)
        except groups.Waiting:
            pane |= {"waiting": True, "error": "Fetching the industry's bars, half a minute…"}
            return
        if not name or frame.empty:
            pane["error"] = "No group to show for this stock."
            return
        pane["name"] = name
        if until:
            frame = frame[frame["session_date"] <= until]
        times = [c["time"] for c in body["candles"]]
        points = chart_view.compare_points(times, frame, timeframe)
        at = {p["time"]: round(p["value"], 2) for p in points}
        pane["values"] = [at.get(x) for x in times]

    def study_minutes(t: str, day: dt.date | None) -> pd.DataFrame:
        """Without keys: the minute study's newest day of this stock, up to `day`."""
        days = chart_view.minute_days(chart_view.minute_index(ctx.root()), t)
        found = next((d for d in days if day is None or d <= day), None)
        return chart_view.minute_bars(ctx.root(), t, found) if found else pd.DataFrame()

    def minute_chart(
        t: str, timeframe: str, ext: bool, day: dt.date | None, lines: list[str], levels: bool,
        formula: str, panes: list[str], other: str | None,
    ) -> tuple[dict, dict]:  # fmt: skip
        frame, schedule = live_chart.FRAMES[timeframe], ctx.cfg().schedule

        def bars_of(ticker: str) -> pd.DataFrame:
            if not live.on:
                raw = study_minutes(ticker, day)
            else:
                with alpaca_errors():
                    raw = live.minutes(schedule, ticker, frame, day)
            return live_chart.candles(raw, frame.every, ext)

        data = bars_of(t)
        prev = None
        if len(data):
            last = data["session_date"].iloc[-1].date()
            prev = chart_view.prior_close(replay_frame("eod", t, "2y"), last)
        shown = (
            chart_view.levels_for(ctx.root(), ctx.runs(), ctx.cfg(), t, read) if levels else None
        )
        body = chart_view.minute_payload(
            data, timeframe, lines=lines, levels=shown, prev_close=prev, formula=formula,
            panes=panes, bench=bars_of("QQQ") if "rs" in panes else None,
        )  # fmt: skip
        if other:
            add_compare(body, other, bars_of(other), timeframe)
        for pane in body["panes"]:
            if pane["id"] == "grp":
                pane["error"] = "Only on day, week and month bars."
        if not live.on:
            return body, idle_state(chart_view.STUDY_DAY if len(data) else chart_view.NO_MINUTES)
        state = live_state()
        return body, state | ({"poll": None} if day else {})

    def answer(
        t: str, period: str, timeframe: str, body: dict, marks: pd.DataFrame, quick: dict,
        replay: dict | None, state: dict,
    ) -> dict:  # fmt: skip
        eod = next((r for r in ctx.runs() if r.slot == "eod" and r.universe.exists()), None)
        exchange = ctx.exchanges(str(eod.universe)).get(t) if eod else None
        saved = marks.to_dict("records") if len(marks) else []
        # scalar(): saved marks and bars come from parquet (numpy numbers)
        return scalar(
            body
            | {
                "ticker": t,
                "period": period,
                "timeframe": timeframe,
                "replay": replay,
                "live": state,
                "quick_anchors": {k: scalar(v) for k, v in quick.items()},
                "marks": [
                    {
                        k: scalar(m.get(k))
                        for k in (
                            "mark_id",
                            "kind",
                            "label",
                            "x0",
                            "y0",
                            "x1",
                            "y1",
                            "extend",
                            "anchor",
                        )
                    }
                    for m in saved
                    if m["kind"] != "shape"
                ],  # fmt: skip
                "dates": [c["time"] for c in body["candles"]][-504:][::-1],
                "tradingview": board_data.tradingview_url(t, exchange),
                "note": CHART_NOTE,
            }
        )

    @app.post("/api/chart/{ticker}/lines")
    def add_line(ticker: str, line: LineIn) -> dict:
        if line.x0 == line.x1 or not (line.y0 > 0 and line.y1 > 0):
            raise HTTPException(400, "A line needs two different days and prices above 0.")
        mark_id = chart_marks.add_line(
            ctx.root(), _ticker(ticker), line.x0, line.y0, line.x1, line.y1, line.label,
            line.extend,
        )  # fmt: skip
        return {"mark_id": mark_id}

    def mark_of(t: str, mark_id: str) -> dict:
        marks = chart_marks.current(ctx.root(), t)
        found = marks[marks["mark_id"] == mark_id] if len(marks) else marks
        if not len(found):
            raise HTTPException(404, "No such drawing on this stock.")
        return found.iloc[0].to_dict()

    @app.put("/api/chart/{ticker}/lines/{mark_id}")
    def move_line(ticker: str, mark_id: str, line: LineIn) -> dict:
        """Move a line's ends (it keeps its name and extension)."""
        t = _ticker(ticker)
        old = mark_of(t, mark_id)
        if old.get("kind") != "line" or line.x0 == line.x1:
            raise HTTPException(400, "Not a line, or both ends on one day.")
        points = line.model_dump()
        return {"mark_id": chart_marks.move(ctx.root(), t, mark_id, points, old, False)}

    @app.get("/api/chart/{ticker}/earnings")
    def earnings(ticker: str, period: str = Query("2y", pattern="^(2y|10y)$")) -> list[dict]:
        """The stock's earnings days with what it did on them (`stock_facts.earnings`)."""
        t = _ticker(ticker)
        bars = replay_frame("eod", t, period)
        return scalar(stock_facts.earnings(ctx.root(), t, bars, snapshot()))

    # --- the drawing tools: every drawing on the stock, saved under an id the chart makes

    @app.get("/api/chart/{ticker}/drawings")
    def drawings(ticker: str) -> list[dict]:
        return chart_marks.drawings(ctx.root(), _ticker(ticker))

    @app.put("/api/chart/{ticker}/drawings/{mark_id}")
    def save_drawing(ticker: str, mark_id: str, body: DrawingIn) -> dict:
        """A new drawing, a changed one, or (undo) one that was deleted."""
        try:
            chart_marks.save_drawing(
                ctx.root(), _ticker(ticker), mark_id, body.tool,
                [(p.time, p.price) for p in body.points], body.colour, body.extend, body.label,
            )  # fmt: skip
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        points = [[p.time, p.price] for p in body.points]
        return {"mark_id": mark_id, "alerts": alerts_follow(mark_id, points, body.last)}

    def alerts_follow(mark_id: str, points: list | None, last: float | None = None) -> int:
        """An alert on this line goes with it, or ends with it; how many there were."""
        schedule = ctx.cfg().schedule
        day = clock.ny_time(schedule, dt.datetime.now(dt.UTC)).date()
        if not clock.is_session(schedule, day):
            day = clock.next_session(schedule, day)
        return alerts.follow(ctx.root(), mark_id, points, schedule, day, last)

    @app.post("/api/chart/{ticker}/anchors")
    def add_anchor(ticker: str, anchor: AnchorIn) -> dict:
        return {"mark_id": chart_marks.add_anchor(ctx.root(), _ticker(ticker), anchor.day,
                                                  anchor.label)}  # fmt: skip

    @app.delete("/api/chart/{ticker}/marks/{mark_id}")
    def remove_mark(ticker: str, mark_id: str) -> dict:
        mark_of(_ticker(ticker), mark_id)
        chart_marks.remove(ctx.root(), mark_id)
        return {"removed": mark_id, "alerts": alerts_follow(mark_id, None)}

    # --- the stock's notes (all of them, with edit and delete) and tagged daily notes

    @app.get("/api/chart/{ticker}/notes")
    def chart_notes(ticker: str) -> dict:
        t = _ticker(ticker)
        notes = stock_notes.current(ctx.root(), t)
        rows = []
        for n in notes.to_dict("records") if len(notes) else []:
            created, saved = n.get("created_ts"), n.get("saved_ts")
            rows.append(
                {
                    "note_id": n["note_id"],
                    "note_date": scalar(n["note_date"]),
                    "text": n["text"],
                    "price": scalar(n.get("price")),
                    "written": scalar(pd.Timestamp(created).date())
                    if created is not None
                    else None,
                    "edited": scalar(pd.Timestamp(saved).date())
                    if saved is not None and created is not None and saved != created
                    else None,
                }
            )
        tagged = daily_notes.current(ctx.root(), t)
        days = [
            {
                "note_date": scalar(n["note_date"]),
                "text": n["text"],
                "also": [x for x in n["tag_list"] if x != t],
            }
            for n in (tagged.to_dict("records") if len(tagged) else [])
        ]
        return {"notes": rows, "daily": days}

    @app.post("/api/chart/{ticker}/notes")
    def chart_note_add(ticker: str, body: NoteIn) -> dict:
        if not body.text.strip():
            raise HTTPException(400, "The note is empty.")
        note_id = stock_notes.add(ctx.root(), _ticker(ticker), body.text, body.day, body.price)
        return chart_notes(ticker) | {"note_id": note_id}

    def note_known(t: str, note_id: str) -> None:
        notes = stock_notes.current(ctx.root(), t)
        if not len(notes) or note_id not in set(notes["note_id"]):
            raise HTTPException(404, "No such note on this stock.")

    @app.put("/api/chart/{ticker}/notes/{note_id}")
    def chart_note_edit(ticker: str, note_id: str, body: NoteIn) -> dict:
        t = _ticker(ticker)
        note_known(t, note_id)
        if not body.text.strip():
            raise HTTPException(400, "The note is empty.")
        stock_notes.edit(ctx.root(), note_id, t, body.text, body.day or dt.date.today())
        return chart_notes(ticker)

    @app.delete("/api/chart/{ticker}/notes/{note_id}")
    def chart_note_remove(ticker: str, note_id: str) -> dict:
        t = _ticker(ticker)
        note_known(t, note_id)
        stock_notes.remove(ctx.root(), note_id)
        return chart_notes(ticker)

    # --- the stock panel: facts for any stock, and its last quarters

    @app.get("/api/chart/{ticker}/facts")
    def chart_facts(ticker: str) -> dict:
        return stock_facts.facts(ctx.root(), snapshot(), _ticker(ticker))

    @app.get("/api/chart/{ticker}/group")
    def chart_group(ticker: str) -> dict:
        """The stock's industry and how it stands in it (`groups.table`)."""
        return groups.table(snapshot(), _ticker(ticker))

    @app.get("/api/chart/{ticker}/news")
    def chart_news(ticker: str, day: dt.date | None = None, until: dt.date | None = None) -> dict:
        """Headlines on the stock from Alpaca: the newest, or behind one day's move."""
        t = _ticker(ticker)
        if not live.on:
            return {"on": False, "rows": []}
        with alpaca_errors():
            return {"on": True, "rows": live.news(ctx.cfg().schedule, t, day, until)}

    @app.get("/api/chart/{ticker}/quarters")
    def chart_quarters(ticker: str) -> dict:
        """The last 8 quarters of EPS and sales as filed with SEC."""
        return stock_facts.quarters(ctx.root(), _ticker(ticker))

    # --- live prices

    @app.get("/api/live")
    def live_quotes(t: str = "") -> dict:
        """The last trade and the change on the last close, for up to 200 stocks. `poll`: ask
        again after so many seconds, null when there are no Alpaca keys."""
        if not live.on:
            return {"on": False, "state": "closed", "at": None, "poll": None, "quotes": {}}
        schedule = ctx.cfg().schedule
        ny = clock.ny_time(schedule, live.now())
        state = live_chart.session_state(schedule, live.now())
        out = {
            "on": True,
            "state": state,
            "at": f"{ny:%H:%M}",
            "poll": live_chart.IDLE_S if state == "closed" else live_chart.POLL_S,
            "quotes": {},
        }
        tickers = my_watchlists.parse_tickers(t)
        if state == "closed" or not tickers:
            return out  # the last close stands
        with alpaca_errors():
            prices = live.prices(tickers)
        before = next(
            (r for r in ctx.runs()
             if r.slot == "eod" and r.session < ny.date() and r.universe.exists()), None,
        )  # fmt: skip
        table = read(str(before.universe)) if before else pd.DataFrame()
        closes = dict(zip(table["ticker"], table["close"], strict=True)) if len(table) else {}
        for ticker, last in prices.items():
            close = closes.get(ticker)
            chg = (last / close - 1) * 100 if close and close == close else None
            out["quotes"][ticker] = {"last": last, "chg_pct": chg}
        return scalar(out)

    @app.get("/api/daily-notes")
    def daily_notes_list(ticker: str | None = None) -> list[dict]:
        notes = daily_notes.current(ctx.root(), ticker)
        return _frame(notes, ["note_id", "note_date", "text", "tags"]) if len(notes) else []
