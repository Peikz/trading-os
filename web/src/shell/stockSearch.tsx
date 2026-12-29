// The stocks a typed text can mean (UX round 3, 18 Nov 2026): the tickers of the universe that start
// with it, then company names that contain it, at most 20 rows; each row is the ticker, the company,
// a grade chip when the stock is a hit today and the list it is on. An exact ticker only the daily
// bars have (an ETF) comes first. The search window and every box that takes a ticker
// (`TickerInput`, 29 Dec 2026) show these rows and no others.
import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import { api } from "../api";
import { GradeBadge } from "../components/Card";
import { looksLikeTicker, tickerOf } from "./SearchDetail";
import { matchSymbols, useSymbols } from "./symbols";

export interface StockRow {
  ticker: string;
  name: string;
  grade: string;
  where: string;
}

/** Grade today and the list a stock is on, for the rows (today's hits, your lists, positions). */
function useStockFacts(wanted: boolean): Map<string, { grade: string; where: string }> {
  const [facts, setFacts] = useState<Map<string, { grade: string; where: string }>>(new Map());
  useEffect(() => {
    if (!wanted) return;
    let live = true;
    Promise.all([api.chartPicks().catch(() => []), api.chartList("hits").catch(() => null)]).then(([picks, hits]) => {
      if (!live) return;
      const out = new Map<string, { grade: string; where: string }>();
      for (const p of Array.isArray(picks) ? picks : []) out.set(p.ticker, { grade: "", where: p.where });
      for (const r of Array.isArray(hits?.rows) ? hits.rows : []) out.set(r.ticker, { grade: r.grade, where: out.get(r.ticker)?.where ?? "Today's hits" });
      setFacts(out);
    });
    return () => {
      live = false;
    };
  }, [wanted]);
  return facts;
}

export interface StockResults {
  rows: StockRow[];
  /** The universe has loaded (an empty one too). */
  loaded: boolean;
  /** False when the API has no universe: only an exact ticker in the daily bars is found. */
  known: boolean;
  /** Still asking whether an exact ticker outside the universe exists. */
  checking: boolean;
  /** The typed text is a ticker that does not exist. */
  unknown: boolean;
}

/** The stocks for the typed text. */
export function useStockResults(query: string): StockResults {
  const symbols = useSymbols();
  const facts = useStockFacts(query.trim() !== "");
  const listed = useMemo(
    () =>
      matchSymbols(symbols ?? [], query).map((s) => ({
        ticker: s.ticker,
        name: s.name,
        grade: facts.get(s.ticker)?.grade ?? "",
        where: facts.get(s.ticker)?.where ?? "",
      })),
    [symbols, facts, query],
  );
  const loaded = symbols !== null;
  // A ticker that is not a universe stock may still exist (an ETF in the daily bars): ask
  const typed = looksLikeTicker(query) ? tickerOf(query) : "";
  const ask = typed !== "" && loaded && !listed.some((r) => r.ticker === typed);
  const [answer, setAnswer] = useState<{ ticker: string; known: boolean | null } | null>(null);
  useEffect(() => {
    if (!ask) return;
    let live = true;
    const timer = setTimeout(
      () => api.known(typed).then((k) => live && setAnswer(k), () => live && setAnswer({ ticker: typed, known: null })),
      200,
    );
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [typed, ask]);
  const said = ask && answer?.ticker === typed ? answer : null;
  const rows = useMemo(
    () => (said?.known ? [{ ticker: typed, name: "", grade: "", where: "In the data repo" }, ...listed] : listed),
    [said?.known, typed, listed],
  );
  return { rows, loaded, known: (symbols?.length ?? 0) > 0, checking: ask && !said, unknown: said?.known === false };
}

export function StockRowView({ row }: { row: StockRow }) {
  return (
    <>
      <b className="sr-tk">{row.ticker}</b>
      <span className="sr-name">{row.name}</span>
      {row.grade && <GradeBadge grade={row.grade} />}
      {row.where && <span className="kind">{row.where}</span>}
    </>
  );
}

/** A box that takes a ticker (or, with `many`, a row of them): typing drops down the stocks it can
 * mean, a tap or the arrows and Enter write the ticker. Without a chosen row Enter is the form's own,
 * and a typed ticker stays as it is: a stock you traded may have left the market since. */
export function TickerInput({
  label,
  value,
  onChange,
  placeholder,
  many = false,
  onEnter,
}: {
  label: string;
  value: string;
  onChange: (text: string) => void;
  placeholder: string;
  many?: boolean;
  onEnter?: () => void;
}) {
  const id = useId();
  const [open, setOpen] = useState(false);
  const [index, setIndex] = useState(-1);
  const head = many ? value.slice(0, value.search(/[^\s,;]*$/)) : "";
  const text = value.slice(head.length).trim();
  const { rows, loaded, known, checking } = useStockResults(open ? text : "");
  const shown = open && text !== "";
  const pick = Math.min(index, rows.length - 1);
  // The list starts at the box, moved left as far as it must to stay in the window
  const list = useRef<HTMLUListElement>(null);
  useLayoutEffect(() => {
    const el = list.current;
    if (!shown || !el) return;
    el.style.left = "0px";
    const over = el.getBoundingClientRect().right - (document.documentElement.clientWidth - 8);
    if (over > 0) el.style.left = `${-over}px`;
  }, [shown]);
  const close = () => {
    setOpen(false);
    setIndex(-1);
  };
  const choose = (ticker: string) => {
    onChange(many ? `${head}${ticker} ` : ticker);
    close();
  };
  return (
    <span className="ticker-input">
      <input
        aria-label={label}
        role="combobox"
        aria-expanded={shown}
        aria-controls={shown ? id : undefined}
        aria-autocomplete="list"
        aria-activedescendant={shown && pick >= 0 ? `${id}-${pick}` : undefined}
        placeholder={placeholder}
        autoComplete="off"
        autoCapitalize="characters"
        spellCheck={false}
        value={value}
        onChange={(e) => {
          onChange(e.target.value);
          setOpen(true);
          setIndex(-1);
        }}
        onBlur={close}
        onKeyDown={(e) => {
          if (shown && e.key === "ArrowDown") setIndex(Math.min(pick + 1, rows.length - 1));
          else if (shown && e.key === "ArrowUp") setIndex(Math.max(pick - 1, -1));
          else if (shown && e.key === "Enter" && rows[pick]) choose(rows[pick].ticker);
          else if (shown && e.key === "Escape") close();
          else {
            if (e.key === "Enter") {
              close();
              onEnter?.();
            }
            return;
          }
          e.preventDefault();
          e.stopPropagation();
        }}
      />
      {shown && (
        <ul className="stock-results" ref={list} id={id} role="listbox" aria-label="Stocks" onMouseDown={(e) => e.preventDefault()}>
          {rows.map((r, k) => (
            <li key={r.ticker} role="presentation">
              <button type="button" tabIndex={-1} role="option" id={`${id}-${k}`} aria-selected={k === pick} onClick={() => choose(r.ticker)}>
                <StockRowView row={r} />
              </button>
            </li>
          ))}
          {rows.length === 0 && (
            <li className="empty">{!loaded || checking ? "Looking…" : known ? "No stock matches" : "The stock list is not available"}</li>
          )}
        </ul>
      )}
    </span>
  );
}
