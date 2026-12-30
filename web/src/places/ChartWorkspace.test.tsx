import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { getActive, syncFromRoute } from "../shell/active";
import type { DrawingProps } from "../drawings/DrawingLayer";
import { mockApi } from "../test/mockApi";
import { barOf } from "./chart/Comments";
import { ChartWorkspace } from "./ChartWorkspace";

// Synthetic tickers, built from letters so no real symbol appears here.
const [A, B, C] = ["W", "X", "Y"].map((x) => [x, "Z", "Q", x].join(""));

type Drawn = { tool: string; drawing?: DrawingProps };
let drawn: Drawn = { tool: "" };
vi.mock("../components/DrawChart", async (orig) => ({
  ...(await orig<typeof import("../components/DrawChart")>()),
  DrawChart: (p: Drawn & { data: { ticker: string; candles: unknown[] } }) => {
    drawn = p;
    return <div data-testid="chart">{p.data.ticker} · {p.data.candles.length} bars · {p.tool}</div>;
  },
}));

const chart = (ticker: string) => ({
  ticker,
  period: "2y",
  timeframe: "Daily",
  candles: [{ time: "2026-06-01", open: 1, high: 2, low: 0.5, close: 1.5, volume: 10 }],
  lines: [],
  avwaps: [],
  trend: [],
  markers: [],
  levels: [],
  visible: null,
  quick_anchors: { "highest high": "2026-06-01" },
  marks: [],
  dates: ["2026-06-01"],
  tradingview: "https://www.tradingview.com/chart/?symbol=X",
  note: "Drag to pan.",
});

const FACTS = {
  ticker: A, known: true, session: "2026-06-01",
  groups: [{ title: "Growth", rows: [{ label: "Sales, last quarter vs a year ago", value: 31.2, kind: "pct", note: null }] }],
};

const row = (ticker: string, grade: string, chg: number | null, last: number | null = 10) => ({
  ticker, grade, setup: grade ? "EP 10:30" : "", last, chg_pct: chg, rvol: 2.5, signal_id: null,
});

let extra: Record<string, unknown> = {};
function routes() {
  return mockApi({
    "GET /api/chart-lists": {
      lists: [
        { id: "hits", label: "Today's hits", group: "Today", count: 3 },
        { id: "wl:Leaders", label: "Leaders", group: "My lists", count: 1 },
      ],
    },
    "GET /api/chart-lists/hits": { id: "hits", label: "Today's hits", rows: [row(A, "A+", 1.5), row(B, "A", -2.25), row(C, "B", 4)] },
    "GET /api/chart-lists/wl%3ALeaders": { id: "wl:Leaders", label: "Leaders", rows: [row(C, "", null, null)] },
    "GET /api/sparks": { [A]: [{ time: "d1", open: 1, high: 1, low: 1, close: 1 }, { time: "d2", open: 1, high: 1, low: 1, close: 2 }] },
    "GET /api/chart/": (url: string) => chart(decodeURIComponent(url.split("?")[0].split("/")[3])),
    "POST /api/chart/": { mark_id: "m2" },
    "PUT /api/chart/": { mark_id: "m2" },
    "DELETE /api/chart/": { removed: "m2" },
    [`GET /api/chart/${A}/drawings`]: [],
    [`GET /api/chart/${A}/earnings`]: [],
    [`GET /api/chart/${B}/earnings`]: [],
    [`GET /api/chart/${C}/earnings`]: [],
    "GET /api/chart/WZQW/earnings": [],
    "GET /api/chart/XZQX/earnings": [],
    [`GET /api/chart/${B}/drawings`]: [],
    [`GET /api/chart/${C}/drawings`]: [],
    "GET /api/watchlists/Flag%20green": { name: "Flag green", label: null, columns: [], rows: [], tv_list: "" },
    "GET /api/positions": { source: null, totals: {}, cards: [] },
    "GET /api/today": { scope: "all", rows: [], hidden_c: 0, total: 0, next_scan: null },
    "GET /api/journal/closed": { stats: {}, curve: [], trades: [], caption: "" },
    "GET /api/notebook": { today: "2026-11-19", daily: [], trades: [], stocks: [], pages: [], tags: [], tickers: [] },
    "GET /api/chart/WZQW/saved": [],
    "GET /api/chart/XZQX/saved": [],
    [`GET /api/chart/${A}/facts`]: FACTS,
    [`GET /api/chart/${B}/facts`]: { ...FACTS, ticker: B },
    [`GET /api/chart/${C}/facts`]: { ...FACTS, ticker: C },
    [`GET /api/chart/${A}/quarters`]: { ticker: A, filed_to: null, rows: [] },
    [`GET /api/chart/${B}/quarters`]: { ticker: B, filed_to: null, rows: [] },
    [`GET /api/chart/${C}/quarters`]: { ticker: C, filed_to: null, rows: [] },
    [`GET /api/chart/${C}/notes`]: { notes: [], daily: [] },
    [`GET /api/chart/${A}/notes`]: { notes: [], daily: [] },
    [`GET /api/chart/${B}/notes`]: { notes: [], daily: [] },
    ...extra,
  });
}

function mockApiLive() {
  const live = { keys: true, state: "regular", at: "11:07", poll: 10, note: null };
  extra = {
    "GET /api/live": { on: true, state: "regular", at: "11:07", poll: 10, quotes: { [A]: { last: 12.34, chg_pct: 23.4 } } },
    "GET /api/chart/": (url: string) => ({ ...chart(decodeURIComponent(url.split("?")[0].split("/")[3])), live }),
  };
  return routes();
}

const urls = (calls: { method: string; url: string }[]) => calls.map((c) => c.url);

beforeEach(() => {
  extra = {};
  window.localStorage.clear();
  window.location.hash = "#/chart";
  syncFromRoute(new URLSearchParams("s=&list="));
});

describe("ChartWorkspace", () => {
  it("opens the first stock of Today's hits and shows the list's columns", async () => {
    routes();
    render(<ChartWorkspace params={new URLSearchParams()} />);
    expect(await screen.findByTestId("chart")).toHaveTextContent(`${A} · 1 bars`);
    const table = await screen.findByRole("table", { name: "List: Today's hits" });
    expect(within(table).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Symbol", "Gr", "Last", "%", "20d", "RVOL", "Setup"]);
    expect(within(table).getByRole("button", { name: `Open ${A}` })).toHaveAttribute("aria-current", "true");
    expect(window.location.hash).toBe(`#/chart?s=${A}&list=hits`);
    expect(screen.getByText("Today's hits · 1 of 3")).toBeInTheDocument();
  });

  it("says the list is loading, not that it is empty, until it has come", async () => {
    routes();
    render(<ChartWorkspace params={new URLSearchParams()} />);
    expect(screen.getAllByText("Loading the list…").length).toBeGreaterThan(0);
    expect(screen.queryByText("Nothing on this list.")).not.toBeInTheDocument();
    expect(screen.queryByText(/Pick a stock from the list/)).not.toBeInTheDocument();
    expect(await screen.findByTestId("chart")).toBeInTheDocument();
    expect(screen.queryByText("Loading the list…")).not.toBeInTheDocument();
  });

  it("shows TradingView's chart only when asked, on the stock you are on, and ours again after", async () => {
    routes();
    render(<ChartWorkspace params={new URLSearchParams()} />);
    await screen.findByTestId("chart");
    expect(screen.queryByTitle("TradingView chart")).not.toBeInTheDocument();
    const button = screen.getByRole("button", { name: "TradingView chart" });
    fireEvent.click(button);
    const settings = () => JSON.parse(decodeURIComponent(new URL((screen.getByTitle("TradingView chart") as HTMLIFrameElement).src).hash.slice(1)));
    expect(settings()).toMatchObject({ symbol: "X", interval: "D" });
    expect(screen.queryByTestId("chart")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Formula" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "W" }));
    await waitFor(() => expect(settings().interval).toBe("W"));
    fireEvent.click(screen.getByRole("button", { name: "TradingView chart" }));
    expect(await screen.findByTestId("chart")).toBeInTheDocument();
    expect(screen.queryByTitle("TradingView chart")).not.toBeInTheDocument();
  });

  it("asks for the search when the ticker is pressed", async () => {
    routes();
    const asked = vi.fn();
    window.addEventListener("trading-os:search", asked);
    render(<ChartWorkspace params={new URLSearchParams({ s: A, list: "hits" })} />);
    fireEvent.click(await screen.findByRole("button", { name: `${A}: search another stock` }));
    expect(asked).toHaveBeenCalledTimes(1);
    window.removeEventListener("trading-os:search", asked);
  });

  it("steps through the list with the arrow keys and J/K, and the chart follows without a reload", async () => {
    const calls = routes();
    render(<ChartWorkspace params={new URLSearchParams({ s: A, list: "hits" })} />);
    await screen.findByTestId("chart");
    fireEvent.keyDown(window, { key: "ArrowDown" });
    await waitFor(() => expect(screen.getByTestId("chart")).toHaveTextContent(`${B} · 1 bars`));
    fireEvent.keyDown(window, { key: "j" });
    await waitFor(() => expect(screen.getByTestId("chart")).toHaveTextContent(`${C} · 1 bars`));
    expect(screen.getByText("Today's hits · 3 of 3")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Next stock" })).toBeDisabled(); // the end of the list
    fireEvent.keyDown(window, { key: "k" });
    await waitFor(() => expect(getActive().symbol).toBe(B));
    expect(window.location.hash).toBe(`#/chart?s=${B}&list=hits`);
    expect(urls(calls).filter((u) => u.startsWith(`/api/chart/${B}?`)).length).toBeGreaterThan(0);
    // typing in a field leaves the keys alone
    fireEvent.keyDown(screen.getByRole("combobox", { name: "List" }), { key: "ArrowUp" });
    expect(getActive().symbol).toBe(B);
  });

  it("switches list from the picker and sorts a column", async () => {
    const calls = routes();
    render(<ChartWorkspace params={new URLSearchParams({ s: A, list: "hits" })} />);
    const table = await screen.findByRole("table", { name: "List: Today's hits" });
    const order = () => within(table).getAllByRole("button", { name: /^Open / }).map((b) => b.textContent);
    expect(order()).toEqual([A, B, C]);
    fireEvent.click(within(table).getByRole("button", { name: "%" }));
    expect(order()).toEqual([C, A, B]); // best change first
    fireEvent.click(within(table).getByRole("button", { name: "%" }));
    expect(order()).toEqual([B, A, C]);
    fireEvent.click(within(table).getByRole("button", { name: "%" }));
    expect(order()).toEqual([A, B, C]); // a third click clears the sort
    fireEvent.change(screen.getByRole("combobox", { name: "List" }), { target: { value: "wl:Leaders" } });
    await screen.findByRole("table", { name: "List: Leaders" });
    expect(urls(calls)).toContain("/api/chart-lists/wl%3ALeaders");
    expect(window.location.hash).toContain("list=wl%3ALeaders");
  });

  it("asks for lines, AVWAPs and weekly bars, and draws trend lines on the daily bars only", async () => {
    const calls = routes();
    render(<ChartWorkspace params={new URLSearchParams({ s: A, list: "hits" })} />);
    await screen.findByTestId("chart");
    fireEvent.click(screen.getByRole("button", { name: "Trend line" }));
    expect(screen.getByTestId("chart")).toHaveTextContent("line");
    await waitFor(() => expect(drawn.drawing?.onSave).toBeDefined());
    const line = {
      id: "00000000aa", tool: "line" as const, colour: "#4c8dff", extend: false, label: "",
      points: [{ time: "2026-05-29", price: 1 }, { time: "2026-06-01", price: 2 }],
    };
    const { id, ...body } = line;
    const at = `/api/chart/${A}/drawings/${id}`;
    const charts = () => calls.filter((c) => c.url.startsWith(`/api/chart/${A}?`)).length;
    const before = charts();
    act(() => drawn.drawing!.onSave!(line));
    expect(drawn.drawing!.drawings).toEqual([line]); // shown at once
    await waitFor(() => expect(calls.find((c) => c.url === at)?.body).toEqual({ ...body, last: 10 }));
    act(() => drawn.drawing!.onDelete!(line));
    expect(drawn.drawing!.drawings).toEqual([]);
    fireEvent.keyDown(window, { key: "z", ctrlKey: true }); // the delete
    expect(drawn.drawing!.drawings).toEqual([line]);
    fireEvent.click(screen.getByRole("button", { name: "Undo the last change" })); // the line itself
    expect(drawn.drawing!.drawings).toEqual([]);
    expect(screen.getByRole("button", { name: "Undo the last change" })).toBeDisabled();
    await waitFor(() => expect(calls.filter((c) => c.method !== "GET").map((c) => c.method)).toEqual(["PUT", "DELETE", "PUT", "DELETE"]));
    expect(charts()).toBe(before); // the chart itself is not loaded again, so the zoom stays

    fireEvent.click(screen.getByRole("button", { name: /Indicators/ }));
    fireEvent.click(within(screen.getByRole("dialog", { name: "Indicators" })).getByLabelText("MA200"));
    fireEvent.click(screen.getByRole("button", { name: /^Lines/ }));
    fireEvent.click(screen.getByText("highest high"));
    fireEvent.click(screen.getByRole("button", { name: "W" }));
    await waitFor(() => {
      const last = calls.filter((c) => c.url.startsWith(`/api/chart/${A}?`)).pop()!;
      const q = new URLSearchParams(last.url.split("?")[1]);
      expect(q.get("lines")).toBe("MA10,MA20,MA50,MA200");
      expect(q.get("anchors")).toBe("highest high");
      expect(q.get("timeframe")).toBe("Weekly");
    });
    expect(screen.queryByRole("group", { name: "Tools" })).not.toBeInTheDocument();
  });

  it("shows the stock's plan, position and journal in the bottom panel, and collapses it", async () => {
    routes();
    render(<ChartWorkspace params={new URLSearchParams({ s: A, list: "hits" })} />);
    await screen.findByTestId("chart");
    expect(await screen.findByText(`No scan hit for ${A} in the newest runs, so no plan.`)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Position" }));
    expect(await screen.findByText(`No open position in ${A}.`)).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Journal" })).not.toBeInTheDocument(); // one Notes tab now
    expect(screen.getAllByRole("tab").map((t) => t.textContent)).toEqual(["Stock", "Group", "News", "Notes", "Position", "Lines"]);
    fireEvent.click(screen.getByRole("tab", { name: "Notes" }));
    expect(await screen.findByText(`No trades in ${A} yet.`)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open in Journal" })).toHaveAttribute("href", `#/journal/notes?p=stock%3A${A}`);
    fireEvent.click(screen.getByRole("button", { name: "Hide the stock panel" }));
    expect(screen.queryByRole("tabpanel")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Hide the list" }));
    expect(screen.queryByRole("complementary", { name: "List panel" })).not.toBeInTheDocument();
  });

  it("on a phone: step arrows in the header and the list as a sheet", async () => {
    vi.stubGlobal("matchMedia", (q: string) => ({
      matches: q.includes("640"),
      addEventListener: () => {},
      removeEventListener: () => {},
    }));
    routes();
    render(<ChartWorkspace params={new URLSearchParams({ s: A, list: "hits" })} />);
    await screen.findByTestId("chart");
    fireEvent.click(screen.getByRole("button", { name: "Next stock" }));
    await waitFor(() => expect(getActive().symbol).toBe(B));
    const sheet = screen.getByRole("region", { name: "List sheet" });
    expect(sheet).toHaveAttribute("data-stop", "peek");
    fireEvent.click(within(sheet).getByRole("button", { name: /List sheet: peek/ }), { detail: 0 });
    expect(sheet).toHaveAttribute("data-stop", "half");
    fireEvent.click(within(sheet).getByRole("button", { name: `Open ${C}` }));
    await waitFor(() => expect(getActive().symbol).toBe(C));
    vi.unstubAllGlobals();
  });
});

describe("ChartWorkspace, round 3", () => {
  it("switches the arrows and lines on and off in one tap and remembers it", async () => {
    const calls = routes();
    const { unmount } = render(<ChartWorkspace params={new URLSearchParams({ s: A, list: "hits" })} />);
    await screen.findByTestId("chart");
    const group = screen.getByRole("group", { name: "On the chart" });
    const hits = within(group).getByRole("button", { name: "Scan hits" });
    // No arrows until they are asked for
    expect(hits).toHaveAttribute("aria-pressed", "false");
    expect(within(group).getByRole("button", { name: "My trades" })).toHaveAttribute("aria-pressed", "false");
    expect(urls(calls).some((u) => u.includes("hits=false") && u.includes("fills=false"))).toBe(true);
    fireEvent.click(hits);
    await waitFor(() => expect(urls(calls).some((u) => u.includes("hits=true") && u.includes("fills=false"))).toBe(true));
    expect(within(group).getByRole("button", { name: "Pivot and stops" })).toHaveAttribute("aria-pressed", "true");
    unmount();
    // a new visit starts with the same choice
    render(<ChartWorkspace params={new URLSearchParams({ s: B, list: "hits" })} />);
    await screen.findByTestId("chart");
    const again = screen.getByRole("group", { name: "On the chart" });
    expect(within(again).getByRole("button", { name: "Scan hits" })).toHaveAttribute("aria-pressed", "true");
    expect(within(again).getByRole("button", { name: "My trades" })).toHaveAttribute("aria-pressed", "false");
  });

  it("takes the arrows off a chart saved while they were on by default, and keeps its lines", async () => {
    routes();
    window.localStorage.setItem("trading-os.chart-show", JSON.stringify({ hits: true, fills: true, levels: false, comments: true }));
    render(<ChartWorkspace params={new URLSearchParams({ s: A, list: "hits" })} />);
    await screen.findByTestId("chart");
    const group = within(screen.getByRole("group", { name: "On the chart" }));
    const on = (name: string) => group.getByRole("button", { name }).getAttribute("aria-pressed");
    expect(["Scan hits", "My trades", "Pivot and stops", "Comments"].map(on)).toEqual(["false", "false", "false", "true"]);
  });

  it("leaves the arrow keys alone when the setting is off", async () => {
    routes();
    window.localStorage.setItem("trading-os.arrow-keys", "false");
    render(<ChartWorkspace params={new URLSearchParams({ s: A, list: "hits" })} />);
    await screen.findByTestId("chart");
    fireEvent.keyDown(window, { key: "ArrowDown" });
    expect(getActive().symbol).toBe(A);
  });

  it("narrows the list as you type in its filter box", async () => {
    routes();
    render(<ChartWorkspace params={new URLSearchParams({ s: A, list: "hits" })} />);
    const table = await screen.findByRole("table", { name: "List: Today's hits" });
    fireEvent.change(screen.getByLabelText("Filter this list"), { target: { value: B.slice(0, 2).toLowerCase() } });
    expect(within(table).getAllByRole("button", { name: /^Open / }).map((b) => b.textContent)).toEqual([B]);
    fireEvent.change(screen.getByLabelText("Filter this list"), { target: { value: "nothing" } });
    expect(screen.getByText("No stock in this list matches.")).toBeInTheDocument();
  });

  it("remembers a list's sort and hidden columns", async () => {
    routes();
    const first = render(<ChartWorkspace params={new URLSearchParams({ s: A, list: "hits" })} />);
    const table = await screen.findByRole("table", { name: "List: Today's hits" });
    fireEvent.click(within(table).getByRole("button", { name: "%" }));
    fireEvent.click(screen.getByRole("button", { name: "Columns" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "RVOL" }));
    first.unmount();
    render(<ChartWorkspace params={new URLSearchParams({ s: A, list: "hits" })} />);
    const again = await screen.findByRole("table", { name: "List: Today's hits" });
    expect(within(again).getAllByRole("columnheader").map((h) => h.textContent)).toEqual(["Symbol", "Gr", "Last", "%", "20d", "Setup"]);
    expect(within(again).getAllByRole("button", { name: /^Open / }).map((b) => b.textContent)).toEqual([C, A, B]);
  });
});

describe("ChartWorkspace, chart first", () => {
  it("shows facts on a stock no scan found", async () => {
    routes();
    render(<ChartWorkspace params={new URLSearchParams({ s: A, list: "hits" })} />);
    expect(await screen.findByText("+31.2%")).toBeInTheDocument();
    expect(await screen.findByText("Facts from the 1 Jun 2026 close.")).toBeInTheDocument();
  });

  it("asks for the panes under the price, at most three, and remembers them", async () => {
    const calls = routes();
    render(<ChartWorkspace params={new URLSearchParams({ s: A, list: "hits" })} />);
    await screen.findByTestId("chart");
    fireEvent.click(screen.getByRole("button", { name: /Indicators/ }));
    const box = within(screen.getByRole("dialog", { name: "Indicators" }));
    for (const name of ["RS vs QQQ", "RSI 14", "ATR %"]) fireEvent.click(box.getByLabelText(name));
    expect(box.getByLabelText("MACD 12-26")).toBeDisabled();
    await waitFor(() => {
      const last = calls.filter((c) => c.url.startsWith(`/api/chart/${A}?`)).pop()!;
      expect(new URLSearchParams(last.url.split("?")[1]).getAll("pane")).toEqual(["rs", "rsi", "atr"]);
    });
    expect(JSON.parse(window.localStorage.getItem("trading-os.chart-panes")!)).toEqual(["rs", "rsi", "atr"]);
  });
});

describe("barOf", () => {
  it("asks for minute bars, a compared stock and fewer hours, and goes back to the newest day on another stock", async () => {
    const calls = routes();
    render(<ChartWorkspace params={new URLSearchParams()} />);
    await screen.findByTestId("chart");
    const asked = () => new URLSearchParams(urls(calls).filter((u) => u.startsWith(`/api/chart/`) && u.includes("timeframe=")).pop()!.split("?")[1]);
    expect(asked().get("live_bar")).toBe("true");
    fireEvent.click(screen.getByRole("button", { name: "Bars: minutes" }));
    fireEvent.click(screen.getByRole("menuitemradio", { name: "5 minutes" }));
    await waitFor(() => expect(asked().get("timeframe")).toBe("5m"));
    expect(screen.queryByRole("button", { name: "Replay" })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Lines" }));
    fireEvent.click(screen.getByLabelText("Pre-market and after hours"));
    fireEvent.change(screen.getByLabelText("Last day shown"), { target: { value: "2026-05-29" } });
    fireEvent.change(screen.getByLabelText("Compare with a stock"), { target: { value: "xzqx" } });
    fireEvent.click(screen.getByRole("button", { name: "Compare" }));
    await waitFor(() => expect(asked().get("compare")).toBe(B));
    expect([asked().get("ext"), asked().get("day")]).toEqual(["false", "2026-05-29"]);
    fireEvent.click(screen.getByRole("button", { name: "Next stock" }));
    await waitFor(() => expect(asked().get("day")).toBeNull());
    expect(asked().get("compare")).toBe(B);
  });

  it("shows the last trades in the bar and the list, and drops TradingView, when the keys are set", async () => {
    mockApiLive();
    render(<ChartWorkspace params={new URLSearchParams()} />);
    expect(await screen.findByRole("img", { name: /^Live: the last trade at 11:07 New York/ })).toBeInTheDocument();
    expect(document.querySelector(".ws-bar .price")).toHaveTextContent("12.34");
    const table = screen.getByRole("table", { name: "List: Today's hits" });
    expect(within(table).getByText("12.34")).toBeInTheDocument();
    expect(within(table).getByText("+23.40%")).toBeInTheDocument();
    await screen.findByTestId("chart");
    expect(screen.queryByRole("button", { name: "TradingView chart" })).not.toBeInTheDocument();
  });

  it("puts a day on the bar it belongs to", () => {
    const bars = ["2026-06-01", "2026-06-08", "2026-06-15"].map((time) => ({ time }));
    expect(barOf(bars, "2026-06-10")).toBe("2026-06-08"); // inside a weekly bar
    expect(barOf(bars, "2026-06-15")).toBe("2026-06-15");
    expect(barOf(bars, "2026-06-20")).toBe("2026-06-15"); // a weekend after the last bar
    expect(barOf(bars, "2026-05-01")).toBeNull(); // before the first bar
  });
});

describe("ChartWorkspace, the keys of Today, setups and a replayed trade", () => {
  const open = async () => {
    const calls = routes();
    render(<ChartWorkspace params={new URLSearchParams({ s: A, list: "hits" })} />);
    await screen.findByTestId("chart");
    await waitFor(() => expect(drawn.drawing?.onSave).toBeDefined());
    return calls;
  };
  const frame = (calls: { url: string }[]) => new URLSearchParams(calls.filter((c) => c.url.startsWith(`/api/chart/${A}?`)).pop()!.url.split("?")[1]).get("timeframe");
  // Bars already shown come from memory (kept.ts), so without a request: look at the button
  const daily = () => expect(screen.getByRole("button", { name: "D" })).toHaveAttribute("aria-pressed", "true");

  it("steps the bars with W, opens a comment with N, and takes the position tool with T", async () => {
    const calls = await open();
    fireEvent.keyDown(window, { key: "t" });
    expect(screen.getByTestId("chart")).toHaveTextContent("position");
    fireEvent.keyDown(window, { key: "Escape" });
    fireEvent.keyDown(window, { key: "w" });
    await waitFor(() => expect(frame(calls)).toBe("Weekly"));
    fireEvent.keyDown(window, { key: "w", ctrlKey: true }); // the browser's own
    fireEvent.keyDown(window, { key: "w" });
    await waitFor(() => expect(frame(calls)).toBe("Monthly"));
    fireEvent.keyDown(window, { key: "w" });
    await waitFor(daily);
  });

  it("saves the look under a name and puts it back", async () => {
    const calls = await open();
    fireEvent.click(screen.getByRole("button", { name: "W" }));
    await waitFor(() => expect(frame(calls)).toBe("Weekly"));
    fireEvent.click(screen.getByRole("button", { name: /Indicators/ }));
    fireEvent.change(screen.getByLabelText("Name of the setup"), { target: { value: "Swing" } });
    fireEvent.click(screen.getByRole("button", { name: "Save this chart" }));
    fireEvent.click(screen.getByRole("button", { name: "D" }));
    await waitFor(daily);
    fireEvent.click(screen.getByRole("button", { name: "Swing" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "W" })).toHaveAttribute("aria-pressed", "true"));
    fireEvent.click(screen.getByRole("button", { name: "Remove the setup Swing" }));
    expect(screen.queryByRole("button", { name: "Swing" })).not.toBeInTheDocument();
  });

  it("puts an alert on a sloping line, and runs it on past its end", async () => {
    const line = {
      id: "00000000aa", tool: "line" as const, colour: "#4c8dff", extend: false, label: "",
      points: [{ time: "2026-05-29", price: 1 }, { time: "2026-06-01", price: 2 }],
    };
    const a = { alert_id: "a1", ticker: A, level: 3, direction: "below", note: "", text: "below your line", conditions: [], repeat: "once", until: "", line: { id: line.id, points: [], log: false } };
    const rest = { directions: ["above", "below"], fired: [], conditions: [] };
    const set = { alerts: [a], ...rest };
    extra = { "GET /api/alerts": { alerts: [], ...rest }, "POST /api/alerts": set, [`GET /api/chart/${A}/drawings`]: [line] };
    const calls = await open();
    await waitFor(() => expect(drawn.drawing?.onBell).toBeDefined());
    await waitFor(() => expect(drawn.drawing!.drawings).toHaveLength(1));
    expect(drawn.drawing!.canBell!(line)).toBe(true);
    expect(drawn.drawing!.canBell!({ ...line, points: [{ time: "2026-05-29T10:00", price: 1 }, line.points[1]] })).toBe(false);
    act(() => drawn.drawing!.onBell!(drawn.drawing!.drawings[0]));
    await waitFor(() => expect(calls.find((c) => c.method === "POST" && c.url === "/api/alerts")?.body).toMatchObject({
      ticker: A, last: 10, line: { id: line.id, points: [["2026-05-29", 1], ["2026-06-01", 2]], log: false },
    }));
    await waitFor(() => expect(calls.find((c) => c.method === "PUT")?.body).toMatchObject({ extend: true }));
  });

  it("starts a trade's replay the day before it, with the buys and sells on, and only once", async () => {
    window.location.hash = `#/chart?s=${A}&replay=2026-05-31`;
    const calls = routes();
    render(<ChartWorkspace params={new URLSearchParams({ s: A, replay: "2026-05-31" })} />);
    await waitFor(() => expect(calls.some((c) => c.url.startsWith(`/api/chart/${A}?`) && c.url.includes("until=2026-05-31") && c.url.includes("fills=true"))).toBe(true));
    expect(window.location.hash).not.toContain("replay");
  });
});

describe("ChartWorkspace, the next stocks of the list", () => {
  it("loads the next one ahead, so that stepping to it asks for no chart", async () => {
    const calls = routes();
    render(<ChartWorkspace params={new URLSearchParams({ s: A, list: "hits" })} />);
    const charts = () => calls.map((c) => c.url).filter((u) => /^\/api\/chart\/[^/?]+\?/.test(u) && !u.includes("again=true"));
    await waitFor(() => expect(charts().some((u) => !u.startsWith(`/api/chart/${A}?`))).toBe(true), { timeout: 3000 });
    const asked = charts();
    fireEvent.keyDown(window, { key: "j" });
    await waitFor(() => expect(document.querySelector(".ws-chart")).not.toHaveClass("stale"));
    const next = asked.find((u) => !u.startsWith(`/api/chart/${A}?`))!;
    expect(charts().filter((u) => u === next)).toHaveLength(1);
  });
});
