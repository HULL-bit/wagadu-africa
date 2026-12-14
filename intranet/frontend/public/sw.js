// Service worker — mise en cache de l'app shell pour usage en connexion faible /
// hors-ligne partiel (section 6.2 / 6.3).
//
// Stratégies :
//  - fichiers à empreinte (/_next/static/…), icônes, logo : cache d'abord (immuables) ;
//  - pages et données de navigation : RÉSEAU d'abord — une nouvelle version déployée
//    s'affiche dès le premier chargement — avec repli sur le cache si le réseau est
//    absent ou plus lent que NETWORK_TIMEOUT_MS (connexion faible) ;
//  - API : réseau d'abord, jamais servie depuis un cache périmé.
//
// Changer CACHE purge tous les anciens caches au prochain démarrage du service worker.
const CACHE = "wagadu-hub-v2";
const NETWORK_TIMEOUT_MS = 4000;
const SHELL = ["/", "/login", "/dashboard", "/manifest.webmanifest", "/icons/icon-300.png"];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))),
    ).then(() => self.clients.claim()),
  );
});

const isImmutable = (pathname) =>
  pathname.startsWith("/_next/static/") ||
  pathname.startsWith("/icons/") ||
  pathname.startsWith("/brand/") ||
  pathname === "/manifest.webmanifest";

function remember(request, response) {
  // On ne garde que les réponses valides de notre propre origine.
  if (response && response.ok && response.type === "basic") {
    const copy = response.clone();
    caches.open(CACHE).then((c) => c.put(request, copy));
  }
}

function cacheFirst(request) {
  return caches.match(request).then((cached) => {
    if (cached) return cached;
    return fetch(request).then((res) => {
      remember(request, res);
      return res;
    });
  });
}

function networkFirst(request) {
  return new Promise((resolve) => {
    let settled = false;
    const settle = (response) => {
      if (!settled) {
        settled = true;
        resolve(response);
      }
    };
    // Réseau trop lent : on sert la copie en cache si on en a une, sans abandonner la requête
    // (elle finira de mettre le cache à jour pour la prochaine fois).
    const timer = setTimeout(() => {
      caches.match(request).then((cached) => cached && settle(cached));
    }, NETWORK_TIMEOUT_MS);

    fetch(request)
      .then((res) => {
        clearTimeout(timer);
        remember(request, res);
        settle(res);
      })
      .catch(() => {
        clearTimeout(timer);
        caches.match(request).then((cached) => settle(cached || Response.error()));
      });
  });
}

self.addEventListener("fetch", (event) => {
  const { request } = event;
  if (request.method !== "GET") return;

  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;

  if (url.pathname.startsWith("/api/")) {
    event.respondWith(fetch(request).catch(() => caches.match(request)));
  } else if (isImmutable(url.pathname)) {
    event.respondWith(cacheFirst(request));
  } else {
    event.respondWith(networkFirst(request));
  }
});
