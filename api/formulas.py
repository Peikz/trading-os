"""Your own formulas (`trading_os.formulas`): the help beside the box, a check while you type, and
every stock's value for the Screener. Nothing is written here."""

from __future__ import annotations

import threading
from typing import Any

import pandas as pd
from fastapi import FastAPI

from api.pages import Context
from trading_os import clock, formula_bars, formulas

KEEP = 24  # formulas whose results stay in memory, until the bars change


class Values:
    """Every stock's newest value per formula. The bars are read once and kept until a new bars
    file or EOD run arrives."""

    def __init__(self, ctx: Context) -> None:
        self.ctx = ctx
        self.lock = threading.Lock()  # the first formula of the day reads the bars, once
        self.key: Any = None
        self.panel: formulas.Panel | None = None
        self.missing = 0
        self.done: dict[formulas.Node, pd.Series] = {}

    def _load(self) -> formulas.Panel:
        runs = [r for r in self.ctx.runs() if r.slot == "eod" and r.universe.exists()]
        eod = runs[0]
        paths = formula_bars.files(self.ctx.root())
        key = (str(eod.universe), eod.universe.stat().st_mtime_ns, *sorted(p.name for p in paths))
        if self.panel is None or key != self.key:
            bars = formula_bars.read(paths, self.ctx.table(eod.universe)["ticker"].astype(str))
            newest = bars["session_date"].max().date() if len(bars) else None
            # The newest run of each session the bars file doesn't have yet, a week at most
            later = {}
            for run in runs[:10]:
                if run.session not in later and (newest is None or run.session > newest):
                    later[run.session] = self.ctx.table(run.universe)
            bars = formula_bars.add_snapshots(bars, later, eod.session)
            have = set(bars["session_date"].dt.date.unique()) if len(bars) else set()
            recent = clock.sessions_back(self.ctx.cfg().schedule, eod.session, 10)
            self.missing = sum(d not in have for d in recent)
            self.panel, self.key, self.done = formula_bars.panel(bars), key, {}
        return self.panel

    def of(self, node: formulas.Node) -> pd.Series:
        with self.lock:
            panel = self._load()
            if node not in self.done:
                if len(self.done) >= KEEP:
                    self.done.clear()
                self.done[node] = formula_bars.newest(node, panel)
            return self.done[node]

    def note(self, stocks: pd.Series, nodes: list[formulas.Node]) -> str | None:
        """What a formula could not see, in words; None when nothing is missing."""
        unknown = pd.Series(False, index=stocks.index)
        for node in nodes:
            unknown |= stocks.map(self.of(node)).isna()
        parts = []
        if unknown.any():
            n = int(unknown.sum())
            parts.append(f"{n} {'stock has' if n == 1 else 'stocks have'} too little price history")
        if self.missing:
            days = "day is" if self.missing == 1 else "days are"
            parts.append(f"{self.missing} of the last 10 trading {days} missing from the prices")
        return "; ".join(parts) or None


def register(app: FastAPI, ctx: Context) -> Values:
    @app.get("/api/formula/help")
    def formula_help() -> dict:
        """Examples to click and the words a formula knows."""
        examples = [e | {"yes_no": formulas.parse(e["text"]).yes_no} for e in formulas.EXAMPLES]
        return {"examples": examples, "words": formulas.WORDS_HELP}

    @app.get("/api/formula/check")
    def formula_check(text: str = "") -> dict:
        """Whether a formula can be read, what it gives (yes/no or a number), or what is wrong."""
        try:
            node = formulas.parse(text)
        except formulas.FormulaError as exc:
            return {"ok": False, "yes_no": False, "message": str(exc), "at": exc.at}
        return {"ok": True, "yes_no": node.yes_no, "message": None, "at": None}

    return Values(ctx)
