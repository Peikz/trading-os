// One chart (27 Dec 2026): minute bars and prices that move, drawings on them, log and compare.
// Runs against the server with a stand-in for Alpaca (tests/e2e/fake_alpaca.py).
import type { Page } from "@playwright/test";
import { LIVE_PORT } from "../playwright.config";
import { expect, test, TICKERS } from "./fixtures";

test.use({ baseURL: `http://127.0.0.1:${LIVE_PORT}` });
const T = TICKERS[4];

test.beforeEach(async ({ request }) => {
  for (const d of await (await request.get(`/api/chart/${T}/drawings`)).json()) await request.delete(`/api/chart/${T}/marks/${d.id}`);
  for (const a of (await (await request.get("/api/alerts")).json()).alerts.filter((x: { ticker: string }) => x.ticker === T)) await request.delete(`/api/alerts/${a.alert_id}`);
});

/** The page asks again every second here, so it is never idle: wait for the chart instead. */
async function chart(page: Page) {
  await page.goto(`/#/chart?s=${T}`);
  await expect(page.locator(".ws-chart canvas").first()).toBeVisible();
  await expect(page.locator(".ws-bar .live-dot")).toBeVisible();
}
async function minutes(page: Page, name: string) {
  await page.getByRole("button", { name: /^Bars: minutes/ }).click();
  await page.getByRole("menuitemradio", { name, exact: true }).click();
  await expect(page.getByLabel("Lines on the chart").getByText("VWAP")).toBeVisible();
}

test("the price moves in the bar, the list and on the chart without a reload", async ({ page }) => {
  await chart(page);
  const price = page.locator(".ws-bar .price");
  const first = Number(await price.textContent());
  await expect.poll(async () => Number(await price.textContent())).toBeGreaterThan(first);
  const cell = page.locator(".wl tbody tr").first().locator("td.num").first();
  const was = await cell.textContent();
  await expect(cell).not.toHaveText(was ?? "");
  // The daily chart has today's candle, one more than the stored bars
  const stored = await (await page.request.get(`/api/chart/${T}`)).json();
  const now = await (await page.request.get(`/api/chart/${T}?live_bar=true`)).json();
  expect(now.candles.length).toBe(stored.candles.length + 1);
  await expect(page.getByRole("button", { name: "TradingView chart" })).toHaveCount(0);
  await page.setViewportSize({ width: 1280, height: 900 }); // the bar's last button stays in view
  const last = (await page.getByRole("button", { name: "Hide the list" }).boundingBox())!;
  expect(last.x + last.width).toBeLessThanOrEqual(1280);
});

test("minute bars take drawings, which stay while the bars move and stay off the daily chart", async ({ page }) => {
  await chart(page);
  await minutes(page, "5 minutes");
  const box = (await page.getByLabel("Chart", { exact: true }).boundingBox())!;
  await page.getByRole("button", { name: "Trend line" }).click();
  await page.mouse.click(box.x + box.width * 0.62, box.y + box.height * 0.5);
  // Both points are on today; several answers come in between the two clicks: the half-made line must survive them
  await page.waitForTimeout(3500);
  await page.mouse.click(box.x + box.width * 0.8, box.y + box.height * 0.4);
  const line = page.locator('.drawings g[data-tool="line"]');
  await expect(line).toHaveCount(1);
  await page.keyboard.press("Escape");
  // The line is on the screen before the server has it: wait for the save
  const saved = async () => (await page.request.get(`/api/chart/${T}/drawings`)).json();
  await expect.poll(async () => (await saved()).length).toBe(1);
  expect((await saved())[0].points[0].time).toMatch(/^\d{4}-\d\d-\d\dT\d\d:\d\d$/);
  await page.screenshot({ path: "test-results/live-5m.png" });

  await page.getByRole("button", { name: "Price alert (click a price)" }).click();
  await page.mouse.click(box.x + box.width * 0.5, box.y + box.height * 0.3);
  await expect(page.locator('.drawings g[data-tool="alert"]')).toHaveCount(1);
  await page.getByRole("button", { name: "D", exact: true }).click();
  await expect(line).toHaveCount(0);
  await expect(page.locator('.drawings g[data-tool="alert"]')).toHaveCount(1);
});

test("the zoom stays when a new price comes", async ({ page }) => {
  await chart(page);
  await minutes(page, "1 minute");
  const box = (await page.getByLabel("Chart", { exact: true }).boundingBox())!;
  await page.getByRole("button", { name: "Vertical line" }).click();
  await page.mouse.click(box.x + box.width * 0.5, box.y + box.height * 0.5);
  const line = page.locator('.drawings g[data-tool="vline"] line');
  await expect(line).toHaveCount(1);
  await page.mouse.move(box.x + box.width * 0.5, box.y + box.height * 0.5);
  await page.mouse.wheel(0, -400);
  await page.waitForTimeout(500);
  const at = Number(await line.getAttribute("x1"));
  await page.waitForTimeout(3500);
  expect(Math.abs(Number(await line.getAttribute("x1")) - at)).toBeLessThan(30);
});

test("log scale, compare, a past day, and a second chart of minutes beside the days", async ({ page }) => {
  await chart(page);
  await page.getByRole("button", { name: "Log", exact: true }).click();
  await expect(page.getByRole("button", { name: "Log", exact: true })).toHaveAttribute("aria-pressed", "true");
  await page.getByRole("button", { name: "Lines", exact: true }).click();
  await page.getByLabel("Compare with a stock").fill(TICKERS[2]);
  await page.getByRole("button", { name: "Compare", exact: true }).click();
  await expect(page.getByLabel("Lines on the chart").first().getByText(TICKERS[2])).toContainText("%");
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "Second chart", exact: true }).click();
  await page.getByRole("button", { name: /^Second chart bars: minutes/ }).click();
  await page.getByRole("menuitemradio", { name: "15 minutes", exact: true }).click();
  await expect(page.locator(".second").getByText("VWAP")).toBeVisible();
  await page.screenshot({ path: "test-results/live-two.png" });
});

test.describe("on a phone", () => {
  test.use({ viewport: { width: 375, height: 812 }, hasTouch: true, isMobile: true });
  test("the minutes are beside D, W and M, and nothing runs off the side", async ({ page }) => {
    await page.goto(`/#/chart?s=${T}`);
    await expect(page.locator(".ws-phone-head .live-dot")).toBeVisible();
    await page.getByRole("button", { name: /^Bars: minutes/ }).click();
    await page.getByRole("menuitemradio", { name: "5 minutes", exact: true }).click();
    await expect(page.getByLabel("Lines on the chart").getByText("VWAP")).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
    await page.screenshot({ path: "test-results/live-phone.png" });
  });
});

test("without keys the minutes say how to get them", async ({ page }) => {
  await page.goto(`http://127.0.0.1:${LIVE_PORT - 1000}/#/chart?s=${T}`);
  await page.getByRole("button", { name: /^Bars: minutes/ }).click();
  await page.getByRole("menuitemradio", { name: "5 minutes", exact: true }).click();
  await expect(page.getByText(/need the Alpaca keys on this PC/)).toBeVisible();
  await expect(page.getByRole("button", { name: "TradingView chart" })).toBeVisible();
});
