/* ממשק תחבורה ציבורית גבעת רם בסגנון מוביט — שלב 2 (זמן אמת, מטמון C היסטורי, היסטוריית מסלולים, שיבוש GPS) */

const CAMPUS_CENTER = {
  lat: 31.7744,
  lon: 35.1978,
  label: "מרכז קמפוס ספרא (גבעת רם)",
};

// Default location & safe GPS-disruption fallback (Central Station Light Rail)
const DEFAULT_LOCATION = {
  lat: 31.788481,
  lon: 35.202605,
  label: "תחנת רכבת קלה - תחנה מרכזית",
};

// Simple Jerusalem bounding-box constants for modular GPS disruption detection
const JERUSALEM_BOUNDS = {
  minLat: 31.68,
  maxLat: 31.86,
  minLon: 35.10,
  maxLon: 35.30,
};

const SPOOFED_DEMO_GPS = {
  lat: 33.8938,
  lon: 35.5018,
  label: "ביירות (סימולציית שיבוש GPS)",
};

const PRESET_LANDMARKS = [
  { key: "campus", lat: 31.7744, lon: 35.1978, label: "מרכז קמפוס ספרא (גבעת רם)" },
  { key: "mahane", lat: 31.7851, lon: 35.2123, label: "שוק מחנה יהודה (רכבת קלה)" },
  { key: "scopus", lat: 31.7924, lon: 35.2435, label: "קמפוס הר הצופים" },
  { key: "malha", lat: 31.7518, lon: 35.1872, label: "קניון מלחה" },
];

const LOCAL_HISTORY_STORAGE_KEY = "givat_ram_route_history_v1";
const LOCAL_ROUTE_PAYLOADS_KEY = "givat_ram_route_payloads_v1";
const MAX_HISTORY_ITEMS = 10;
const NEARBY_LINES_RADIUS_M = 500;
const MAX_NEARBY_RADIUS_STOPS = 25;

const OPERATOR_HE = {
  Egged: "אגד",
  Extra: "אקסטרה ירושלים",
  Superbus: "סופרבוס",
  Tnufa: "תנופה",
};

const state = {
  mode: "route", // "route" | "nearby" | "stop"
  appMode: "live", // "live" | "offline" (unified Offline + GPS Disruption mode)
  gpsDisrupted: false,
  histDay: null,
  histPeriod: null,
  routeHistory: [],

  stops: [],     // Already ordered by proximity in C via /api/stops
  stopsById: {},
  stopsByNameEn: {},
  nearestStopId: null,
  userLocation: { ...DEFAULT_LOCATION }, // { lat, lon, label }
  customOrigin: null, // { lat, lon, label }
  customDest: null,   // { lat, lon, label }
  mapPickMode: null,  // null | "user_location" | "origin" | "dest"

  // Tab 1: מסלול
  routeSort: "duration",
  lastRoutes: [],
  lastRoutesPayload: null,
  lastRoutesOrigin: null,
  lastRoutesDest: null,
  selectedRouteId: null,

  // Tab 2: קווים (5 תחנות קרובות — קיבוץ או רשימה מאוחדת)
  nearbySort: "duration",
  nearbyView: "grouped", // "grouped" | "flat"
  nearbyGroups: [],
  nearbyFlatLines: [],
  nearbyColorByStopId: {},
  nearbyEnabledStops: {},   // stop_id -> boolean
  nearbyCollapsedStops: {}, // stop_id -> boolean

  // Tab 3: תחנה
  selectedStopId: "4190",
  stopSort: "duration",
  stopSearchQuery: "",
  viewportFetchTimer: null,
  searchFetchTimer: null,

  toastTimer: null,
};

const map = L.map("map").setView([DEFAULT_LOCATION.lat, DEFAULT_LOCATION.lon], 14);
L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
  maxZoom: 19,
  attribution: "&copy; OpenStreetMap contributors",
}).addTo(map);

// Dedicated high-z-index panes so the selected yellow route & station rings always sit above background stops
map.createPane("selectedRouteLinePane");
map.getPane("selectedRouteLinePane").style.zIndex = 560;
map.createPane("selectedRouteStopPane");
map.getPane("selectedRouteStopPane").style.zIndex = 650;

const stopLayer = L.layerGroup().addTo(map);
const routeLayer = L.layerGroup().addTo(map);
const markerLayer = L.layerGroup().addTo(map);

const stopMarkers = {};

const els = {
  cEnginePill: document.getElementById("c-engine-pill"),
  sourceStatusPill: document.getElementById("source-status-pill"),
  demoModeBar: document.getElementById("demo-mode-bar"),
  offlineSlotBar: document.getElementById("offline-slot-bar"),
  histDaySelect: document.getElementById("hist-day-select"),
  histPeriodSelect: document.getElementById("hist-period-select"),

  btnGps: document.getElementById("btn-gps"),
  btnManualLoc: document.getElementById("btn-manual-loc"),
  mapHint: document.getElementById("map-hint"),
  microToast: document.getElementById("micro-toast"),
  microToastText: document.getElementById("micro-toast-text"),
  microToastClose: document.getElementById("micro-toast-close"),

  tabRoute: document.getElementById("tab-route"),
  tabNearbyWrap: document.getElementById("tab-nearby-wrap"),
  tabNearby: document.getElementById("tab-nearby"),
  btnNearbyViewGrouped: document.getElementById("btn-nearby-view-grouped"),
  btnNearbyViewFlat: document.getElementById("btn-nearby-view-flat"),
  tabStop: document.getElementById("tab-stop"),
  panelRoute: document.getElementById("panel-route"),
  panelNearby: document.getElementById("panel-nearby"),
  panelStop: document.getElementById("panel-stop"),

  // Tab 1: מסלול
  originSelect: document.getElementById("origin-select"),
  destSelect: document.getElementById("dest-select"),
  btnPickOrigin: document.getElementById("btn-pick-origin"),
  btnPickDest: document.getElementById("btn-pick-dest"),
  btnSwapOd: document.getElementById("btn-swap-od"),
  routeSortBar: document.getElementById("route-sort-bar"),
  routeHistoryWrap: document.getElementById("route-history-wrap"),
  btnToggleHistory: document.getElementById("btn-toggle-history"),
  historyCount: document.getElementById("history-count"),
  historyList: document.getElementById("history-list"),
  routeResults: document.getElementById("route-results"),

  // Tab 2: קווים
  nearbySortBar: document.getElementById("nearby-sort-bar"),
  nearbyRadiusMeta: document.getElementById("nearby-radius-meta"),
  nearbyStopChips: document.getElementById("nearby-stop-chips"),
  nearbyResults: document.getElementById("nearby-results"),

  // Tab 3: תחנה
  stopSearchInput: document.getElementById("stop-search-input"),
  stopSelect: document.getElementById("stop-select"),
  btnNearestStop: document.getElementById("btn-nearest-stop"),
  stopViewportNote: document.getElementById("stop-viewport-note"),
  stopHeaderCard: document.getElementById("stop-header-card"),
  stopSortBar: document.getElementById("stop-sort-bar"),
  stopResults: document.getElementById("stop-results"),
};

function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function showToast(message, durationMs = 3500) {
  if (state.toastTimer) {
    clearTimeout(state.toastTimer);
    state.toastTimer = null;
  }
  els.microToastText.textContent = message;
  els.microToast.classList.remove("hidden");
  if (durationMs > 0) {
    state.toastTimer = setTimeout(() => {
      els.microToast.classList.add("hidden");
      state.toastTimer = null;
    }, durationMs);
  }
}

function updateCEnginePill(cFunction, details) {
  els.cEnginePill.title = `פונקציית C אחרונה: ${cFunction}() | ${details}`;
}

/* Modular Jerusalem Bounding-Box GPS Check (no complex accuracy/speed heuristics yet) */
function isOutsideJerusalemBounds(lat, lon) {
  return (
    lat < JERUSALEM_BOUNDS.minLat ||
    lat > JERUSALEM_BOUNDS.maxLat ||
    lon < JERUSALEM_BOUNDS.minLon ||
    lon > JERUSALEM_BOUNDS.maxLon
  );
}

function getApiModeParam() {
  if (state.appMode === "offline" || !navigator.onLine) {
    return "offline";
  }
  return "live";
}

function appendStage2QueryParams(params) {
  params.set("mode", getApiModeParam());
  if (state.histDay) params.set("hist_day", state.histDay);
  if (state.histPeriod) params.set("hist_period", state.histPeriod);
}

function updateConnectionStatusBadge(serverMode = null, isFromOfflineFallback = false) {
  els.sourceStatusPill.classList.remove("source-offline", "source-gps-alert");

  const modeObj =
    serverMode && typeof serverMode === "object"
      ? serverMode
      : typeof serverMode === "string"
      ? { source: serverMode }
      : null;
  const serverSource = modeObj && modeObj.source ? String(modeObj.source).toLowerCase() : null;

  const isOffline =
    !navigator.onLine ||
    state.appMode === "offline" ||
    Boolean(isFromOfflineFallback) ||
    (serverSource !== null && serverSource !== "live");

  if (isOffline) {
    els.sourceStatusPill.textContent = "לא מקוון";
    if (state.gpsDisrupted) {
      els.sourceStatusPill.classList.add("source-gps-alert");
      els.sourceStatusPill.title = "מצב לא מקוון / שיבוש GPS — מציג נתונים ממטמון C והיסטוריה";
    } else {
      els.sourceStatusPill.classList.add("source-offline");
      const slot = modeObj && modeObj.historical_slot;
      const slotTxt = slot ? ` | ${slot.day_he} ${slot.period_in_he}` : "";
      const offlineReason = !navigator.onLine
        ? "אין חיבור לאינטרנט — עובד על נתוני מטמון שמורים"
        : `מצב לא מקוון • מטמון C${slotTxt}`;
      els.sourceStatusPill.title = offlineReason;
    }
    els.offlineSlotBar.classList.remove("hidden");
    return;
  }

  els.sourceStatusPill.textContent =
    (modeObj && modeObj.status_label_he) || 'זמן אמת • לו"ז GTFS';
  els.sourceStatusPill.title = `ספירה לאחור לפי לוח זמנים GTFS רשמי (${(modeObj && modeObj.reason) || "ok"})`;
  els.offlineSlotBar.classList.add("hidden");
}

function updateSourceStatusPill(dataStatus, isFromOfflineFallback = false) {
  updateConnectionStatusBadge(dataStatus, isFromOfflineFallback);
}

function setAppDemoMode(nextMode, isGpsDisrupted = false) {
  const normalized = nextMode === "live" ? "live" : "offline";
  state.appMode = normalized;
  state.gpsDisrupted = normalized === "offline" && Boolean(isGpsDisrupted);
  els.demoModeBar.querySelectorAll(".demo-mode-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.getAttribute("data-demo-mode") === normalized);
  });
  els.offlineSlotBar.classList.toggle("hidden", normalized === "live");
  updateConnectionStatusBadge();
}

function reloadActiveTab() {
  if (state.mode === "route") {
    loadRoutes();
  } else if (state.mode === "nearby") {
    loadNearbyGroupedLines(true);
  } else {
    loadStopLines();
  }
}

async function handleGpsDisruptionFallback(lat, lon) {
  setAppDemoMode("offline", true);
  updateSourceStatusPill({ source: "c_cache_historical", reason: "gps_disruption" });
  showToast(
    `זוהה שיבוש GPS (${lat.toFixed(4)}, ${lon.toFixed(4)} מחוץ לירושלים). עובר למצב לא מקוון ולמיקום ברירת המחדל (${DEFAULT_LOCATION.label}).`,
    5500
  );
  await applyUserLocation(DEFAULT_LOCATION.lat, DEFAULT_LOCATION.lon, DEFAULT_LOCATION.label);
  map.panTo([DEFAULT_LOCATION.lat, DEFAULT_LOCATION.lon]);
}

/* Route History Sync (Backend JSON + Browser localStorage mirror for offline resilience) */
function readLocalHistoryMirror() {
  try {
    const raw = localStorage.getItem(LOCAL_HISTORY_STORAGE_KEY);
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed : [];
  } catch (err) {
    return [];
  }
}

function writeLocalHistoryMirror(items) {
  try {
    localStorage.setItem(LOCAL_HISTORY_STORAGE_KEY, JSON.stringify(items.slice(0, 10)));
  } catch (err) {
    // Ignore storage quota issues
  }
}

function buildRoutePairKey(origin, dest) {
  const oKey =
    origin && origin.originOrDest === "stop" && origin.stopId
      ? `stop:${origin.stopId}`
      : origin && origin.stop_id
      ? `stop:${origin.stop_id}`
      : origin && origin.lat != null && origin.lon != null
      ? `${Number(origin.lat).toFixed(4)},${Number(origin.lon).toFixed(4)}`
      : "";
  const dKey =
    dest && dest.originOrDest === "stop" && dest.stopId
      ? `stop:${dest.stopId}`
      : dest && dest.stop_id
      ? `stop:${dest.stop_id}`
      : dest && dest.lat != null && dest.lon != null
      ? `${Number(dest.lat).toFixed(4)},${Number(dest.lon).toFixed(4)}`
      : "";
  return oKey && dKey ? `${oKey}->${dKey}` : "";
}

function readLocalRoutePayloads() {
  try {
    const raw = localStorage.getItem(LOCAL_ROUTE_PAYLOADS_KEY);
    const parsed = raw ? JSON.parse(raw) : {};
    return parsed && typeof parsed === "object" ? parsed : {};
  } catch (err) {
    return {};
  }
}

function saveLocalRoutePayload(pairKey, payload) {
  if (!pairKey || !payload || !Array.isArray(payload.routes) || !payload.routes.length) return;
  try {
    const store = readLocalRoutePayloads();
    store[pairKey] = { savedAt: Date.now(), data: payload };
    // Cap at 10 most recent saved route payloads to keep localStorage lightweight
    const entries = Object.entries(store).sort((a, b) => (b[1].savedAt || 0) - (a[1].savedAt || 0));
    const trimmed = Object.fromEntries(entries.slice(0, 10));
    localStorage.setItem(LOCAL_ROUTE_PAYLOADS_KEY, JSON.stringify(trimmed));
  } catch (err) {
    // Ignore storage quota issues
  }
}

function getLocalRoutePayload(pairKey) {
  if (!pairKey) return null;
  const store = readLocalRoutePayloads();
  return store[pairKey] && store[pairKey].data ? store[pairKey].data : null;
}

function buildOfflineFallbackPayloadFromHistory(entry) {
  if (!entry || !entry.origin || !entry.destination) return null;
  const oLat = Number(entry.origin.lat);
  const oLon = Number(entry.origin.lon);
  const dLat = Number(entry.destination.lat);
  const dLon = Number(entry.destination.lon);
  const oLabel = localizePlaceName(entry.origin.label, entry.origin.stop_id);
  const dLabel = localizePlaceName(entry.destination.label, entry.destination.stop_id);
  const top = entry.top_summary;
  if (!top) return null;

  const isWalkOnly = Boolean(top.is_walk_only);
  const dur = Number(top.total_duration_min || 0);
  const walkM = Number(top.total_walk_distance_m || 0);
  const freq = Number(top.bottleneck_frequency_min || 0);
  const lines = Array.isArray(top.lines) && top.lines.length ? top.lines : [];
  const lineLabel = lines.join(" / ");

  const legs = isWalkOnly
    ? [
        {
          type: "walk",
          label: "Direct walk",
          line: null,
          from_name: oLabel,
          to_name: dLabel,
          from_stop_id: entry.origin.stop_id || null,
          to_stop_id: entry.destination.stop_id || null,
          duration_min: dur,
          distance_m: walkM,
          frequency_min: 0,
          coords: [
            [oLat, oLon],
            [dLat, dLon],
          ],
        },
      ]
    : [
        {
          type: "bus",
          label: `Ride ${lineLabel}`,
          line: lineLabel || "מסלול שמור",
          from_name: oLabel,
          to_name: dLabel,
          from_stop_id: entry.origin.stop_id || null,
          to_stop_id: entry.destination.stop_id || null,
          stop_count: 1,
          path_ids: [entry.origin.stop_id || "o", entry.destination.stop_id || "d"],
          duration_min: dur,
          distance_m: 0,
          frequency_min: freq,
          is_light_rail: lines.some((ln) => isLightRailLineLabel(ln)),
          coords: [
            [oLat, oLon],
            [dLat, dLon],
          ],
        },
      ];

  return {
    mode: "route_planner",
    sort_by: entry.sort_by || "duration",
    c_function: "bus_quick_sort",
    total_candidates_ranked: 1,
    direct_walk_distance_m: walkM,
    direct_walk_minutes: Math.max(1, Math.round(walkM / 80)),
    data_status: {
      source: "c_cache_historical",
      reason: "offline_history_cache",
      status_label_he: "לא מקוון • מסלול שמור",
    },
    routes: [
      {
        route_id: "hist0",
        is_walk_only: isWalkOnly,
        transfers: Number(top.transfers || 0),
        lines,
        total_duration_min: dur,
        total_walk_distance_m: walkM,
        bottleneck_frequency_min: freq,
        historical_badge_he: "מסלול שמור מהיסטוריה (מצב לא מקוון)",
        legs,
      },
    ],
  };
}

function rankTopHistoryItems(items) {
  if (!Array.isArray(items)) return [];
  return [...items]
    .filter((item) => item && item.pair_key && item.origin && item.destination)
    .sort((a, b) => {
      const ca = Number(a.click_count || 1);
      const cb = Number(b.click_count || 1);
      if (cb !== ca) return cb - ca;
      const ta = String(a.last_clicked || a.timestamp || "");
      const tb = String(b.last_clicked || b.timestamp || "");
      return tb.localeCompare(ta);
    })
    .slice(0, MAX_HISTORY_ITEMS);
}

function mergeHistoryLists(localItems, serverItems) {
  const byKey = new Map();
  const addEntry = (item) => {
    if (!item || !item.pair_key || !item.origin || !item.destination) return;
    const key = String(item.pair_key);
    const existing = byKey.get(key);
    if (!existing) {
      byKey.set(key, {
        ...item,
        click_count: Math.max(1, Number(item.click_count || 1)),
        last_clicked: item.last_clicked || item.timestamp || "",
      });
      return;
    }
    const exTime = String(existing.last_clicked || existing.timestamp || "");
    const inTime = String(item.last_clicked || item.timestamp || "");
    const newer = inTime >= exTime ? item : existing;
    byKey.set(key, {
      ...existing,
      ...newer,
      click_count: Math.max(
        Number(existing.click_count || 1),
        Number(item.click_count || 1)
      ),
      last_clicked: inTime >= exTime ? inTime : exTime,
      origin_value: newer.origin_value || existing.origin_value || null,
      dest_value: newer.dest_value || existing.dest_value || null,
      top_summary: newer.top_summary || existing.top_summary || null,
    });
  };
  (Array.isArray(localItems) ? localItems : []).forEach(addEntry);
  (Array.isArray(serverItems) ? serverItems : []).forEach(addEntry);
  return rankTopHistoryItems(Array.from(byKey.values()));
}

function resolvePointCoordsForHistory(point, fallbackPoint) {
  if (point && point.originOrDest === "stop" && point.stopId) {
    const st = state.stopsById[point.stopId];
    return {
      lat: st ? Number(st.lat) : Number((fallbackPoint && fallbackPoint.lat) || DEFAULT_LOCATION.lat),
      lon: st ? Number(st.lon) : Number((fallbackPoint && fallbackPoint.lon) || DEFAULT_LOCATION.lon),
      label: st ? getStopNameHe(st) : `תחנה ${point.stopId}`,
      stop_id: String(point.stopId),
    };
  }
  return {
    lat: Number((point && point.lat) ?? (fallbackPoint && fallbackPoint.lat) ?? DEFAULT_LOCATION.lat),
    lon: Number((point && point.lon) ?? (fallbackPoint && fallbackPoint.lon) ?? DEFAULT_LOCATION.lon),
    label: String((point && point.label) || (fallbackPoint && fallbackPoint.label) || "נקודה"),
    stop_id: (point && point.stop_id) || null,
  };
}

function recordRouteClick(clickedRoute, originObj, destObj, fullPayload) {
  if (!clickedRoute || !originObj || !destObj) return;
  const payloadOrigin = fullPayload && fullPayload.origin ? fullPayload.origin : null;
  const payloadDest = fullPayload && fullPayload.destination ? fullPayload.destination : null;

  const originMeta = resolvePointCoordsForHistory(originObj, payloadOrigin);
  const destMeta = resolvePointCoordsForHistory(destObj, payloadDest);
  const pairKey = buildRoutePairKey(originMeta, destMeta);
  if (!pairKey) return;

  const nowIso = new Date().toISOString();
  const topSummary = {
    is_walk_only: Boolean(clickedRoute.is_walk_only),
    lines: Array.isArray(clickedRoute.lines) ? [...clickedRoute.lines] : [],
    transfers: Number(clickedRoute.transfers || 0),
    total_duration_min: Number(clickedRoute.total_duration_min || 0),
    total_walk_distance_m: Number(clickedRoute.total_walk_distance_m || 0),
    bottleneck_frequency_min: Number(clickedRoute.bottleneck_frequency_min || 0),
  };

  const currentLocal = readLocalHistoryMirror();
  const currentList = state.routeHistory.length ? mergeHistoryLists(currentLocal, state.routeHistory) : currentLocal;
  const existing = currentList.find((item) => item.pair_key === pairKey);
  const nextClicks = (existing ? Number(existing.click_count || 1) : 0) + 1;

  const updatedEntry = {
    pair_key: pairKey,
    timestamp: nowIso,
    last_clicked: nowIso,
    click_count: nextClicks,
    sort_by: state.routeSort,
    source: getApiModeParam(),
    origin_value: els.originSelect.value || (existing && existing.origin_value) || null,
    dest_value: els.destSelect.value || (existing && existing.dest_value) || null,
    origin: originMeta,
    destination: destMeta,
    top_summary: topSummary,
  };

  const others = currentList.filter((item) => item.pair_key !== pairKey);
  state.routeHistory = rankTopHistoryItems([updatedEntry, ...others]);
  writeLocalHistoryMirror(state.routeHistory);

  if (fullPayload && Array.isArray(fullPayload.routes) && fullPayload.routes.length) {
    saveLocalRoutePayload(pairKey, fullPayload);
  }
  renderRouteHistory();

  // Non-blocking sync to backend when online (never breaks offline clicks or wipes localStorage)
  if (navigator.onLine) {
    fetch("/api/history/click", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        origin: originMeta,
        destination: destMeta,
        sort_by: state.routeSort,
        source: getApiModeParam(),
        origin_value: updatedEntry.origin_value,
        dest_value: updatedEntry.dest_value,
        top_summary: topSummary,
      }),
    }).catch(() => {});
  }
}

async function refreshRouteHistory() {
  // Always load localStorage first so history NEVER resets to 0 on offline/server restart
  const localItems = rankTopHistoryItems(readLocalHistoryMirror());
  if (localItems.length || !state.routeHistory.length) {
    state.routeHistory = mergeHistoryLists(localItems, state.routeHistory);
    renderRouteHistory();
  }

  if (!navigator.onLine) {
    return;
  }

  try {
    const resp = await fetch("/api/history");
    if (resp.ok) {
      const data = await resp.json();
      const serverItems = Array.isArray(data.history) ? data.history : [];
      // Merge server items with local items; NEVER wipe localStorage if server is empty
      if (serverItems.length > 0) {
        state.routeHistory = mergeHistoryLists(state.routeHistory, serverItems);
        writeLocalHistoryMirror(state.routeHistory);
        renderRouteHistory();
      }
    }
  } catch (err) {
    // Keep existing localStorage history intact on network failure
  }
}

function renderRouteHistory() {
  els.historyCount.textContent = String(state.routeHistory.length);
  if (!state.routeHistory.length) {
    els.historyList.innerHTML = `<div style="font-size:0.72rem;color:#64748b;padding:4px;">לחץ על כרטיס מסלול כדי לשמור אותו בהיסטוריית המסלולים הנפוצים.</div>`;
    return;
  }

  els.historyList.innerHTML = state.routeHistory
    .map((entry, idx) => {
      const oLabel = localizePlaceName(entry.origin.label, entry.origin.stop_id);
      const dLabel = localizePlaceName(entry.destination.label, entry.destination.stop_id);
      const top = entry.top_summary;
      const clicks = Math.max(1, Number(entry.click_count || 1));
      const clickBadge = clicks > 1 ? `<span class="nowrap" style="font-size:0.68rem;color:#64748b;margin-right:4px;" title="מספר לחיצות">(${clicks}×)</span>` : "";
      const summary = top
        ? top.is_walk_only
          ? `הליכה (${top.total_duration_min}\u00A0דק')`
          : `קו ${top.lines.map((ln) => formatLineLtrSpan(ln)).join(" ← ")} (${top.total_duration_min}\u00A0דק')`
        : "";
      return `
        <button type="button" class="history-item-btn" data-hist-idx="${idx}">
          <span>${escapeHtml(oLabel)} &larr; ${escapeHtml(dLabel)}${clickBadge}</span>
          <span class="nowrap" style="font-weight:700;color:#0f766e;">${summary}</span>
        </button>
      `;
    })
    .join("");

  els.historyList.querySelectorAll(".history-item-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const idx = Number(btn.getAttribute("data-hist-idx"));
      const entry = state.routeHistory[idx];
      if (!entry) return;

      const oLabelHe = localizePlaceName(entry.origin.label, entry.origin.stop_id);
      const dLabelHe = localizePlaceName(entry.destination.label, entry.destination.stop_id);

      if (entry.origin.stop_id && state.stopsById[entry.origin.stop_id]) {
        state.customOrigin = null;
        populateRouteSelects();
        const oVal = `stop:${entry.origin.stop_id}`;
        if (!Array.from(els.originSelect.options).some((o) => o.value === oVal)) {
          const opt = document.createElement("option");
          opt.value = oVal;
          opt.textContent = `תחנה ${entry.origin.stop_id} — ${oLabelHe}`;
          els.originSelect.appendChild(opt);
        }
        els.originSelect.value = oVal;
      } else {
        state.customOrigin = {
          lat: entry.origin.lat,
          lon: entry.origin.lon,
          label: oLabelHe,
        };
        populateRouteSelects();
        els.originSelect.value = "custom";
      }

      if (entry.destination.stop_id && state.stopsById[entry.destination.stop_id]) {
        state.customDest = null;
        populateRouteSelects();
        const dVal = `stop:${entry.destination.stop_id}`;
        if (!Array.from(els.destSelect.options).some((o) => o.value === dVal)) {
          const opt = document.createElement("option");
          opt.value = dVal;
          opt.textContent = `תחנה ${entry.destination.stop_id} — ${dLabelHe}`;
          els.destSelect.appendChild(opt);
        }
        els.destSelect.value = dVal;
      } else {
        state.customDest = {
          lat: entry.destination.lat,
          lon: entry.destination.lon,
          label: dLabelHe,
        };
        populateRouteSelects();
        els.destSelect.value = "custom";
      }

      if (entry.sort_by && ["duration", "distance", "frequency"].includes(entry.sort_by)) {
        state.routeSort = entry.sort_by;
        els.routeSortBar.querySelectorAll(".sort-btn").forEach((b) => {
          b.classList.toggle("active", b.getAttribute("data-sort") === state.routeSort);
        });
      }

      // Increment click_count when re-opening a saved history route
      const savedPayload = getLocalRoutePayload(entry.pair_key);
      recordRouteClick(
        entry.top_summary || { lines: [], transfers: 0, total_duration_min: 0, total_walk_distance_m: 0, bottleneck_frequency_min: 0 },
        entry.origin,
        entry.destination,
        savedPayload
      );

      renderUserMarker();
      loadRoutes(false, entry);
    });
  });
}

function getStopNameHe(stop) {
  if (!stop) return "";
  return stop.name_he || stop.name_en || "";
}

function getShortStopNameHe(stop) {
  const full = getStopNameHe(stop);
  const parts = full.split("/");
  if (parts.length >= 2) {
    const first = parts[0].trim();
    const second = parts[1].trim();
    if (first.includes("קמפוס ספרא")) {
      return second;
    }
    return first;
  }
  return full;
}

function localizePlaceName(rawName, stopId) {
  if (stopId && state.stopsById[stopId]) {
    return getStopNameHe(state.stopsById[stopId]);
  }
  if (!rawName) return "";
  if (state.stopsByNameEn[rawName]) {
    return state.stopsByNameEn[rawName];
  }
  const stopMatch = /^Stop\s+(\d+)\s+\((.+)\)$/.exec(rawName);
  if (stopMatch) {
    const matchedStop = state.stopsById[stopMatch[1]];
    if (matchedStop) {
      return `תחנה ${matchedStop.stop_id} (${getStopNameHe(matchedStop)})`;
    }
  }
  const knownLabels = {
    Origin: "מוצא",
    Destination: "יעד",
    "Selected Origin": "מוצא שנבחר",
    "Selected Destination": "יעד שנבחר",
    "My GPS Location": "המיקום שלי (GPS)",
    "Safra Campus Center": CAMPUS_CENTER.label,
  };
  return knownLabels[rawName] || rawName;
}

function localizeOperator(operator) {
  return OPERATOR_HE[operator] || operator || "תחבורה ציבורית";
}

function setMapPickMode(pickMode) {
  state.mapPickMode = state.mapPickMode === pickMode ? null : pickMode;
  els.btnManualLoc.classList.toggle("active-pick", state.mapPickMode === "user_location");
  els.btnPickOrigin.classList.toggle("active-pick", state.mapPickMode === "origin");
  els.btnPickDest.classList.toggle("active-pick", state.mapPickMode === "dest");

  if (state.mapPickMode === "user_location") {
    els.mapHint.textContent = "לחץ על נקודה במפה כדי להגדיר את המיקום הנוכחי שלך";
    els.mapHint.classList.remove("hidden");
  } else if (state.mapPickMode === "origin") {
    els.mapHint.textContent = "לחץ על נקודה במפה כדי לבחור מוצא";
    els.mapHint.classList.remove("hidden");
  } else if (state.mapPickMode === "dest") {
    els.mapHint.textContent = "לחץ על נקודה במפה כדי לבחור יעד";
    els.mapHint.classList.remove("hidden");
  } else {
    els.mapHint.classList.add("hidden");
  }
}

function updateNearbyViewButtons() {
  const isGrouped = state.nearbyView === "grouped";
  els.btnNearbyViewGrouped.classList.toggle("active-view", isGrouped);
  els.btnNearbyViewFlat.classList.toggle("active-view", !isGrouped);
  els.btnNearbyViewGrouped.setAttribute("aria-pressed", String(isGrouped));
  els.btnNearbyViewFlat.setAttribute("aria-pressed", String(!isGrouped));
}

function switchMode(mode) {
  state.mode = mode;
  const isRoute = mode === "route";
  const isNearby = mode === "nearby";
  const isStop = mode === "stop";

  els.tabRoute.classList.toggle("active", isRoute);
  els.tabNearbyWrap.classList.toggle("active", isNearby);
  els.tabNearby.classList.toggle("active", isNearby);
  els.tabStop.classList.toggle("active", isStop);

  els.tabRoute.setAttribute("aria-selected", String(isRoute));
  els.tabNearby.setAttribute("aria-selected", String(isNearby));
  els.tabStop.setAttribute("aria-selected", String(isStop));

  els.panelRoute.classList.toggle("hidden", !isRoute);
  els.panelNearby.classList.toggle("hidden", !isNearby);
  els.panelStop.classList.toggle("hidden", !isStop);

  updateNearbyViewButtons();

  if (isRoute) {
    renderStopMarkers();
    loadRoutes();
  } else if (isNearby) {
    routeLayer.clearLayers();
    renderStopMarkers();
    loadNearbyGroupedLines();
  } else {
    routeLayer.clearLayers();
    updateViewportStopDropdown();
    renderStopMarkers();
    loadStopLines();
  }
}

async function applyUserLocation(lat, lon, label) {
  state.userLocation = { lat, lon, label };
  state.customOrigin = null;
  await fetchStops();
  renderUserMarker();

  // Auto-sync Origin in Route Planner to user's updated location
  els.originSelect.value = "gps";

  if (state.nearestStopId) {
    state.selectedStopId = state.nearestStopId;
  }

  if (state.mode === "route") {
    loadRoutes();
  } else if (state.mode === "nearby") {
    loadNearbyGroupedLines();
  } else {
    updateViewportStopDropdown();
    renderStopMarkers();
    loadStopLines();
  }
}

async function fetchStops(options = {}) {
  const params = new URLSearchParams();
  if (state.userLocation) {
    params.set("lat", state.userLocation.lat);
    params.set("lon", state.userLocation.lon);
  }
  const queryText = options.query !== undefined ? options.query : state.stopSearchQuery.trim();
  if (queryText) {
    params.set("q", queryText);
    params.set("limit", "60");
  } else if (options.useViewport !== false) {
    const b = map.getBounds();
    params.set("min_lat", b.getSouth().toFixed(5));
    params.set("max_lat", b.getNorth().toFixed(5));
    params.set("min_lon", b.getWest().toFixed(5));
    params.set("max_lon", b.getEast().toFixed(5));
    params.set("limit", "200");
  } else {
    params.set("limit", "200");
  }

  let data;
  try {
    const resp = await fetch(`/api/stops?${params}`);
    if (!resp.ok) {
      return;
    }
    data = await resp.json();
  } catch (err) {
    // Preserve already-loaded stops when offline without crashing
    return;
  }

  state.stops = data.stops || [];
  state.stops.forEach((s) => {
    state.stopsById[s.stop_id] = s;
    if (s.name_en) {
      state.stopsByNameEn[s.name_en] = getStopNameHe(s);
    }
  });
  if (!queryText && data.nearest_stop_id) {
    state.nearestStopId = data.nearest_stop_id;
  }

  populateRouteSelects();
  updateViewportStopDropdown();
  renderStopMarkers();
}

function populateRouteSelects() {
  const prevOrigin = els.originSelect.value || "gps";
  const prevDest = els.destSelect.value || "campus";

  function fillPointSelect(selectEl, customPoint, defaultVal) {
    selectEl.innerHTML = "";
    if (state.userLocation) {
      const gpsOpt = document.createElement("option");
      gpsOpt.value = "gps";
      gpsOpt.textContent = `${state.userLocation.label} (${state.userLocation.lat.toFixed(4)}, ${state.userLocation.lon.toFixed(4)})`;
      selectEl.appendChild(gpsOpt);
    }
    if (customPoint) {
      const customOpt = document.createElement("option");
      customOpt.value = "custom";
      customOpt.textContent = `${customPoint.label} (${customPoint.lat.toFixed(4)}, ${customPoint.lon.toFixed(4)})`;
      selectEl.appendChild(customOpt);
    }
    PRESET_LANDMARKS.forEach((lm) => {
      const lmOpt = document.createElement("option");
      lmOpt.value = lm.key;
      lmOpt.textContent = lm.label;
      selectEl.appendChild(lmOpt);
    });

    state.stops.slice(0, 60).forEach((stop) => {
      const opt = document.createElement("option");
      opt.value = `stop:${stop.stop_id}`;
      const lrPrefix = stop.is_light_rail ? "רכבת קלה • " : "";
      opt.textContent = `${lrPrefix}תחנה ${stop.stop_id} — ${getStopNameHe(stop)}`;
      selectEl.appendChild(opt);
    });

    if (
      defaultVal &&
      defaultVal.startsWith("stop:") &&
      !Array.from(selectEl.options).some((o) => o.value === defaultVal)
    ) {
      const savedStop = state.stopsById[defaultVal.slice(5)];
      if (savedStop) {
        const opt = document.createElement("option");
        opt.value = defaultVal;
        const lrPrefix = savedStop.is_light_rail ? "רכבת קלה • " : "";
        opt.textContent = `${lrPrefix}תחנה ${savedStop.stop_id} — ${getStopNameHe(savedStop)}`;
        selectEl.appendChild(opt);
      }
    }

    const hasVal = Array.from(selectEl.options).some((o) => o.value === defaultVal);
    if (hasVal) {
      selectEl.value = defaultVal;
    }
  }

  fillPointSelect(els.originSelect, state.customOrigin, prevOrigin);
  fillPointSelect(els.destSelect, state.customDest, prevDest);
}

/* Tab 3: Viewport-Aware + Search-Filtered Stop Dropdown */
function updateViewportStopDropdown() {
  const query = state.stopSearchQuery.trim().toLowerCase();
  const bounds = map.getBounds();

  // `state.stops` is already proximity-ordered by C (`bus_quick_sort` on DISTANCE).
  let candidateStops;
  let noteText = "";

  if (query) {
    candidateStops = state.stops.filter((stop) => {
      const haystack = `${stop.stop_id} ${stop.name_he || ""} ${stop.name_en || ""}`.toLowerCase();
      return haystack.includes(query);
    });
    if (!candidateStops.length) {
      noteText = `לא נמצאו תחנות התואמות לחיפוש "${state.stopSearchQuery.trim()}" — מציג את כל התחנות`;
      candidateStops = state.stops;
    }
  } else {
    const inViewport = state.stops.filter((stop) => bounds.contains([stop.lat, stop.lon]));
    if (inViewport.length > 0) {
      candidateStops = inViewport;
    } else {
      noteText = "אין תחנות באזור הנראה במפה — מציג את כל התחנות";
      candidateStops = state.stops;
    }
  }

  // Keep currently selected stop visible in dropdown so selection doesn't jump unexpectedly
  const selectedExists = candidateStops.some((s) => s.stop_id === state.selectedStopId);
  const displayStops =
    !selectedExists && !query && state.stopsById[state.selectedStopId]
      ? [state.stopsById[state.selectedStopId], ...candidateStops]
      : candidateStops;

  if (noteText) {
    els.stopViewportNote.textContent = noteText;
    els.stopViewportNote.classList.remove("hidden");
  } else {
    els.stopViewportNote.classList.add("hidden");
  }

  els.stopSelect.innerHTML = "";
  displayStops.forEach((stop) => {
    const opt = document.createElement("option");
    opt.value = stop.stop_id;
    const suffix = state.nearestStopId === stop.stop_id ? " [הכי קרובה]" : "";
    opt.textContent = `${stop.stop_id} — ${getStopNameHe(stop)} (${stop.user_walk_distance_m} מ')${suffix}`;
    els.stopSelect.appendChild(opt);
  });

  if (displayStops.some((s) => s.stop_id === state.selectedStopId)) {
    els.stopSelect.value = state.selectedStopId;
  } else if (displayStops.length > 0) {
    state.selectedStopId = displayStops[0].stop_id;
    els.stopSelect.value = state.selectedStopId;
  }
}

function renderStopMarkers() {
  stopLayer.clearLayers();
  // Declutter map in Route Planner mode: hide all general transit stop markers
  // so only the selected route polyline, its own stops, and origin/dest markers show.
  if (state.mode === "route") {
    return;
  }
  const isNearbyMode = state.mode === "nearby";

  state.stops.forEach((stop) => {
    const isSelected = stop.stop_id === state.selectedStopId;
    const isNearest = stop.stop_id === state.nearestStopId;
    const nearbyColor = state.nearbyColorByStopId[stop.stop_id];
    const isNearbyStop = Boolean(nearbyColor);
    const isNearbyEnabled = state.nearbyEnabledStops[stop.stop_id] !== false;

    let marker;

    if (isNearbyMode && isNearbyStop) {
      const size = isNearbyEnabled ? 22 : 14;
      const pinIcon = L.divIcon({
        className: "nearby-pin-wrapper",
        html: `<div class="nearby-map-pin ${isNearbyEnabled ? "" : "pin-dimmed"}" style="background:${escapeHtml(nearbyColor)};"></div>`,
        iconSize: [size, size],
        iconAnchor: [size / 2, size / 2],
      });
      marker = L.marker([stop.lat, stop.lon], {
        icon: pinIcon,
        zIndexOffset: isNearbyEnabled ? 500 : 100,
      }).addTo(stopLayer);
    } else if (stop.is_light_rail) {
      const lrSize = isSelected && state.mode === "stop" ? 20 : 16;
      const lrIcon = L.divIcon({
        className: "lr-pin-wrapper",
        html: `<div class="lr-map-pin ${isSelected && state.mode === "stop" ? "lr-selected" : ""}"></div>`,
        iconSize: [lrSize, lrSize],
        iconAnchor: [lrSize / 2, lrSize / 2],
      });
      marker = L.marker([stop.lat, stop.lon], {
        icon: lrIcon,
        zIndexOffset: 300,
      }).addTo(stopLayer);
    } else {
      let radius = 6.5;
      let fillColor = "#0f766e";
      let fillOpacity = 0.88;
      let weight = 1.8;

      if (isNearbyMode) {
        fillColor = "#94a3b8";
        radius = 4.5;
        fillOpacity = 0.4;
        weight = 1;
      } else if (state.mode === "stop") {
        radius = isSelected ? 10 : 6.5;
        fillColor = isSelected ? "#ea580c" : isNearest ? "#1D4ED8" : "#0f766e";
      } else {
        radius = isNearest ? 8 : 6;
        fillColor = isNearest ? "#1D4ED8" : "#0f766e";
      }

      marker = L.circleMarker([stop.lat, stop.lon], {
        radius,
        fillColor,
        color: "#ffffff",
        weight,
        opacity: 1,
        fillOpacity,
      }).addTo(stopLayer);
    }

    const lrBadgeTxt = stop.is_light_rail ? "רכבת קלה • " : "";
    const tooltipLinesHtml = (stop.lines || [])
      .slice(0, 12)
      .map((ln) => `<bdi dir="ltr" class="line-token">${escapeHtml(ln)}</bdi>`)
      .join(", ");
    marker.bindTooltip(
      `<strong>${lrBadgeTxt}תחנה ${escapeHtml(stop.stop_id)}</strong><br>${escapeHtml(getStopNameHe(stop))}<br>קווים: <span dir="ltr">${tooltipLinesHtml}</span>`,
      { direction: "top" }
    );

    marker.on("click", async () => {
      if (state.mapPickMode === "user_location") {
        setMapPickMode(null);
        await applyUserLocation(stop.lat, stop.lon, "מיקום ידני במפה");
        showToast(`מיקום ידני הוגדר ליד תחנה ${stop.stop_id} והמוצא עודכן.`);
        return;
      }
      if (state.mapPickMode === "origin") {
        state.customOrigin = null;
        const val = `stop:${stop.stop_id}`;
        if (!Array.from(els.originSelect.options).some((o) => o.value === val)) {
          const opt = document.createElement("option");
          opt.value = val;
          const lrPrefix = stop.is_light_rail ? "רכבת קלה • " : "";
          opt.textContent = `${lrPrefix}תחנה ${stop.stop_id} — ${getStopNameHe(stop)}`;
          els.originSelect.appendChild(opt);
        }
        els.originSelect.value = val;
        setMapPickMode(null);
        switchMode("route");
        return;
      }
      if (state.mapPickMode === "dest") {
        state.customDest = null;
        const val = `stop:${stop.stop_id}`;
        if (!Array.from(els.destSelect.options).some((o) => o.value === val)) {
          const opt = document.createElement("option");
          opt.value = val;
          const lrPrefix = stop.is_light_rail ? "רכבת קלה • " : "";
          opt.textContent = `${lrPrefix}תחנה ${stop.stop_id} — ${getStopNameHe(stop)}`;
          els.destSelect.appendChild(opt);
        }
        els.destSelect.value = val;
        setMapPickMode(null);
        switchMode("route");
        return;
      }
      // Standard stop click: select stop and inspect in Tab 3 (תחנה)
      state.selectedStopId = stop.stop_id;
      if (state.mode !== "stop") {
        switchMode("stop");
      } else {
        updateViewportStopDropdown();
        renderStopMarkers();
        loadStopLines();
      }
    });

    stopMarkers[stop.stop_id] = marker;
  });
}

function renderUserMarker() {
  markerLayer.clearLayers();
  if (state.userLocation) {
    L.circleMarker([state.userLocation.lat, state.userLocation.lon], {
      radius: 8,
      fillColor: "#2563eb",
      color: "#ffffff",
      weight: 3,
      fillOpacity: 1,
    })
      .bindTooltip(escapeHtml(state.userLocation.label), { direction: "top" })
      .addTo(markerLayer);
  }
  if (state.customOrigin) {
    L.circleMarker([state.customOrigin.lat, state.customOrigin.lon], {
      radius: 8,
      fillColor: "#16a34a",
      color: "#ffffff",
      weight: 2,
      fillOpacity: 1,
    })
      .bindTooltip("מוצא שנבחר במפה", { direction: "top" })
      .addTo(markerLayer);
  }
  if (state.customDest) {
    L.circleMarker([state.customDest.lat, state.customDest.lon], {
      radius: 8,
      fillColor: "#dc2626",
      color: "#ffffff",
      weight: 2,
      fillOpacity: 1,
    })
      .bindTooltip("יעד שנבחר במפה", { direction: "top" })
      .addTo(markerLayer);
  }
}

/* ============================================================================
 * Tab 2: קווים (5 Nearby Color-Coded Stops + Grouped Collapsible Cards)
 * ============================================================================ */

function formatMetersHe(meters) {
  return `<span class="nowrap">${escapeHtml(meters)}\u00A0מ'</span>`;
}

async function loadNearbyGroupedLines(useActiveChipFilter = false) {
  const t0 = performance.now();
  const params = new URLSearchParams({
    sort: state.nearbySort,
    view: state.nearbyView,
    radius: String(NEARBY_LINES_RADIUS_M),
    count: String(MAX_NEARBY_RADIUS_STOPS),
  });
  appendStage2QueryParams(params);
  if (state.userLocation) {
    params.set("lat", state.userLocation.lat);
    params.set("lon", state.userLocation.lon);
  }
  if (useActiveChipFilter && state.nearbyGroups.length > 0) {
    const activeIds = state.nearbyGroups
      .map((g) => g.stop.stop_id)
      .filter((sid) => state.nearbyEnabledStops[sid] !== false);
    params.set("stop_ids", activeIds.join(","));
  }

  let resp;
  let data;
  try {
    resp = await fetch(`/api/nearby/lines?${params}`);
    data = await resp.json();
  } catch (err) {
    els.nearbyResults.innerHTML = `<div class="empty-state">אין חיבור לאינטרנט ואין מטמון שמור עבור תחנות אלו.</div>`;
    return;
  }

  if (!resp.ok) {
    els.nearbyResults.innerHTML = `<div class="empty-state">שגיאה: ${escapeHtml(data.error || "טעינה נכשלה")}</div>`;
    return;
  }

  state.nearbyGroups = data.groups || [];
  state.nearbyFlatLines = data.flat_lines || [];
  state.nearbyColorByStopId = {};
  const nextEnabled = {};

  state.nearbyGroups.forEach((group, idx) => {
    const sid = group.stop.stop_id;
    state.nearbyColorByStopId[sid] = group.color;
    // Preserve previous toggle state if the stop was already present; default ON
    nextEnabled[sid] =
      Object.prototype.hasOwnProperty.call(state.nearbyEnabledStops, sid)
        ? state.nearbyEnabledStops[sid]
        : true;
    // Keep top 3 nearest stops expanded by default and collapse further ones for scannability
    if (!Object.prototype.hasOwnProperty.call(state.nearbyCollapsedStops, sid)) {
      state.nearbyCollapsedStops[sid] = idx >= 3;
    }
  });
  state.nearbyEnabledStops = nextEnabled;

  // If any stops were previously toggled OFF on initial load without stop_ids, re-sync flat deduplication
  const allEnabled = state.nearbyGroups.every(
    (g) => state.nearbyEnabledStops[g.stop.stop_id] !== false
  );
  if (!useActiveChipFilter && !allEnabled) {
    await loadNearbyGroupedLines(true);
    return;
  }

  const elapsedMs = Number((performance.now() - t0).toFixed(1));
  console.info("[C Engine | Nearby 500m Stops]", {
    c_function: data.c_function,
    view: state.nearbyView,
    sort_by: data.sort_by,
    radius_m: data.radius_m || NEARBY_LINES_RADIUS_M,
    stops_count: data.stops_count,
    flat_lines_count: state.nearbyFlatLines.length,
    walk_reference: data.walk_reference,
    elapsed_ms: elapsedMs,
  });
  updateCEnginePill(
    data.c_function,
    `${data.stops_count} תחנות ברדיוס ${data.radius_m || NEARBY_LINES_RADIUS_M} מ' (${state.nearbyView === "flat" ? "רשימה מאוחדת" : "קיבוץ לפי תחנה"}) לפי ${data.sort_by}`
  );
  updateSourceStatusPill(data.data_status);

  if (els.nearbyRadiusMeta) {
    els.nearbyRadiusMeta.textContent = `נמצאו ${data.stops_count} תחנות ברדיוס ${data.radius_m || NEARBY_LINES_RADIUS_M} מ' מהמיקום הנבחר`;
    els.nearbyRadiusMeta.classList.remove("hidden");
  }

  renderNearbyChips();
  renderNearbyContent();
  renderStopMarkers();
}

function renderNearbyContent() {
  if (state.nearbyView === "flat") {
    renderNearbyFlatList();
  } else {
    renderNearbyGroups();
  }
}

function isLightRailLineLabel(label) {
  const txt = String(label || "").replace(/[\u2066\u2069]/g, "").trim();
  if (!txt) return false;
  if (txt.includes('רק"ל')) return true;
  const parts = txt.split("/").map((p) => p.trim().split(" ")[0]);
  return parts.length > 0 && parts.every((p) => /^L\d/i.test(p));
}

function isolateBidiPlainText(label) {
  const clean = String(label || "").replace(/[\u2066\u2069]/g, "").trim();
  if (!clean) return "";
  const overflowMatch = clean.match(/^(.*?)\s+(\+\d+)$/);
  const mainPart = overflowMatch ? overflowMatch[1] : clean;
  const overflowPart = overflowMatch ? overflowMatch[2] : "";
  const tokens = mainPart
    .split(/\s*\/\s*/)
    .map((t) => t.trim())
    .filter(Boolean)
    .map((t) => (/[\u0590-\u05ff]/.test(t) ? `\u2066${t}\u2069` : t));
  const joined = tokens.join(" / ");
  return overflowPart ? `${joined} \u2066${overflowPart}\u2069` : joined;
}

function formatIsolatedLineTokensHtml(label) {
  const clean = String(label || "").replace(/[\u2066\u2069]/g, "").trim();
  if (!clean) return "";
  const overflowMatch = clean.match(/^(.*?)\s+(\+\d+)$/);
  const mainPart = overflowMatch ? overflowMatch[1] : clean;
  const overflowPart = overflowMatch ? overflowMatch[2] : "";
  const tokens = mainPart
    .split(/\s*\/\s*/)
    .map((t) => t.trim())
    .filter(Boolean);
  const tokensHtml = tokens
    .map((t) => `<bdi dir="ltr" class="line-token">${escapeHtml(t)}</bdi>`)
    .join(" / ");
  if (overflowPart) {
    return `${tokensHtml} <bdi dir="ltr" class="line-token">${escapeHtml(overflowPart)}</bdi>`;
  }
  return tokensHtml;
}

function formatLineLtrSpan(label) {
  return `<span dir="ltr" class="ltr-inline">${formatIsolatedLineTokensHtml(label)}</span>`;
}

function formatLiveOrFrequencyBadge(item) {
  if (!item) return "";
  if (item.is_live && item.live_countdown_he) {
    const freqTooltip = `תדירות: כל ${item.frequency} דק'`;
    return `<span class="live-eta-badge has-tooltip" title="${escapeHtml(freqTooltip)}" data-tooltip="${escapeHtml(freqTooltip)}" tabindex="0"><span class="live-dot"></span>${escapeHtml(item.live_countdown_he)}</span>`;
  }
  return `<span class="metric-chip freq-chip">כל ${item.frequency}\u00A0דק'</span>`;
}

function formatDurationBadge(durationMin) {
  const tip = "זמן לתחנה סופית";
  return `<span class="metric-chip duration-chip has-tooltip" title="${tip}" data-tooltip="${tip}" tabindex="0"><svg class="target-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" aria-hidden="true"><circle cx="12" cy="12" r="9"></circle><circle cx="12" cy="12" r="5"></circle><circle cx="12" cy="12" r="1.5" fill="currentColor"></circle></svg><span>${durationMin}\u00A0דק'</span></span>`;
}

function formatLineSummaryHtml(item) {
  const op = localizeOperator(item.operator);
  const summary =
    (item.route_summary_he && String(item.route_summary_he).trim()) ||
    (item.origin && item.destination ? `${item.origin} ← ${item.destination}` : op);
  const fullRoute = (item.full_route_he && String(item.full_route_he).trim()) || summary;
  const tooltip = fullRoute && op ? `${fullRoute} • מפעיל: ${op}` : fullRoute || op;
  return `<span class="compact-line-summary" title="${escapeHtml(tooltip)}">${escapeHtml(summary)}</span>`;
}

function renderNearbyFlatList() {
  const visibleLines = state.nearbyFlatLines;

  if (!visibleLines.length) {
    els.nearbyResults.innerHTML = `<div class="empty-state">כל התחנות מוסתרות בסינון. לחץ על אחת מתגיות התחנות למעלה כדי להציג קווים.</div>`;
    return;
  }

  els.nearbyResults.innerHTML = visibleLines
    .map(
      (item) => `
      <div class="flat-line-card" style="--stop-color: ${escapeHtml(item.stop_color)};">
        <div class="flat-line-top">
          <div class="compact-line-left">
            <span class="color-dot" style="background: ${escapeHtml(item.stop_color)};"></span>
            <span class="line-badge ${item.is_light_rail || isLightRailLineLabel(item.display_name) ? "line-badge-lr" : ""}" dir="ltr" style="${item.is_light_rail || isLightRailLineLabel(item.display_name) ? "" : `background: ${escapeHtml(item.stop_color)};`}">${formatIsolatedLineTokensHtml(item.display_name || item.name)}</span>
            ${formatLineSummaryHtml(item)}
          </div>
          <div class="compact-line-metrics">
            ${formatLiveOrFrequencyBadge(item)}
            ${formatDurationBadge(item.duration)}
          </div>
        </div>
        <div class="flat-stop-meta">
          <span class="color-dot" style="background: ${escapeHtml(item.stop_color)}; width:7px; height:7px;"></span>
          <span>${escapeHtml(item.stop_name_he || item.stop_name_en)} • תחנה ${escapeHtml(item.stop_id)} • ${formatMetersHe(item.stop_walk_distance_m)}</span>
        </div>
        ${item.historical_badge_he && !item.is_live ? `<div class="hist-micro-badge">${escapeHtml(item.historical_badge_he)}</div>` : ""}
      </div>
    `
    )
    .join("");
}

function renderNearbyChips() {
  els.nearbyStopChips.innerHTML = state.nearbyGroups
    .map((group) => {
      const stop = group.stop;
      const sid = stop.stop_id;
      const isEnabled = state.nearbyEnabledStops[sid] !== false;
      const shortName = getShortStopNameHe(stop);
      return `
        <button
          type="button"
          class="stop-chip ${isEnabled ? "chip-active" : "chip-dimmed"}"
          data-stop-id="${escapeHtml(sid)}"
          style="--chip-color: ${escapeHtml(group.color)};"
          title="תחנה ${escapeHtml(sid)} — ${escapeHtml(getStopNameHe(stop))} (${stop.user_walk_distance_m}\u00A0מ')"
          aria-pressed="${String(isEnabled)}"
        >
          <span class="color-dot" style="background: ${escapeHtml(group.color)};"></span>
          <span>${escapeHtml(shortName)}</span>
          <span class="chip-dist nowrap">${stop.user_walk_distance_m}\u00A0מ'</span>
        </button>
      `;
    })
    .join("");

  els.nearbyStopChips.querySelectorAll(".stop-chip").forEach((chip) => {
    chip.addEventListener("click", async () => {
      const sid = chip.getAttribute("data-stop-id");
      state.nearbyEnabledStops[sid] = !(state.nearbyEnabledStops[sid] !== false);
      renderNearbyChips();
      renderStopMarkers();
      // Re-fetch with active stop_ids so smart deduplication + C sort update dynamically
      await loadNearbyGroupedLines(true);
    });
  });
}

function renderNearbyGroups() {
  const activeGroups = state.nearbyGroups.filter(
    (group) => state.nearbyEnabledStops[group.stop.stop_id] !== false
  );

  if (!activeGroups.length) {
    els.nearbyResults.innerHTML = `<div class="empty-state">כל התחנות מוסתרות בסינון. לחץ על אחת מתגיות התחנות למעלה כדי להציג קווים.</div>`;
    return;
  }

  els.nearbyResults.innerHTML = activeGroups
    .map((group) => {
      const stop = group.stop;
      const sid = stop.stop_id;
      const isCollapsed = Boolean(state.nearbyCollapsedStops[sid]);

      const linesHtml = group.lines
        .map(
          (line) => `
          <div class="compact-line-row">
            <div class="compact-line-left">
              <span class="line-badge ${line.is_light_rail || isLightRailLineLabel(line.display_name) ? "line-badge-lr" : ""}" dir="ltr" style="${line.is_light_rail || isLightRailLineLabel(line.display_name) ? "" : `background: ${escapeHtml(group.color)};`}">${formatIsolatedLineTokensHtml(line.display_name || line.name)}</span>
              ${formatLineSummaryHtml(line)}
            </div>
            <div class="compact-line-metrics">
              ${formatLiveOrFrequencyBadge(line)}
              ${formatDurationBadge(line.duration)}
            </div>
          </div>
          ${line.historical_badge_he && !line.is_live ? `<div class="hist-micro-badge">${escapeHtml(line.historical_badge_he)}</div>` : ""}
        `
        )
        .join("");

      return `
        <div class="stop-group ${isCollapsed ? "collapsed" : ""}" data-group-stop-id="${escapeHtml(sid)}">
          <button
            type="button"
            class="stop-group-header"
            style="--group-color: ${escapeHtml(group.color)};"
            aria-expanded="${String(!isCollapsed)}"
          >
            <div class="stop-group-title-wrap">
              <span class="stop-group-name">
                <span class="color-dot" style="background: ${escapeHtml(group.color)};"></span>
                <span>${escapeHtml(getStopNameHe(stop))}</span>
              </span>
              <span class="stop-group-sub">תחנה ${escapeHtml(sid)} • ${formatMetersHe(stop.user_walk_distance_m)} (כ-${stop.user_walk_minutes}\u00A0דק' הליכה)</span>
            </div>
            <div class="stop-group-right">
              <span class="pill pill-count">${group.lines.length} קווים</span>
              <svg class="chevron-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" aria-hidden="true">
                <path d="M6 9l6 6 6-6"></path>
              </svg>
            </div>
          </button>
          <div class="stop-group-body">${linesHtml}</div>
        </div>
      `;
    })
    .join("");

  els.nearbyResults.querySelectorAll(".stop-group-header").forEach((headerBtn) => {
    headerBtn.addEventListener("click", () => {
      const parent = headerBtn.closest(".stop-group");
      const sid = parent.getAttribute("data-group-stop-id");
      const nextCollapsed = !state.nearbyCollapsedStops[sid];
      state.nearbyCollapsedStops[sid] = nextCollapsed;
      parent.classList.toggle("collapsed", nextCollapsed);
      headerBtn.setAttribute("aria-expanded", String(!nextCollapsed));
    });
  });
}

/* ============================================================================
 * Tab 3: תחנה (Single Stop View)
 * ============================================================================ */

async function loadStopLines() {
  const stopId = state.selectedStopId || els.stopSelect.value;
  if (!stopId) return;

  const t0 = performance.now();
  const params = new URLSearchParams({ sort: state.stopSort });
  appendStage2QueryParams(params);
  if (state.userLocation) {
    params.set("lat", state.userLocation.lat);
    params.set("lon", state.userLocation.lon);
  }

  let resp;
  let data;
  try {
    resp = await fetch(`/api/stop/${encodeURIComponent(stopId)}/lines?${params}`);
    data = await resp.json();
  } catch (err) {
    els.stopResults.innerHTML = `<div class="empty-state">שגיאת תקשורת בטעינת הקווים לתחנה.</div>`;
    return;
  }

  if (!resp.ok) {
    els.stopResults.innerHTML = `<div class="empty-state">שגיאה בטעינת הקווים: ${escapeHtml(data.error || "תחנה לא נמצאה")}</div>`;
    return;
  }

  const elapsedMs = Number((performance.now() - t0).toFixed(1));
  console.info("[C Engine | Single Stop]", {
    c_function: data.c_function,
    stop_id: stopId,
    sort_by: data.sort_by,
    lines_sorted: data.lines.length,
    elapsed_ms: elapsedMs,
  });
  updateCEnginePill(data.c_function, `תחנה ${stopId} (${data.sort_by})`);
  updateSourceStatusPill(data.data_status);

  const s = data.stop;
  const walkRefLabel = s.walk_reference === "user" ? "מהמיקום שלך" : "ממרכז הקמפוס";
  els.stopHeaderCard.classList.remove("hidden");
  els.stopHeaderCard.innerHTML = `
    <div class="stop-header-title">תחנה ${escapeHtml(s.stop_id)} — ${escapeHtml(getStopNameHe(s))}</div>
    <div class="stop-walk-meta">הליכה ${walkRefLabel}: ${formatMetersHe(s.user_walk_distance_m)} (כ-${s.user_walk_minutes}\u00A0דק')</div>
  `;

  if (!data.lines.length) {
    els.stopResults.innerHTML = `<div class="empty-state">לא נמצאו קווים פעילים בתחנה זו.</div>`;
    return;
  }

  els.stopResults.innerHTML = data.lines
    .map(
      (line) => `
      <div class="card">
        <div class="card-top">
          <div class="compact-line-left">
            <span class="line-badge ${line.is_light_rail || isLightRailLineLabel(line.display_name) ? "line-badge-lr" : ""}" dir="ltr">${formatIsolatedLineTokensHtml(line.display_name || line.name)}</span>
            ${formatLineSummaryHtml(line)}
          </div>
          <div class="compact-line-metrics">
            ${formatLiveOrFrequencyBadge(line)}
            ${formatDurationBadge(line.duration)}
          </div>
        </div>
        <div class="card-meta" style="text-align:right;">
          ${escapeHtml(line.full_route_he || `${line.origin}${line.destination ? ` ← ${line.destination}` : ""}`)}${line.operator ? ` • ${escapeHtml(localizeOperator(line.operator))}` : ""}
        </div>
        ${line.historical_badge_he && !line.is_live ? `<div class="hist-micro-badge">${escapeHtml(line.historical_badge_he)}</div>` : ""}
      </div>
    `
    )
    .join("");
}

/* ============================================================================
 * Tab 1: מסלול (Route Planner)
 * ============================================================================ */

function resolvePointSelection(selectVal, customPoint, fallbackLabel) {
  if (selectVal === "gps" && state.userLocation) {
    return {
      originOrDest: "coords",
      lat: state.userLocation.lat,
      lon: state.userLocation.lon,
      label: state.userLocation.label,
    };
  }
  if (selectVal === "custom" && customPoint) {
    return {
      originOrDest: "coords",
      lat: customPoint.lat,
      lon: customPoint.lon,
      label: customPoint.label,
    };
  }
  const preset = PRESET_LANDMARKS.find((lm) => lm.key === selectVal);
  if (preset) {
    return {
      originOrDest: "coords",
      lat: preset.lat,
      lon: preset.lon,
      label: preset.label,
    };
  }
  if (selectVal && selectVal.startsWith("stop:")) {
    return { originOrDest: "stop", stopId: selectVal.slice(5) };
  }
  return {
    originOrDest: "coords",
    lat: CAMPUS_CENTER.lat,
    lon: CAMPUS_CENTER.lon,
    label: fallbackLabel,
  };
}

function buildHebrewDurationFormula(route) {
  if (route.is_walk_only) {
    return `הליכה ישירה (${route.total_walk_distance_m} מ') = <span class="formula-total">סה"כ ${route.total_duration_min} דק'</span>`;
  }
  let waitIndex = 0;
  const parts = route.legs.map((leg) => {
    const mins = leg.duration_min;
    if (leg.type === "walk") {
      return leg.label === "Transfer walk" ? `הליכת החלפה ${mins} דק'` : `הליכה ${mins} דק'`;
    }
    if (leg.type === "wait") {
      waitIndex += 1;
      return waitIndex > 1 ? `המתנת החלפה ${mins} דק'` : `המתנה ${mins} דק'`;
    }
    return `קו ${formatLineLtrSpan(leg.line)} (${mins} דק')`;
  });

  return `${parts.join(" + ")} = <span class="formula-total">סה"כ ${route.total_duration_min} דק'</span>`;
}

function describeLegHebrew(leg, waitIndex) {
  const fromHe = localizePlaceName(leg.from_name, leg.from_stop_id);
  const toHe = localizePlaceName(leg.to_name, leg.to_stop_id);

  if (leg.type === "walk") {
    if (leg.label === "Direct walk") {
      return `הליכה ישירה: ${escapeHtml(fromHe)} &larr; ${escapeHtml(toHe)}`;
    }
    if (leg.label === "Transfer walk") {
      return `הליכת החלפה מתחנת ${escapeHtml(fromHe)} אל ${escapeHtml(toHe)}`;
    }
    if (leg.label === "Walk to destination") {
      return `הליכה אל היעד: ${escapeHtml(fromHe)} &larr; ${escapeHtml(toHe)}`;
    }
    return `הליכה לתחנה: ${escapeHtml(fromHe)} &larr; ${escapeHtml(toHe)}`;
  }

  const lineSpan = formatLineLtrSpan(leg.line);
  if (leg.type === "wait") {
    if (waitIndex > 1) {
      return `החלפה בתחנת ${escapeHtml(fromHe)} — המתנה לקו ${lineSpan}`;
    }
    return `המתנה לקו ${lineSpan} בתחנת ${escapeHtml(fromHe)}`;
  }

  return `נסיעה בקו ${lineSpan} מתחנת ${escapeHtml(fromHe)} עד תחנת ${escapeHtml(toHe)} (${leg.stop_count} תחנות, כל ${leg.frequency_min} דק')`;
}

function applyRenderedRoutesPayload(
  data,
  elapsedMs,
  pairKey,
  originObj,
  destObj,
  isOfflineFallback = false
) {
  state.lastRoutes = data.routes || [];
  state.lastRoutesPayload = data;
  state.lastRoutesOrigin = originObj;
  state.lastRoutesDest = destObj;

  console.info("[C Engine | Route Planner]", {
    c_function: data.c_function,
    sort_by: data.sort_by,
    total_candidates_ranked: data.total_candidates_ranked,
    displayed_routes: state.lastRoutes.length,
    direct_walk_distance_m: data.direct_walk_distance_m,
    elapsed_ms: elapsedMs,
  });
  updateCEnginePill(
    data.c_function || "bus_quick_sort",
    `דורגו ${data.total_candidates_ranked || state.lastRoutes.length} מסלולים לפי ${data.sort_by || state.routeSort} (מוצגים ${state.lastRoutes.length})`
  );
  updateConnectionStatusBadge(data.data_status, isOfflineFallback);

  if (pairKey && state.lastRoutes.length && !isOfflineFallback) {
    saveLocalRoutePayload(pairKey, data);
  }

  if (!state.lastRoutes.length) {
    routeLayer.clearLayers();
    els.routeResults.innerHTML = `<div class="empty-state">לא נמצאו מסלולים בין נקודות אלו (הליכה ישירה: ${data.direct_walk_distance_m} מ', כ-${data.direct_walk_minutes} דק').</div>`;
    return;
  }

  state.selectedRouteId = state.lastRoutes[0].route_id;
  renderRouteCards();
  drawSelectedRoute(state.lastRoutes[0]);
}

async function loadRoutes(_unusedAutoSave = false, historyEntry = null) {
  const origin = resolvePointSelection(els.originSelect.value, state.customOrigin, "מוצא");
  const dest = resolvePointSelection(els.destSelect.value, state.customDest, "יעד");
  const pairKey = (historyEntry && historyEntry.pair_key) || buildRoutePairKey(origin, dest);

  const t0 = performance.now();
  // Never auto-save to route history on searches, filter changes, or swaps;
  // history increments strictly when the user clicks a route card.
  const params = new URLSearchParams({
    sort: state.routeSort,
    save_history: "0",
  });
  appendStage2QueryParams(params);
  if (origin.originOrDest === "stop") {
    params.set("origin_stop_id", origin.stopId);
  } else {
    params.set("origin_lat", origin.lat);
    params.set("origin_lon", origin.lon);
    params.set("origin_label", origin.label);
  }

  if (dest.originOrDest === "stop") {
    params.set("dest_stop_id", dest.stopId);
  } else {
    params.set("dest_lat", dest.lat);
    params.set("dest_lon", dest.lon);
    params.set("dest_label", dest.label);
  }

  let resp = null;
  let data = null;
  let fetchFailed = false;
  try {
    resp = await fetch(`/api/routes?${params}`);
    data = await resp.json();
  } catch (err) {
    fetchFailed = true;
  }

  if (fetchFailed || !resp || !resp.ok) {
    const localSaved =
      getLocalRoutePayload(pairKey) ||
      (historyEntry && getLocalRoutePayload(buildRoutePairKey(historyEntry.origin, historyEntry.destination)));
    const fallbackData = localSaved || buildOfflineFallbackPayloadFromHistory(historyEntry);
    if (fallbackData && fallbackData.routes && fallbackData.routes.length) {
      const elapsedMs = Number((performance.now() - t0).toFixed(1));
      applyRenderedRoutesPayload(fallbackData, elapsedMs, null, origin, dest, true);
      showToast("מציג מסלול שמור מהיסטוריה (מצב לא מקוון)", 3500);
      return;
    }

    updateConnectionStatusBadge(null, true);
    els.routeResults.innerHTML = `<div class="empty-state">${
      fetchFailed
        ? "אין חיבור לאינטרנט ואין מסלול שמור עבור נקודות אלו."
        : `לא ניתן לחשב מסלולים: ${escapeHtml((data && data.error) || "שגיאה בבקשה")}`
    }</div>`;
    return;
  }

  const elapsedMs = Number((performance.now() - t0).toFixed(1));
  applyRenderedRoutesPayload(data, elapsedMs, pairKey, origin, dest, !navigator.onLine);
}

function renderRouteCards() {
  els.routeResults.innerHTML = state.lastRoutes
    .map((route, idx) => {
      const isSelected = route.route_id === state.selectedRouteId;
      const isWalkOnly = Boolean(route.is_walk_only);

      let headerLeftHtml;
      let typePillHtml;
      let metricsHtml;

      if (isWalkOnly) {
        headerLeftHtml = `
          <strong style="font-size:0.75rem;color:#64748b;">#${idx + 1}</strong>
          <span class="walk-badge">
            <svg class="icon-svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true">
              <circle cx="13" cy="4" r="2"></circle>
              <path d="M13 8l-2 5 3 3 1 5M11 13l-3 3-2 4M9 10l4-2 3 2"></path>
            </svg>
            הליכה בלבד
          </span>
        `;
        typePillHtml = `<span class="pill pill-walk">ללא אוטובוס</span>`;
        metricsHtml = `
          <span class="metric-chip">סה"כ: ${route.total_duration_min} דק'</span>
          <span class="metric-chip">מרחק: ${route.total_walk_distance_m} מ'</span>
          <span class="metric-chip">יציאה מיידית</span>
        `;
      } else {
        const badges = route.lines
          .map((ln, i) => {
            const isLr = isLightRailLineLabel(ln);
            const isMerged = String(ln).includes(" / ");
            const cls = [
              isLr ? "line-badge-lr" : i > 0 ? "line-badge-alt" : "",
              isMerged ? "line-badge-merged" : "",
            ]
              .filter(Boolean)
              .join(" ");
            const fullAlts =
              Array.isArray(route.leg_alternatives) && Array.isArray(route.leg_alternatives[i])
                ? isolateBidiPlainText(route.leg_alternatives[i].join(" / "))
                : isolateBidiPlainText(String(ln));
            return `<span class="line-badge ${cls}" dir="ltr" title="קווים חלופיים: ${escapeHtml(fullAlts)}">${formatIsolatedLineTokensHtml(ln)}</span>`;
          })
          .join(`<span style="font-weight:700;color:#64748b;">&larr;</span>`);
        headerLeftHtml = `<strong style="font-size:0.75rem;color:#64748b;">#${idx + 1}</strong>${badges}`;
        typePillHtml =
          route.transfers === 0
            ? `<span class="pill pill-direct">קו ישיר</span>`
            : `<span class="pill pill-transfer">החלפה אחת</span>`;
        metricsHtml = `
          <span class="metric-chip">סה"כ: ${route.total_duration_min} דק'</span>
          <span class="metric-chip">מרחק הליכה: ${route.total_walk_distance_m} מ'</span>
          <span class="metric-chip">תדירות: כל ${route.bottleneck_frequency_min} דק'</span>
        `;
      }

      let busLegIdx = 0;
      let waitIdx = 0;
      const legsHtml = route.legs
        .map((leg) => {
          let cls = `leg-${leg.type}`;
          let dotHtml = "";
          if (leg.type === "bus") {
            busLegIdx += 1;
            cls = busLegIdx === 1 ? "leg-transit-1" : "leg-transit-2";
            dotHtml = `<span class="leg-color-dot ${busLegIdx === 1 ? "leg-dot-1" : "leg-dot-2"}" aria-hidden="true"></span>`;
          } else if (leg.type === "wait") {
            waitIdx += 1;
          }

          const detail = describeLegHebrew(leg, waitIdx);
          const stat =
            leg.type === "walk"
              ? `${leg.duration_min} דק' (${leg.distance_m} מ')`
              : `${leg.duration_min} דק'`;

          return `<div class="leg-item ${cls}"><span>${dotHtml}${detail}</span><span class="leg-stat">${stat}</span></div>`;
        })
        .join("");

      return `
        <div class="card route-card ${isWalkOnly ? "walk-only-card" : ""} ${isSelected ? "selected" : ""}" data-route-id="${escapeHtml(route.route_id)}">
          <div class="card-top">
            <div class="inline-row">${headerLeftHtml}</div>
            <div class="inline-row">${typePillHtml}</div>
          </div>
          <div class="metrics-row">${metricsHtml}</div>
          ${route.historical_badge_he ? `<div class="hist-micro-badge">${escapeHtml(route.historical_badge_he)}</div>` : ""}
          <div class="formula-box">${buildHebrewDurationFormula(route)}</div>
          <div class="legs-list">${legsHtml}</div>
        </div>
      `;
    })
    .join("");

  els.routeResults.querySelectorAll(".route-card").forEach((cardEl) => {
    cardEl.addEventListener("click", () => {
      const rid = cardEl.getAttribute("data-route-id");
      const found = state.lastRoutes.find((r) => r.route_id === rid);
      if (found) {
        state.selectedRouteId = rid;
        renderRouteCards();
        drawSelectedRoute(found);
        recordRouteClick(
          found,
          state.lastRoutesOrigin || resolvePointSelection(els.originSelect.value, state.customOrigin, "מוצא"),
          state.lastRoutesDest || resolvePointSelection(els.destSelect.value, state.customDest, "יעד"),
          state.lastRoutesPayload
        );
      }
    });
  });
}

const ROUTE_LEG_COLORS = [
  "#FACC15", // Leg 1: Bright Yellow
  "#06B6D4", // Leg 2: Vivid Cyan / Teal
];

function drawSelectedRoute(route) {
  routeLayer.clearLayers();
  const bounds = [];
  const routeStops = new Map();
  const hasTransfer = Number(route.transfers || 0) >= 1;
  let transitLegIdx = 0;

  function registerRouteStop(pt, stopId, roleLabel, isKeyStop, fillColor, isTransferStop) {
    if (!pt || pt.length < 2) return;
    const key = stopId ? `id:${stopId}` : `${Number(pt[0]).toFixed(5)},${Number(pt[1]).toFixed(5)}`;
    const existing = routeStops.get(key);
    if (!existing) {
      routeStops.set(key, {
        pt,
        stopId: stopId || null,
        roleLabel,
        isKeyStop: Boolean(isKeyStop),
        fillColor,
        isTransferStop: Boolean(isTransferStop),
      });
    } else {
      if (isTransferStop) {
        existing.isTransferStop = true;
        existing.isKeyStop = true;
        existing.roleLabel = roleLabel;
      } else if (isKeyStop && !existing.isKeyStop) {
        existing.isKeyStop = true;
        existing.roleLabel = roleLabel;
        existing.fillColor = fillColor;
      }
    }
  }

  route.legs.forEach((leg) => {
    const polyCoords =
      leg.type === "bus" && Array.isArray(leg.geometry) && leg.geometry.length >= 2
        ? leg.geometry
        : leg.coords;
    if (!polyCoords || polyCoords.length < 2) return;
    polyCoords.forEach((pt) => bounds.push(pt));

    if (leg.type === "walk") {
      const walkTitle =
        leg.label === "Direct walk"
          ? "הליכה בלבד"
          : leg.label === "Transfer walk"
          ? "הליכת החלפה"
          : "הליכה";
      L.polyline(polyCoords, {
        pane: "selectedRouteLinePane",
        color: "#111827",
        weight: route.is_walk_only ? 5.5 : 4.5,
        dashArray: "6, 8",
        opacity: 0.92,
      })
        .bindTooltip(`${walkTitle}: ${leg.distance_m} מ' (${leg.duration_min} דק')`)
        .addTo(routeLayer);
    } else if (leg.type === "bus") {
      const legColor = ROUTE_LEG_COLORS[transitLegIdx % ROUTE_LEG_COLORS.length];
      const currentLegNum = transitLegIdx;
      transitLegIdx += 1;

      // Dark/black casing directly underneath distinct high-contrast leg color (Yellow -> Cyan)
      L.polyline(polyCoords, {
        pane: "selectedRouteLinePane",
        color: "#111827",
        weight: 10,
        opacity: 0.94,
        lineCap: "round",
        lineJoin: "round",
      }).addTo(routeLayer);

      L.polyline(polyCoords, {
        pane: "selectedRouteLinePane",
        color: legColor,
        weight: 6,
        opacity: 1,
        lineCap: "round",
        lineJoin: "round",
      })
        .bindTooltip(`${formatLineLtrSpan(leg.line)}: ${leg.duration_min} דק' (כל ${leg.frequency_min} דק')`)
        .addTo(routeLayer);

      // Register boarding, intermediate, transfer, and alighting stations at exact stop coords
      const stopCoords = Array.isArray(leg.coords) ? leg.coords : [];
      const pathIds = Array.isArray(leg.path_ids) ? leg.path_ids : [];
      stopCoords.forEach((pt, idx) => {
        bounds.push(pt);
        const sid = pathIds[idx] || (idx === 0 ? leg.from_stop_id : idx === stopCoords.length - 1 ? leg.to_stop_id : null);
        const isFirst = idx === 0;
        const isLast = idx === stopCoords.length - 1;
        const isTransferStop =
          hasTransfer && ((currentLegNum === 0 && isLast) || (currentLegNum === 1 && isFirst));
        const lineLtr = formatLineLtrSpan(leg.line);

        let role = `תחנת ביניים (קו ${lineLtr})`;
        if (isTransferStop) {
          const stName = isFirst
            ? localizePlaceName(leg.from_name, leg.from_stop_id)
            : localizePlaceName(leg.to_name, leg.to_stop_id);
          role = `<strong>תחנת החלפה</strong> — ${escapeHtml(stName)} (קו ${lineLtr})`;
        } else if (isFirst) {
          role = `עלייה לקו ${lineLtr} — ${escapeHtml(localizePlaceName(leg.from_name, leg.from_stop_id))}`;
        } else if (isLast) {
          role = `ירידה מקו ${lineLtr} — ${escapeHtml(localizePlaceName(leg.to_name, leg.to_stop_id))}`;
        } else if (sid && state.stopsById[sid]) {
          role = `${escapeHtml(getStopNameHe(state.stopsById[sid]))} (תחנה ${escapeHtml(sid)} • קו ${lineLtr})`;
        } else if (sid) {
          role = `תחנה ${escapeHtml(sid)} (קו ${lineLtr})`;
        }
        registerRouteStop(pt, sid, role, isFirst || isLast, legColor, isTransferStop);
      });
    }
  });

  // Render regular & endpoint route stations first, then transfer stations on top
  const regularStops = [];
  const transferStops = [];
  routeStops.forEach((item) => {
    if (item.isTransferStop) {
      transferStops.push(item);
    } else {
      regularStops.push(item);
    }
  });

  regularStops.forEach((item) => {
    const marker = L.circleMarker(item.pt, {
      pane: "selectedRouteStopPane",
      radius: item.isKeyStop ? 7.5 : 5.5,
      fillColor: item.fillColor,
      color: "#000000",
      weight: 3,
      fillOpacity: 1,
      opacity: 1,
    })
      .bindTooltip(item.roleLabel, { direction: "top" })
      .addTo(routeLayer);
    marker.bringToFront();
  });

  transferStops.forEach((item) => {
    const marker = L.circleMarker(item.pt, {
      pane: "selectedRouteStopPane",
      radius: 9.5,
      fillColor: "#FFFFFF",
      color: "#111827",
      weight: 4,
      fillOpacity: 1,
      opacity: 1,
    })
      .bindTooltip(item.roleLabel, { direction: "top" })
      .addTo(routeLayer);
    marker.bringToFront();
  });

  if (bounds.length >= 2) {
    map.fitBounds(bounds, { padding: [40, 40], maxZoom: 16 });
  }
}

/* ============================================================================
 * Event Wiring
 * ============================================================================ */

els.microToastClose.addEventListener("click", () => {
  els.microToast.classList.add("hidden");
});

els.tabRoute.addEventListener("click", () => switchMode("route"));
els.tabNearby.addEventListener("click", () => switchMode("nearby"));
els.tabStop.addEventListener("click", () => switchMode("stop"));

function selectNearbyView(viewMode) {
  state.nearbyView = viewMode;
  updateNearbyViewButtons();
  if (state.mode !== "nearby") {
    switchMode("nearby");
  } else {
    renderNearbyContent();
    console.info("[C Engine | Nearby View Toggle]", {
      view: state.nearbyView,
      sort_by: state.nearbySort,
      flat_lines_count: state.nearbyFlatLines.length,
    });
  }
}

els.btnNearbyViewGrouped.addEventListener("click", (evt) => {
  evt.stopPropagation();
  selectNearbyView("grouped");
});

els.btnNearbyViewFlat.addEventListener("click", (evt) => {
  evt.stopPropagation();
  selectNearbyView("flat");
});

/* Tab 1 events */
els.routeSortBar.querySelectorAll(".sort-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    els.routeSortBar.querySelectorAll(".sort-btn").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    state.routeSort = btn.getAttribute("data-sort");
    loadRoutes();
  });
});

els.originSelect.addEventListener("change", () => loadRoutes());
els.destSelect.addEventListener("change", () => loadRoutes());

els.btnSwapOd.addEventListener("click", () => {
  const oVal = els.originSelect.value;
  const dVal = els.destSelect.value;
  const tmpCustom = state.customOrigin;
  state.customOrigin = state.customDest;
  state.customDest = tmpCustom;
  populateRouteSelects();
  els.originSelect.value = dVal;
  els.destSelect.value = oVal;
  renderUserMarker();
  loadRoutes();
});

/* Tab 2 events */
els.nearbySortBar.querySelectorAll(".sort-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    els.nearbySortBar.querySelectorAll(".sort-btn").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    state.nearbySort = btn.getAttribute("data-sort");
    loadNearbyGroupedLines(true);
  });
});

/* Tab 3 events (All-Jerusalem SQLite search + viewport sync) */
els.stopSearchInput.addEventListener("input", () => {
  state.stopSearchQuery = els.stopSearchInput.value;
  if (state.searchFetchTimer) clearTimeout(state.searchFetchTimer);
  state.searchFetchTimer = setTimeout(async () => {
    await fetchStops({ query: state.stopSearchQuery.trim(), useViewport: !state.stopSearchQuery.trim() });
    if (els.stopSelect.value && els.stopSelect.value !== state.selectedStopId) {
      state.selectedStopId = els.stopSelect.value;
      renderStopMarkers();
      loadStopLines();
    }
  }, 200);
});

els.stopSelect.addEventListener("change", () => {
  state.selectedStopId = els.stopSelect.value;
  renderStopMarkers();
  loadStopLines();
  const stop = state.stopsById[state.selectedStopId];
  if (stop) {
    map.panTo([stop.lat, stop.lon]);
  }
});

els.btnNearestStop.addEventListener("click", () => {
  const targetId = state.nearestStopId || (state.stops[0] && state.stops[0].stop_id);
  if (targetId) {
    state.selectedStopId = targetId;
    state.stopSearchQuery = "";
    els.stopSearchInput.value = "";
    updateViewportStopDropdown();
    renderStopMarkers();
    loadStopLines();
    const stop = state.stopsById[targetId];
    if (stop) {
      map.panTo([stop.lat, stop.lon]);
    }
  } else {
    showToast("לחץ על 'הפעלת GPS' או 'מיקום ידני במפה' כדי לאתר את התחנה הקרובה.");
  }
});

els.stopSortBar.querySelectorAll(".sort-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    els.stopSortBar.querySelectorAll(".sort-btn").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    state.stopSort = btn.getAttribute("data-sort");
    loadStopLines();
  });
});

/* Map viewport sync for All-Jerusalem stops (debounced) */
map.on("moveend zoomend", () => {
  if (state.stopSearchQuery.trim()) return;
  if (state.viewportFetchTimer) clearTimeout(state.viewportFetchTimer);
  state.viewportFetchTimer = setTimeout(() => {
    fetchStops({ useViewport: true });
  }, 250);
});

/* Location toolbar & map click */
els.btnManualLoc.addEventListener("click", () => setMapPickMode("user_location"));
els.btnPickOrigin.addEventListener("click", () => setMapPickMode("origin"));
els.btnPickDest.addEventListener("click", () => setMapPickMode("dest"));

/* Stage 2 Unified 2-State Mode Toggle & Historical Slot Controls */
els.demoModeBar.querySelectorAll(".demo-mode-btn").forEach((btn) => {
  btn.addEventListener("click", async () => {
    const nextMode = btn.getAttribute("data-demo-mode");
    if (nextMode === "offline") {
      await handleGpsDisruptionFallback(SPOOFED_DEMO_GPS.lat, SPOOFED_DEMO_GPS.lon);
      return;
    }
    setAppDemoMode("live", false);
    showToast('מצב זמן אמת פעיל (ספירה לאחור לפי לו"ז GTFS רשמי).', 2800);
    reloadActiveTab();
  });
});

els.histDaySelect.addEventListener("change", () => {
  state.histDay = els.histDaySelect.value;
  reloadActiveTab();
});

els.histPeriodSelect.addEventListener("change", () => {
  state.histPeriod = els.histPeriodSelect.value;
  reloadActiveTab();
});

els.btnToggleHistory.addEventListener("click", () => {
  const isCollapsed = els.routeHistoryWrap.classList.toggle("collapsed");
  els.btnToggleHistory.setAttribute("aria-expanded", String(!isCollapsed));
});

window.addEventListener("offline", () => {
  setAppDemoMode("offline", false);
  updateConnectionStatusBadge({ source: "c_cache_historical", reason: "browser_offline" }, true);
  showToast("אין חיבור לאינטרנט — עובד על נתוני מטמון שמורים", 5000);
  reloadActiveTab();
});

window.addEventListener("online", () => {
  updateConnectionStatusBadge();
  if (state.appMode === "offline" && !state.gpsDisrupted) {
    showToast("החיבור לאינטרנט חזר — ניתן לחזור למצב 'זמן אמת' בסרגל העליון.", 3500);
  }
});

function formatGpsErrorMessage(err) {
  const code = err && typeof err.code === "number" ? err.code : "?";
  const defaultByCode = {
    1: "הרשאת מיקום נדחתה (PERMISSION_DENIED)",
    2: "מיקום אינו זמין כרגע (POSITION_UNAVAILABLE)",
    3: "פג הזמן לאיתור מיקום (TIMEOUT)",
  };
  const detail = (err && err.message && String(err.message).trim()) || defaultByCode[code] || "שגיאה לא ידועה";
  return `קוד ${code}: ${detail}`;
}

async function handleGpsSuccess(pos) {
  try {
    const { latitude, longitude } = pos.coords;
    if (isOutsideJerusalemBounds(latitude, longitude)) {
      await handleGpsDisruptionFallback(latitude, longitude);
      return;
    }
    if (state.appMode === "offline" && state.gpsDisrupted) {
      setAppDemoMode("live", false);
    }
    map.setView([latitude, longitude], Math.max(map.getZoom(), 15));
    await applyUserLocation(latitude, longitude, "המיקום שלי (GPS)");
    showToast("מיקום GPS תקין עודכן והוזן אוטומטית כמוצא.", 3500);
  } catch (err) {
    console.error("[GPS Post-Fix Error]", err);
    const msg = err && err.message ? err.message : String(err || "שגיאה לא ידועה");
    showToast(`המיקום התקבל אך אירעה שגיאה בעדכון הנתונים (${msg})`, 6000);
  }
}

els.btnGps.addEventListener("click", () => {
  if (!window.isSecureContext) {
    showToast("נדרש חיבור HTTPS מאובטח להפעלת GPS", 5500);
    return;
  }
  if (!navigator.geolocation) {
    showToast("הדפדפן אינו תומך באיתור מיקום (GPS). השתמש במיקום ידני במפה.", 5000);
    return;
  }

  showToast("מאתר מיקום GPS...", 3000);

  // Stage 1: High-accuracy GPS fix (allowing 30s cached OS fix)
  navigator.geolocation.getCurrentPosition(
    handleGpsSuccess,
    (stage1Err) => {
      console.warn("[GPS Stage 1 Failed]", stage1Err);
      // Automatically retry Stage 2 (network/Wi-Fi low-accuracy) on POSITION_UNAVAILABLE (2) or TIMEOUT (3)
      if (stage1Err && (stage1Err.code === 2 || stage1Err.code === 3)) {
        showToast("מנסה איתור מיקום מהיר (Wi-Fi/רשת)...", 3500);
        navigator.geolocation.getCurrentPosition(
          handleGpsSuccess,
          (stage2Err) => {
            console.warn("[GPS Stage 2 Failed]", stage2Err);
            showToast(
              `איתור GPS נכשל (${formatGpsErrorMessage(stage2Err)}) — ניתן לבחור 'מיקום ידני במפה'.`,
              6500
            );
          },
          { enableHighAccuracy: false, timeout: 15000, maximumAge: 120000 }
        );
        return;
      }

      // Permission denied (code 1) or other immediate error: show exact diagnostic code & message
      showToast(
        `איתור GPS נכשל (${formatGpsErrorMessage(stage1Err)}) — ניתן לבחור 'מיקום ידני במפה'.`,
        6500
      );
    },
    { enableHighAccuracy: true, timeout: 8000, maximumAge: 30000 }
  );
});

map.on("click", async (evt) => {
  if (!state.mapPickMode) return;
  const { lat, lng } = evt.latlng;
  const activePick = state.mapPickMode;
  setMapPickMode(null);

  if (activePick === "user_location") {
    await applyUserLocation(lat, lng, "מיקום ידני במפה");
    showToast("המיקום הידני עודכן במפה והוזן אוטומטית כמוצא.");
    return;
  }

  if (activePick === "origin") {
    state.customOrigin = { lat, lon: lng, label: "מוצא במפה" };
    populateRouteSelects();
    els.originSelect.value = "custom";
  } else if (activePick === "dest") {
    state.customDest = { lat, lon: lng, label: "יעד במפה" };
    populateRouteSelects();
    els.destSelect.value = "custom";
  }
  renderUserMarker();
  switchMode("route");
});

/* רישום Service Worker לתמיכת PWA ולא מקוון אמיתי */
if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker
      .register("/sw.js", { scope: "/" })
      .then((reg) => {
        console.info("[PWA] Service Worker registered:", reg.scope);
      })
      .catch((err) => {
        console.warn("[PWA] Service Worker registration skipped:", err);
      });
  });
}

/* אתחול ראשוני */
(async function init() {
  // Immediately hydrate local history & connection badge before any network call
  state.routeHistory = rankTopHistoryItems(readLocalHistoryMirror());
  renderRouteHistory();

  if (!navigator.onLine) {
    setAppDemoMode("offline", false);
    updateConnectionStatusBadge({ source: "c_cache_historical", reason: "browser_offline" }, true);
    showToast("אין חיבור לאינטרנט — עובד על נתוני מטמון שמורים", 5000);
  } else {
    updateConnectionStatusBadge();
  }

  try {
    const metaResp = await fetch("/api/historical/meta");
    if (metaResp.ok) {
      const meta = await metaResp.json();
      if (meta.default_slot) {
        state.histDay = meta.default_slot.day;
        state.histPeriod = meta.default_slot.period;
        els.histDaySelect.value = state.histDay;
        els.histPeriodSelect.value = state.histPeriod;
      }
    }
  } catch (err) {
    state.histDay = "sun";
    state.histPeriod = "morning";
  }

  await fetchStops();
  renderUserMarker();
  await refreshRouteHistory();
  loadRoutes(false);
})();
