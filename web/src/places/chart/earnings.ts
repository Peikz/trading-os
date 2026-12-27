// The E marks under the chart: the days a stock reacted to its results, and what each one says.
import { useEffect, useMemo, useState } from "react";
import { api, type Candle, type EarningsDay } from "../../api";
import type { Earned } from "../../components/DrawChart";
import { barOf } from "./Comments";

const pct = (x: number) => `${x >= 0 ? "+" : "−"}${Math.abs(x).toFixed(1)}%`;
const WHEN: Record<string, string> = {
  "pre-market": "reported before the open",
  "after-close": "reported after the close the day before",
  intraday: "reported the day before, during the session",
};

/** In words. In a replay the quarter's figures wait until SEC had them. */
export function earningsLines(e: EarningsDay, until: string | null = null): string[] {
  const out = [`Earnings ${e.day}${e.timing ? `, ${WHEN[e.timing] ?? e.timing}` : ""}`];
  if (e.move_pct === null || e.gap_pct === null) out.push("The move isn't given: before or after the session isn't known yet");
  else out.push(`Opened ${pct(e.gap_pct)}, closed ${pct(e.move_pct)}`);
  if (e.quarter && (!until || (e.filed !== null && e.filed <= until))) {
    const known = [e.eps_growth !== null && `EPS ${pct(e.eps_growth)}`, e.sales_growth !== null && `sales ${pct(e.sales_growth)}`].filter(Boolean);
    out.push(known.length ? `${e.quarter}: ${known.join(", ")} on a year earlier` : `${e.quarter}: no growth figure (a loss or nothing a year earlier)`);
  }
  return out;
}

const NONE: Earned[] = [];

/** The marks on the bars shown; none on minute bars. */
export function useEarnings(symbol: string, period: string, on: boolean, candles: Candle[] | undefined, until: string | null): Earned[] {
  const [found, setFound] = useState<{ symbol: string; days: EarningsDay[] }>({ symbol: "", days: [] });
  useEffect(() => {
    if (!symbol || !on) return;
    let live = true;
    // An addition to the chart: without an answer the chart just has no marks
    api.earnings(symbol, period).then((days) => live && setFound({ symbol, days }), () => {});
    return () => {
      live = false;
    };
  }, [symbol, period, on]);
  return useMemo(() => {
    if (!on || !candles || found.symbol !== symbol) return NONE;
    return found.days.flatMap((e) => {
      const time = until && e.day > until ? null : barOf(candles, e.day);
      return time ? [{ time, day: e.day, lines: earningsLines(e, until) }] : [];
    });
  }, [found, symbol, on, candles, until]);
}
