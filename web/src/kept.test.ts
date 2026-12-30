import { afterEach, beforeEach, expect, test, vi } from "vitest";
import { api, chartPath } from "./api";
import { isKept, KEEP_MS } from "./kept";

let calls: string[] = [];
let answers: Record<string, unknown> = {};

beforeEach(() => {
  calls = [];
  answers = {};
  vi.stubGlobal(
    "fetch",
    vi.fn(async (path: string, init?: RequestInit) => {
      calls.push(`${init?.method ?? "GET"} ${path}`);
      const body = answers[path] ?? {};
      if (body instanceof Error) return { ok: false, statusText: body.message, json: async () => ({}) };
      return { ok: true, json: async () => body };
    }),
  );
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const q = { period: "2y", timeframe: "Daily", span: "1Y", lines: [], hits: false, fills: false, levels: true, anchors: [] };

test("two parts of a page asking the same share one request, and so does coming back", async () => {
  await Promise.all([api.chartLists(), api.chartLists()]);
  await api.chartLists();
  expect(calls).toHaveLength(1);
});

test("an answer is asked for again after a minute", async () => {
  vi.useFakeTimers();
  await api.chartLists();
  vi.advanceTimersByTime(KEEP_MS + 1);
  await api.chartLists();
  expect(calls).toHaveLength(2);
});

test("after a save everything is asked for again; a sizing that only computes keeps it", async () => {
  await api.drawings("AAA");
  await api.tradeSize({} as never);
  await api.drawings("AAA");
  expect(calls.filter((c) => c.startsWith("GET"))).toHaveLength(1);
  await api.addLevel("AAA", 10);
  await api.drawings("AAA");
  expect(calls.filter((c) => c.startsWith("GET"))).toHaveLength(2);
});

test("an answer that was on its way during a save is not kept", async () => {
  const old = api.drawings("AAA");
  await api.addLevel("AAA", 10);
  await old;
  await api.drawings("AAA");
  expect(calls.filter((c) => c.startsWith("GET"))).toHaveLength(2);
});

test("a pull empties the memory only when it brought something", async () => {
  answers["/api/sync/pull"] = { ok: true, message: "Already up to date." };
  await api.chartLists();
  await api.pull();
  await api.chartLists();
  expect(calls.filter((c) => c.startsWith("GET"))).toHaveLength(1);
  answers["/api/sync/pull"] = { ok: true, message: "3 files changed" };
  await api.pull();
  await api.chartLists();
  expect(calls.filter((c) => c.startsWith("GET"))).toHaveLength(2);
});

test("a refresh empties the memory", async () => {
  await api.chartLists();
  window.dispatchEvent(new Event("trading-os:refresh"));
  await api.chartLists();
  expect(calls).toHaveLength(2);
});

test("an error is not kept", async () => {
  answers["/api/chart-lists"] = new Error("down");
  await expect(api.chartLists()).rejects.toThrow("down");
  answers["/api/chart-lists"] = { lists: [] };
  await expect(api.chartLists()).resolves.toEqual({ lists: [] });
});

test("alerts, live prices and the live chart's own questions are never kept", async () => {
  for (let i = 0; i < 2; i++) {
    await api.alerts();
    await api.live(["AAA"]);
    await api.chart("AAA", q, true);
  }
  expect(calls).toHaveLength(6);
  expect(isKept(chartPath("AAA", q))).toBe(false);
  await api.chart("AAA", q);
  expect(isKept(chartPath("AAA", q))).toBe(true);
  await api.chart("AAA", { ...q, until: "2026-01-05" });
  expect(isKept(chartPath("AAA", { ...q, until: "2026-01-05" }))).toBe(false);
});
