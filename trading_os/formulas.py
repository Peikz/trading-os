"""Your own formulas in TC2000's notation (Emil, 23 Dec 2026): a small parser and evaluator.

    C > AVGC50 AND V > 2 * AVGV50 AND C >= MAXH20.1

`parse` turns the text into a tree, or raises `FormulaError` with a message in plain words;
`evaluate` works it out for every bar of every stock at once. Only the names below exist, so
nothing else can run. Offsets look back over the stock's own bars, never ahead.

A yes/no value is -1 for true and 0 for false, as TC2000 documents. NaN is "unknown" (not enough
history): it never counts as true, and NOT of unknown stays unknown.

A formula gives a list to look at: no grade, no push (docs/superpowers/specs/2026-12-23-*).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

MAX_LENGTH = 1000
MAX_BARS = 500
MAX_DEPTH = 40
FIELDS = {"O": "open", "H": "high", "L": "low", "C": "close", "V": "volume"}


class FormulaError(ValueError):
    """What is wrong with a formula, in plain words; `at` is the character it is about."""

    def __init__(self, message: str, at: int = 0) -> None:
        super().__init__(message)
        self.at = at


@dataclass(frozen=True)
class Node:
    """One step: `op` applied to `args`, with whole-number `params` (bars)."""

    op: str
    args: tuple[Node, ...] = ()
    params: tuple[float, ...] = ()
    yes_no: bool = False


@dataclass
class Panel:
    """Daily bars as arrays (bars x stocks), every stock's newest bar in the last row, so an
    offset counts the stock's own bars. Rows before a stock's first bar are NaN."""

    tickers: list[str]
    data: dict[str, np.ndarray]
    memo: dict[Node, np.ndarray] = field(default_factory=dict)

    @property
    def shape(self) -> tuple[int, int]:
        return self.data["close"].shape


# --- the arithmetic (every function takes and returns bars x stocks arrays) -------------------


def _back(x: np.ndarray, n: int) -> np.ndarray:
    """The value `n` bars ago."""
    if n == 0:
        return x
    out = np.full_like(x, np.nan)
    if n < len(x):
        out[n:] = x[:-n]
    return out


def _roll(x: np.ndarray, n: int):
    return pd.DataFrame(x).rolling(n, min_periods=n)


def _mean(x: np.ndarray, n: int) -> np.ndarray:
    return x if n == 1 else _roll(x, n).mean().to_numpy()


def _ema(x: np.ndarray, n: int, wilder: bool = False) -> np.ndarray:
    """Exponential average from the first bar on; empty until it has `n` bars."""
    alpha = 1 / n if wilder else 2 / (n + 1)
    return pd.DataFrame(x).ewm(alpha=alpha, adjust=False, min_periods=n).mean().to_numpy()


def _divide(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    with np.errstate(divide="ignore", invalid="ignore"):
        out = a / b
    return np.where(np.isfinite(out), out, np.nan)


def _yes(where: np.ndarray, *known_from: np.ndarray) -> np.ndarray:
    """-1 / 0 from a mask, NaN where any input is unknown."""
    out = np.where(where, -1.0, 0.0)
    for x in known_from:
        out = np.where(np.isnan(x), np.nan, out)
    return out


def _rsi(c: np.ndarray, n: int, wilder: bool) -> np.ndarray:
    move = c - _back(c, 1)
    up = np.where(np.isnan(move), np.nan, np.maximum(move, 0))
    down = np.where(np.isnan(move), np.nan, np.maximum(-move, 0))
    if wilder:
        gain, loss = _ema(up, n, wilder=True), _ema(down, n, wilder=True)
    else:
        gain, loss = _mean(up, n), _mean(down, n)
    total = gain + loss
    # No move at all in the window: neither strong nor weak
    return np.where(total == 0, 50.0, _divide(100 * gain, total))


def _stoc(p: Panel, n: int) -> np.ndarray:
    low = _roll(p.data["low"], n).min().to_numpy()
    high = _roll(p.data["high"], n).max().to_numpy()
    return _divide(100 * (p.data["close"] - low), high - low)


def _atr(p: Panel, n: int) -> np.ndarray:
    h, low, before = p.data["high"], p.data["low"], _back(p.data["close"], 1)
    true_range = np.maximum(h - low, np.maximum(np.abs(h - before), np.abs(low - before)))
    return _mean(true_range, n)


def _since_true(b: np.ndarray, n: int) -> np.ndarray:
    """Bars since `b` was last true within `n` bars: 0 = this bar, -1 = not in them."""
    row = np.arange(len(b), dtype=float)[:, None]
    last = np.where((b != 0) & ~np.isnan(b), row, np.nan)
    last = pd.DataFrame(last).ffill().to_numpy()
    gap = row - last
    return np.where(gap < n, gap, -1.0)


def _in_row(b: np.ndarray, n: int) -> np.ndarray:
    """How many bars in a row up to this one `b` was true, at most `n`."""
    row = np.arange(len(b), dtype=float)[:, None]
    stop = np.where((b != 0) & ~np.isnan(b), np.nan, row)
    stop = pd.DataFrame(stop).ffill().fillna(-1).to_numpy()
    return np.minimum(row - stop, n)


def _logic(op: str, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """AND / OR / XOR and their negations. Unknown stays unknown unless the other side settles
    it (false AND anything is false; true OR anything is true)."""
    unknown_a, unknown_b = np.isnan(a), np.isnan(b)
    true_a, true_b = (a != 0) & ~unknown_a, (b != 0) & ~unknown_b
    if op in ("AND", "NAND"):
        out = np.where(true_a & true_b, -1.0, 0.0)
        false = (~true_a & ~unknown_a) | (~true_b & ~unknown_b)
        out = np.where((unknown_a | unknown_b) & ~false, np.nan, out)
    elif op in ("OR", "NOR"):
        out = np.where(true_a | true_b, -1.0, 0.0)
        out = np.where((unknown_a | unknown_b) & ~(true_a | true_b), np.nan, out)
    else:
        out = _yes(true_a != true_b, a, b)
    return -1.0 - out if op in ("NAND", "NOR", "XNOR") else out


COMPARE: dict[str, Callable] = {
    ">": np.greater, ">=": np.greater_equal, "<": np.less, "<=": np.less_equal,
    "=": np.equal, "<>": np.not_equal,
}  # fmt: skip


def _math(op: str, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    if op == "+":
        return a + b
    if op == "-":
        return a - b
    if op == "*":
        return a * b
    if op == "/":
        return _divide(a, b)
    if op == "\\":
        return np.trunc(_divide(np.trunc(a), np.trunc(b)))
    with np.errstate(all="ignore"):
        out = np.fmod(a, b) if op == "MOD" else np.power(a, b)
    return np.where(np.isfinite(out), out, np.nan)


ONE = {
    "ABS": np.abs,
    "SGN": np.sign,
    "SQR": np.sqrt,
    "LOG": np.log,
    "CLG": np.log10,
    "EXP": np.exp,
}


def evaluate(node: Node, panel: Panel) -> np.ndarray:
    """The formula's value for every bar and stock (each repeated part worked out once)."""
    if node in panel.memo:
        return panel.memo[node]
    out = _evaluate(node, panel)
    panel.memo[node] = out
    return out


def _evaluate(node: Node, p: Panel) -> np.ndarray:
    op = node.op
    if op == "number":
        return np.broadcast_to(np.float64(node.params[0]), p.shape)  # no memory per bar
    if op == "field":
        return p.data[list(FIELDS.values())[int(node.params[0])]]
    a = [evaluate(x, p) for x in node.args]
    n = [int(x) for x in node.params]
    if op == "back":
        return _back(a[0], n[0])
    if op in COMPARE:
        with np.errstate(invalid="ignore"):
            return _yes(COMPARE[op](a[0], a[1]), a[0], a[1])
    if op in LOGIC:
        return _logic(op, a[0], a[1])
    if op == "NOT":
        return _yes(a[0] == 0, a[0])
    if op == "negate":
        return -a[0]
    if op in ("+", "-", "*", "/", "\\", "MOD", "^"):
        return _math(op, a[0], a[1])
    if op in ONE:
        with np.errstate(all="ignore"):
            out = ONE[op](a[0])
        return np.where(np.isfinite(out), out, np.nan)
    if op == "IIF":
        return np.where(np.isnan(a[0]), np.nan, np.where(a[0] != 0, a[1], a[2]))
    if op in ("GREATEST", "LEAST"):
        pick = np.maximum if op == "GREATEST" else np.minimum
        out = a[0]
        for x in a[1:]:
            out = pick(out, x)
        return out
    if op in ("XUP", "XDOWN"):
        was_a, was_b = _back(a[0], n[0]), _back(a[1], n[0])
        with np.errstate(invalid="ignore"):
            if op == "XUP":
                crossed = (a[0] >= a[1]) & (was_a < was_b)
            else:
                crossed = (a[0] <= a[1]) & (was_a > was_b)
        return _yes(crossed, a[0], a[1], was_a, was_b)
    if op == "AVG":
        return _mean(a[0], n[0])
    if op == "XAVG":
        return _ema(a[0], n[0])
    if op == "SUM":
        return _roll(a[0], n[0]).sum().to_numpy()
    if op == "MAX":
        return _roll(a[0], n[0]).max().to_numpy()
    if op == "MIN":
        return _roll(a[0], n[0]).min().to_numpy()
    if op == "COUNTTRUE":
        true = np.where(np.isnan(a[0]), np.nan, a[0] != 0)
        return np.round(_roll(true, n[0]).sum().to_numpy())
    if op == "SINCETRUE":
        return _since_true(a[0], n[0])
    if op == "TRUEINROW":
        return _in_row(a[0], n[0])
    close = p.data["close"]
    if op == "ATR":
        return _atr(p, n[0])
    if op == "RSI":
        return _mean(_rsi(close, n[0], wilder=False), n[1])
    if op == "WRSI":
        return _rsi(close, n[0], wilder=True)
    if op == "STOC":
        return _mean(_stoc(p, n[0]), n[1])
    if op == "MACD":
        return _ema(close, n[0]) - _ema(close, n[1])
    if op == "STDDEV":
        return _roll(close, n[0]).std(ddof=0).to_numpy()
    if op in ("BBTOP", "BBBOT"):
        width = node.params[0] * _roll(close, n[1]).std(ddof=0).to_numpy()
        return _mean(close, n[1]) + (width if op == "BBTOP" else -width)
    raise FormulaError(f"{op} can't be worked out here.")  # pragma: no cover


# --- reading the text ---------------------------------------------------------------------------

LOGIC = ("AND", "NAND", "OR", "NOR", "XOR", "XNOR")
WORDS = (*LOGIC, "NOT", "MOD")
# Of a price or volume: AVGC20.1 or AVG(C, 20, 1)
SERIES = ("XAVG", "AVG", "MAX", "MIN", "SUM")
# On the bars themselves: name -> (parameters, how many must be given, an example)
BUILT_IN = {
    "ATR": (("bars",), 1, "ATR14"),
    "RSI": (("bars", "smoothing"), 1, "RSI14"),
    "WRSI": (("bars",), 1, "WRSI14"),
    "STOC": (("bars", "smoothing"), 1, "STOC14.3"),
    "MACD": (("short", "long"), 2, "MACD12.26"),
    "STDDEV": (("bars",), 1, "STDDEV20"),
    "BBTOP": (("deviations", "bars"), 2, "BBTOP2.20"),
    "BBBOT": (("deviations", "bars"), 2, "BBBOT2.20"),
}
COUNTS = ("COUNTTRUE", "SINCETRUE", "TRUEINROW")
NOT_HERE = {
    **dict.fromkeys(("TSV", "BOP", "MS", "WSTOC"), "is TC2000's own indicator"),
    **dict.fromkeys(
        ("ADX", "DIPLUS", "DIMINUS", "CCI", "OBV", "AROONUP", "AROONDOWN", "HAVG", "FAVG"),
        "isn't built yet",
    ),
}
HINTS = {
    "&&": "Write AND instead of &&.", "||": "Write OR instead of ||.",
    "==": "Write = instead of ==.", "!=": "Write <> instead of !=.",
    "=>": "Write >= instead of =>.", "=<": "Write <= instead of =<.",
    "%": "The % sign isn't used here: write 0.05 for 5%, or 100 * (C / C1 - 1) for a change.",
}  # fmt: skip
TOKEN = re.compile(
    r"\s*(?:(?P<hint>&&|\|\||==|!=|=>|=<|%)|(?P<name>[A-Za-z]+(?:\d+(?:\.\d+)*)?)"
    r"|(?P<number>\d+(?:\.\d*)?|\.\d+)|(?P<sign><>|>=|<=|[-+*/\\^()<>=,]))"
)


@dataclass(frozen=True)
class Token:
    kind: str  # name | number | sign | end
    text: str
    at: int


def _tokens(text: str) -> list[Token]:
    out, at = [], 0
    end = len(text.rstrip())
    while at < end:
        m = TOKEN.match(text, at)
        if m is None:
            at += len(text[at:]) - len(text[at:].lstrip())
            raise FormulaError(f"I don't know the sign {text[at]!r}.", at)
        kind = str(m.lastgroup)
        start = m.start(kind)
        if kind == "hint":
            raise FormulaError(HINTS[m[kind]], start)
        out.append(Token(kind, m[kind].upper(), start))
        at = m.end()
    return [*out, Token("end", "", end)]


def _bars(value: float, at: int, what: str = "bars", least: int = 1) -> int:
    if value != int(value) or not least <= value <= MAX_BARS:
        raise FormulaError(f"The {what} must be a whole number from {least} to {MAX_BARS}.", at)
    return int(value)


def _back_node(node: Node, offset: float, at: int) -> Node:
    n = _bars(offset, at, "bars ago", 0)
    return Node("back", (node,), (n,), node.yes_no) if n else node


class _Parser:
    def __init__(self, text: str) -> None:
        self.tokens = _tokens(text)
        self.i = 0
        self.depth = 0

    @property
    def now(self) -> Token:
        return self.tokens[self.i]

    def take(self, *texts: str) -> Token | None:
        t = self.now
        if t.kind in ("sign", "name") and t.text in texts:
            self.i += 1
            return t
        return None

    def need(self, text: str, after: str) -> None:
        if not self.take(text):
            t = self.now
            found = f"found {t.text}" if t.text else "the formula ends"
            raise FormulaError(f"Expected {text!r} {after}, but {found}.", t.at)

    def whole(self) -> Node:
        node = self.either()
        if self.now.kind != "end":
            t = self.now
            why = "There is one ) too many." if t.text == ")" else f"I didn't expect {t.text} here."
            raise FormulaError(why, t.at)
        return node

    def yes_no(self, node: Node, at: int, where: str) -> Node:
        if not node.yes_no:
            raise FormulaError(
                f"{where} needs a yes/no condition, such as C > O, not just a number.", at
            )
        return node

    def _joined(self, ops: tuple[str, ...], below: Callable[[], Node]) -> Node:
        start = self.now.at
        left = below()
        while t := self.take(*ops):
            at = self.now.at
            right = self.yes_no(below(), at, t.text)
            left = Node(t.text, (self.yes_no(left, start, t.text), right), (), True)
        return left

    def either(self) -> Node:
        self.depth += 1
        if self.depth > MAX_DEPTH:
            raise FormulaError("Too many brackets inside each other.", self.now.at)
        out = self._joined(("XOR", "XNOR"), lambda: self._joined(("OR", "NOR"), self.both))
        self.depth -= 1
        return out

    def both(self) -> Node:
        return self._joined(("AND", "NAND"), self.negated)

    def negated(self) -> Node:
        flips = 0
        while self.take("NOT"):
            flips += 1
        at = self.now.at
        node = self.compared()
        if flips:
            self.yes_no(node, at, "NOT")
        return Node("NOT", (node,), (), True) if flips % 2 else node

    def compared(self) -> Node:
        left = self.sum()
        t = self.take(*COMPARE)
        if not t:
            return left
        node = Node(t.text, (left, self.sum()), (), True)
        if self.now.kind == "sign" and self.now.text in COMPARE:
            raise FormulaError("Compare two things at a time: C > 5 AND C < 10.", self.now.at)
        return node

    def _chain(self, ops: tuple[str, ...], below: Callable[[], Node]) -> Node:
        left = below()
        while t := self.take(*ops):
            left = Node(t.text, (left, below()))
        return left

    def sum(self) -> Node:
        return self._chain(
            ("+", "-"),
            lambda: self._chain(
                ("MOD",), lambda: self._chain(("\\",), lambda: self._chain(("*", "/"), self.signed))
            ),
        )

    def signed(self) -> Node:
        flips = 0
        while t := self.take("-", "+"):
            flips += t.text == "-"
        node = self.power()
        return Node("negate", (node,)) if flips % 2 else node

    def power(self) -> Node:
        left = self.value()
        while self.take("^"):
            flip = bool(self.take("-"))
            right = self.value()
            left = Node("^", (left, Node("negate", (right,)) if flip else right))
        return left

    def value(self) -> Node:
        t = self.now
        self.i += t.kind != "end"
        if t.kind == "number":
            return Node("number", (), (float(t.text),))
        if t.text == "(":
            node = self.either()
            self.need(")", "to close the bracket")
            return node
        if t.kind == "name" and t.text not in WORDS:
            return self.name(t)
        if t.kind == "end":
            raise FormulaError(
                "The formula stops too early: something is missing at the end.", t.at
            )
        raise FormulaError(f"Something is missing before {t.text}.", t.at)

    def arguments(self, name: str) -> list[tuple[Node, int]]:
        out = []
        if self.take(")"):
            return out
        while True:
            at = self.now.at
            out.append((self.either(), at))
            if not self.take(","):
                break
        self.need(")", f"to close {name}(")
        return out

    def name(self, t: Token) -> Node:
        letters = t.text.rstrip("0123456789.")
        given = [float(x) for x in t.text[len(letters) :].split(".") if x]
        if letters in FIELDS:
            return self.price(letters, given, t)
        for name in SERIES:
            if letters.startswith(name) and letters[len(name) :] in FIELDS:
                return self.series(name, letters[len(name) :], given, t)
        if letters in BUILT_IN:
            return self.built_in(letters, given, t)
        if letters in NOT_HERE:
            raise FormulaError(f"{letters} {NOT_HERE[letters]}, so it can't be used.", t.at)
        known = letters in (*SERIES, *COUNTS, *ONE, "IIF", "GREATEST", "LEAST", "XUP", "XDOWN")
        if known and not given and self.take("("):
            return self.function(letters, t)
        if known:
            raise FormulaError(f"{letters} needs brackets: {EXAMPLE[letters]}.", t.at)
        raise FormulaError(f"I don't know {t.text}.", t.at)

    def price(self, letter: str, given: list[float], t: Token) -> Node:
        node = Node("field", (), (list(FIELDS).index(letter),))
        if not given and self.take("("):
            given = [self.constant(*a) for a in self.arguments(letter)]
        if len(given) > 1:
            raise FormulaError(f"{t.text}: write {letter}5 for five bars ago.", t.at)
        return _back_node(node, given[0], t.at) if given else node

    def series(self, name: str, letter: str, given: list[float], t: Token) -> Node:
        if len(given) not in (1, 2):
            raise FormulaError(
                f"{t.text}: write {name}{letter}20 for 20 bars, {name}{letter}20.1 for the same "
                "one bar ago.",
                t.at,
            )
        node = Node(
            name, (Node("field", (), (list(FIELDS).index(letter),)),), (_bars(given[0], t.at),)
        )
        return _back_node(node, given[1], t.at) if len(given) == 2 else node

    def built_in(self, name: str, given: list[float], t: Token) -> Node:
        params, least, example = BUILT_IN[name]
        if not given and self.take("("):
            given = [self.constant(*a) for a in self.arguments(name)]
        if not least <= len(given) <= len(params) + 1:
            raise FormulaError(f"{name} needs its numbers, such as {example}.", t.at)
        offset = given[len(params)] if len(given) > len(params) else 0
        own = given[: len(params)] + [1.0] * (len(params) - len(given))
        for what, x in zip(params, own, strict=True):
            if what == "deviations":
                if not 0 < x <= 10:
                    raise FormulaError("The deviations must be between 0 and 10.", t.at)
            else:
                _bars(x, t.at, what)
        return _back_node(Node(name, (), tuple(own)), offset, t.at)

    def constant(self, node: Node, at: int) -> float:
        if node.op == "number":
            return node.params[0]
        if node.op == "negate" and node.args[0].op == "number":
            raise FormulaError("Bars can't be negative: a formula never looks ahead.", at)
        raise FormulaError("This has to be a plain number.", at)

    def function(self, name: str, t: Token) -> Node:
        args = self.arguments(name)
        nodes = [a for a, _ in args]
        usage = FormulaError(f"{name} is written like this: {EXAMPLE[name]}.", t.at)
        if name in ONE:
            if len(args) != 1:
                raise usage
            return Node(name, (nodes[0],))
        if name in ("GREATEST", "LEAST"):
            if len(args) < 2:
                raise usage
            return Node(name, tuple(nodes))
        if name == "IIF":
            if len(args) != 3:
                raise usage
            self.yes_no(*args[0], name)
            return Node(name, tuple(nodes), (), nodes[1].yes_no and nodes[2].yes_no)
        if name in ("XUP", "XDOWN"):
            if len(args) not in (2, 3):
                raise usage
            n = _bars(self.constant(*args[2]), args[2][1]) if len(args) == 3 else 1
            return Node(name, tuple(nodes[:2]), (n,), True)
        if name in COUNTS:
            if len(args) != 2:
                raise usage
            self.yes_no(*args[0], name)
            return Node(name, (nodes[0],), (_bars(self.constant(*args[1]), args[1][1]),))
        if len(args) not in (2, 3):  # AVG, XAVG, MAX, MIN, SUM
            raise usage
        node = Node(name, (nodes[0],), (_bars(self.constant(*args[1]), args[1][1]),))
        return _back_node(node, self.constant(*args[2]), args[2][1]) if len(args) == 3 else node


def parse(text: str) -> Node:
    """The formula as a tree; FormulaError says what is wrong and where."""
    if not text or not text.strip():
        raise FormulaError("Write a formula first.")
    if len(text) > MAX_LENGTH:
        raise FormulaError(f"The formula is too long (at most {MAX_LENGTH} characters).")
    return _Parser(text).whole()


def parse_condition(text: str) -> Node:
    """A yes/no formula (a filter, or marks on the chart)."""
    node = parse(text)
    if not node.yes_no:
        raise FormulaError(
            "This gives a number, not yes or no. Compare it with something, such as > 5."
        )
    return node


# --- help: shown beside the box ---------------------------------------------------------------

EXAMPLE = {
    "XAVG": "XAVG(C, 20)", "AVG": "AVG(C, 20)", "MAX": "MAX(H, 20)", "MIN": "MIN(L, 20)",
    "SUM": "SUM(V, 5)", "COUNTTRUE": "CountTrue(C > C1, 10)",
    "SINCETRUE": "SinceTrue(C > C1, 10)", "TRUEINROW": "TrueInRow(C > C1, 10)",
    "ABS": "ABS(C - O)", "SGN": "SGN(C - O)", "SQR": "SQR(C)", "LOG": "LOG(C)", "CLG": "CLG(C)",
    "EXP": "EXP(1)", "IIF": "IIF(C > O, 1, 0)", "GREATEST": "GREATEST(C, O)",
    "LEAST": "LEAST(C, O)", "XUP": "XUP(C, AVGC50)", "XDOWN": "XDOWN(C, AVGC50)",
}  # fmt: skip
EXAMPLES = [
    {"name": "New 20-day high on twice normal volume",
     "text": "C > AVGC50 AND V > 2 * AVGV50 AND C >= MAXH20.1"},
    {"name": "Crossed above the 50-day line today", "text": "XUP(C, AVGC50)"},
    {"name": "Up 10% or more on a day in the last 5",
     "text": "CountTrue(C / C1 >= 1.1, 5) >= 1"},
    {"name": "Inside day", "text": "H < H1 AND L > L1"},
    {"name": "10-day line above the 20, above the 50",
     "text": "AVGC10 > AVGC20 AND AVGC20 > AVGC50"},
    {"name": "Change over 5 days, in %", "text": "100 * (C / C5 - 1)"},
    {"name": "Average daily range over 20 days, in %", "text": "100 * (AVG(H / L, 20) - 1)"},
    {"name": "Distance from the 50-day line, in %", "text": "100 * (C / AVGC50 - 1)"},
]  # fmt: skip
WORDS_HELP = [
    ["C  O  H  L  V", "Close, open, high, low and volume (in single shares)"],
    ["C1  V5", "One bar ago, five bars ago"],
    ["AVGC50  XAVGC20", "Simple and exponential average"],
    ["MAXH20.1  MINL20.1", "Highest high and lowest low of 20 bars, up to one bar ago"],
    ["ATR14  RSI14  WRSI14  STOC14.3  MACD12.26  STDDEV20  BBTOP2.20  BBBOT2.20", "Indicators"],
    ["XUP(C, AVGC50)  XDOWN(C, AVGC50)", "Crossed above, crossed below"],
    ["CountTrue(C > C1, 10)", "On how many of the last 10 bars it was true"],
    ["TrueInRow(C > C1, 10)  SinceTrue(C > C1, 10)", "Bars in a row; bars since it was true"],
    ["IIF(C > O, 1, 0)", "If, then, else"],
    ["AND  OR  NOT  ( )", "Combine conditions"],
]
