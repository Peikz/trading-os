// The stock's industry (27 Dec 2026): whether the whole group moves or only this stock, and where
// the stock stands in it. From the last close; the line under the chart is in Indicators.
import { api, type GroupMoves, type StockGroup } from "../../api";
import { useStock } from "./StockFacts";

const pct = (x: number | null) =>
  x === null ? <span className="muted">–</span> : <span className={x >= 0 ? "up" : "down"}>{`${x >= 0 ? "+" : "−"}${Math.abs(x).toFixed(1)}%`}</span>;

export function GroupTab({ symbol, onPick, line, onLine }: { symbol: string; onPick: (t: string) => void; line: boolean; onLine: () => void }) {
  const { value: g, error } = useStock<StockGroup>(symbol, api.stockGroup);
  if (error) return <p className="error">Couldn&apos;t load the group: {error}</p>;
  if (!g) return <p className="muted">Loading the group…</p>;
  if (!g.industry) return <p className="muted">{symbol} has no industry in the last close&apos;s snapshot.</p>;
  const mine = g.rows.find((r) => r.ticker === symbol);
  const moves: [string, GroupMoves | null][] = [[g.industry, g.industry_moves], [`${g.sector} (sector)`, g.sector ? g.sector_moves : null]];
  return (
    <section className="facts-group group-tab" aria-label="Group">
      <h3>{g.industry}</h3>
      <p>
        {g.rank !== null && g.rank_of !== null && <>Industry <b className="num">{g.rank}</b> of {g.rank_of}, strongest first. </>}
        {g.place !== null && <>{symbol} is <b className="num">{g.place}</b> of {g.place_of} in it by RS.</>}
      </p>
      <button type="button" className="chip-toggle" aria-pressed={line} onClick={onLine} title="The average of the industry's biggest other stocks, under the price">
        Industry line under the chart
      </button>
      <table className="quarters" aria-label={`${symbol} and its group`}>
        <thead>
          <tr>
            <th />
            <th className="r">Day</th>
            <th className="r" title="1 month">1M</th>
            <th className="r" title="3 months">3M</th>
          </tr>
        </thead>
        <tbody>
          {mine && (
            <tr>
              <td><b>{symbol}</b></td>
              <td className="r num">{pct(mine.chg_pct)}</td>
              <td className="r num">{pct(mine.ret_22)}</td>
              <td className="r num">{pct(mine.ret_63)}</td>
            </tr>
          )}
          {moves.map(([name, m]) => m && (
            <tr key={name}>
              <td title={`The middle one of ${m.stocks} stocks`}>{name}</td>
              <td className="r num">{pct(m.chg_pct)}</td>
              <td className="r num">{pct(m.ret_22)}</td>
              <td className="r num">{pct(m.ret_63)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <h3>Strongest in the industry</h3>
      <table className="quarters" aria-label="Stocks in the industry">
        <thead>
          <tr>
            <th>Stock</th>
            <th className="r">RS</th>
            <th className="r">Day</th>
            <th className="r" title="1 month">1M</th>
            <th className="r" title="3 months">3M</th>
          </tr>
        </thead>
        <tbody>
          {g.rows.map((r) => (
            <tr key={r.ticker} className={r.ticker === symbol ? "on" : ""}>
              <td>
                <span className="muted num">{r.place}</span>{" "}
                {r.ticker === symbol ? <b>{r.ticker}</b> : <button type="button" className="link" onClick={() => onPick(r.ticker)}>{r.ticker}</button>}
              </td>
              <td className="r num">{r.rs_pct === null ? "–" : Math.round(r.rs_pct)}</td>
              <td className="r num">{pct(r.chg_pct)}</td>
              <td className="r num">{pct(r.ret_22)}</td>
              <td className="r num">{pct(r.ret_63)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="muted hint">From the {g.session ?? "last"} close. The industry and sector rows are the middle stock of each.</p>
    </section>
  );
}
