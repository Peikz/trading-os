// The Chart's drawing tools: every tool drawn on the real chart, then selected, moved, coloured,
// deleted and undone; what is stored; and the same by touch on a phone.
import type { APIRequestContext, Page } from "@playwright/test";
import { expect, open, test, TICKERS } from "./fixtures";

const T = TICKERS[1];
type Drawing = { id: string; tool: string; points: { time: string; price: number }[]; colour: string | null; extend: boolean };
const stored = async (request: APIRequestContext) => (await (await request.get(`/api/chart/${T}/drawings`)).json()) as Drawing[];
const pick = (page: Page, name: string) => page.getByRole("group", { name: "Tools" }).getByRole("button", { name, exact: true }).click();
const layer = (page: Page) => page.locator(".ws-chart:not(.second) .drawings");

/** The chart's box, and a pixel on it by shares of its width and height. */
async function spots(page: Page) {
  const chart = page.getByLabel("Chart", { exact: true });
  await expect(chart.locator("canvas").first()).toBeVisible();
  await expect(layer(page)).toBeVisible();
  const b = (await chart.boundingBox())!;
  return (x: number, y: number): [number, number] => [Math.round(b.x + b.width * x), Math.round(b.y + b.height * y)];
}

test.beforeEach(async ({ request }) => {
  for (const d of await stored(request)) await request.delete(`/api/chart/${T}/marks/${d.id}`);
});

test("every tool draws, is stored, and is there after a reload", async ({ page, request }) => {
  await open(page, `chart?s=${T}`);
  const at = await spots(page);
  const draw = async (name: string, ...points: [number, number][]) => {
    await pick(page, name);
    for (const p of points) await page.mouse.click(...at(...p));
    await expect(page.getByRole("button", { name: "Pan, and select a drawing" })).toHaveAttribute("aria-pressed", "true"); // back to the pointer
    await page.keyboard.press("Escape");
  };
  await draw("Trend line", [0.1, 0.3], [0.3, 0.2]);
  await draw("Ray", [0.1, 0.45], [0.2, 0.43]);
  await draw("Horizontal line", [0.5, 0.12]);
  await draw("Horizontal ray", [0.6, 0.18]);
  await draw("Vertical line", [0.05, 0.5]);
  await draw("Parallel channel", [0.35, 0.6], [0.5, 0.5], [0.4, 0.68]);
  await draw("Rectangle", [0.12, 0.55], [0.25, 0.7]);
  await draw("Fib retracement", [0.62, 0.7], [0.75, 0.3]);
  await draw("Long or short position", [0.8, 0.5], [0.9, 0.58]);
  await expect.poll(async () => (await stored(request)).map((d) => d.tool).sort()).toEqual(["channel", "fib", "hline", "hray", "line", "position", "ray", "rect", "vline"]);
  const position = (await stored(request)).find((d) => d.tool === "position")!;
  const [entry, stop, target] = position.points.map((p) => p.price);
  expect((target - entry) / (entry - stop)).toBeCloseTo(2, 1);

  // The measure is shown, never stored
  await pick(page, "Measure");
  await page.mouse.click(...at(0.3, 0.35));
  await page.mouse.click(...at(0.4, 0.25));
  await expect(layer(page).locator('[data-tool="measure"] text')).toHaveText(/^\+\d+\.\d\d \(\+\d+\.\d\d%\) · \d+ bars?$/);
  await page.screenshot({ path: "test-results/drawings.png" });
  expect(await stored(request)).toHaveLength(9);
  await page.keyboard.press("Escape");
  await expect(layer(page).locator('[data-tool="measure"]')).toHaveCount(0);

  await page.reload();
  await expect(layer(page).locator('[data-id]:not([data-tool="alert"])')).toHaveCount(9);
  // On the weekly bars they are shown; the tools are for the daily ones
  await page.getByRole("group", { name: "Bars" }).getByRole("button", { name: "W", exact: true }).click();
  await expect(page.getByRole("group", { name: "Tools" })).toHaveCount(0);
  await expect(layer(page).locator('[data-id]:not([data-tool="alert"])')).toHaveCount(9);
});

test("select, move, pull an end, colour, delete and undo; the zoom stays", async ({ page, request }) => {
  await open(page, `chart?s=${T}`);
  const at = await spots(page);
  let loads = 0;
  page.on("request", (r) => (loads += r.url().includes(`/api/chart/${T}?`) ? 1 : 0));
  // Press, drag and let go draws too
  await pick(page, "Trend line");
  await page.mouse.move(...at(0.3, 0.6));
  await page.mouse.down();
  await page.mouse.move(...at(0.4, 0.5), { steps: 4 });
  await page.mouse.move(...at(0.5, 0.4), { steps: 4 });
  await page.mouse.up();
  await expect.poll(async () => (await stored(request)).length).toBe(1);
  const [first] = await stored(request);
  expect(first.points[1].price).toBeGreaterThan(first.points[0].price);

  // Drag the line's middle: both points move by the same bars and dollars; the chart stays put
  await page.keyboard.press("Escape");
  await expect(page.locator(".draw-bar")).toHaveCount(0);
  await page.mouse.move(...at(0.4, 0.5));
  await page.mouse.down();
  await page.mouse.move(...at(0.45, 0.4), { steps: 5 });
  await page.mouse.up();
  await expect.poll(async () => (await stored(request))[0].points[0].time).not.toBe(first.points[0].time);
  const [moved] = await stored(request);
  expect(moved.id).toBe(first.id);
  expect(moved.points[0].price - first.points[0].price).toBeCloseTo(moved.points[1].price - first.points[1].price, 1);
  await expect(page.getByRole("toolbar", { name: "Trend line selected" })).toBeVisible();

  // Pull its second end
  const end = (await page.locator(".drawings .handle").nth(1).boundingBox())!;
  await page.mouse.move(end.x + end.width / 2, end.y + end.height / 2);
  await page.mouse.down();
  await page.mouse.move(...at(0.7, 0.6), { steps: 5 });
  await page.mouse.up();
  await expect.poll(async () => (await stored(request))[0].points[1].time > moved.points[1].time).toBe(true);
  expect((await stored(request))[0].points[0]).toEqual(moved.points[0]);

  await page.getByRole("toolbar").getByRole("button", { name: "Green" }).click();
  await page.getByRole("toolbar").getByRole("button", { name: "Extend" }).click();
  await expect.poll(async () => (await stored(request)).map((d) => [d.colour, d.extend])).toEqual([["#26a69a", true]]);
  await page.screenshot({ path: "test-results/drawing-selected.png" });

  await page.keyboard.press("Delete");
  await expect(layer(page).locator('[data-id]:not([data-tool="alert"])')).toHaveCount(0);
  await expect.poll(async () => (await stored(request)).length).toBe(0);
  await page.keyboard.press("Control+z");
  await expect.poll(async () => (await stored(request)).map((d) => d.colour)).toEqual(["#26a69a"]);
  for (let i = 0; i < 5; i++) await page.getByRole("button", { name: "Undo the last change" }).click();
  await expect.poll(async () => (await stored(request)).length).toBe(0); // back to before the first click
  await expect(page.getByRole("button", { name: "Undo the last change" })).toBeDisabled();
  expect(loads).toBe(0);
});

test("the empty chart still pans, and Esc puts a tool away", async ({ page, request }) => {
  await open(page, `chart?s=${T}`);
  const at = await spots(page);
  await pick(page, "Horizontal ray");
  await page.mouse.click(...at(0.6, 0.3));
  const ray = layer(page).locator('[data-id]:not([data-tool="alert"]) line');
  const x = async () => Number(await ray.getAttribute("x1"));
  const before = await x();
  await page.mouse.move(...at(0.5, 0.6));
  await page.mouse.down();
  await page.mouse.move(...at(0.3, 0.6), { steps: 5 });
  await page.mouse.up();
  await expect.poll(x).toBeLessThan(before - 50); // the drawing follows its bar
  await pick(page, "Rectangle");
  await page.mouse.click(...at(0.4, 0.4));
  await page.keyboard.press("Escape"); // drops the half-made one
  await page.keyboard.press("Escape"); // and the tool
  await expect(page.getByRole("button", { name: "Rectangle" })).toHaveAttribute("aria-pressed", "false");
  await expect.poll(async () => (await stored(request)).length).toBe(1); // saved just behind what is shown
});

test.describe("on a phone", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true });
  test("two taps draw a line, a tap selects it, and it can be deleted", async ({ page, request }) => {
    await open(page, `chart?s=${T}`);
    await pick(page, "Trend line");
    const at = await spots(page);
    await page.touchscreen.tap(...at(0.2, 0.6));
    await page.touchscreen.tap(...at(0.6, 0.4));
    await expect.poll(async () => (await stored(request)).length).toBe(1);
    await page.touchscreen.tap(...at(0.7, 0.8));
    await expect(page.locator(".draw-bar")).toHaveCount(0);
    await page.touchscreen.tap(...at(0.4, 0.5));
    await expect(page.locator(".draw-bar")).toBeVisible();
    await page.screenshot({ path: "test-results/drawing-phone.png" });
    expect(await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)).toBeLessThanOrEqual(0);
    await page.getByRole("button", { name: "Delete this drawing" }).tap();
    await expect.poll(async () => (await stored(request)).length).toBe(0);
  });
});
