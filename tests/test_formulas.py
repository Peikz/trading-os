"""Formulas in TC2000's notation (`trading_os/formulas.py`, `formula_bars.py`): every function
against a hand-computed value, the reading order, unknown values, the plain error messages, and
how the bars are arranged. Synthetic numbers and tickers only."""

import datetime as dt
import math

import numpy as np
import pandas as pd
import pytest

from trading_os import formula_bars, formulas

CLOSE = [10, 11, 12, 11, 13, 14]
OPEN = [10, 10, 11, 12, 11, 13]
HIGH = [11, 12, 13, 12, 14, 15]
LOW = [9, 10, 11, 10, 11, 12]
VOLUME = [100, 200, 300, 400, 500, 600]


def bars() -> pd.DataFrame:
    return pd.DataFrame(
        {"open": OPEN, "high": HIGH, "low": LOW, "close": CLOSE, "volume": VOLUME}, dtype=float
    )


def value(text: str, at: int = -1) -> float:
    return formula_bars.on_chart(formulas.parse(text), bars())[at]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("C", 14), ("c1", 13), ("C(2)", 11), ("V5", 100), ("C0", 14), (" h ", 15),
        # averages: (11+13+14)/3; one bar ago (12+11+13)/3
        ("AVGC3", 38 / 3), ("AVGC3.1", 12), ("AVG(C, 3, 1)", 12), ("AVGV2", 550),
        ("AVG(C / O, 2)", (13 / 11 + 14 / 13) / 2),
        # exponential, alpha 1/2: 10, 10.5, 11.25, 11.125, 12.0625, 13.03125
        ("XAVGC3", 13.03125), ("XAVGC3.1", 12.0625),
        ("MAXH3", 15), ("MAXH3.1", 14), ("MINL3.1", 10), ("MAX(C, 2)", 14), ("SUM(V, 2)", 1100),
        # RSI over the last 4 moves (+1, -1, +2, +1): up 4, down 1
        ("RSI4", 80), ("RSI(4)", 80),
        # one bar ago the moves were +1, +1, -1, +2: also 80, so the 2-bar average is 80
        ("RSI4.2", 80), ("RSI4.1.1", 80),
        # Wilder, 2 bars: up .5*prev+.5*x: 1, 1, .5, 1.25, 1.125; down 0, 0, .5, .25, .125
        ("WRSI2", 90),
        # range of 3 bars: low 10, high 15; before that low 10, high 14
        ("STOC3", 80), ("STOC3.1.1", 75), ("STOC3.2", 77.5),
        # true ranges of the last two bars: max(3, |14-11|, |11-11|)=3 and max(3, 2, 1)=3
        ("ATR2", 3), ("ATR1.3", 2),
        # 2-bar EMA less the 3-bar EMA; 2-bar: 10, 10.6667, 11.5556, 11.1852, 12.3951, 13.4650
        ("MACD2.3", 13.465020576131687 - 13.03125),
        ("STDDEV2", 0.5), ("BBTOP2.2", 14.5), ("BBBOT2.2", 12.5), ("BBTOP(1.5, 2)", 14.25),
        ("100 * (C / C5 - 1)", 40), ("ABS(C1 - C)", 1), ("SGN(O - C)", -1), ("SQR(V1 - 100)", 20),
        ("LOG(EXP(2))", 2), ("CLG(V5)", 2), ("GREATEST(C, O, 20)", 20), ("LEAST(C, O)", 13),
        ("IIF(C > O, 5, 6)", 5), ("IIF(C < O, 5, 6)", 6),
        ("CountTrue(C > C1, 5)", 4), ("TrueInRow(C > C1, 5)", 2), ("SinceTrue(C < C1, 5)", 2),
        ("SinceTrue(C < C1, 2)", -1), ("TrueInRow(C > C1, 1)", 1),
    ],
)  # fmt: skip
def test_a_value_by_hand(text, expected):
    assert value(text) == pytest.approx(expected)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2 + 3 * 4", 14), ("(2 + 3) * 4", 20), ("10 - 4 - 3", 3), ("2 ^ 3 ^ 2", 64),
        ("-2 ^ 2", -4), ("2 ^ -1", 0.5), ("7 \\ 2", 3), ("7 MOD 4", 3), ("--3", 3),
        (".5 + 1.", 1.5),
        ("C > O", -1), ("C < O", 0), ("ABS(C > O)", 1),  # TC2000: true is -1
        ("C > 100 AND C > 1 OR C > 1", -1),  # AND before OR
        ("C > 1 OR C > 1 AND C > 100", -1),
        ("NOT C > 100", -1), ("NOT(C > 1)", 0), ("NOT NOT C > 1", -1),
        ("C > 1 XOR O > 1", 0), ("C > 1 NAND O > 1", 0), ("C > 1 NOR O > 1", 0),
        ("C > 1 XNOR O > 1", -1), ("C = 14", -1), ("C <> 14", 0), ("C >= 14 AND C <= 14", -1),
    ],
)  # fmt: skip
def test_signs_words_and_their_order(text, expected):
    assert value(text) == pytest.approx(expected)


def test_crossing_is_below_before_and_at_or_above_now():
    # close against 12: 10 11 12 11 13 14
    up = formula_bars.on_chart(formulas.parse("XUP(C, 12)"), bars())
    assert math.isnan(up[0])
    assert list(up[1:]) == [0, -1, 0, -1, 0]
    down = formula_bars.on_chart(formulas.parse("XDOWN(C, 11)"), bars())
    assert list(down[1:]) == [0, 0, -1, 0, 0]
    assert value("XUP(C, 12, 2)") == -1  # 11 two bars ago, 14 now... 11 < 12 <= 14
    assert value("XUP(C, 12, 3)") == 0  # 12 three bars ago was not below 12


def test_unknown_is_never_true():
    for text in ("C > AVGC50", "NOT C > AVGC50", "C > 1 AND C > AVGC50", "C / (C - C) > 1"):
        assert math.isnan(value(text)), text
    assert value("C > 1 OR C > AVGC50") == -1  # settled by the known side
    assert value("C < 1 AND C > AVGC50") == 0
    assert math.isnan(value("AVGC3", 1)) and value("AVGC3", 2) == 11
    assert math.isnan(value("SQR(0 - C)"))


@pytest.mark.parametrize(
    ("text", "words"),
    [
        ("", "Write a formula"), ("C >", "stops too early"), ("(C > O", "close the bracket"),
        ("C > O)", "too many"), ("C == O", "= instead of =="), ("C > O && V > 1", "AND instead"),
        ("C > 5%", "0.05 for 5%"), ("PRICE > 5", "don't know PRICE"), ("TSV18 > 0", "TC2000's own"),
        ("ADX14 > 20", "isn't built"), ("AVGC > 5", "AVGC20 for 20 bars"), ("C-1.5.2 > 1", ""),
        ("C(-1) > 5", "never looks ahead"), ("AVG(C, -5)", "never looks ahead"),
        ("AVGC0", "from 1 to 500"), ("AVGC9999", "from 1 to 500"), ("RSI > 50", "RSI14"),
        ("1 < C < 5", "two things at a time"), ("C AND V > 1", "needs a yes/no condition"),
        ("NOT C", "needs a yes/no condition"), ("IIF(C, 1, 2)", "needs a yes/no condition"),
        ("CountTrue(C > 1)", "CountTrue(C > C1, 10)"), ("C # 1", "don't know the sign"),
        ("AVG(C, V)", "plain number"), ("BBTOP99.20", "between 0 and 10"), ("ABS C", "brackets"),
        ("(" * 200 + "C" + ")" * 200, "Too many brackets"), ("C + " * 400 + "C", "too long"),
        ("__import__('os')", "don't know"), ("C.close", "don't know"), ("AND C > 1", "missing"),
    ],
)  # fmt: skip
def test_mistakes_are_said_in_plain_words(text, words):
    with pytest.raises(formulas.FormulaError) as err:
        formulas.parse(text)
    assert words in str(err.value)
    assert 0 <= err.value.at <= len(text)


def test_a_filter_must_be_a_yes_no_formula():
    assert formulas.parse_condition("C > O").yes_no
    assert formulas.parse_condition("IIF(C > 5, V > 1, V > 2)").yes_no
    with pytest.raises(formulas.FormulaError, match="gives a number"):
        formulas.parse_condition("C - O")


def test_every_example_in_the_help_can_be_read():
    for text in [e["text"] for e in formulas.EXAMPLES] + list(formulas.EXAMPLE.values()):
        formulas.parse(text)


# --- the bars ---------------------------------------------------------------------------------

DAYS = [dt.date(2026, 3, d) for d in (2, 3, 4, 5, 6)]


def long(ticker: str, closes: dict[int, float], volume: float = 100) -> pd.DataFrame:
    """Bars on DAYS[i] for each i in `closes`."""
    rows = [
        {"ticker": ticker, "session_date": pd.Timestamp(DAYS[i]), "open": c, "high": c, "low": c,
         "close": c, "volume": volume}
        for i, c in closes.items()
    ]  # fmt: skip
    return pd.DataFrame(rows)


def test_offsets_count_the_stocks_own_bars_and_a_halted_stock_is_left_out():
    data = pd.concat([
        long("QQXA", {0: 1, 1: 2, 2: 3, 3: 4}),
        long("QQXB", {0: 5, 3: 6}),  # did not trade on two days
        long("QQXC", {0: 7, 1: 8}),  # no bar on the newest day
    ])  # fmt: skip
    p = formula_bars.panel(data)
    assert p.tickers == ["QQXA", "QQXB"]
    assert formula_bars.newest(formulas.parse("C1"), p).to_dict() == {"QQXA": 3, "QQXB": 5}
    three = formula_bars.newest(formulas.parse("AVGC3"), p)
    assert three["QQXA"] == 3 and math.isnan(three["QQXB"])


def test_newer_snapshots_are_added_and_a_split_that_day_is_rescaled():
    old = pd.concat([long("QQXA", {0: 100, 1: 110}), long("QQXB", {0: 10, 1: 10})])
    snap = pd.DataFrame({
        "ticker": ["QQXA", "QQXB"], "open": [55.0, 10], "high": [57.0, 11], "low": [54.0, 9],
        "close": [56.0, 10.5], "volume": [900.0, 50], "prev_close": [55.0, 10.0],
    })  # fmt: skip
    out = formula_bars.add_snapshots(old, {DAYS[2]: snap, DAYS[3]: snap}, DAYS[2])
    p = formula_bars.panel(out)
    assert p.shape == (3, 2)  # DAYS[3] is after the Screener's session
    assert formula_bars.newest(formulas.parse("C2"), p).to_dict() == {"QQXA": 50, "QQXB": 10}
    assert formula_bars.newest(formulas.parse("V1"), p).to_dict() == {"QQXA": 200, "QQXB": 100}
    assert old["close"].tolist() == [100, 110, 10, 10]  # the caller's bars are untouched
    # A bar the file already has is kept; later bars than the session are dropped
    assert len(formula_bars.add_snapshots(old, {DAYS[1]: snap}, DAYS[0])) == 2


def test_chunks_give_the_same_as_one_piece(monkeypatch):
    rng = np.random.default_rng(3)
    data = pd.concat([long(f"QX{i}", dict(enumerate(rng.uniform(5, 50, 5)))) for i in range(7)])
    p = formula_bars.panel(data)
    node = formulas.parse("C > AVGC3 OR C / C1 > 1.1")
    whole = formula_bars.newest(node, p)
    monkeypatch.setattr(formula_bars, "CHUNK", 2)
    pd.testing.assert_series_equal(whole, formula_bars.newest(node, p))
    assert not p.memo  # nothing piles up on the kept bars


def test_no_bars_gives_no_values():
    p = formula_bars.panel(formula_bars.read([], ["QQXA"]))
    assert formula_bars.newest(formulas.parse("C"), p).empty
