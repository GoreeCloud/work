// SPDX-License-Identifier: AGPL-3.0-only
// Sent in place of the service worker to take a faulty version off every device.
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (event) => {
  event.waitUntil(caches.keys()
    .then((names) => Promise.all(names.filter((name) => name.startsWith("work-")).map((name) => caches.delete(name))))
    .then(() => self.registration.unregister()));
});
