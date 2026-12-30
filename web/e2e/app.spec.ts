import { expect, test } from "@playwright/test";

test("it can be installed: a manifest with icons that exist", async ({ page, request }) => {
  await page.goto("/");
  const href = await page.locator('link[rel="manifest"]').getAttribute("href");
  const manifest = await (await request.get(href!)).json();
  expect(manifest.display).toBe("standalone");
  const touch = await page.locator('link[rel="apple-touch-icon"]').getAttribute("href");
  for (const src of [touch, ...manifest.icons.map((i: { src: string }) => i.src)]) {
    const icon = await request.get(src);
    expect(icon.status(), src).toBe(200);
    expect(icon.headers()["content-type"]).toBe("image/png");
  }
});

test("when the PC does not answer it says so, and opens by itself when it does", async ({ page, context }) => {
  await page.goto("/");
  await page.evaluate(() => navigator.serviceWorker.ready);
  await context.setOffline(true);
  await page.reload();
  await expect(page.getByRole("heading", { name: "Trading OS can't be reached" })).toBeVisible();
  await context.setOffline(false);
  await expect(page.getByRole("navigation").first()).toBeVisible({ timeout: 15_000 });
});
