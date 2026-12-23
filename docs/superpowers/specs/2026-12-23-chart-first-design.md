# The Chart as the heart of the dashboard (Emil, 23 Dec 2026)

**Why:** go through stocks quickly and decide without leaving the chart. Approved in chat, with one
addition: comments written on the chart, saved by themselves to his notes.

## What changes
- **Start page:** the dashboard opens on the Chart with today's hits. Push links (`/?push=...`)
  still open Today, and Today is one click away.
- **Layout (1200 px and wider):** list left, chart in the middle, stock panel right. The `.` key
  hides both sides and brings them back. Narrower windows and the phone keep the panel below.
- **Stock tab** (was Plan): the plan when a scan found the stock, then facts for every stock
  (growth, earnings, strength, size, short interest, funds) from the last close's snapshot.
- **Comments:** the comment tool, a click on a bar, then typing. A comment is a stock note
  (`stock_notes`) with an optional `price`, so it also shows in the Notes tab and the Journal.
  Notes without a price sit above their bar. A chip hides them all.
- **Second chart:** the same stock beside the first, weekly by default, to look at (no drawing).
- **Under the price:** up to three panes: RS against QQQ, RSI, MACD, stochastic, ATR %, or your
  own formula.
- **Quarters:** the last 8 quarters of EPS and sales as filed with SEC, each against the year before.

## Rules
- Facts only: no new grade, scan, threshold or push. No ticker or price in logs.
- Notes stay an append-only log; `price` is a new column, and older files simply lack it. A note
  moved to another day in the notebook loses its price.
- Quarters read the release `sec-latest` if it exists, else `sec-10y`. `sec-10y` belongs to the
  studies and is not refreshed for this. The panel says how fresh the table is.

## Approaches
1. **Chart in the middle with panels (chosen):** the biggest chart, everything about one stock in view.
2. Four linked charts: closest to TC2000, but each chart is small on a laptop.
3. TradingView's embedded chart: quicker, but no scan hits, trades, comments or formulas on it.

Panes are drawn in the one chart with their own scales (Lightweight Charts 4 has no panes), so the
time axis and crosshair are shared by construction.

## Later
Alerts on trend lines; live prices (needs the Alpaca keys on the computer).
