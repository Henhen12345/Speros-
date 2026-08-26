/* Offline support. You check this before dawn at a dock or a ramp, where
   signal is unreliable — the app should still open with this morning's
   numbers rather than a browser error page.
   Shell: cache-first (it only changes on deploy).
   Data:  network-first with a cache fallback, so a live device gets the
          latest build and an offline one gets the last it saw.
   Tiles: never cached here; the basemap is the one thing allowed to fail. */
const VERSION = 'speros-v1';
const SHELL = ['./', './index.html', './vendor/leaflet.js', './vendor/leaflet.css',
               './manifest.webmanifest', './offline.html'];

self.addEventListener('install', e => {
  e.waitUntil(caches.open(VERSION)
    .then(c => c.addAll(SHELL).catch(() => {}))
    .then(() => self.skipWaiting()));
});

self.addEventListener('activate', e => {
  e.waitUntil(caches.keys()
    .then(keys => Promise.all(keys.filter(k => k !== VERSION).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});

self.addEventListener('fetch', e => {
  const url = new URL(e.request.url);
  if (e.request.method !== 'GET') return;
  if (url.origin !== self.location.origin) return;    // tiles and the like

  if (url.pathname.includes('/data/')) {
    e.respondWith(
      fetch(e.request)
        .then(r => { const copy = r.clone();
          caches.open(VERSION).then(c => c.put(e.request, copy)); return r; })
        .catch(() => caches.match(e.request)
          .then(hit => hit || new Response('{}', { headers:{'content-type':'application/json'} }))));
    return;
  }

  e.respondWith(
    caches.match(e.request).then(hit => hit ||
      fetch(e.request).catch(() => caches.match('./offline.html'))));
});
