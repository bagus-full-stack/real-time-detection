// Service worker minimal : l'application s'installe et son coquille (HTML, JS, CSS hachés) s'ouvre sans réseau.
// L'API n'est jamais mise en cache : une détection n'a de sens qu'en direct.
// shortcut: les anciens fichiers hachés restent en cache (un jeu par déploiement) ; changer CACHE pour tout vider.
const CACHE = 'shell-v1';

self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(['/', '/icon.svg'])).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (e) => {
  e.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

self.addEventListener('fetch', (e) => {
  const req = e.request;
  const url = new URL(req.url);
  if (req.method !== 'GET' || url.origin !== location.origin || url.pathname.startsWith('/api/')) return;

  if (req.mode === 'navigate') { // réseau d'abord : un déploiement est visible tout de suite ; hors ligne, la coquille en cache
    e.respondWith(
      fetch(req).then((res) => {
        if (res.ok) { const copy = res.clone(); caches.open(CACHE).then((c) => c.put('/', copy)); } // pas une page d'erreur
        return res;
      }).catch(() => caches.match('/')),
    );
    return;
  }
  e.respondWith( // fichiers statiques : cache d'abord (leurs noms changent à chaque version)
    caches.match(req).then((hit) => hit || fetch(req).then((res) => {
      if (res.ok) { const copy = res.clone(); caches.open(CACHE).then((c) => c.put(req, copy)); }
      return res;
    })),
  );
});
