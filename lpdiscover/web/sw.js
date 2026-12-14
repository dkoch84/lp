// lp discover's service worker: the app opens with no network, and pages
// you have visited still show.
//
//   the app itself     network first, the cached copy when offline
//   covers and photos  from the cache once fetched (they never change)
//   other API answers  network first, the last answer when offline
const VERSION = 'v1';
const SHELL = `shell-${VERSION}`;
const IMAGES = 'images-v2';      // v2: thumbnails, not the full-size originals
const DATA = 'data';
const SHELL_FILES = ['./', 'index.html', 'app.js', 'style.css', 'manifest.webmanifest',
  'fonts/InterVariable.woff2', 'fonts/InstrumentSerif-latin.woff2',
  'fonts/InstrumentSerif-latin-ext.woff2', 'icons/icon-192.png', 'icons/favicon-64.png'];
const MAX_IMAGES = 1500;

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(SHELL)
    .then((c) => Promise.all(SHELL_FILES.map((f) => c.add(f).catch(() => null))))
    .then(() => self.skipWaiting()));
});

self.addEventListener('activate', (event) => {
  event.waitUntil(caches.keys()
    .then((keys) => Promise.all(keys.filter((k) => (k.startsWith('shell-') && k !== SHELL) || (k.startsWith('images') && k !== IMAGES)).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

const isImage = (path) => /\/api\/(albums\/\d+\/cover|images\/)/.test(path);

async function networkFirst(request, cacheName, fallback) {
  const cache = await caches.open(cacheName);
  try {
    const res = await fetch(request);
    if (res.ok) cache.put(request, res.clone());
    return res;
  } catch (e) {
    const hit = await cache.match(request) || (fallback && await caches.match(fallback));
    if (hit) return hit;
    throw e;
  }
}

async function cacheFirst(request) {
  const cache = await caches.open(IMAGES);
  const hit = await cache.match(request);
  if (hit) return hit;
  const res = await fetch(request);
  if (res.ok) {
    await cache.put(request, res.clone());
    const keys = await cache.keys();
    for (const old of keys.slice(0, Math.max(0, keys.length - MAX_IMAGES))) await cache.delete(old);
  }
  return res;
}

self.addEventListener('fetch', (event) => {
  const req = event.request;
  const url = new URL(req.url);
  if (req.method !== 'GET' || url.origin !== location.origin) return;
  if (req.mode === 'navigate') {
    event.respondWith(networkFirst(req, SHELL, 'index.html'));
  } else if (isImage(url.pathname)) {
    event.respondWith(cacheFirst(req));
  } else if (url.pathname.includes('/api/')) {
    if (url.pathname.endsWith('/api/status')) return;      // live, never cached
    event.respondWith(networkFirst(req, DATA));
  } else {
    event.respondWith(networkFirst(req, SHELL));
  }
});
