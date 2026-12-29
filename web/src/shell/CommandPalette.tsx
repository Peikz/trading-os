// The search: Ctrl+K, "/", typing a letter outside a field, or pressing the ticker or Search. It opens
// right at what was pressed and drops down the stocks the typed text can mean, and nothing else: the
// universe's tickers that start with it, then company names that contain it (at most 20), each with
// its grade if it is a hit today and the list it is on. Up / Down and Enter or a tap open it on the
// Chart. The last row shows the pages, the scan hits and the notes for the text too; without a stock
// that matches they show at once.
import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api";
import { hrefFor, PLACES, TABS } from "../routes";
import { openChart } from "./active";
import { StockRowView, type StockRow, useStockResults } from "./stockSearch";
import { Icon } from "../ui/Icon";
import { SearchDetail, tickerOf } from "./SearchDetail";

interface Item {
  id: string;
  label: string;
  kind: string;
  icon: string;
  run: () => void;
  stock?: StockRow;
}


export function CommandPalette({
  onClose,
  onPull,
  onPush,
  initial = "",
  anchor = null,
}: {
  initial?: string;
  /** What was pressed: the search opens there. */
  anchor?: Element | null;
  onClose: () => void;
  onPull: () => void;
  onPush: () => void;
}) {
  const [query, setQuery] = useState(initial);
  const [picks, setPicks] = useState<{ ticker: string; where: string }[] | null>(null);
  const [index, setIndex] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const found = useStockResults(query);
  const [more, setMore] = useState(false); // the pages and notes under the stocks
  // Under the thing that was pressed, inside the window
  const [at] = useState(() => {
    const r = anchor?.getBoundingClientRect();
    if (!r) return undefined;
    const width = Math.min(460, window.innerWidth - 16);
    const left = r.left + width > window.innerWidth - 8 ? r.right - width : r.left - 8;
    return { width, left: Math.max(8, Math.min(left, window.innerWidth - width - 8)), top: Math.max(4, r.top - 6) };
  });

  useEffect(() => {
    input.current?.focus();
    api.chartPicks().then(setPicks, () => setPicks([]));
  }, []);

  const { items, stocks } = useMemo(() => {
    const q = query.trim().toLowerCase();
    const open = (href: string) => () => {
      window.location.hash = href;
      onClose();
    };
    const pages: Item[] = PLACES.flatMap((p) => [
      { id: `p-${p.id}`, label: p.label, kind: p.question, icon: p.icon, run: open(hrefFor(p.id)) },
      ...TABS[p.id].map(([tab, text]) => ({
        id: `p-${p.id}-${tab}`,
        label: `${p.label} · ${text}`,
        kind: "Tab",
        icon: p.icon,
        run: open(hrefFor(p.id, tab)),
      })),
    ]);
    const actions: Item[] = [
      { id: "a-pull", label: "Pull latest", kind: "Sync", icon: "refresh", run: () => { onPull(); onClose(); } },
      { id: "a-push", label: "Save & push", kind: "Sync", icon: "upload", run: () => { onPush(); onClose(); } },
    ];
    const stock = (t: string, kind: string, row?: StockRow): Item => ({
      id: `s-${t}`,
      label: t,
      kind,
      icon: "stocks",
      stock: row,
      run: () => {
        openChart(t);
        onClose();
      },
    });
    const match = (i: Item) => !q || i.label.toLowerCase().includes(q) || i.kind.toLowerCase().includes(q);
    let stocks: Item[];
    if (!q) {
      stocks = (picks ?? []).map((p) => stock(p.ticker, p.where)).slice(0, 14);
    } else {
      // Only stocks that exist (owner, 19 Nov 2026): without the universe, only your own picks that
      // match the text; a typed ticker is never opened on trust.
      stocks = found.rows.map((r) => stock(r.ticker, r.where, r));
      if (!found.known) stocks.push(...(picks ?? []).filter((p) => !found.rows.some((r) => r.ticker === p.ticker)).map((p) => stock(p.ticker, p.where)).filter(match));
    }
    // Nothing typed: your own stocks; the pages only when there are none
    if (!q) return { items: stocks.length || picks === null ? stocks : [...pages, ...actions].slice(0, 14), stocks: 0 };
    const rest = [...pages.filter(match), ...actions.filter(match)];
    if (!stocks.length || more) return { items: [...stocks, ...rest], stocks: stocks.length };
    const show: Item = { id: "more", label: `Pages and notes for “${query.trim()}”`, kind: "", icon: "search", run: () => setMore(true) };
    return { items: [...stocks, show], stocks: stocks.length };
  }, [query, picks, found.rows, found.known, onClose, onPull, onPush, more]);
  const noStock = query.trim() !== "" && found.loaded && !found.checking && !stocks;

  useEffect(() => {
    setIndex(0);
    setMore(false);
  }, [query]);
  const pick = Math.min(index, Math.max(0, items.length - 1));

  return (
    <div
      className={`palette-back${at ? " at" : ""}`}
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="palette" role="dialog" aria-label="Search" style={at}>
        <div className="palette-input">
          <Icon name="search" />
          <input
            ref={input}
            aria-label="Search stocks, pages and tabs"
            placeholder="Search a stock or a page"
            autoComplete="off"
            autoCapitalize="characters"
            spellCheck={false}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "ArrowDown") setIndex((i) => Math.min(i + 1, items.length - 1));
              else if (e.key === "ArrowUp") setIndex((i) => Math.max(i - 1, 0));
              else if (e.key === "Enter") items[pick]?.run();
              else if (e.key === "Escape") onClose();
              else return;
              e.preventDefault();
            }}
          />
          <kbd>Esc</kbd>
        </div>
        {noStock && <p className="empty no-stock">{found.unknown ? `${tickerOf(query)} is not in the universe` : "No stock matches"}</p>}
        {items.length === 0 ? (
          !noStock && <p className="empty">{picks === null || found.checking || !found.loaded ? "Looking…" : "Nothing matches."}</p>
        ) : (
          <ul role="listbox" aria-label="Results">
            {items.map((i, k) => (
              <li key={i.id} className={i.id === "more" ? "more" : undefined}>
                <button role="option" aria-selected={k === pick} onMouseEnter={() => setIndex(k)} onClick={i.run}>
                  {i.stock ? (
                    <StockRowView row={i.stock} />
                  ) : (
                    <>
                      <Icon name={i.icon} size={16} />
                      <b>{i.label}</b>
                      <span className="kind">{i.kind}</span>
                    </>
                  )}
                </button>
              </li>
            ))}
          </ul>
        )}
        {(!stocks || more) && !found.checking && <SearchDetail text={query} onClose={onClose} />}
      </div>
    </div>
  );
}
