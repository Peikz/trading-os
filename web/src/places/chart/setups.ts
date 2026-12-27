// Named chart setups (27 Dec 2026): the lines, panes, dots, bars and scale you look at, saved under
// a name and put back with one press. Kept in this browser, like the Chart's other choices.
import type { ChartQuery } from "../../api";
import { CHART_SETUPS_KEY, type MoreCharts, usePref } from "../../shell/prefs";

/** What a setup keeps: how the chart looks, not which stock, day or comparison it shows. */
const KEPT = ["timeframe", "span", "period", "lines", "panes", "formula", "hits", "fills", "levels", "comments", "earnings", "news", "profile", "anchors", "ext"] as const;
type Look = Partial<Pick<ChartQuery, (typeof KEPT)[number]>>;

export interface Setup {
  name: string;
  look: Look;
  log: boolean;
  second: MoreCharts;
}

export const lookOf = (q: ChartQuery): Look => Object.fromEntries(KEPT.filter((k) => q[k] !== undefined).map((k) => [k, q[k]]));

/** A setup of the same name (in any case) is replaced where it is. */
export function withSetup(all: Setup[], s: Setup): Setup[] {
  const at = all.findIndex((x) => x.name.toLowerCase() === s.name.toLowerCase());
  return at < 0 ? [...all, s] : all.map((x, i) => (i === at ? s : x));
}

const NONE: Setup[] = [];
export const useSetups = () => usePref<Setup[]>(CHART_SETUPS_KEY, NONE);
