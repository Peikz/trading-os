// Small remembered choices (UX round 3, 18 Nov 2026): the Chart's arrows and lines, the arrow keys
// setting, a list's sort and columns, the Today run. Browser storage only, every read and write
// wrapped in try/catch (a private window, blocked site data), and the page works without it.
// A change is announced in-page, so two places that show the same choice stay in step.
import { useCallback, useEffect, useState } from "react";

const PREFIX = "trading-os.";
const EVENT = "trading-os:pref";

export function readPref<T>(key: string, fallback: T): T {
  try {
    const raw = window.localStorage.getItem(PREFIX + key);
    return raw === null ? fallback : (JSON.parse(raw) as T);
  } catch {
    return fallback;
  }
}

export function writePref<T>(key: string, value: T): void {
  try {
    window.localStorage.setItem(PREFIX + key, JSON.stringify(value));
  } catch {
    /* a private window: the choice lasts until the page closes */
  }
  try {
    window.dispatchEvent(new CustomEvent(EVENT, { detail: key }));
  } catch {
    /* no CustomEvent in this environment */
  }
}

/** A remembered value: `[value, set]`, shared by every component that uses the same key. */
export function usePref<T>(key: string, fallback: T): [T, (v: T) => void] {
  const [value, setValue] = useState<T>(() => readPref(key, fallback));
  useEffect(() => {
    const on = (e: Event) => {
      if ((e as CustomEvent<string>).detail === key) setValue(readPref(key, fallback));
    };
    window.addEventListener(EVENT, on);
    return () => window.removeEventListener(EVENT, on);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the fallback is a constant
  }, [key]);
  const set = useCallback(
    (v: T) => {
      setValue(v);
      writePref(key, v);
    },
    [key],
  );
  return [value, set];
}

/** The Chart's arrows and lines, one tap each (the Chart's symbol bar and the phone tools row).
 * The arrows (scan hits, buys and sells) are off unless switched on (Emil, 23 Dec 2026). */
export const CHART_SHOW = { hits: false, fills: false, levels: true, comments: true, earnings: true, news: true, profile: false };
export type ChartShow = typeof CHART_SHOW;
export const CHART_SHOW_KEY = "chart-show-2";
/** The saved switches. A choice saved while the arrows were on by default keeps only its lines. */
export function readChartShow(): ChartShow {
  const { levels, comments } = { ...CHART_SHOW, ...readPref<Partial<ChartShow>>("chart-show", {}) };
  return { ...CHART_SHOW, levels, comments, ...readPref<Partial<ChartShow>>(CHART_SHOW_KEY, {}) };
}

/** The arrow keys, J and K step through the list (Settings). On unless switched off. */
export const useArrowKeys = () => usePref<boolean>("arrow-keys", true);
export const arrowKeysOn = () => readPref<boolean>("arrow-keys", true);

/** Show the manual test runs next to the scheduled ones (Settings). On unless switched off, as in
 * Streamlit; the API reads it from a header on every request. */
export const useManualRuns = () => usePref<boolean>("manual-runs", true);
export const manualRunsOn = () => readPref<boolean>("manual-runs", true);

/** The formula whose dots the Chart shows, and the Screener's last one (offered there). */
export const CHART_FORMULA_KEY = "chart-formula";
/** What the Chart shows under the price, the second chart, and which side panels are open. */
export const CHART_PANES_KEY = "chart-panes";
export const CHART_SECOND_KEY = "chart-second";
/** The charts beside the first: one, or three (`four`), each with its own bars. */
export interface MoreCharts {
  on: boolean;
  frame: string;
  four?: boolean;
  frames?: [string, string];
}
/** Equal steps on the price scale are equal percentages. */
export const CHART_LOG_KEY = "chart-log";
/** Named setups of the chart, and the last choices for a trade on margin. */
export const CHART_SETUPS_KEY = "chart-setups";
export const CHART_MARGIN_KEY = "chart-margin";
export const CHART_SIDES_KEY = "chart-sides";
/** The colour the next drawing gets, and whether points snap to a bar's open, high, low or close. */
export const DRAW_COLOUR_KEY = "draw-colour";
export const DRAW_MAGNET_KEY = "draw-magnet";
export const MAX_PANES = 3; // as in trading_os/chart_view.py

export const LAST_FORMULA_KEY = "last-formula";

/** The stocks of the Screener's last result, for the Chart's "Last screener result" list. */
export const LAST_SCREEN_KEY = "last-screen";
export const readLastScreen = () => readPref<string[]>(LAST_SCREEN_KEY, []);
export const writeLastScreen = (tickers: string[]) => writePref(LAST_SCREEN_KEY, tickers.slice(0, 200));
