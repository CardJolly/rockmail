// Service worker. Rendered by Flask so the version changes with every update.
const VERSION = {{ version | tojson }};
const CACHE = 'static-' + VERSION;
const OFFLINE_URL = {{ offline_url | tojson }};
const PRECACHE = {{ precache | tojson }};

self.addEventListener('install', event => {
    event.waitUntil(caches.open(CACHE).then(cache => cache.addAll(PRECACHE)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', event => {
    event.waitUntil(
        caches.keys()
            .then(keys => Promise.all(keys.filter(k => k !== CACHE).map(k => caches.delete(k))))
            .then(() => self.clients.claim())
    );
});

self.addEventListener('fetch', event => {
    const request = event.request;
    if (request.method !== 'GET') return;  // forms and sign-in always go to the server
    const url = new URL(request.url);
    if (url.origin !== self.location.origin) return;  // e.g. Cloudinary pictures: the browser handles them

    // Pages: always from the server (mail is private and changes), offline page if there's no connection.
    if (request.mode === 'navigate') {
        event.respondWith(fetch(request).catch(() => caches.match(OFFLINE_URL)));
        return;
    }

    // Styles, scripts and images: show the stored copy at once and refresh it in the background.
    if (url.pathname.startsWith('/static/')) {
        event.respondWith(caches.open(CACHE).then(cache => cache.match(request).then(cached => {
            const fresh = fetch(request).then(response => {
                if (response.ok) cache.put(request, response.clone());
                return response;
            }).catch(() => cached);
            return cached || fresh;
        })));
    }
});
