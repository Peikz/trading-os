import { describe, expect, it } from "vitest";
import { endOfBar, outcome, randomBar, type ReplayTrade, signedR, wrongStop } from "./trade";

const bar = (time: string, open: number, high: number, low: number, close: number) => ({ time, open, high, low, close });
const DAYS = [
  bar("2026-06-01", 10, 10.5, 9, 10), // bought at this close; its low was under the stop before that
  bar("2026-06-02", 10, 12, 9.8, 11),
  bar("2026-06-03", 11, 13, 10.5, 12),
  bar("2026-06-04", 9, 9.2, 8.5, 9), // opens under the stop
];
const long: ReplayTrade = { id: 1, side: "long", day: "2026-06-01", entry: 10, stop: 9.5, exit: null };

describe("a practice trade", () => {
  it("is not there before its day, and stands at 0R on it", () => {
    expect(outcome(long, [bar("2026-05-29", 9, 9, 9, 9)])).toBeNull();
    expect(outcome(long, DAYS.slice(0, 1))).toMatchObject({ state: "open", r: 0, held: 0 });
  });
  it("counts the move in risks", () => {
    expect(outcome(long, DAYS.slice(0, 3))).toEqual({ state: "open", day: "2026-06-03", price: 12, held: 2, r: 4 });
  });
  it("fills a gap past the stop at the open, not at the stop", () => {
    expect(outcome(long, DAYS)).toEqual({ state: "stopped", day: "2026-06-04", price: 9, held: 3, r: -2 });
  });
  it("closed by you stays closed, and a step back opens it again", () => {
    const t = { ...long, exit: { day: "2026-06-03", price: 12 } };
    expect(outcome(t, DAYS)).toMatchObject({ state: "closed", r: 4, held: 2 });
    expect(outcome(t, DAYS.slice(0, 2))).toMatchObject({ state: "open", r: 2 });
  });
  it("a short gains when the price falls and is stopped above", () => {
    const short: ReplayTrade = { ...long, side: "short", stop: 14 };
    expect(outcome(short, DAYS)).toMatchObject({ state: "open", r: 0.25 });
    expect(outcome({ ...short, stop: 12.5 }, DAYS)).toMatchObject({ state: "stopped", price: 12.5, r: -1 });
  });
  it("wants the stop on the right side", () => {
    expect(wrongStop("long", 10, 9)).toBeNull();
    expect(wrongStop("long", 10, 10)).toMatch(/under/);
    expect(wrongStop("short", 10, 9)).toMatch(/over/);
    expect(wrongStop("long", 10, Number(""))).toMatch(/Give/);
  });
  it("signs its R", () => {
    expect([signedR(2.04), signedR(-1)]).toEqual(["+2.0R", "−1.0R"]);
  });
});

describe("where a replay starts", () => {
  it("a clicked week is whole", () => {
    const weeks = [{ time: "2026-06-01" }, { time: "2026-06-08" }];
    expect(endOfBar(weeks, 0, true)).toBe("2026-06-01");
    expect(endOfBar(weeks, 0, false)).toBe("2026-06-07");
  });
  it("a random bar has days before and after it", () => {
    for (const n of [2, 10, 24, 504]) {
      for (const x of [0, 0.5, 0.9999]) {
        const i = randomBar(n, () => x);
        expect(i).toBeGreaterThanOrEqual(0);
        expect(i).toBeLessThan(n - 1);
      }
    }
    expect(randomBar(504, () => 0)).toBe(60);
    expect(randomBar(504, () => 0.9999)).toBe(463);
  });
});
