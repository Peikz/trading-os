// The stock panel's facts (Emil, 23 Dec 2026): growth, earnings, strength, trading, size and owners
// for any stock, whether a scan found it or not, and its last eight quarters as filed with SEC.
import { useEffect, useState } from "react";
import { api, type StockFacts as Facts, type StockQuarters } from "../../api";
import { compact, formatValue } from "../../format";

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const day = (iso: string) => `${Number(iso.slice(8, 10))} ${MONTHS[Number(iso.slice(5, 7)) - 1]} ${iso.slice(0, 4)}`;
const month = (iso: string) => `${MONTHS[Number(iso.slice(5, 7)) - 1]} ${iso.slice(0, 4)}`;

export function factText(value: number | string | null, kind: string): string {
  if (value === null) return "–";
  if (kind === "date") return day(String(value));
  if (kind === "share") return `${Number(value).toFixed(1)}%`;
  if (kind === "rank") return String(Math.round(Number(value)));
  return formatValue(value, kind as "num");
}

/** Load `get(symbol)` for the active stock; null while it loads. */
export function useStock<T>(symbol: string, get: (s: string) => Promise<T>) {
  const [state, setState] = useState<{ symbol: string; value: T | null; error: string | null }>({ symbol: "", value: null, error: null });
  useEffect(() => {
    let live = true;
    // Stepping fast through a list asks only for the stock you stop on
    const timer = setTimeout(() => {
      get(symbol).then(
        (value) => live && setState({ symbol, value, error: null }),
        (e: Error) => live && setState({ symbol, value: null, error: e.message }),
      );
    }, 150);
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [symbol, get]);
  return state.symbol === symbol ? state : { symbol, value: null, error: null };
}

export function StockFacts({ symbol }: { symbol: string }) {
  const { value: f, error } = useStock<Facts>(symbol, api.stockFacts);
  return (
    <>
      {error && <p className="error">Couldn&apos;t load the facts: {error}</p>}
      {!f && !error && <p className="muted">Loading the facts…</p>}
      {f && !f.known && <p className="muted">{symbol} is not in the last close&apos;s snapshot, so there are few facts on it.</p>}
      {f &&
        f.groups
          .filter((g) => g.rows.some((r) => r.value !== null))
          .map((g) => (
            <section key={g.title} className="facts-group" aria-label={g.title}>
              <h3>{g.title}</h3>
              <dl>
                {g.rows.map((r) => (
                  <div key={r.label}>
                    <dt>{r.label}</dt>
                    <dd className={`num${r.kind === "pct" && typeof r.value === "number" ? (r.value >= 0 ? " up" : " down") : ""}`}>
                      {factText(r.value, r.kind)}
                      {r.note && <span className="muted"> {/^\d{4}-/.test(r.note) ? day(r.note) : r.note}</span>}
                    </dd>
                  </div>
                ))}
              </dl>
            </section>
          ))}
      <Quarters symbol={symbol} />
      {f?.session && <p className="muted hint">Facts from the {day(f.session)} close.</p>}
    </>
  );
}

const growth = (x: number | null) =>
  x === null ? <span className="muted">–</span> : <span className={x >= 0 ? "up" : "down"}>{`${x >= 0 ? "+" : ""}${x.toFixed(0)}%`}</span>;

function Quarters({ symbol }: { symbol: string }) {
  const { value: q, error } = useStock<StockQuarters>(symbol, api.stockQuarters);
  return (
    <section className="facts-group" aria-label="Quarters">
      <h3>Quarters</h3>
      {error && <p className="error">Couldn&apos;t load the quarters: {error}</p>}
      {!q && !error && <p className="muted">Loading the quarters…</p>}
      {q && q.rows.length === 0 && (
        <p className="muted">{q.filed_to ? `No quarterly reports from ${symbol} at SEC. Foreign companies often file only once a year.` : "The SEC table could not be loaded."}</p>
      )}
      {q && q.rows.length > 0 && (
        <table className="quarters">
          <thead>
            <tr>
              <th>Ended</th>
              <th className="r">EPS</th>
              <th className="r">Year</th>
              <th className="r">Sales</th>
              <th className="r">Year</th>
            </tr>
          </thead>
          <tbody>
            {q.rows.map((r) => (
              <tr key={r.period_end} title={`Fiscal ${r.quarter}`}>
                <td>{month(r.period_end)}</td>
                <td className="r num">{r.eps === null ? "–" : r.eps.toFixed(2)}</td>
                <td className="r num">{growth(r.eps_growth)}</td>
                <td className="r num">{r.sales === null ? "–" : `$${compact(r.sales)}`}</td>
                <td className="r num">{growth(r.sales_growth)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {q?.filed_to && q.rows.length > 0 && <p className="muted hint">“Year” is the change from the same quarter a year before. SEC filings up to {day(q.filed_to)}.</p>}
    </section>
  );
}
