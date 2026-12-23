# Formulas in the Screener and on the Chart

Emil, 23 Dec 2026: "Can we do more to get the features of TC2000? Maybe even the formulas", then
yes to the design below.

## What and why

The Screener filters on about 45 ready-made fields. A formula lets Emil write his own condition or
number in TC2000's notation, so conditions he knows from TC2000 mostly paste straight in.

- **Screener filter:** a yes/no formula, on top of the usual filters, saved with the screen.
- **Screener column:** any formula as a named, sortable column, saved with the screen.
- **Chart:** a dot on every past bar where a yes/no formula was true.

## Not in it

- No grade, push or price alert from a formula. A formula screen is a list to look at, like every
  other screen; `config/scans.yaml` and the scans are untouched.
- No streaming: daily bars up to the last close, about two years (the `bars-2y` release).
- Not TC2000's own indicators (TSV, BOP, MoneyStream, Worden stochastics).

## Approaches considered

1. **Own small parser over arrays (picked).** Nothing but the listed names can run, errors can be
   written in plain words, and it reads TC2000's joined-up names (`AVGC20.1`).
2. Translate to Python and `eval`: shorter, but a pasted formula could run code.
3. A formula library or DuckDB SQL: neither knows TC2000's notation or bars-ago offsets.

## Rules

- `trading_os/formulas.py` parses and evaluates; no input or output. `trading_os/formula_bars.py`
  arranges the bars. `api/formulas.py` serves help and checks a formula while it is typed.
- Offsets count a stock's own bars, never the future: a negative offset is an error.
- True is -1 and false 0, as TC2000 documents. Missing history is "unknown": it never passes a
  filter, and `NOT` of unknown is unknown.
- The bars file is refreshed in the morning, so newer EOD snapshots are added after it. If a stock
  split that day (its prior close is over 20 % off the file's last close), its older bars are
  rescaled first. Older splits are as the bars file has them, as on the Chart.
- Bars after the Screener's own session are left out.
- Limits: 1,000 characters, 500 bars per parameter.

## Left open

Whether TC2000 counts volume in single shares or hundreds is not documented on its formula pages.
Here `V` is single shares, and the help says so.
