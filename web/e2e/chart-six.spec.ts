// The Chart's six additions of 27 Dec 2026: shares and risk of a drawn position (also on margin),
// the replay of a trade from the Journal, alerts on sloping lines, earnings days, the keys of
// Today, and saved setups.
import type { APIRequestContext, Page } from "@playwright/test";
import { expect, open, test, TICKERS } from "./fixtures";

const T = TICKERS[5];
type Mark = { id: string; tool: string; extend: boolean; points: { time: string; price: number }[] };
type Alert = { alert_id: string; ticker: string; level: number; direction: string; text: string; line: { id: string } | null };
const drawings = async (r: APIRequestContext, t = T) => (await (await r.get(`/api/chart/${t}/drawings`)).json()) as Mark[];
const alerts = async (r: APIRequestContext, t = T) => ((await (await r.get("/api/alerts")).json()) as { alerts: Alert[] }).alerts.filter((a) => a.ticker === t);
const layer = (page: Page) => page.locator(".ws-chart:not(.second) .drawings");
const bar = (page: Page) => page.locator(".draw-bar");

async function spots(page: Page) {
  const chart = page.getByLabel("Chart", { exact: true });
  await expect(chart.locator("canvas").first()).toBeVisible();
  await expect(layer(page)).toBeVisible();
  const b = (await chart.boundingBox())!;
  return (x: number, y: number): [number, number] => [b.x + b.width * x, b.y + b.height * y];
}
const pick = (page: Page, name: string) => page.getByRole("group", { name: "Tools" }).getByRole("button", { name, exact: true }).click();

test.beforeEach(async ({ request }) => {
  for (const a of await alerts(request)) await request.delete(`/api/alerts/${a.alert_id}`);
  for (const d of await drawings(request)) await request.delete(`/api/chart/${T}/marks/${d.id}`);
});

test("a drawn position: shares, margin risk, copy and save as plan", async ({ page, request, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await open(page, `chart?s=${T}`);
  const at = await spots(page);
  await pick(page, "Long or short position");
  await page.mouse.click(...at(0.5, 0.4));
  await page.mouse.click(...at(0.6, 0.45));
  await bar(page).getByRole("button", { name: "Shares & risk" }).click();
  const box = page.getByRole("dialog", { name: "Shares and risk" });
  const facts = box.getByLabel("The trade's numbers");
  await expect(facts).toContainText("Loss at the stop");
  await expect(facts).not.toContainText("Margin call");
  await box.getByLabel("Use margin").check();
  await expect(facts).toContainText("Margin call");
  await box.getByLabel("Shares").fill("3");
  await expect(box.locator("code")).toContainText("Buy 3");
  await page.screenshot({ path: "test-results/trade-box.png" });
  await box.getByRole("button", { name: "Copy for Saxo" }).click();
  await expect(box.getByRole("button", { name: "Copied" })).toBeVisible();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toContain(`${T}: Buy 3`);
  await box.getByRole("button", { name: "Save as plan" }).click();
  await expect(box.getByRole("status")).toContainText("Saved as a plan");
  await page.keyboard.press("Escape");
  await expect(box).toHaveCount(0);
  await page.keyboard.press("t");
  await expect(box).toBeVisible();
  expect((await drawings(request)).map((d) => d.tool)).toEqual(["position"]);
});

test("the margin box fits a phone", async ({ page, request }) => {
  const { candles } = (await (await request.get(`/api/chart/${T}`)).json()) as { candles: { time: string; close: number }[] };
  const { time, close } = candles[candles.length - 20];
  const points = [close, close * 0.95, close * 1.1].map((price) => ({ time, price }));
  await request.put(`/api/chart/${T}/drawings/00000000cc`, { data: { tool: "position", points, colour: null, extend: false, label: "" } });
  await page.setViewportSize({ width: 375, height: 812 });
  await open(page, `chart?s=${T}`);
  await spots(page);
  await expect(layer(page).locator('[data-tool="position"]')).toBeVisible();
  await page.keyboard.press("t");
  const box = page.getByRole("dialog", { name: "Shares and risk" });
  await box.getByLabel("Use margin").check();
  await expect(box).toContainText("Margin call");
  await page.screenshot({ path: "test-results/trade-box-phone.png" });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
  const b = (await box.boundingBox())!;
  expect(b.x).toBeGreaterThanOrEqual(0);
  expect(b.x + b.width).toBeLessThanOrEqual(375);
});

test("an alert on a trend line follows it and ends with it", async ({ page, request }) => {
  await open(page, `chart?s=${T}`);
  const at = await spots(page);
  await pick(page, "Trend line");
  await page.mouse.click(...at(0.3, 0.7));
  await page.mouse.click(...at(0.6, 0.65));
  await bar(page).getByRole("button", { name: /alert/i }).click();
  await expect.poll(async () => (await alerts(request)).length).toBe(1);
  const [first] = await alerts(request);
  expect(first.text).toContain("your line, now");
  await expect.poll(async () => (await drawings(request))[0].extend).toBe(true); // it is watched past its end
  await expect(bar(page).getByRole("button", { name: /Edit/ })).toBeVisible();

  // Dragged by its middle: the same alert, at another price
  await page.mouse.move(...at(0.45, 0.675));
  await page.mouse.down();
  await page.mouse.move(...at(0.45, 0.8), { steps: 5 });
  await page.mouse.up();
  await expect.poll(async () => (await alerts(request))[0]?.level).toBeLessThan(first.level);
  expect((await alerts(request))[0].alert_id).toBe(first.alert_id);
  await bar(page).getByRole("button", { name: /Edit/ }).click();
  await expect(page.getByText(/your line, now \d/).first()).toBeVisible();
  await page.screenshot({ path: "test-results/line-alert.png" });
  await page.getByRole("button", { name: "Cancel" }).click();
  await expect(layer(page).locator('[data-tool="line"] text')).toContainText(/ \d+\.\d\d today$/);

  await page.keyboard.press("Delete");
  await expect.poll(async () => (await alerts(request)).length).toBe(0);
});

test("an E on each earnings day says how the stock moved", async ({ page }) => {
  await open(page, `chart?s=${TICKERS[0]}`);
  await spots(page);
  const marks = page.locator(".earn");
  await expect(marks.first()).toBeAttached();
  const seen = page.locator('.earn[style*="visible"]');
  await expect(seen.first()).toBeVisible();
  await seen.last().click();
  await expect(page.locator(".earn-card")).toContainText(/Opened [+−]\d+\.\d%, closed [+−]\d+\.\d%/);
  await expect(page.locator(".earn-card")).toContainText(/EPS \+/);
  await page.screenshot({ path: "test-results/earnings.png" });
  await page.getByRole("button", { name: /^Lines/ }).click();
  await page.getByLabel("Earnings days (E)").uncheck();
  await expect(marks).toHaveCount(0);
});

test("the keys of Today, and a saved setup", async ({ page }) => {
  await open(page, `chart?s=${T}`);
  await spots(page);
  const frame = (name: string) => page.getByRole("group", { name: "Bars" }).getByRole("button", { name, exact: true });
  await page.keyboard.press("w");
  await expect(frame("W")).toHaveAttribute("aria-pressed", "true");
  await page.getByRole("button", { name: /Indicators/ }).click();
  await page.getByLabel("Name of the setup").fill("Swing");
  await page.getByRole("button", { name: "Save this chart" }).click();
  await page.screenshot({ path: "test-results/setups.png" });
  await page.keyboard.press("Escape");
  await frame("D").click();
  await page.reload();
  await spots(page);
  await page.getByRole("button", { name: /Indicators/ }).click();
  await page.getByRole("button", { name: "Swing", exact: true }).click();
  await expect(frame("W")).toHaveAttribute("aria-pressed", "true");
  await page.keyboard.press("Escape");
  await frame("D").click();
  await page.keyboard.press("n");
  await expect(page.getByRole("dialog", { name: new RegExp(`Comment on ${T}`) })).toBeVisible();
});

test("replay a closed trade from the Journal, with its buys and sells", async ({ page, request }) => {
  const closed = (await (await request.get("/api/journal/closed")).json()) as { trades: { ticker: string; entry_date: string }[] };
  expect(closed.trades.length).toBeGreaterThan(0);
  await open(page, "journal/trades");
  await page.locator("table tbody tr").first().click();
  const link = page.getByRole("link", { name: "Replay this trade" });
  await expect(link).toBeVisible();
  const from = /replay=(\d{4}-\d\d-\d\d)/.exec((await link.getAttribute("href"))!)![1];
  const answer = page.waitForResponse((r) => r.url().includes("until=") && r.url().includes("fills=true"));
  await link.click();
  const { candles } = (await (await answer).json()) as { candles: { time: string }[] };
  expect(candles[candles.length - 1].time <= from).toBe(true);
  const replay = page.getByRole("region", { name: "Replay" });
  await expect(replay.getByRole("status")).toBeVisible();
  expect(page.url()).not.toContain("replay=");
  await page.screenshot({ path: "test-results/trade-replay.png" });
});
