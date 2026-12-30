// The replay on the Chart: start on a past day, step and play, a practice trade, and nothing of
// today on the page while it runs.
import type { Page } from "@playwright/test";
import { expect, open, test, TICKERS } from "./fixtures";

const T = TICKERS[4];
type Answer = { candles: { time: string; low: number; close: number }[] };

const bar = (page: Page) => page.getByRole("region", { name: "Replay" });
const day = (page: Page) => bar(page).getByRole("status");
const full = async (page: Page) => (await (await page.request.get(`/api/chart/${T}`)).json()) as Answer;
const named = (d: string) =>
  new Date(`${d}T00:00:00Z`).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });

async function startOn(page: Page, d: string) {
  await page.getByRole("button", { name: "Replay", exact: true }).click();
  await bar(page).getByLabel("Start day").fill(d);
  await bar(page).getByRole("button", { name: "Start", exact: true }).click();
  await expect(day(page)).toHaveText(named(d));
}

test("start on a day, step, play, and stop; today's numbers are put away", async ({ page }) => {
  const { candles } = await full(page);
  const at = candles.length - 60;
  await open(page, `chart?s=${T}`);
  const price = page.locator(".ws-bar .price");
  await expect(price).toHaveText(candles[candles.length - 1].close.toFixed(2));
  const answers: string[] = [];
  page.on("response", async (r) => {
    if (r.url().includes("until=")) answers.push(await r.text());
  });
  await startOn(page, candles[at].time);
  await expect(price).toHaveText(candles[at].close.toFixed(2));
  await expect(page.getByLabel("List panel")).toHaveCount(0);
  await expect(page.getByLabel("Stock panel", { exact: true })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Price alert (click a price)" })).toHaveCount(0);

  await page.keyboard.press("ArrowRight");
  await expect(day(page)).toHaveText(named(candles[at + 1].time));
  await expect(price).toHaveText(candles[at + 1].close.toFixed(2));
  await bar(page).getByRole("button", { name: "Step back" }).click();
  await expect(day(page)).toHaveText(named(candles[at].time));
  await page.screenshot({ path: "test-results/replay.png" });

  // The arrow down does not leave the stock
  await page.keyboard.press("ArrowDown");
  await expect(page.locator(".ws-bar .ticker")).toHaveText(T);

  await bar(page).getByRole("button", { name: "5×" }).click();
  await bar(page).getByRole("button", { name: "Play", exact: true }).click();
  // Five days a second: the day may have passed by the time we look
  const days = candles.map((c) => named(c.time));
  await expect.poll(async () => days.indexOf(await day(page).innerText())).toBeGreaterThanOrEqual(at + 4);
  await bar(page).getByRole("button", { name: "Pause" }).click();
  await expect(bar(page).getByRole("button", { name: "Play", exact: true })).toBeVisible();
  // Nothing after the day shown (and the day to ask for next) ever came to the browser
  const newest = candles[candles.length - 1].time;
  expect(answers.length).toBeGreaterThan(3);
  for (const a of answers) expect(a).not.toContain(newest);

  await bar(page).getByRole("button", { name: "Stop replay" }).click();
  await expect(bar(page)).toHaveCount(0);
  await expect(price).toHaveText(candles[candles.length - 1].close.toFixed(2));
  await expect(page.getByLabel("List panel")).toBeVisible();
});

test("the zoom stays from day to day, and a click on a bar starts there", async ({ page }) => {
  await open(page, `chart?s=${T}`);
  await page.getByRole("button", { name: "Replay", exact: true }).click();
  await expect(page.getByText("Click the bar to start from.")).toBeVisible();
  const box = page.getByLabel("Chart", { exact: true });
  const b = (await box.boundingBox())!;
  await page.mouse.click(b.x + b.width * 0.5, b.y + b.height * 0.4);
  await expect(day(page)).toHaveText(/20\d\d$/);
  // The same canvas is used for the next day: the chart is not built again
  await box.locator("canvas").first().evaluate((c) => ((c as HTMLElement).dataset.mine = "yes"));
  const before = await day(page).textContent();
  await page.keyboard.press("ArrowRight");
  await expect(day(page)).not.toHaveText(before!);
  await expect(box.locator("canvas").first()).toHaveAttribute("data-mine", "yes");
  // Weeks: a step is a week
  const weekly = () => page.waitForResponse((r) => r.url().includes("timeframe=Weekly") && r.url().includes("until="));
  const weeks = weekly();
  await page.getByRole("group", { name: "Bars" }).getByRole("button", { name: "W", exact: true }).click();
  await (await weeks).finished();
  await expect(page.getByRole("group", { name: "Tools" })).toHaveCount(0); // the weeks are on the chart
  const step = weekly();
  await page.keyboard.press("ArrowRight");
  const { replay } = (await (await step).json()) as { replay: { day: string; days: unknown[] } };
  await expect(day(page)).toHaveText(named(replay.day));
  expect(replay.days.length).toBeGreaterThan(100);
});

test("a practice trade: the stop is checked, the result counts in R, and it is not in the journal", async ({ page }) => {
  const { candles } = await full(page);
  const at = candles.length - 80;
  const fills = await (await page.request.get("/api/positions")).text();
  await open(page, `chart?s=${T}`);
  await startOn(page, candles[at].time);
  const trade = bar(page).getByLabel("Practice trade");
  await trade.getByRole("button", { name: "Buy" }).click();
  await trade.getByLabel("Stop").fill("9999");
  await expect(trade.getByText("The stop must be under the entry.")).toBeVisible();
  await expect(trade.getByRole("button", { name: "Start trade" })).toBeDisabled();
  const entry = candles[at].close;
  const stop = Number((entry / 2).toFixed(2));
  await trade.getByLabel("Stop").fill(String(stop));
  await trade.getByRole("button", { name: "Start trade" }).click();
  await expect(trade).toContainText(`Bought ${entry.toFixed(2)}, stop ${stop.toFixed(2)}`);
  await expect(trade).toContainText("+0.0R");
  await bar(page).getByRole("button", { name: "Step forward" }).click();
  const r = (candles[at + 1].close - entry) / (entry - stop);
  await expect(trade).toContainText(`${r >= 0 ? "+" : "−"}${Math.abs(r).toFixed(1)}R`);
  await page.screenshot({ path: "test-results/replay-trade.png" });
  await trade.getByRole("button", { name: "Close trade" }).click();
  await expect(trade).toContainText("Closed");
  await expect(trade.getByRole("button", { name: "Buy" })).toBeVisible();
  expect(await (await page.request.get("/api/positions")).text()).toBe(fills);
});

test.describe("on a phone", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true });
  test("the replay's buttons are under the chart and fit", async ({ page }) => {
    await open(page, `chart?s=${T}`);
    await page.getByRole("button", { name: "Replay", exact: true }).tap();
    await bar(page).getByRole("button", { name: "Random day" }).tap();
    await expect(day(page)).toHaveText(/20\d\d$/);
    const before = await day(page).textContent();
    await bar(page).getByRole("button", { name: "Step forward" }).tap();
    await expect(day(page)).not.toHaveText(before!);
    await page.screenshot({ path: "test-results/replay-phone.png" });
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
  });
});
