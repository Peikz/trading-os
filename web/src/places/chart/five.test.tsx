// The Chart's five additions after that (27 Dec 2026): group, news, volume at price.
import { fireEvent, render, screen } from "@testing-library/react";
import { inView, profileOf } from "../../components/volumeProfile";
import { mockApi } from "../../test/mockApi";
import { GroupTab } from "./GroupTab";
import { gapDays, NewsTab } from "./News";

const [A, B] = ["W", "X"].map((x) => [x, "Z", "Q", x].join(""));

describe("profileOf", () => {
  it("spreads a bar's shares over its prices, by hand", () => {
    // 100 shares over 10-14, 60 over 12-14: rows of 1 give 25, 25, 25 + 30, 25 + 30
    const p = profileOf([{ low: 10, high: 14, volume: 100 }, { low: 12, high: 14, volume: 60 }], 4)!;
    expect(p).toMatchObject({ low: 10, step: 1, top: 2 });
    expect(p.rows).toEqual([25, 25, 55, 55]);
  });
  it("puts a bar of one price in one row, and gives nothing without prices", () => {
    expect(profileOf([{ low: 10, high: 12, volume: 0 }, { low: 11.5, high: 11.5, volume: 7 }], 2)!.rows).toEqual([0, 7]);
    expect(profileOf([])).toBeNull();
    expect(profileOf([{ low: 5, high: 5, volume: 9 }])).toBeNull();
  });
  it("takes only the bars in view", () => {
    expect(inView([0, 1, 2, 3], { from: 0.6, to: 2.4 })).toEqual([1, 2]);
    expect(inView([0, 1, 2, 3], { from: -5, to: 9 })).toEqual([0, 1, 2, 3]);
    expect(inView([0, 1], { from: -9, to: -4 })).toEqual([]);
  });
});

describe("gapDays", () => {
  it("marks opens 4% or more from the close before", () => {
    const c = (time: string, open: number, close: number) => ({ time, open, close });
    const got = gapDays([c("2026-06-01", 50, 100), c("2026-06-02", 104, 100), c("2026-06-03", 103.9, 100), c("2026-06-04", 90, 90)]);
    expect(got.map((g) => g.time)).toEqual(["2026-06-02", "2026-06-04"]);
    expect(got[1].label).toBe("Opened −10.0% on 2026-06-04: news behind it");
  });
});

const moves = (chg: number) => ({ stocks: 40, chg_pct: chg, ret_22: 2, ret_63: null });
const group = {
  ticker: A, industry: "Chips", sector: "Tech", session: "2026-06-01", rank: 4, rank_of: 112, place: 2, place_of: 40,
  industry_moves: moves(1.5), sector_moves: moves(-0.5),
  rows: [{ ticker: B, place: 1, rs_pct: 95, chg_pct: 3, ret_22: 1, ret_63: 1 }, { ticker: A, place: 2, rs_pct: 80, chg_pct: 1, ret_22: 1, ret_63: null }],
};

describe("GroupTab", () => {
  it("gives the ranks and the moves, and goes to another stock of the group", async () => {
    mockApi({ [`GET /api/chart/${A}/group`]: group });
    const [pick, line] = [vi.fn(), vi.fn()];
    render(<GroupTab symbol={A} onPick={pick} line={false} onLine={line} />);
    expect(await screen.findByText(/of 112/)).toHaveTextContent(`Industry 4 of 112, strongest first. ${A} is 2 of 40 in it by RS.`);
    expect(screen.getByRole("table", { name: `${A} and its group` })).toHaveTextContent("Tech (sector)−0.5%+2.0%–");
    fireEvent.click(screen.getByRole("button", { name: B }));
    expect(pick).toHaveBeenCalledWith(B);
    fireEvent.click(screen.getByRole("button", { name: /Industry line/ }));
    expect(line).toHaveBeenCalled();
  });
  it("says when there is no industry", async () => {
    mockApi({ [`GET /api/chart/${A}/group`]: { ...group, industry: null, rows: [] } });
    render(<GroupTab symbol={A} onPick={() => {}} line={false} onLine={() => {}} />);
    expect(await screen.findByText(/has no industry/)).toBeInTheDocument();
  });
});

describe("NewsTab", () => {
  it("lists headlines, with a link only when there is one", async () => {
    const row = { time: "2026-06-01T07:30", headline: "Beats", source: "benzinga", url: "https://example.com/a", stocks: 1 };
    mockApi({ [`GET /api/chart/${A}/news`]: { on: true, rows: [row, { ...row, headline: "Movers", url: null, stocks: 12 }] } });
    render(<NewsTab symbol={A} />);
    expect(await screen.findByRole("link", { name: "Beats" })).toHaveAttribute("rel", expect.stringContaining("noreferrer"));
    expect(screen.getAllByRole("listitem")[1]).toHaveTextContent("Movers1 Jun 07:30 · benzinga · names 12 stocks");
  });
  it("says that it needs the keys", async () => {
    mockApi({ [`GET /api/chart/${A}/news`]: { on: false, rows: [] } });
    render(<NewsTab symbol={A} />);
    expect(await screen.findByText(/needs your keys/)).toBeInTheDocument();
  });
});
