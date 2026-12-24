// The Chart as the start page: comments written on the chart and saved to the notes, facts and
// quarters for any stock, the panes under the price and the second chart.
import type { Page } from "@playwright/test";
import { expect, open, test, TICKERS } from "./fixtures";

const T = TICKERS[0];
type Notes = { notes: { note_id: string; text: string; price: number | null; note_date: string }[] };
const box = async (page: Page) => (await page.getByLabel("Chart", { exact: true }).boundingBox())!;

test.use({ viewport: { width: 1400, height: 900 } });

test("the dashboard opens on the Chart; a push link still opens Today", async ({ page }) => {
  await page.goto("/");
  await page.waitForLoadState("networkidle");
  await expect(page).toHaveURL(/#\/chart\?s=/);
  await expect(page.getByRole("region", { name: "Stock panel" })).toBeVisible();
  await page.goto(`/?push=am&t=${T}`);
  await expect(page).toHaveTitle(/^Today/);
});

test("a comment on the chart is saved by itself, is in the notes, and can be changed and deleted", async ({ page, request }) => {
  const stored = async () => ((await (await request.get(`/api/chart/${T}/notes`)).json()) as Notes).notes;
  await open(page, `chart?s=${T}`);
  const b = await box(page);
  const text = `e2e comment ${Date.now()}`;
  await page.getByRole("button", { name: "Write a comment (click a bar)" }).click();
  await page.mouse.click(b.x + b.width * 0.5, b.y + b.height * 0.3);
  const editor = page.getByRole("textbox", { name: "Comment", exact: true });
  await expect(editor).toBeFocused();
  await page.keyboard.type(text);
  await expect(page.locator(".comment-box .nb-save")).toHaveText("Saved");
  const mine = (await stored()).find((n) => n.text === text)!;
  expect(mine.price).toBeGreaterThan(0);
  await page.screenshot({ path: "test-results/chart-comment.png" });
  await page.keyboard.press("Escape");
  await expect(editor).toHaveCount(0);

  // It stays on its bar when the chart is scrolled
  const bubble = page.getByRole("button", { name: `Comment ${mine.note_date}: ${text}` });
  await expect(bubble).toBeVisible();
  const before = (await bubble.boundingBox())!.x;
  await page.mouse.move(b.x + b.width * 0.5, b.y + b.height * 0.6);
  await page.mouse.down();
  await page.mouse.move(b.x + b.width * 0.35, b.y + b.height * 0.6, { steps: 5 });
  await page.mouse.up();
  await expect.poll(async () => (await bubble.boundingBox())!.x).toBeLessThan(before - 50);

  // It is a note on the stock: the Notes tab and the notebook have it
  await page.getByRole("tab", { name: "Notes", exact: true }).click();
  await expect(page.locator(".notes-tab").getByText(text)).toBeVisible();

  // Typed and closed at once: the last words are saved too
  await bubble.click();
  await editor.fill(`${text} more`);
  await page.keyboard.press("Escape");
  await expect.poll(async () => (await stored()).find((n) => n.note_id === mine.note_id)?.text).toBe(`${text} more`);

  await page.getByRole("group", { name: "On the chart" }).getByRole("button", { name: "Comments" }).click();
  await expect(page.locator(".comment")).toHaveCount(0);
  await page.getByRole("group", { name: "On the chart" }).getByRole("button", { name: "Comments" }).click();
  page.once("dialog", (d) => d.accept());
  await page.getByRole("button", { name: `Comment ${mine.note_date}: ${text} more` }).click();
  await page.getByRole("button", { name: "Delete this comment" }).click();
  await expect(page.locator(".comment").filter({ hasText: text })).toHaveCount(0);
  expect((await stored()).some((n) => n.note_id === mine.note_id)).toBe(false);
});

test("facts and quarters on the stock, panes under the price and a second chart", async ({ page }) => {
  await open(page, `chart?s=${T}`);
  const panel = page.getByRole("region", { name: "Stock panel" });
  await expect(panel.getByRole("region", { name: "Strength" })).toContainText("RS (1-99)");
  await expect(panel.getByRole("region", { name: "Quarters" }).locator("tbody tr")).toHaveCount(8);
  await expect(panel.getByRole("region", { name: "Quarters" }).locator("tbody tr").first()).toContainText("+100%");

  await page.getByRole("button", { name: "Indicators" }).click();
  const menu = page.getByRole("dialog", { name: "Indicators" });
  for (const name of ["RSI 14", "ATR %"]) await menu.getByLabel(name).check();
  await page.keyboard.press("Escape");
  await expect(page.locator(".pane-name")).toHaveCount(2);
  await expect(page.locator(".pane-name").first()).toHaveText(/RSI 14\d/);
  await page.waitForLoadState("networkidle");
  await page.screenshot({ path: "test-results/chart-panes.png" });

  // The corner names the lines on the chart, and follows the ones you pick
  const lines = page.getByRole("list", { name: "Lines on the chart" });
  const count = await lines.first().getByRole("listitem").count();
  expect(count).toBeGreaterThan(0);
  await page.getByRole("button", { name: "Indicators" }).click();
  await menu.getByLabel("MA200").check();
  await page.keyboard.press("Escape");
  await expect(lines.first().getByRole("listitem")).toHaveCount(count + 1);
  await expect(lines.first()).toContainText("200");

  await page.getByRole("button", { name: "Second chart" }).click();
  await expect(page.getByLabel("Second chart", { exact: true }).locator("canvas").first()).toBeVisible();
  await expect(page.getByRole("group", { name: "Second chart bars" }).getByRole("button", { name: "W", exact: true })).toHaveAttribute("aria-pressed", "true");
  await page.waitForLoadState("networkidle");
  await page.screenshot({ path: "test-results/chart-second.png" });
  await page.getByRole("button", { name: "Remove RSI 14" }).click();
  await expect(page.locator(".pane-name")).toHaveCount(1);
  for (const width of [1280, 1400]) {
    await page.setViewportSize({ width, height: 900 });
    const last = (await page.getByRole("button", { name: "Hide the list" }).boundingBox())!;
    expect(last.x + last.width).toBeLessThanOrEqual(width);
  }

  // Another stock without reports at SEC says so
  await page.goto(`/#/chart?s=${TICKERS[2]}`);
  await expect(panel.getByText(/No quarterly reports from/)).toBeVisible();
});

test.describe("on a phone", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true });
  test("a comment is written on the chart and the facts are under it", async ({ page, request }) => {
    await open(page, `chart?s=${T}`);
    await page.getByRole("button", { name: "Write a comment (click a bar)" }).click();
    await page.getByLabel("Chart", { exact: true }).scrollIntoViewIfNeeded();
    const b = await box(page);
    await page.touchscreen.tap(b.x + b.width * 0.6, b.y + b.height * 0.4);
    const editor = page.getByRole("textbox", { name: "Comment", exact: true });
    await editor.fill("e2e phone comment");
    await expect(page.locator(".comment-box .nb-save")).toHaveText("Saved");
    const at = (await page.locator(".comment-box").boundingBox())!;
    expect(at.x).toBeGreaterThanOrEqual(0);
    expect(at.x + at.width).toBeLessThanOrEqual(390);
    await page.screenshot({ path: "test-results/chart-phone.png" });
    const { notes } = (await (await request.get(`/api/chart/${T}/notes`)).json()) as Notes;
    await request.delete(`/api/chart/${T}/notes/${notes.find((n) => n.text === "e2e phone comment")!.note_id}`);
    await expect(page.getByRole("region", { name: "Growth" })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
  });
});

test("TV swaps in TradingView's chart and back; nothing is asked of TradingView before that", async ({ page }) => {
  const asked: string[] = [];
  await page.route("https://www.tradingview-widget.com/**", (r) => {
    asked.push(r.request().url());
    return r.fulfill({ contentType: "text/html", body: "<p>widget</p>" });
  });
  await open(page, `chart?s=${T}`);
  const tv = page.getByRole("button", { name: "TradingView chart" });
  expect(asked).toHaveLength(0);
  await tv.click();
  await expect(page.frameLocator('iframe[title="TradingView chart"]').getByText("widget")).toBeVisible();
  const frame = (await page.getByTitle("TradingView chart", { exact: true }).boundingBox())!;
  expect(frame.height).toBeGreaterThan(400);
  expect(asked).toHaveLength(1);
  await tv.click();
  await expect(page.getByLabel("Chart", { exact: true })).toBeVisible();
  await expect(page.locator(".tv-frame")).toHaveCount(0);
});
