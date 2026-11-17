/* Canvas Pulse service worker.
 *
 * - Cache-first: '/demo' and everything under /static/ (manifest,
 *   icons). The same for every visitor.
 * - Network-first: '/', '/briefing', '/ask' — '/' redirects signed-in
 *   users to /briefing, and the worker cannot see the HttpOnly session
 *   cookie, so '/' must always ask the server first (cached copy is
 *   only the offline fallback). Briefing/ask are personal data: fresh
 *   when online, last good copy offline.
 * - Everything else (auth flows, POSTs, /login, /oauth/*): network
 *   only, never cached.
 * - Push: shows a notification from the push payload; tapping it
 *   opens (or focuses) /briefing. Subscription + server-side
 *   sending live in push.py (v10); this handler only displays
 *   what arrives.
 *
 * NOTE: this worker is registered from /static/sw.js with scope '/',
 so
 * the server sends `Service-Worker-Allowed: /` with it (see main.py).
 */
const CACHE = 'canvas-pulse-v3';
const SHELL = [
  '/',
 '/demo',
  '/static/manifest.webmanifest',
  '/static/icon-192.png',
  '/static/icon-512.png',
  '/static/apple-touch-icon.png',
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE).then((cache) => cache.addAll(SHELL)).then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) => Promise.all(
      keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))
    )).then(() => self.clients.claim())
  );
});

function cacheFirst(request) {
  return caches.match(request, { ignoreSearch: true }).then((cached) => {
    if (cached) return cached;
    return fetch(request).then((resp) => {
      if (resp && resp.ok) {
        const copy = resp.clone();
        caches.open(CACHE).then((cache) => cache.put(request, copy));
      }
      return resp;
    });
  });
}

function networkFirst(request) {
  return fetch(request).then((resp) => {
    if (resp && resp.ok) {
      const copy = resp.clone();
      caches.open(CACHE).then((cache) => cache.put(request, copy));
    }
    return resp;
  }).catch(() => caches.match(request, { ignoreSearch: true }));
}

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') return; // POSTs etc. go straight to network
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  const path = url.pathname;
  if (path === '/demo' || path.startsWith('/static/')) {
    event.respondWith(cacheFirst(req));
  } else if (path === '/' || path.startsWith('/briefing') || path.startsWith('/ask')) {
    event.respondWith(networkFirst(req));
  }
  // anything else: network only, no interception
});

self.addEventListener('push', (event) => {
  let title = 'Canvas Pulse';
  let body = 'Your morning report is ready — Canvas Pulse';
  try {
    if (event.data) {
      const data = event.data.json();
      if (data && data.title) title = String(data.title);
      if (data && data.body) body = String(data.body);
    }
  } catch (e) {
    try {
      const text = event.data && event.data.text();
      if (text) body = text;
    } catch (e2) { /* fall through to the defaults */ }
  }
  event.waitUntil(self.registration.showNotification(title, {
    body: body,
    icon: '/static/icon-192.png',
    badge: '/static/icon-192.png',
    tag: 'canvas-pulse-morning', // each morning replaces yesterday's
    data: { url: '/briefing' },
  }));
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const url = (event.notification.data && event.notification.data.url) || '/briefing';
  event.waitUntil(
    clients.matchAll({ type: 'window', includeUncontrolled: true }).then((list) => {
      for (const client of list) {
        try {
          if (new URL(client.url).pathname === url && 'focus' in client) {
            return client.focus();
          }
        } catch (e) { /* ignore unparseable client URLs */ }
      }
      return clients.openWindow(url);
    })
  );
});
