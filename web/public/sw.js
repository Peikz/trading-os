// Only one job: when the PC does not answer, show offline.html instead of the browser's error.
// Nothing else is kept here, so a page never shows old numbers or an old build.
const KEPT = "trading-os-offline-1";

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(KEPT).then((c) => c.add(new Request("/offline.html", { cache: "reload" }))));
  self.skipWaiting();
});
self.addEventListener("activate", (e) => {
  e.waitUntil(
    caches
      .keys()
      .then((names) => Promise.all(names.filter((n) => n.startsWith("trading-os-") && n !== KEPT).map((n) => caches.delete(n))))
      .then(() => self.clients.claim()),
  );
});
self.addEventListener("fetch", (e) => {
  if (e.request.mode !== "navigate") return;
  e.respondWith(fetch(e.request).catch(async () => (await caches.match("/offline.html")) ?? Response.error()));
});
