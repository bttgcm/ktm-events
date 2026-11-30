/* Service worker for KTM events.
   - App shell (HTML/JS/CSS/icons): cache-first, refreshed in the
     background after a successful fetch (stale-while-revalidate).
   - Data (events.json / weather.json): network-first so visitors get
     fresh events whenever online, falling back to the last cached copy
     when offline. */
var CACHE_NAME = "ktm-events-v1";

var APP_SHELL = [
  "./",
  "./index.html",
  "./app.js",
  "./style.css",
  "./manifest.json",
  "./icons/icon-192.png",
  "./icons/icon-512.png",
  "./icons/apple-touch-icon.png",
];

var DATA_URLS = ["./events.json", "./weather.json"];

self.addEventListener("install", function (event) {
  event.waitUntil(
    caches.open(CACHE_NAME).then(function (cache) {
      return cache.addAll(APP_SHELL);
    }).then(function () {
      return self.skipWaiting();
    })
  );
});

self.addEventListener("activate", function (event) {
  event.waitUntil(
    caches.keys().then(function (names) {
      return Promise.all(
        names.filter(function (name) {
          return name !== CACHE_NAME;
        }).map(function (name) {
          return caches.delete(name);
        })
      );
    }).then(function () {
      return self.clients.claim();
    })
  );
});

self.addEventListener("fetch", function (event) {
  var request = event.request;
  if (request.method !== "GET") return;

  var url = new URL(request.url);
  if (url.origin !== self.location.origin) return;

  var isData = DATA_URLS.some(function (path) {
    return url.pathname.endsWith(path.slice(1));
  });

  if (isData) {
    // Network-first: fresh data when online, cached copy when offline.
    event.respondWith(
      fetch(request).then(function (response) {
        var copy = response.clone();
        caches.open(CACHE_NAME).then(function (cache) {
          cache.put(request, copy);
        });
        return response;
      }).catch(function () {
        return caches.match(request);
      })
    );
    return;
  }

  // App shell: serve from cache, refresh the cache in the background.
  event.respondWith(
    caches.match(request).then(function (cached) {
      var fetched = fetch(request).then(function (response) {
        var copy = response.clone();
        caches.open(CACHE_NAME).then(function (cache) {
          cache.put(request, copy);
        });
        return response;
      }).catch(function () {
        return cached;
      });
      return cached || fetched;
    })
  );
});
