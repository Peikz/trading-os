// Headlines on a stock (27 Dec 2026), from Alpaca: the newest ones in the panel, and behind each
// day that opened with a gap an N under the chart. Asked for when you look, never saved.
import { useEffect, useMemo, useState } from "react";
import { api, type Candle, type Headline } from "../../api";
import type { NewsMark } from "../../components/DrawChart";

/** A gap this big (open against the close before, in %) gets an N. Only for show. */
export const NEWS_GAP = 4;
const MANY = 4; // more stocks than this in one article: a list, not about this stock

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const when = (t: string) => `${Number(t.slice(8, 10))} ${MONTHS[Number(t.slice(5, 7)) - 1]} ${t.slice(11)}`;

export function gapDays(candles: Pick<Candle, "time" | "open" | "close">[]): NewsMark[] {
  return candles.flatMap((c, i) => {
    const before = candles[i - 1]?.close;
    const gap = before ? (c.open / before - 1) * 100 : 0;
    return Math.abs(gap) >= NEWS_GAP ? [{ time: c.time, label: `Opened ${gap > 0 ? "+" : "−"}${Math.abs(gap).toFixed(1)}% on ${c.time}: news behind it` }] : [];
  });
}

const NONE: NewsMark[] = [];
export const useGapDays = (candles: Candle[] | undefined, on: boolean) => useMemo(() => (on && candles ? gapDays(candles) : NONE), [candles, on]);

function Headlines({ symbol, day, until }: { symbol: string; day?: string; until?: string }) {
  const [state, setState] = useState<{ on: boolean; rows: Headline[] } | string | null>(null);
  useEffect(() => {
    let live = true;
    setState(null);
    const timer = setTimeout(() => {
      api.news(symbol, day, until).then((n) => live && setState(n), (e: Error) => live && setState(e.message));
    }, day ? 0 : 150);
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [symbol, day, until]);
  if (state === null) return <p className="muted">Loading the news…</p>;
  if (typeof state === "string") return <p className="error">Couldn&apos;t load the news: {state}</p>;
  if (!state.on) return <p className="muted">News comes from Alpaca and needs your keys on this PC: run scripts\set_local_secrets.ps1, then restart the dashboard.</p>;
  if (!state.rows.length) return <p className="muted">{day ? "No headlines between the close before and this day's close." : `No headlines on ${symbol} in the last 30 days.`}</p>;
  return (
    <ul className="headlines">
      {state.rows.map((n) => (
        <li key={n.time + n.headline}>
          {n.url ? <a href={n.url} target="_blank" rel="noreferrer noopener">{n.headline}</a> : n.headline}
          <span className="muted num">
            {when(n.time)}
            {n.source && ` · ${n.source}`}
            {n.stocks > MANY && ` · names ${n.stocks} stocks`}
          </span>
        </li>
      ))}
    </ul>
  );
}

export function NewsTab({ symbol }: { symbol: string }) {
  return (
    <section className="facts-group" aria-label="News">
      <h3>News on {symbol}</h3>
      <Headlines symbol={symbol} />
      <p className="muted hint">Times are New York. An N under a daily bar is a day that opened {NEWS_GAP}% or more away from the close before: press it for that day&apos;s news.</p>
    </section>
  );
}

/** What an N opens: the headlines from the close before to that day's close. */
export function DayNews({ symbol, mark, until }: { symbol: string; mark: NewsMark; until?: string }) {
  return (
    <>
      <b>{mark.label.replace(": news behind it", "")}</b>
      <Headlines symbol={symbol} day={mark.time} until={until} />
    </>
  );
}
