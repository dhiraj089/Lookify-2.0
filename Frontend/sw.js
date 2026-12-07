/* Lookify Progressive Web App Service Worker — Safe Static Caching Only */
'use strict';

const CACHE_VERSION = 'lookify-static-v2';

const PRECACHE_URLS = [
  '/offline.html',
  '/css/lookify-responsive.css',
  '/js/lookify-store.js',
  '/js/lookify-pwa.js',
  '/js/collection.js',
  '/manifest.webmanifest',
  '/assets/icons/favicon-32x32.png',
  '/assets/icons/icon-192x192.png',
  '/assets/icons/icon-512x512.png',
  '/assets/icons/apple-touch-icon-180x180.png',
  '/assets/icons/lookify-logo-original.png'
];

const SAFE_CURATED_IMAGES = new Set([
  '/hoodie.jpg',
  '/denim.jpg',
  '/white-Tee.jpg',
  '/image.jpg',
  '/index.jpg',
  '/bag.jpg',
  '/black.jpg',
  '/glass.jpg',
  '/heels.jpg',
  '/jacket.jpg',
  '/jogger.jpg',
  '/men-shoe.jpg',
  '/men.jpg',
  '/watch.jpg',
  '/white.jpg'
]);

function shouldBypassCache(url, request) {
  if (request.method !== 'GET') return true;
  if (url.origin !== self.location.origin) return true;
  if (request.headers && request.headers.has('authorization')) return true;

  const p = url.pathname;
  if (
    p.startsWith('/api/') ||
    p === '/api' ||
    p.startsWith('/studio/') ||
    p === '/studio' ||
    p === '/js/lookify-config.js' ||
    p.startsWith('/database/') ||
    p.startsWith('/temp_upload/') ||
    p.startsWith('/upload/') ||
    p.startsWith('/test-email')
  ) {
    return true;
  }
  return false;
}

function isSafeStaticAsset(pathname) {
  return (
    pathname === '/manifest.webmanifest' ||
    pathname === '/manifest.json' ||
    pathname === '/offline.html' ||
    pathname.startsWith('/css/') ||
    pathname === '/js/lookify-store.js' ||
    pathname === '/js/lookify-pwa.js' ||
    pathname === '/js/collection.js' ||
    SAFE_CURATED_IMAGES.has(pathname)
  );
}

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_VERSION).then(async (cache) => {
      await Promise.allSettled(
        PRECACHE_URLS.map((assetUrl) =>
          cache.add(new Request(assetUrl, { cache: 'reload' })).catch(() => null)
        )
      );
    }).then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(
        keys
          .filter((key) => key !== CACHE_VERSION)
          .map((oldKey) => caches.delete(oldKey))
      )
    ).then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const { request } = event;
  const url = new URL(request.url);

  if (shouldBypassCache(url, request)) {
    return;
  }

  // Page navigations: always prefer live server, fall back to honest offline page.
  if (request.mode === 'navigate') {
    event.respondWith(
      fetch(request).catch(async () => {
        const cachedOffline = await caches.match('/offline.html');
        if (cachedOffline) return cachedOffline;
        return new Response('Offline — please reconnect to use Lookify.', {
          status: 503,
          headers: { 'Content-Type': 'text/plain; charset=utf-8' }
        });
      })
    );
    return;
  }

  // App icons & favicon: cache-first with background refresh.
  if (url.pathname.startsWith('/assets/icons/') || url.pathname === '/favicon.ico') {
    event.respondWith(
      caches.match(request).then((cached) => {
        const networkFetch = fetch(request)
          .then((res) => {
            if (res && res.ok) {
              const copy = res.clone();
              caches.open(CACHE_VERSION).then((c) => c.put(request, copy));
            }
            return res;
          })
          .catch(() => cached);
        return cached || networkFetch;
      })
    );
    return;
  }

  // Public CSS/JS/manifest/curated storefront photos: network-first so updates apply immediately.
  if (isSafeStaticAsset(url.pathname)) {
    event.respondWith(
      fetch(request)
        .then((res) => {
          if (res && res.ok) {
            const copy = res.clone();
            caches.open(CACHE_VERSION).then((c) => c.put(request, copy));
          }
          return res;
        })
        .catch(() => caches.match(request))
    );
  }
});
