// TradingView's own chart, when you want it (Emil, 24 Dec 2026): their free Advanced Chart widget
// in the place of ours, with their indicators and drawing tools. It is off until "TV" is pressed.
// Only the symbol, the bars and the moving averages are sent to TradingView; the widget cannot
// show your pivots, stops, trades or comments, and drawings made in it are not saved here.
import type { ChartQuery } from "../../api";

const INTERVAL: Record<string, string> = { Daily: "D", Weekly: "W", Monthly: "M", "1m": "1", "5m": "5", "15m": "15", "30m": "30", "1h": "60" };

/** "https://www.tradingview.com/chart/?symbol=NASDAQ%3AXYZ" gives "NASDAQ:XYZ"; else the ticker. */
export function tvSymbol(link: string | undefined, ticker: string): string {
  try {
    return new URL(link ?? "").searchParams.get("symbol") || ticker;
  } catch {
    return ticker;
  }
}

const study = (line: string) => {
  const m = /^(EMA|MA)(\d+)$/.exec(line);
  return m && { id: m[1] === "EMA" ? "MAExp@tv-basicstudies" : "MASimple@tv-basicstudies", inputs: { length: Number(m[2]) } };
};

/** The widget's address: TradingView reads its settings from the part after "#". */
export function tvUrl(symbol: string, q: Pick<ChartQuery, "timeframe" | "lines">): string {
  const settings = {
    autosize: true,
    symbol,
    interval: INTERVAL[q.timeframe] ?? "D",
    timezone: "America/New_York",
    theme: "dark",
    style: "1",
    hide_side_toolbar: false,
    allow_symbol_change: false, // the stock is picked in the list, so the panel beside it stays right
    save_image: false,
    studies: q.lines.map(study).filter(Boolean),
  };
  return `https://www.tradingview-widget.com/embed-widget/advanced-chart/?locale=en#${encodeURIComponent(JSON.stringify(settings))}`;
}

export function TradingViewChart({ symbol, q }: { symbol: string; q: Pick<ChartQuery, "timeframe" | "lines"> }) {
  const src = tvUrl(symbol, q);
  // A new key per address: a change after "#" alone would not load the new stock
  return (
    <>
      <p className="muted ws-empty">Loading TradingView's chart… the first time can take ten seconds. It needs the internet.</p>
      <iframe key={src} className="tv-frame" title="TradingView chart" src={src} allow="fullscreen" referrerPolicy="no-referrer" />
    </>
  );
}
