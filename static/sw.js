// lp service worker.
//
// lp runs on the LAN with the server almost always up, so this is tuned for
// FRESHNESS, with offline as a bonus:
//   - /api/* is NEVER handled here. app.js polls /api/status and playback is
//     live; caching any of it would freeze the UI. This is the one rule that
//     must not break.
//   - navigations are network-first, falling back to the cached shell offline.
//   - static shell assets are stale-while-revalidate: served from cache
//     instantly, refreshed in the background, so a new release is picked up
//     within one extra load without a version bump here.
//
// Bump CACHE only on changes to THIS file's logic; content changes are picked
// up automatically by stale-while-revalidate.
const CACHE = 'lp-shell-v1';

const SHELL = [
  '/',
  '/index.html',
  '/style.css',
  '/app.js',
  '/manifest.webmanifest',
  '/icons/icon-192.png',
  '/icons/icon-512.png',
  '/icons/icon-maskable-512.png',
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE)
      .then((cache) => cache.addAll(SHELL))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(
        keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))
      ))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const { request } = event;

  // Only GET is cacheable; everything else (POST /api/play etc.) passes through.
  if (request.method !== 'GET') return;

  const url = new URL(request.url);

  // Never touch /api/* — status polling, playback, previews and screenshots
  // must stay live. Let the browser talk to the server directly.
  if (url.origin === self.location.origin && url.pathname.startsWith('/api/')) {
    return;
  }

  // Navigations: network-first, fall back to the cached shell when offline.
  if (request.mode === 'navigate') {
    event.respondWith(
      fetch(request).catch(() =>
        caches.match(request).then((hit) => hit || caches.match('/index.html'))
      )
    );
    return;
  }

  // Same-origin static assets: stale-while-revalidate.
  if (url.origin === self.location.origin) {
    event.respondWith(
      caches.open(CACHE).then((cache) =>
        cache.match(request).then((cached) => {
          const network = fetch(request)
            .then((res) => {
              if (res && res.ok) cache.put(request, res.clone());
              return res;
            })
            .catch(() => cached);
          return cached || network;
        })
      )
    );
    return;
  }

  // Cross-origin: pass through untouched.
});
