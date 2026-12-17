/* Service worker для офлайн-режиму дашборду «Без світла».
   Стратегія: network-first (свіжі дані), з кешем як запасним варіантом офлайн.
   Запити /api/* завжди йдуть у мережу — кешуємо лише статику. */
const CACHE = 'bezsvitla-v206';

self.addEventListener('install', () => {
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil((async () => {
    const keys = await caches.keys();
    await Promise.all(keys.filter(k => k !== CACHE).map(k => caches.delete(k)));
    await self.clients.claim();
  })());
});

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') return;

  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;   // зовнішні ресурси — як є
  if (url.pathname.startsWith('/api/')) return;      // API завжди з мережі

  event.respondWith((async () => {
    try {
      const res = await fetch(req);
      if (res && res.ok && (res.type === 'basic' || res.type === 'default')) {
        const cache = await caches.open(CACHE);
        try { await cache.put(req, res.clone()); } catch (_) {}
      }
      return res;
    } catch (err) {
      const cache = await caches.open(CACHE);
      const hit = await cache.match(req);
      if (hit) return hit;
      if (req.mode === 'navigate') {
        const page = await cache.match('dashboard.html');
        if (page) return page;
      }
      throw err;
    }
  })());
});
