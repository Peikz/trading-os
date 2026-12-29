// Typing a ticker drops down the stocks it can mean, at the place that was pressed (29 Dec 2026)
import type { Locator, Page } from "@playwright/test";
import { expect, open, test, TICKERS } from "./fixtures";

const T = TICKERS[0];
const U = TICKERS[1];
const inside = async (page: Page, l: Locator) => {
  const r = (await l.boundingBox())!;
  const w = page.viewportSize()!.width;
  expect(r.x).toBeGreaterThanOrEqual(0);
  expect(r.x + r.width).toBeLessThanOrEqual(w);
};

for (const [name, width, height] of [["desk", 1400, 900], ["phone", 390, 844]] as const) {
  test(`the Chart's ticker drops down stocks right there, and only stocks (${name})`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await open(page, `chart?s=${T}`);
    const ticker = page.getByRole("button", { name: `${T}: search another stock` });
    await page.waitForLoadState("networkidle"); // the page has stopped moving
    const was = (await ticker.boundingBox())!;
    await ticker.click();
    const dialog = page.getByRole("dialog", { name: "Search" });
    await dialog.getByRole("textbox").fill(U.toLowerCase());
    const options = dialog.getByRole("option");
    await expect(options.first()).toContainText(U);
    await expect(options.last()).toContainText("Pages and notes for");
    await expect(dialog.getByLabel("Search details")).toHaveCount(0);
    const box = (await dialog.boundingBox())!;
    expect(Math.abs(box.y - was.y)).toBeLessThan(20);
    await inside(page, dialog);
    await page.screenshot({ path: `test-results/drop-${name}.png` });
    await options.first().click();
    await expect(page.locator("button.ticker")).toContainText(U);
    await page.getByRole("button", { name: "Search stocks, pages and tabs" }).click();
    await inside(page, dialog);
    await page.screenshot({ path: `test-results/drop-top-${name}.png` });
  });
}

test("compare, a watchlist and a fill drop down the same stocks", async ({ page }) => {
  const list = page.getByRole("listbox", { name: "Stocks" });
  await open(page, `chart?s=${T}`);
  await page.getByRole("button", { name: /^Lines/ }).click();
  const menus = [/^Lines/, /^Indicators/];
  if (!(await page.getByLabel("Compare with a stock").isVisible())) await page.getByRole("button", { name: menus[1] }).click();
  await page.getByLabel("Compare with a stock").fill(U.toLowerCase());
  await expect(list.getByRole("option").first()).toContainText(U);
  await page.screenshot({ path: "test-results/drop-compare.png" });
  await page.keyboard.press("Escape"); // closes the drop-down, not the menu
  await expect(list).toHaveCount(0);
  await expect(page.getByLabel("Compare with a stock")).toBeVisible();

  for (const [w, h] of [[1400, 900], [390, 844]]) {
    await page.setViewportSize({ width: w, height: h });
    await open(page, "journal/trades");
    const fill = page.getByLabel("Ticker", { exact: true });
    if (!(await fill.isVisible())) await page.getByText("Log a fill").first().click();
    await fill.fill(U.toLowerCase());
    await expect(list.getByRole("option").first()).toContainText(U);
    await inside(page, list);
    await page.screenshot({ path: `test-results/drop-fill-${w}.png` });
    await open(page, "watchlists?show=alerts");
    await page.getByLabel("Ticker", { exact: true }).fill(U.toLowerCase());
    await expect(list.getByRole("option").first()).toContainText(U);
    await inside(page, list);
    await page.screenshot({ path: `test-results/drop-alert-${w}.png` });
  }
  await page.setViewportSize({ width: 1400, height: 900 });

  await open(page, "watchlists");
  const add = page.getByLabel(/^(Add|First) tickers$/).first();
  await add.fill(`${T}, ${U.toLowerCase()}`);
  await list.getByRole("option").first().click();
  await expect(add).toHaveValue(`${T}, ${U} `);
  await add.fill(U.toLowerCase());
  await expect(list).toBeVisible();
  await inside(page, list);
  await page.screenshot({ path: "test-results/drop-watch.png" });
});
