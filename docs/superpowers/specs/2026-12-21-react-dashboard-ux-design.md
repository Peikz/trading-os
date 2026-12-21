# React dashboard UX pass: design and plan (21 Dec 2026)

Approved by Emil on 21 Dec 2026 ("Install and start"). React (`web/`) only; Streamlit is out of scope.

**Why:** Today should answer "what do I buy, when, and at what risk" at a glance, on the phone too.

**Not changing:** colours, scans, grades, thresholds, trading rules, the calm layout and the hotkeys.

## Approaches considered
1. Fix the current design screen by screen (picked): keeps what works, small to review.
2. A new visual style from a style library: throws away an approved look, solves none of the findings.
3. A component library: large diff and new dependencies for the same screens.

## What changes
1. **Today, one control row:** run menu, Show, the counts, the market's reasons, next scan, view.
   The run chips become the Run menu the Screener already has (names, times and counts inside).
2. **Counts agree:** "5 setups in 4 stocks to act on" when a stock has more than one setup.
3. **Rows:** ticker and setup name on line one, the full buy time on line two (wraps, never cut).
4. **Card:** Buy at, Stop, Shares, Risk. On a phone they sit above the chart, clear of the copy bar.
5. **Chart page:** says "Loading" while loading, not "Pick a stock" or "Nothing on this list".
6. **Chart legend:** its own line above the plot, never over the candles.
7. **Positions:** one card per position; the two tables fold into "All columns".
8. **Plain words:** setup and exit-rule names instead of code names; long captions fold away.

## Done means
Unit, lint, type and end-to-end tests pass; Impeccable's detector is run and its findings judged;
before/after screenshots at 1440x900 and 390x844; on the phone the four plan numbers are fully
visible without scrolling.
