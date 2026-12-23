// Your own formulas (TC2000 notation): a filter and a column on the Screener, saved with the
// screen, and the dots on the Chart. The expected stocks come from the bars themselves.
import { expect, open, test, TICKERS } from "./fixtures";

type Bars = { candles: { time: string; open: number; close: number }[] };

test("Screener: a formula filters, a formula is a sortable column, and both are saved", async ({ page, request }) => {
  const up: string[] = [];
  const change: Record<string, number> = {};
  for (const t of TICKERS) {
    const { candles } = (await (await request.get(`/api/bars/${t}`)).json()) as Bars;
    const last = candles.at(-1)!;
    if (last.close > last.open) up.push(t);
    change[t] = 100 * (last.close / candles.at(-6)!.close - 1);
  }
  expect(up.length).toBeGreaterThan(0);
  expect(up.length).toBeLessThan(TICKERS.length);

  await open(page, "screener/screen");
  const rows = page.getByRole("table", { name: "Results" }).locator("tbody tr");
  await expect(rows).toHaveCount(TICKERS.length);

  // A mistake is said in words; then a column from the examples
  await page.getByRole("button", { name: "+ Formula" }).click();
  const box = page.getByRole("dialog", { name: "Add a formula" });
  await box.getByLabel("Formula").fill("C > O && V > 1");
  await expect(box.getByText("Write AND instead of &&.")).toBeVisible();
  await box.getByRole("button", { name: /Change over 5 days/ }).click();
  await box.getByLabel("Column name").fill("5 days");
  await box.getByRole("button", { name: "Add as column" }).click();
  await expect(page.getByRole("columnheader", { name: "5 days" })).toBeVisible();
  await expect(rows).toHaveCount(TICKERS.length);
  await page.getByRole("columnheader", { name: "5 days" }).getByRole("button").click();
  const best = [...TICKERS].sort((a, b) => change[b] - change[a])[0];
  await expect(rows.first()).toContainText(best);
  await expect(rows.first().locator("td").nth(1)).toHaveText(
    change[best].toLocaleString("en-US", { maximumFractionDigits: 2 }),
  );

  // The filter
  await page.getByRole("button", { name: "+ Formula" }).click();
  await box.getByLabel("Formula").fill("C > O");
  await box.getByRole("button", { name: "Use as filter" }).click();
  await expect(rows).toHaveCount(up.length);
  await expect(page.locator(".fchip.own")).toHaveCount(2);

  // Saved and picked again
  await page.getByRole("button", { name: /^Screen/ }).click();
  await page.getByLabel("Screen name").fill("e2e formula");
  const menu = page.getByRole("listbox", { name: "Screen" });
  await menu.getByRole("button", { name: "Save", exact: true }).click();
  await expect(menu).toHaveCount(0); // saving closes it
  await page.getByRole("button", { name: /^Screen/ }).click();
  await menu.getByRole("option", { name: "All stocks" }).click();
  await expect(rows).toHaveCount(TICKERS.length);
  await expect(page.locator(".fchip.own")).toHaveCount(0);
  await page.getByRole("button", { name: /^Screen/ }).click();
  await menu.getByRole("option", { name: "e2e formula" }).click();
  await expect(rows).toHaveCount(up.length);
  await expect(page.getByRole("columnheader", { name: "5 days" })).toBeVisible();
  await page.screenshot({ path: "test-results/formula-screener.png" });
  await page.getByRole("button", { name: "Remove formula: C > O" }).click();
  await expect(rows).toHaveCount(TICKERS.length);
  await request.delete("/api/screens/e2e%20formula");
});

test("Chart: dots where the formula was true, and how many", async ({ page, request }) => {
  const t = TICKERS[0];
  const { candles } = (await (await request.get(`/api/bars/${t}`)).json()) as Bars;
  const days = candles.filter((c) => c.close > c.open).length;
  await open(page, `chart?s=${t}`);
  await page.getByRole("button", { name: /^Formula/ }).click();
  const box = page.getByRole("dialog", { name: "Formula on the chart" });
  await expect(box.getByRole("button", { name: /Inside day/ })).toBeVisible();
  await page.screenshot({ path: "test-results/formula-box.png" });
  await box.getByLabel("Formula").fill("C > O");
  await box.getByRole("button", { name: "Show on the chart" }).click();
  await expect(page.getByRole("button", { name: `Formula · ${days}` })).toBeVisible();
  for (const width of [1280, 1400]) {
    await page.setViewportSize({ width, height: 1000 });
    const list = (await page.getByRole("button", { name: "Hide the list" }).boundingBox())!;
    expect(list.x + list.width).toBeLessThanOrEqual(width); // the bar's last button stays in view
  }
  await page.screenshot({ path: "test-results/formula-chart.png" });
  await page.getByRole("button", { name: /^Formula/ }).click();
  await expect(box).toContainText(`True on ${days} of ${candles.length} bars`);
  await box.getByRole("button", { name: "Remove the dots" }).click();
  await expect(box.getByText(/^True on/)).toHaveCount(0);
});

test("On a phone the formula box fits the screen", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await open(page, "screener/screen");
  await page.getByRole("button", { name: "+ Formula" }).click();
  const box = page.getByRole("dialog", { name: "Add a formula" });
  await expect(box.getByRole("button", { name: /Inside day/ })).toBeVisible();
  const size = (await box.boundingBox())!;
  expect(size.x).toBeGreaterThanOrEqual(0);
  expect(size.x + size.width).toBeLessThanOrEqual(375);
  await page.screenshot({ path: "test-results/formula-phone.png" });
});
