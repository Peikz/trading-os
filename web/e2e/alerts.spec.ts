// Price alerts on the Chart: the bell tool, a drag, the form with its conditions, a line's bell,
// delete, and the same by touch; and an alert with conditions on the alerts page.
import type { APIRequestContext, Page } from "@playwright/test";
import { expect, open, test, TICKERS } from "./fixtures";

const T = TICKERS[4];
type Alert = { alert_id: string; ticker: string; level: number | null; direction: string; text: string; repeat: string; until: string };
const stored = async (request: APIRequestContext, t = T) =>
  ((await (await request.get("/api/alerts")).json()) as { alerts: Alert[] }).alerts.filter((a) => a.ticker === t);
const layer = (page: Page) => page.locator(".ws-chart:not(.second) .drawings");
const pick = (page: Page, name: string) => page.getByRole("group", { name: "Tools" }).getByRole("button", { name, exact: true }).click();
const lineY = async (page: Page) => Number(await layer(page).locator('[data-tool="alert"] line').first().getAttribute("y1"));
async function box(page: Page) {
  const chart = page.getByLabel("Chart", { exact: true });
  await expect(chart.locator("canvas").first()).toBeVisible();
  await expect(layer(page)).toBeVisible();
  return (await chart.boundingBox())!;
}

test.beforeEach(async ({ request }) => {
  for (const a of await stored(request)) await request.delete(`/api/alerts/${a.alert_id}`);
});

test("the bell sets an alert, a drag moves it, the form adds conditions, Delete removes it", async ({ page, request }) => {
  await open(page, `chart?s=${T}`);
  const b = await box(page);
  await pick(page, "Price alert (click a price)");
  await page.mouse.click(b.x + b.width * 0.4, b.y + b.height * 0.12);
  await expect(page.locator(".flash")).toContainText(`Alert set: ${T} above`);
  await expect(layer(page).locator('[data-tool="alert"] text')).toHaveText(/^above \d+\.\d\d$/);
  const [first] = await stored(request);
  expect(first).toMatchObject({ direction: "above", repeat: "once" });

  // Dragged under the last price it waits for a fall; it is still the same alert
  const y = b.y + (await lineY(page));
  await page.mouse.move(b.x + b.width * 0.3, y);
  await page.mouse.down();
  await page.mouse.move(b.x + b.width * 0.3, b.y + b.height * 0.7, { steps: 5 });
  await page.mouse.up();
  await expect.poll(async () => (await stored(request))[0]?.direction).toBe("below");
  const [moved] = await stored(request);
  expect(moved.alert_id).toBe(first.alert_id);
  expect(moved.level!).toBeLessThan(first.level!);

  await page.getByRole("button", { name: "Edit alert" }).click();
  const form = page.getByRole("dialog", { name: "Edit alert" });
  await form.getByLabel("When it trades").selectOption("above");
  await form.getByLabel("Add a condition").selectOption("rvol");
  await form.getByLabel("RVOL: value").fill("2.5");
  await form.getByLabel("Add a condition").selectOption("vwap");
  await form.getByLabel("How often").selectOption("daily");
  await page.screenshot({ path: "test-results/alert-chart-form.png" });
  await form.getByRole("button", { name: "Save alert" }).click();
  await expect(form).toHaveCount(0);
  await expect(layer(page).locator('[data-tool="alert"] text')).toHaveText(/^above \d+\.\d\d · RVOL ≥ 2\.5 · above VWAP$/);
  await page.screenshot({ path: "test-results/alert-chart.png" });

  await page.reload();
  await expect(layer(page).locator('[data-tool="alert"]')).toHaveCount(1);
  const again = await box(page);
  await page.mouse.click(again.x + again.width * 0.3, again.y + (await lineY(page)));
  await expect(page.getByRole("toolbar", { name: "Price alert selected" })).toBeVisible();
  await page.keyboard.press("Delete");
  await expect(layer(page).locator('[data-tool="alert"]')).toHaveCount(0);
  await expect.poll(async () => (await stored(request)).length).toBe(0);
});

test("a horizontal line's bell sets an alert at its price", async ({ page, request }) => {
  await open(page, `chart?s=${T}`);
  const b = await box(page);
  await pick(page, "Horizontal line");
  await page.mouse.click(b.x + b.width * 0.5, b.y + b.height * 0.2);
  await page.getByRole("button", { name: "Set alert" }).click();
  await expect.poll(async () => (await stored(request)).length).toBe(1);
  const lines = (await (await request.get(`/api/chart/${T}/drawings`)).json()) as { id: string; points: { price: number }[] }[];
  expect((await stored(request))[0].level).toBeCloseTo(lines[lines.length - 1].points[0].price, 2);
  for (const l of lines) await request.delete(`/api/chart/${T}/marks/${l.id}`);
});

test("the alerts page: conditions without a price, then changed", async ({ page, request }) => {
  await open(page, "watchlists?show=alerts");
  await page.getByLabel("Ticker", { exact: true }).fill(T);
  await page.getByLabel("Add a condition").selectOption("extreme");
  await page.getByLabel("Add a condition").selectOption("change");
  await page.getByLabel("Change today: value").fill("4");
  await page.screenshot({ path: "test-results/alert-page.png" });
  await page.getByRole("button", { name: "Add alert" }).click();
  await expect(page.locator("p.ok")).toHaveText(`Alert set: ${T} new 52-week high · change ≥ 4%.`);
  await page.getByRole("button", { name: `Edit ${T} new 52-week high` }).click();
  await page.getByLabel("Price", { exact: true }).fill("99.5");
  await page.getByRole("button", { name: "Remove the condition Change today" }).click();
  await page.getByLabel("Last day").fill("2099-01-02");
  await page.getByRole("button", { name: "Save alert" }).click();
  await expect(page.locator("p.ok")).toHaveText(`Alert changed: ${T} above 99.50 · new 52-week high.`);
  expect(await stored(request)).toMatchObject([{ level: 99.5, until: "2099-01-02" }]);
});

test("a refused alert says why and keeps the form", async ({ page, guard }) => {
  guard.allow(/^\/api\/alerts$/, 400);
  await open(page, "watchlists?show=alerts");
  await page.getByLabel("Ticker", { exact: true }).fill(T);
  await page.getByRole("button", { name: "Add alert" }).click();
  await expect(page.getByRole("alert")).toHaveText("give a price or a condition");
  await expect(page.getByLabel("Ticker", { exact: true })).toHaveValue(T);
});

test.describe("on a phone", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true });
  test("the bell sets an alert by touch and its form fits", async ({ page, request }) => {
    await open(page, `chart?s=${T}`);
    const b = await box(page);
    const bell = page.getByRole("button", { name: "Price alert (click a price)" });
    await expect(bell).toBeInViewport({ ratio: 1 }); // seen without swiping the row of tools
    await page.screenshot({ path: "test-results/phone-bell.png" });
    await bell.tap();
    await page.touchscreen.tap(b.x + b.width * 0.5, b.y + b.height * 0.25);
    await expect.poll(async () => (await stored(request)).length).toBe(1);
    await page.getByRole("button", { name: "Edit alert" }).tap();
    const form = page.getByRole("dialog", { name: "Edit alert" });
    await form.getByLabel("Add a condition").selectOption("rvol");
    await form.getByLabel("Add a condition").selectOption("time");
    await page.screenshot({ path: "test-results/phone-alert-form.png" });
    await form.getByRole("button", { name: "Save alert" }).tap();
    await expect(form).toHaveCount(0);
    await expect.poll(async () => (await stored(request))[0].text).toMatch(/RVOL ≥ 2 · from 10:30 NY$/);
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
  });
});
