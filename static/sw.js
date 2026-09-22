// lp service worker.
//
// lp runs on the LAN with the server almost always up, so this is tuned for
// FRESHNESS, with offline as a bonus:
//   - /api/* is NEVER handled here. app.js polls /api/status and playback is
//     live; caching any of it would freeze the UI. This is the one rule that
//     must not break.
//   - everything else same-origin (the page and its assets) is network-first,
//     and the cache is only the offline fallback. Serving assets from cache
//     first would pair a new release's index.html with the previous release's
//     app.js on the first load after an update. The server sends
//     `Cache-Control: no-cache`, so each request is an ETag revalidation:
//     a 304 when nothing changed, the new file straight after a release.
//
// Bump CACHE only on changes to THIS file's logic; content changes need no
// bump, since every successful fetch refreshes the cached copy.
const CACHE = 'lp-shell-v2';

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

  // Never touch /api/*: status polling, playback, previews and screenshots
  // must stay live. Let the browser talk to the server directly.
  if (url.origin === self.location.origin && url.pathname.startsWith('/api/')) {
    return;
  }

  // Same-origin page and assets: network-first, cache as the offline fallback.
  // Offline, a navigation to a URL never cached (/?artist=X) gets the shell.
  if (url.origin === self.location.origin) {
    event.respondWith(
      fetch(request)
        .then((res) => {
          if (res && res.ok) {
            const copy = res.clone();
            event.waitUntil(caches.open(CACHE).then((cache) => cache.put(request, copy)));
          }
          return res;
        })
        .catch(() => caches.match(request).then((hit) => {
          if (hit) return hit;
          if (request.mode === 'navigate') return caches.match('/index.html');
          return Response.error();
        }))
    );
    return;
  }

  // Cross-origin: pass through untouched.
});
