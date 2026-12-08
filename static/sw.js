/* Service worker ЧистоДом CRM: нужен, чтобы CRM устанавливалась на телефон как приложение.
   Страницы CRM НЕ кэшируются (в них данные клиентов, и они должны быть всегда свежими).
   Кэшируется только страница «Нет связи» и иконки — её покажем, если сети нет. */
const CACHE = 'chistodom-v2';
const OFFLINE = '/static/offline.html';
const PRECACHE = [OFFLINE];   // логотип встроен в саму страницу

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(CACHE).then((c) => c.addAll(PRECACHE)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  if (event.request.mode !== 'navigate') return;      // остальное — как обычно, через сеть
  event.respondWith(fetch(event.request).catch(() => caches.match(OFFLINE)));
});
