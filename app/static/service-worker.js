"use strict";

const CACHE_NAME = "cellusys-pwa-v10";
const OFFLINE_URL = "/offline";
const APP_SHELL = [
  "/offline",
  "/static/css/variables.css",
  "/static/css/main.css",
  "/static/css/components.css?v=4",
  "/static/css/animations.css",
  "/static/css/responsive.css?v=28",
  "/static/css/clay-ui.css?v=1",
  "/static/js/theme.js",
  "/static/js/app.js",
  "/static/js/pwa.js?v=4",
  "/static/js/aos-init.js",
  "/static/js/offline.js",
  "/static/images/cellusys-app-icon-192.png",
  "/static/images/cellusys-app-icon-512.png",
  "/static/images/cellusys-app-maskable-512.png",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(CACHE_NAME)
      .then((cache) =>
        cache.addAll(
          APP_SHELL.map((url) => new Request(url, { cache: "reload" })),
        ),
      ),
  );
});

self.addEventListener("message", (event) => {
  if (event.data?.type === "SKIP_WAITING") {
    event.waitUntil(self.skipWaiting());
  }
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter((key) => key !== CACHE_NAME)
            .map((key) => caches.delete(key)),
        ),
      )
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("fetch", (event) => {
  if (event.request.method !== "GET") return;
  const url = new URL(event.request.url);
  if (url.origin !== self.location.origin) return;

  if (event.request.mode === "navigate") {
    event.respondWith(
      fetch(event.request).catch(async () => {
        const cached = await caches.match(event.request);
        if (cached) return cached;
        return caches.match(OFFLINE_URL);
      }),
    );
    return;
  }

  if (url.pathname.startsWith("/static/")) {
    event.respondWith(
      fetch(new Request(event.request, { cache: "reload" }))
        .then((response) => {
          if (response.ok) {
            const copy = response.clone();
            event.waitUntil(
              caches.open(CACHE_NAME).then((cache) => cache.put(event.request, copy)),
            );
          }
          return response;
        })
        .catch(async () => {
          const cached = await caches.match(event.request);
          if (cached) return cached;
          throw new Error(`No cached response available for ${url.pathname}`);
        }),
    );
  }
});

self.addEventListener("push", (event) => {
  let message = {};
  if (event.data) {
    try {
      message = event.data.json();
    } catch (error) {
      message = { body: event.data.text() };
    }
  }

  event.waitUntil(
    self.registration.showNotification(message.title || "Cellusys CodeCamp", {
      body: message.body || "You have an admin update.",
      icon: "/static/images/cellusys.ico",
      badge: "/static/images/cellusys.ico",
      tag: message.tag || undefined,
      data: { url: message.url || "/admin/dashboard" },
    }),
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const requestedUrl = new URL(
    event.notification.data?.url || "/admin/dashboard",
    self.location.origin,
  );
  const targetUrl =
    requestedUrl.origin === self.location.origin
      ? requestedUrl.href
      : new URL("/admin/dashboard", self.location.origin).href;

  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((clients) => {
      for (const client of clients) {
        if (client.url.startsWith(self.location.origin) && "focus" in client) {
          return client.navigate(targetUrl).then(() => client.focus());
        }
      }
      return self.clients.openWindow(targetUrl);
    }),
  );
});
