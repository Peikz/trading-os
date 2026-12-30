// What keeps the Chart moving (27 Dec 2026): the chart and the list's prices are asked for again
// while there is trading, as often as the server says, and not while the page is out of sight.
import { useEffect, useMemo, useState } from "react";
import { api, chartPath, type ChartData, type ChartQuery, type LiveQuotes } from "../api";
import { isKept } from "../kept";

/** Run `ask` after `first` seconds, then again after each answer's seconds; null ends it. */
export function repeat(first: number, ask: () => Promise<number | null>): () => void {
  let timer: ReturnType<typeof setTimeout> | undefined;
  let waiting = false; // the time came while the page was out of sight
  let stopped = false;
  const later = (s: number | null) => {
    if (!stopped && s !== null) timer = setTimeout(go, s * 1000);
  };
  const go = () => {
    if (document.hidden) {
      waiting = true;
      return;
    }
    ask().then(later);
  };
  const seen = () => {
    if (document.hidden || !waiting) return;
    waiting = false;
    go();
  };
  document.addEventListener("visibilitychange", seen);
  later(first);
  return () => {
    stopped = true;
    clearTimeout(timer);
    document.removeEventListener("visibilitychange", seen);
  };
}

const RETRY_S = 60;

/** A stock's chart, kept up to date while there is trading. */
export function useChartData(symbol: string, asked: ChartQuery, version: number) {
  const [data, setData] = useState<ChartData | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (!symbol) return setData(null);
    let live = true;
    let stop = () => {};
    setError(null);
    const again = () =>
      api.chart(symbol, asked, true).then(
        (d) => {
          if (live) setData(d);
          return d.live?.poll ?? null;
        },
        (e: Error) => {
          if (live) setData((d) => d && { ...d, live: d.live && { ...d.live, note: `Live prices stopped: ${e.message}` } });
          return RETRY_S;
        },
      );
    const ready = isKept(chartPath(symbol, asked)); // here already: drawn at once
    const timer = setTimeout(
      () => {
        api.chart(symbol, asked).then(
          (d) => {
            if (!live) return;
            setData(d);
            if (d.live?.poll) stop = repeat(ready ? 0 : d.live.poll, again); // a kept price is asked for again
          },
          (e: Error) => live && setError(e.message),
        );
      },
      asked.until || ready ? 0 : 120,
    );
    return () => {
      live = false;
      clearTimeout(timer);
      stop();
    };
  }, [symbol, asked, version]);
  return { data, error };
}

const AHEAD_MS = 250; // after the chart is drawn: a fast step through the list asks for nothing

/** The stocks you may open next, loaded once `ready`, one after the other (see kept.ts). */
export function useAhead(tickers: string[], asked: ChartQuery, ready: boolean): void {
  const key = tickers.join(",");
  useEffect(() => {
    if (!ready || !key || asked.until) return;
    let live = true;
    const timer = setTimeout(async () => {
      for (const t of key.split(",")) {
        if (!live || document.hidden) return;
        const parts = [api.chart(t, asked), api.drawings(t), api.earnings(t, asked.period), api.chartNotes(t), api.stockFacts(t), api.stockQuarters(t), api.today("graded", [t])];
        await Promise.allSettled(parts); // only ahead of time: an error shows when you open it
      }
    }, AHEAD_MS);
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [key, asked, ready]);
}

/** The last trades of `first` and the stocks on the list; null without live prices. */
export function useQuotes(first: string, tickers: string[]): LiveQuotes | null {
  // Sorted, so that another order of the list is not another question
  const key = useMemo(() => [...new Set([first, ...tickers].filter(Boolean))].slice(0, 200).sort().join(","), [first, tickers]);
  const [quotes, setQuotes] = useState<LiveQuotes | null>(null);
  useEffect(() => {
    if (!key) return setQuotes(null);
    let live = true;
    let answered = false;
    const stop = repeat(0, () =>
      api.live(key.split(",")).then(
        (q) => {
          answered = true;
          if (live) setQuotes(q.on ? q : null);
          return q.poll;
        },
        () => {
          if (live) setQuotes(null); // an old price must not pass for a live one
          return answered ? RETRY_S : null;
        },
      ),
    );
    return () => {
      live = false;
      stop();
    };
  }, [key]);
  return quotes;
}
