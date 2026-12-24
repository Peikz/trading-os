import { tvSymbol, tvUrl } from "./TradingViewChart";

describe("TradingView chart", () => {
  it("takes the exchange and symbol from the stock's link, else the ticker", () => {
    expect(tvSymbol("https://www.tradingview.com/chart/?symbol=NASDAQ%3AWZQW", "WZQW")).toBe("NASDAQ:WZQW");
    expect(tvSymbol(undefined, "WZQW")).toBe("WZQW");
    expect(tvSymbol("", "WZQW")).toBe("WZQW");
  });

  it("carries the bars and your moving averages over", () => {
    const s = JSON.parse(decodeURIComponent(new URL(tvUrl("NYSE:WZQW", { timeframe: "Weekly", lines: ["MA50", "EMA21"] })).hash.slice(1)));
    expect(s).toMatchObject({ symbol: "NYSE:WZQW", interval: "W", allow_symbol_change: false });
    expect(s.studies).toEqual([
      { id: "MASimple@tv-basicstudies", inputs: { length: 50 } },
      { id: "MAExp@tv-basicstudies", inputs: { length: 21 } },
    ]);
  });
});
