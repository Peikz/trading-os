// The Chart's six additions of 27 Dec 2026: trade box, saved setups, earnings, keys.
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { mockApi } from "../../test/mockApi";
import type { Drawing } from "../../drawings/model";
import { earningsLines } from "./earnings";
import { lookOf, withSetup } from "./setups";
import { askFor, TradeBox } from "./TradeBox";

const T = ["V", "Z", "Q", "V"].join("");
const position: Drawing = {
  id: "00000000bb", tool: "position", colour: null, extend: false, label: "",
  points: [{ time: "2026-06-01", price: 50 }, { time: "2026-06-01", price: 49 }, { time: "2026-06-01", price: 53 }],
};
const size = {
  shares: 400, suggested: 400, capped: false, usual_risk_pct: 0.5, currency: "USD", usd_rate: 1, kind: "stop",
  kinds: { market: "Market", limit: "Limit", stop: "Stop" }, order: `${T}: Buy 400`, warnings: ["A margin call would come first."],
  position_usd: 20000, position_pct: 200, risk_usd: 400, risk_pct: 4, exposure_usd: 20000, leverage: 2, borrowed_usd: 10000,
  interest_day_usd: 2.19, call_price: 41.67, gaps: [{ pct: 10, loss_usd: 2000, loss_pct: 20 }],
};

beforeEach(() => window.localStorage.clear());

describe("TradeBox", () => {
  it("asks with what is typed, and leaves the rest to your settings", () => {
    const off = { on: false, need: "50", rate: "8" };
    expect(askFor(T, position, 48, "", "", "", off)).toMatchObject({
      ticker: T, direction: "long", entry: 50, stop: 49, target: 53, last: 48, margin: false, risk_pct: undefined, shares: undefined, kind: undefined,
    });
    expect(askFor(T, position, null, "0.25", "12.9", "limit", { on: true, need: "40", rate: "0" })).toMatchObject({
      risk_pct: 0.25, shares: 12, kind: "limit", margin: true, need_pct: 40, rate_pct: 0, last: undefined,
    });
  });

  it("shows the margin risk, remembers the choice, and saves the plan that is on screen", async () => {
    const calls = mockApi({ "POST /api/trade/size": size, "POST /api/trade/plan": { plan_id: "p", message: "Saved as a plan." } });
    const saved = vi.fn();
    render(<TradeBox symbol={T} drawing={position} last={48} onClose={() => {}} onSaved={saved} />);
    fireEvent.click(screen.getByLabelText("Use margin"));
    expect(await screen.findByText("$10,000")).toBeInTheDocument();
    expect(screen.getByText("41.67")).toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("margin call");
    expect(screen.getByText(/costs/)).toHaveTextContent("−10% costs 20.0%");
    fireEvent.change(screen.getByLabelText("Shares"), { target: { value: "100" } });
    await waitFor(() => expect(calls.pop()).toMatchObject({ url: "/api/trade/size", body: { shares: 100, margin: true } }));
    fireEvent.click(screen.getByRole("button", { name: "Save as plan" }));
    expect(await screen.findByText("Saved as a plan.")).toBeInTheDocument();
    expect(calls.find((c) => c.url === "/api/trade/plan")?.body).toMatchObject({ ticker: T, shares: 100, entry: 50, stop: 49 });
    expect(screen.getByRole("button", { name: "Save as plan" })).toBeDisabled(); // not twice
    expect(saved).toHaveBeenCalled();
    expect(JSON.parse(window.localStorage.getItem("trading-os.chart-margin")!).on).toBe(true);
  });

  it("says why there is no trade", async () => {
    render(<TradeBox symbol={T} drawing={position} last={48} onClose={() => {}} onSaved={() => {}} />);
    mockApi({});
    expect(await screen.findByText(/no route/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save as plan" })).not.toBeInTheDocument();
  });
});

describe("saved setups", () => {
  it("keeps the look, not the day or the stock compared, and replaces one of the same name", () => {
    const q = { timeframe: "Weekly", lines: ["MA10"], panes: ["RSI"], day: "2026-06-01", until: "2026-06-01" } as never;
    expect(lookOf(q)).toEqual({ timeframe: "Weekly", lines: ["MA10"], panes: ["RSI"] });
    const s = (name: string, log = false) => ({ name, look: {}, log, second: { on: false, frame: "Weekly" } });
    expect(withSetup([s("EP"), s("Swing")], s("ep", true)).map((x) => [x.name, x.log])).toEqual([["ep", true], ["Swing", false]]);
  });
});

describe("earningsLines", () => {
  const e = {
    day: "2026-08-04", timing: "after-close", gap_pct: 10, move_pct: -3.25, quarter: "Q2 2026",
    eps_growth: 50, sales_growth: null, filed: "2026-08-05",
  };
  it("gives the gap, the move and the growth", () => {
    expect(earningsLines(e)).toEqual([
      "Earnings 2026-08-04, reported after the close the day before",
      "Opened +10.0%, closed −3.3%",
      "Q2 2026: EPS +50.0% on a year earlier",
    ]);
  });
  it("keeps the figures back in a replay until they were filed", () => {
    expect(earningsLines(e, "2026-08-04")).toHaveLength(2);
    expect(earningsLines(e, "2026-08-05")).toHaveLength(3);
  });
});
