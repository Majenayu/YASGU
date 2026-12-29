/* Service worker for the GitHub Pages copy only (app.js registers it on *.github.io). Network first, so data is always fresh; cache is only the offline fallback. */
const CACHE = "yasgu-v5";
self.addEventListener("install", (e) => { self.skipWaiting(); });
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => k.startsWith("yasgu-") && k !== CACHE).map((k) => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener("fetch", (e) => {
  const req = e.request;
  if (req.method !== "GET" || new URL(req.url).origin !== location.origin) return;
  if (new URL(req.url).pathname.includes("/data/")) return; // fresh state only
  e.respondWith(
    fetch(req, { cache: "no-store" }).then((res) => {
      if (res.ok && !/\.(mp4|mov)$/i.test(req.url)) { const copy = res.clone(); caches.open(CACHE).then((c) => c.put(req, copy)); }
      return res;
    }).catch(() => caches.match(req).then((r) => r || caches.match("index.html")))
  );
});
