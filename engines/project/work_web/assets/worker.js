// SPDX-License-Identifier: AGPL-3.0-only
// Keeps only Work's own files and one offline page. Tasks, sign-in pages and answers from Identity are never kept.
const CACHE = "work-" + WORK.VERSION;

self.addEventListener("install", (event) => {
  // All files or none: one that fails to load stops the whole new version.
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(WORK.KEPT)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(caches.keys()
    .then((names) => Promise.all(names.filter((name) => name.startsWith("work-") && name !== CACHE).map((name) => caches.delete(name))))
    .then(() => self.clients.claim()));
});

self.addEventListener("fetch", (event) => {
  const { request } = event, address = new URL(request.url);
  if (request.method !== "GET" || address.origin !== location.origin || WORK.NEVER.some((path) => address.pathname.startsWith(path))) return;
  if (request.mode === "navigate") {
    event.respondWith(fetch(request).catch(() => caches.match(WORK.OFFLINE, { cacheName: CACHE })));
  } else if (WORK.KEPT.includes(address.pathname)) {
    event.respondWith(caches.match(address.pathname, { cacheName: CACHE }).then((kept) => kept || fetch(request)));
  }
});
