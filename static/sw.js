/* Service Worker for Derech HaBira (Jerusalem Transit C-Engine PWA — True Offline Mode) */

const APP_SHELL_CACHE = "jlm-transit-shell-v5";
const TILE_CACHE = "jlm-transit-tiles-v5";
const API_CACHE = "jlm-transit-api-v5";
const MAX_CACHED_TILES = 200;
const NETWORK_TIMEOUT_MS = 2500;

const APP_SHELL_URLS = [
  "/",
  "/static/style.css",
  "/static/app.js",
  "/static/manifest.json",
  "/static/Jerusalem_emblem.svg",
  "https://unpkg.com/leaflet@1.9.4/dist/leaflet.css",
  "https://unpkg.com/leaflet@1.9.4/dist/leaflet.js",
];

const ACTIVE_CACHES = [APP_SHELL_CACHE, TILE_CACHE, API_CACHE];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(APP_SHELL_CACHE).then((cache) =>
      Promise.allSettled(
        APP_SHELL_URLS.map((url) =>
          cache.add(new Request(url, { cache: "reload" })).catch(() => null)
        )
      )
    )
  );
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys.filter((k) => !ACTIVE_CACHES.includes(k)).map((k) => caches.delete(k))
        )
      )
      .then(() => self.clients.claim())
  );
});

async function fetchWithTimeout(request, timeoutMs = NETWORK_TIMEOUT_MS) {
  const controller = new AbortController();
  const timerId = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(request, { signal: controller.signal });
  } finally {
    clearTimeout(timerId);
  }
}

async function trimCache(cacheName, maxItems) {
  const cache = await caches.open(cacheName);
  const keys = await cache.keys();
  if (keys.length > maxItems) {
    const excess = keys.length - maxItems;
    for (let i = 0; i < excess; i += 1) {
      await cache.delete(keys[i]);
    }
  }
}

function isMapTileUrl(url) {
  const host = url.hostname.toLowerCase();
  return (
    host.endsWith("tile.openstreetmap.org") ||
    host.endsWith("basemaps.cartocdn.com")
  );
}

function isLeafletCdnUrl(url) {
  return url.hostname === "unpkg.com" && url.pathname.includes("leaflet");
}

function isCacheableApiUrl(url) {
  if (url.origin !== self.location.origin) return false;
  const p = url.pathname;
  return (
    p.startsWith("/api/stops") ||
    p.startsWith("/api/nearby/lines") ||
    p.startsWith("/api/lines") ||
    p.startsWith("/api/routes") ||
    p.startsWith("/api/route") ||
    p.startsWith("/api/stop/") ||
    p.startsWith("/api/historical/meta") ||
    p.startsWith("/api/history")
  );
}

function isAppShellRequest(url) {
  return (
    url.origin === self.location.origin &&
    (url.pathname === "/" || url.pathname.startsWith("/static/"))
  );
}

function extractRoutePairSignature(urlObj) {
  const sp = urlObj.searchParams;
  const oStop = sp.get("origin_stop_id");
  const dStop = sp.get("dest_stop_id");
  const oLat = sp.get("origin_lat");
  const oLon = sp.get("origin_lon");
  const dLat = sp.get("dest_lat");
  const dLon = sp.get("dest_lon");
  const oKey = oStop
    ? `stop:${oStop}`
    : oLat && oLon
    ? `${Number(oLat).toFixed(4)},${Number(oLon).toFixed(4)}`
    : "";
  const dKey = dStop
    ? `stop:${dStop}`
    : dLat && dLon
    ? `${Number(dLat).toFixed(4)},${Number(dLon).toFixed(4)}`
    : "";
  return oKey && dKey ? `${oKey}->${dKey}` : "";
}

async function handleLeafletCdnRequest(request) {
  // Immutable pinned Leaflet 1.9.4 assets: Cache-First for instant offline load
  const cache = await caches.open(APP_SHELL_CACHE);
  const cached = await cache.match(request, { ignoreSearch: true });
  if (cached) {
    return cached;
  }
  try {
    const resp = await fetchWithTimeout(request, NETWORK_TIMEOUT_MS);
    if (resp && (resp.ok || resp.type === "opaque")) {
      cache.put(request, resp.clone());
    }
    return resp;
  } catch (err) {
    return new Response("", { status: 504, statusText: "Leaflet CDN unavailable offline" });
  }
}

async function handleTileRequest(request) {
  const cache = await caches.open(TILE_CACHE);
  const cached = await cache.match(request);
  if (cached) {
    return cached;
  }
  try {
    const resp = await fetchWithTimeout(request, NETWORK_TIMEOUT_MS);
    if (resp && (resp.ok || resp.type === "opaque")) {
      cache.put(request, resp.clone()).then(() => trimCache(TILE_CACHE, MAX_CACHED_TILES));
    }
    return resp;
  } catch (err) {
    return new Response("", { status: 504, statusText: "Offline tile unavailable" });
  }
}

async function handleApiRequest(request) {
  const cache = await caches.open(API_CACHE);
  try {
    const resp = await fetchWithTimeout(request, NETWORK_TIMEOUT_MS);
    if (resp && resp.ok) {
      cache.put(request, resp.clone());
    }
    return resp;
  } catch (err) {
    const exactMatch = await cache.match(request);
    if (exactMatch) {
      return exactMatch;
    }

    const reqUrl = new URL(request.url);
    const keys = await cache.keys();

    // For /api/routes, match by origin+destination ignoring save_history / mode / hist_day / hist_period
    if (reqUrl.pathname === "/api/routes") {
      const targetPair = extractRoutePairSignature(reqUrl);
      if (targetPair) {
        for (let i = keys.length - 1; i >= 0; i -= 1) {
          const kUrl = new URL(keys[i].url);
          if (kUrl.pathname === "/api/routes" && extractRoutePairSignature(kUrl) === targetPair) {
            const matched = await cache.match(keys[i]);
            if (matched) return matched;
          }
        }
      }
      // Do not return an unrelated cached route for a different origin/destination pair
      return new Response(
        JSON.stringify({
          error: "אין חיבור לאינטרנט ואין מסלול שמור במטמון השרת עבור זוג נקודות זה.",
          offline: true,
        }),
        {
          status: 503,
          headers: { "Content-Type": "application/json; charset=utf-8" },
        }
      );
    }

    // For non-route endpoints (stops, history, meta, nearby), fall back to latest cached response for same path
    for (let i = keys.length - 1; i >= 0; i -= 1) {
      const kUrl = new URL(keys[i].url);
      if (kUrl.pathname === reqUrl.pathname) {
        const fallback = await cache.match(keys[i]);
        if (fallback) return fallback;
      }
    }
    return new Response(
      JSON.stringify({
        error: "אין חיבור לאינטרנט ואין מטמון שמור עבור בקשה זו.",
        offline: true,
      }),
      {
        status: 503,
        headers: { "Content-Type": "application/json; charset=utf-8" },
      }
    );
  }
}

async function handleAppShellRequest(request) {
  const cache = await caches.open(APP_SHELL_CACHE);
  try {
    const resp = await fetchWithTimeout(request, NETWORK_TIMEOUT_MS);
    if (resp && (resp.ok || resp.type === "opaque")) {
      cache.put(request, resp.clone());
    }
    return resp;
  } catch (err) {
    const cached = await cache.match(request, { ignoreSearch: true });
    if (cached) {
      return cached;
    }
    if (request.mode === "navigate") {
      const rootCached = await cache.match("/");
      if (rootCached) return rootCached;
    }
    return new Response("Offline", { status: 503, statusText: "Offline" });
  }
}

self.addEventListener("fetch", (event) => {
  if (event.request.method !== "GET") {
    return;
  }
  const url = new URL(event.request.url);

  if (isLeafletCdnUrl(url)) {
    event.respondWith(handleLeafletCdnRequest(event.request));
    return;
  }

  if (isMapTileUrl(url)) {
    event.respondWith(handleTileRequest(event.request));
    return;
  }

  if (isCacheableApiUrl(url)) {
    event.respondWith(handleApiRequest(event.request));
    return;
  }

  if (isAppShellRequest(url)) {
    event.respondWith(handleAppShellRequest(event.request));
  }
});
