// The Chart's group, news, volume at price, four charts and picture (27 Dec 2026).
import type { Page } from "@playwright/test";
import { expect, open, test, TICKERS } from "./fixtures";

const T = TICKERS[0]; // one of two in its industry
const canvas = (page: Page, name = "Chart") => page.getByLabel(name, { exact: true }).locator("canvas").first();
const ready = async (page: Page, t = T) => {
  await open(page, `chart?s=${t}`);
  await expect(canvas(page)).toBeVisible();
  await expect(page.locator(".ws-chart:not(.second) .drawings")).toBeVisible();
};

test("the group beside the stock, and its line under the chart", async ({ page }) => {
  await ready(page);
  await page.getByRole("tab", { name: "Group" }).click();
  const group = page.getByRole("region", { name: "Group" });
  await expect(group).toContainText("Software");
  await expect(group.getByRole("table", { name: "Stocks in the industry" }).getByRole("row")).toHaveCount(3);
  await group.getByRole("button", { name: /Industry line/ }).click();
  await expect(page.locator(".pane-name")).toHaveCount(1);
  await page.screenshot({ path: "test-results/group.png" });
  await group.getByRole("button", { name: TICKERS[6], exact: true }).click();
  await expect(page).toHaveURL(new RegExp(`s=${TICKERS[6]}`));
});

test("news: the tab, and an N on a gap day", async ({ page }) => {
  const rows = [{ time: "2026-06-01T07:30", headline: "Raises its guidance for the year after a strong quarter", source: "benzinga", url: "https://example.com/a", stocks: 1 }];
  const asked: string[] = [];
  await page.route(/\/api\/chart\/[^/]+\/news/, (r) => {
    asked.push(r.request().url());
    return r.fulfill({ json: { on: true, rows } });
  });
  // As with keys, and with a gap 20 bars back
  let day = "";
  await page.route(/\/api\/chart\/[^/?]+\?/, async (r) => {
    const body = await (await r.fetch()).json();
    const n = body.candles.length;
    const c = body.candles[n - 20];
    day = c.time;
    c.open = body.candles[n - 21].close * 1.1;
    c.high = Math.max(c.high, c.open);
    body.live = { ...body.live, keys: true };
    return r.fulfill({ json: body });
  });
  await ready(page);
  await page.getByRole("tab", { name: "News" }).click();
  await expect(page.getByRole("region", { name: "News" }).getByRole("link")).toHaveText(/Raises its guidance/);
  const mark = page.locator(`.news-mark[data-time="${day}"]`);
  await expect(mark).toBeVisible();
  await mark.click();
  await expect(page.getByRole("dialog", { name: `News of ${day}` })).toContainText("Opened +10.0%");
  await expect(page.getByRole("dialog", { name: `News of ${day}` }).getByRole("link")).toBeVisible();
  expect(asked.at(-1)).toContain(`day=${day}`);
  await page.screenshot({ path: "test-results/news.png" });
  await page.getByRole("button", { name: "Close the news" }).click();
  await expect(page.locator(".news-card")).toHaveCount(0);
});

test("volume at price is drawn, stays through a zoom, and goes off again", async ({ page }) => {
  await ready(page);
  const amber = () =>
    page.locator('.ws-chart:not(.second) [aria-label="Chart"]').evaluate((box) => {
      // The row most shares traded in: amber at half strength over the background
      let n = 0;
      for (const c of box.querySelectorAll("canvas")) {
        const d = c.getContext("2d")!.getImageData(0, 0, c.width || 1, c.height || 1).data;
        for (let i = 0; i < d.length; i += 4) if (Math.abs(d[i] - 131) < 6 && Math.abs(d[i + 1] - 93) < 6 && Math.abs(d[i + 2] - 32) < 8) n++;
      }
      return n;
    });
  const before = await amber();
  await page.getByRole("button", { name: /^Indicators/ }).click();
  await page.getByLabel("Volume at price").check();
  await expect.poll(amber).toBeGreaterThan(before + 300);
  await page.keyboard.press("Escape");
  const b = (await canvas(page).boundingBox())!;
  await page.mouse.move(b.x + b.width / 2, b.y + b.height / 2);
  await page.mouse.wheel(0, -400);
  await page.waitForTimeout(400);
  expect(await amber()).toBeGreaterThan(before + 300);
  await page.screenshot({ path: "test-results/profile.png" });
  await page.getByRole("button", { name: /^Indicators/ }).click();
  await page.getByLabel("Volume at price").uncheck();
  await expect.poll(amber).toBeLessThan(before + 100);
});

test("four charts, each with its own bars, kept for the next visit", async ({ page }) => {
  await ready(page);
  await page.getByRole("button", { name: "Four charts" }).click();
  for (const name of ["Second chart", "Chart 3"]) await expect(canvas(page, name)).toBeVisible();
  await expect(page.locator(".ws-chart")).toHaveCount(4);
  const boxes = await Promise.all((await page.locator(".ws-chart").all()).map(async (c) => (await c.boundingBox())!));
  expect(new Set(boxes.map((b) => Math.round(b.width / 4))).size).toBeLessThanOrEqual(2);
  for (const b of boxes) expect(b.height).toBeGreaterThan(150);
  const third = page.getByRole("group", { name: "Chart 3 bars" });
  await expect(third.getByRole("button", { name: "M", exact: true })).toHaveAttribute("aria-pressed", "true");
  await third.getByRole("button", { name: "W", exact: true }).click();
  await page.waitForTimeout(500);
  await page.screenshot({ path: "test-results/four.png" });
  await page.reload();
  await expect(third.getByRole("button", { name: "W", exact: true })).toHaveAttribute("aria-pressed", "true");
  await page.getByRole("button", { name: "Second chart", exact: true }).click();
  await expect(page.locator(".ws-chart")).toHaveCount(2);
  await page.getByRole("button", { name: "Four charts" }).click();
  await page.getByRole("button", { name: "Four charts" }).click();
  await expect(page.locator(".ws-chart")).toHaveCount(1);
});

test("a picture of the chart goes into the stock's notes, with the drawings on it", async ({ page, request }) => {
  const { candles } = (await (await request.get(`/api/chart/${T}`)).json()) as { candles: { time: string; close: number }[] };
  const last = candles.at(-1)!;
  const line = { tool: "hline", points: [{ time: last.time, price: last.close }], colour: "#ff00ff", extend: false, label: "" };
  await request.put(`/api/chart/${T}/drawings/00000000dd`, { data: line });
  await ready(page);
  await expect(page.locator('.drawings [data-tool="hline"]')).toBeVisible();
  await page.getByRole("button", { name: "Save a picture of the chart" }).click();
  await expect(page.getByText("Picture saved in your notes")).toBeVisible();
  const { notes } = (await (await request.get(`/api/chart/${T}/notes`)).json()) as { notes: { note_id: string; text: string }[] };
  const note = notes.find((n) => n.text.includes("![chart]"))!;
  const url = /\((.*)\)/.exec(note.text)![1];
  const pic = await page.evaluate(async (src) => {
    const img = new Image();
    img.src = src;
    await img.decode();
    const c = document.createElement("canvas");
    [c.width, c.height] = [img.width, img.height];
    const x = c.getContext("2d")!;
    x.drawImage(img, 0, 0);
    const d = x.getImageData(0, 0, c.width, c.height).data;
    let pink = 0;
    for (let i = 0; i < d.length; i += 4) if (d[i] > 200 && d[i + 1] < 60 && d[i + 2] > 200) pink++;
    return { w: img.width, h: img.height, pink };
  }, url);
  expect(pic.w).toBeGreaterThan(400);
  expect(pic.pink).toBeGreaterThan(300);
  const png = await (await request.get(url)).body();
  (await import("node:fs")).writeFileSync("test-results/picture.png", png);
  await page.getByRole("tab", { name: "Notes" }).click();
  await expect(page.locator('.ws-tab-body img[alt="chart"]').first()).toBeVisible();
  await request.delete(`/api/chart/${T}/notes/${note.note_id}`);
  await request.delete(`/api/chart/${T}/marks/00000000dd`);
});

test("group, news and picture on a phone", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await ready(page);
  await expect(page.getByRole("button", { name: "Save a picture of the chart" })).toBeAttached();
  await page.getByRole("tab", { name: "Group" }).click();
  await expect(page.getByRole("region", { name: "Group" })).toContainText("Software");
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
  await page.screenshot({ path: "test-results/group-phone.png" });
});

for (const width of [1024, 1280, 1400, 1600]) {
  test(`every button of the bar and every tab is in view at ${width} px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    await ready(page);
    await page.screenshot({ path: `test-results/bar-${width}.png`, clip: { x: 0, y: 0, width, height: 140 } });
    for (const b of [...(await page.locator(".ws-bar button:not(.show-chips button)").all()), ...(await page.locator(".ws-tabs [role=tab]").all())]) {
      const r = (await b.boundingBox())!;
      expect(r.x + r.width, (await b.getAttribute("aria-label")) ?? (await b.textContent()) ?? "").toBeLessThanOrEqual(width);
    }
  });
}
