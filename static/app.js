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
const LOCAL_DELETED_HISTORY_KEYS = "givat_ram_deleted_history_keys_v1";
const LOCAL_OSRM_WALK_CACHE_KEY = "givat_ram_osrm_walk_cache_v1";
const LOCAL_TOUR_SEEN_KEY = "derech_habira_tour_seen_v1";
const OSRM_FOOT_BASE_URL = "https://routing.openstreetmap.de/routed-foot/route/v1/foot";
const OSRM_TIMEOUT_MS = 2000;
const MAX_CACHED_WALK_LEGS = 50;
const MAX_HISTORY_ITEMS = 10;
const MAX_ANIM_ITEMS = 14;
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
  hasCustomUserLocation: false, // True once user acquires GPS or manually pins a location
  customOrigin: null, // { lat, lon, label }
  customDest: null,   // { lat, lon, label }
  mapPickMode: null,  // null | "user_location" | "origin" | "dest"
  sortAnimEnabled: false, // Top-left "הנפשה" toggle (default OFF / red)
  drawRouteNonce: 0,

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
  lastStopLines: [],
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
  btnSortAnimToggle: document.getElementById("btn-sort-anim-toggle"),
  btnStartTour: document.getElementById("btn-start-tour"),
  sourceStatusPill: document.getElementById("source-status-pill"),
  demoModeBar: document.getElementById("demo-mode-bar"),
  offlineSlotBar: document.getElementById("offline-slot-bar"),
  histDaySelect: document.getElementById("hist-day-select"),
  histPeriodSelect: document.getElementById("hist-period-select"),

  // Guided Tour
  guidedTourRoot: document.getElementById("guided-tour-root"),
  guidedTourBackdrop: document.getElementById("guided-tour-backdrop"),
  guidedTourSpotlight: document.getElementById("guided-tour-spotlight"),
  guidedTourCard: document.getElementById("guided-tour-card"),
  tourStepTitle: document.getElementById("tour-step-title"),
  tourStepCounter: document.getElementById("tour-step-counter"),
  tourStepBody: document.getElementById("tour-step-body"),
  btnTourSkip: document.getElementById("btn-tour-skip"),
  btnTourPrev: document.getElementById("btn-tour-prev"),
  btnTourNext: document.getElementById("btn-tour-next"),

  // Sort Animation Modal
  sortAnimModal: document.getElementById("sort-anim-modal"),
  sortModalAlgoBadge: document.getElementById("sort-modal-algo-badge"),
  sortModalCriterion: document.getElementById("sort-modal-criterion"),
  btnSortModalClose: document.getElementById("btn-sort-modal-close"),
  sortStatComparisons: document.getElementById("sort-stat-comparisons"),
  sortStatSwaps: document.getElementById("sort-stat-swaps"),
  sortStatStep: document.getElementById("sort-stat-step"),
  sortBarsStage: document.getElementById("sort-bars-stage"),
  sortStepStatus: document.getElementById("sort-step-status"),
  btnSortPlay: document.getElementById("btn-sort-play"),
  btnSortPrev: document.getElementById("btn-sort-prev"),
  btnSortNext: document.getElementById("btn-sort-next"),
  btnSortReplay: document.getElementById("btn-sort-replay"),
  sortSpeedSlider: document.getElementById("sort-speed-slider"),
  sortSpeedLabel: document.getElementById("sort-speed-label"),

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
  // Diagnostics remain logged to console; header pill was replaced by the "הנפשה" toggle.
  state.lastCFunction = cFunction;
  state.lastCDetails = details;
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
  updateConnectionStatusBadge({ source: "c_cache_historical", reason: "gps_disruption" }, true);

  // Preserve the user's already-selected GPS or manual location if they set one earlier
  if (state.hasCustomUserLocation && state.userLocation) {
    showToast(
      `מצב לא מקוון / שיבוש GPS פעיל — נשמר המיקום הנבחר שלך (${state.userLocation.label}).`,
      4500
    );
    reloadActiveTab();
    return;
  }

  showToast(
    `זוהה שיבוש GPS (${lat.toFixed(4)}, ${lon.toFixed(4)} מחוץ לירושלים). עובר למצב לא מקוון ולמיקום ברירת המחדל (${DEFAULT_LOCATION.label}).`,
    5500
  );
  await applyUserLocation(DEFAULT_LOCATION.lat, DEFAULT_LOCATION.lon, DEFAULT_LOCATION.label, false);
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

function removeLocalRoutePayload(pairKey) {
  if (!pairKey) return;
  try {
    const store = readLocalRoutePayloads();
    if (Object.prototype.hasOwnProperty.call(store, pairKey)) {
      delete store[pairKey];
      localStorage.setItem(LOCAL_ROUTE_PAYLOADS_KEY, JSON.stringify(store));
    }
  } catch (err) {
    // Ignore storage quota issues
  }
}

function readDeletedHistoryKeys() {
  try {
    const raw = localStorage.getItem(LOCAL_DELETED_HISTORY_KEYS);
    const parsed = raw ? JSON.parse(raw) : [];
    return new Set(Array.isArray(parsed) ? parsed.map(String) : []);
  } catch (err) {
    return new Set();
  }
}

function writeDeletedHistoryKeys(keySet) {
  try {
    localStorage.setItem(LOCAL_DELETED_HISTORY_KEYS, JSON.stringify(Array.from(keySet).slice(-100)));
  } catch (err) {
    // Ignore storage quota issues
  }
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
  const deletedKeys = readDeletedHistoryKeys();
  const byKey = new Map();
  const addEntry = (item, respectDeleted = false) => {
    if (!item || !item.pair_key || !item.origin || !item.destination) return;
    const key = String(item.pair_key);
    if (respectDeleted && deletedKeys.has(key)) return;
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
  (Array.isArray(localItems) ? localItems : []).forEach((it) => addEntry(it, true));
  (Array.isArray(serverItems) ? serverItems : []).forEach((it) => addEntry(it, true));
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
  const lat = Number((point && point.lat) ?? (fallbackPoint && fallbackPoint.lat) ?? DEFAULT_LOCATION.lat);
  const lon = Number((point && point.lon) ?? (fallbackPoint && fallbackPoint.lon) ?? DEFAULT_LOCATION.lon);
  const stopId = (point && point.stop_id) || null;
  const rawLabel = String((point && point.label) || (fallbackPoint && fallbackPoint.label) || "");
  const cleanLabel = formatHistoryPointLabelText({ lat, lon, stop_id: stopId, label: rawLabel });
  return {
    lat,
    lon,
    label: cleanLabel,
    stop_id: stopId,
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

  // If the user explicitly clicks a previously deleted route again, restore it
  const deletedKeys = readDeletedHistoryKeys();
  if (deletedKeys.has(pairKey)) {
    deletedKeys.delete(pairKey);
    writeDeletedHistoryKeys(deletedKeys);
  }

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

const HISTORY_STOP_SNAP_METERS = 35;
const NEARBY_GENERAL_LABEL_RADIUS_M = 150;
const NEARBY_AREA_RADIUS_M = 650;

const JERUSALEM_AREAS = [
  { label: "קמפוס גבעת רם", lat: 31.7744, lon: 35.1978 },
  { label: "תחנה מרכזית / רוממה", lat: 31.7885, lon: 35.2026 },
  { label: "שוק מחנה יהודה", lat: 31.7851, lon: 35.2123 },
  { label: "מרכז העיר / יפו", lat: 31.7815, lon: 35.2185 },
  { label: "ממילא / העיר העתיקה", lat: 31.7775, lon: 35.2255 },
  { label: "הרובע היהודי", lat: 31.7760, lon: 35.2317 },
  { label: "קריית הממשלה", lat: 31.7826, lon: 35.2044 },
  { label: "רחביה", lat: 31.7734, lon: 35.2116 },
  { label: "נחלאות", lat: 31.7820, lon: 35.2098 },
  { label: "בית הכרם", lat: 31.7795, lon: 35.1886 },
  { label: "קריית משה", lat: 31.7867, lon: 35.1945 },
  { label: "גבעת מרדכי", lat: 31.7634, lon: 35.1920 },
  { label: "בית וגן", lat: 31.7662, lon: 35.1820 },
  { label: "קריית יובל", lat: 31.7584, lon: 35.1744 },
  { label: "עין כרם / הדסה", lat: 31.7652, lon: 35.1502 },
  { label: "מלחה", lat: 31.7518, lon: 35.1872 },
  { label: "קטמון", lat: 31.7580, lon: 35.2055 },
  { label: "עמק רפאים / המושבה הגרמנית", lat: 31.7640, lon: 35.2194 },
  { label: "בקעה", lat: 31.7582, lon: 35.2215 },
  { label: "תלפיות", lat: 31.7516, lon: 35.2165 },
  { label: "ארמון הנציב", lat: 31.7525, lon: 35.2375 },
  { label: "גילה", lat: 31.7322, lon: 35.1872 },
  { label: "הר הצופים", lat: 31.7924, lon: 35.2435 },
  { label: "הגבעה הצרפתית", lat: 31.8058, lon: 35.2375 },
  { label: "הר חוצבים", lat: 31.8012, lon: 35.2098 },
  { label: "רמות", lat: 31.8165, lon: 35.1965 },
  { label: "פסגת זאב", lat: 31.8255, lon: 35.2448 },
  { label: "נווה יעקב", lat: 31.8415, lon: 35.2430 },
  { label: "גאולה / מאה שערים", lat: 31.7905, lon: 35.2195 },
];

const GENERIC_PIN_LABELS = new Set([
  "",
  "המיקום שלי (GPS)",
  "מיקום ידני במפה",
  "מוצא במפה",
  "יעד במפה",
  "מוצא שנבחר",
  "יעד שנבחר",
  "מוצא שנבחר במפה",
  "יעד שנבחר במפה",
  "Selected Origin",
  "Selected Destination",
  "Origin",
  "Destination",
  "מוצא",
  "יעד",
  "נקודה",
]);

function haversineMetersJs(lat1, lon1, lat2, lon2) {
  const toRad = (deg) => (deg * Math.PI) / 180;
  const r = 6371000;
  const dLat = toRad(lat2 - lat1);
  const dLon = toRad(lon2 - lon1);
  const a =
    Math.sin(dLat / 2) * Math.sin(dLat / 2) +
    Math.cos(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.sin(dLon / 2) * Math.sin(dLon / 2);
  return 2 * r * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
}

function findNearestStopWithDist(lat, lon) {
  if (!Number.isFinite(lat) || !Number.isFinite(lon) || !Array.isArray(state.stops) || !state.stops.length) {
    return null;
  }
  let bestStop = null;
  let bestDist = Infinity;
  for (let i = 0; i < state.stops.length; i += 1) {
    const st = state.stops[i];
    if (st == null || st.lat == null || st.lon == null) continue;
    const d = haversineMetersJs(lat, lon, Number(st.lat), Number(st.lon));
    if (d < bestDist) {
      bestDist = d;
      bestStop = st;
    }
  }
  return bestStop ? { stop: bestStop, distM: bestDist } : null;
}

function findNearestAreaWithDist(lat, lon) {
  if (!Number.isFinite(lat) || !Number.isFinite(lon)) return null;
  let best = null;
  let bestDist = Infinity;
  for (let i = 0; i < JERUSALEM_AREAS.length; i += 1) {
    const area = JERUSALEM_AREAS[i];
    const d = haversineMetersJs(lat, lon, area.lat, area.lon);
    if (d < bestDist) {
      bestDist = d;
      best = area;
    }
  }
  return best ? { area: best, distM: bestDist } : null;
}

function stripRawCoordinates(text) {
  if (!text) return "";
  return String(text)
    .replace(/\s*\(?\s*-?\d{1,3}\.\d{2,}\s*,\s*-?\d{1,3}\.\d{2,}\s*\)?/g, "")
    .replace(/^\s*(?:מיקום ליד|נקודה ליד)\s*$/g, "")
    .replace(/\s{2,}/g, " ")
    .replace(/^[\s,:\-–—]+|[\s,:\-–—]+$/g, "")
    .trim();
}

function resolveNearbyGeneralLabel(lat, lon) {
  const numLat = Number(lat);
  const numLon = Number(lon);
  if (!Number.isFinite(numLat) || !Number.isFinite(numLon)) {
    return "אזור ירושלים";
  }

  const nearStop = findNearestStopWithDist(numLat, numLon);
  if (nearStop && nearStop.distM <= HISTORY_STOP_SNAP_METERS) {
    return getStopNameHe(nearStop.stop);
  }
  if (nearStop && nearStop.distM <= NEARBY_GENERAL_LABEL_RADIUS_M) {
    const shortStop = getShortStopNameHe(nearStop.stop) || getStopNameHe(nearStop.stop);
    return `ליד ${shortStop}`;
  }

  const nearArea = findNearestAreaWithDist(numLat, numLon);
  if (nearArea && nearArea.distM <= Math.max(NEARBY_AREA_RADIUS_M, 1500)) {
    return `אזור ${nearArea.area.label}`;
  }

  if (nearStop) {
    const fallbackStop = getShortStopNameHe(nearStop.stop) || getStopNameHe(nearStop.stop);
    return `אזור ${fallbackStop}`;
  }
  if (nearArea) {
    return `אזור ${nearArea.area.label}`;
  }
  return "אזור ירושלים";
}

function formatHistoryPointLabelText(point) {
  if (!point) return "אזור ירושלים";
  if (point.stop_id) {
    const st = state.stopsById[point.stop_id];
    const name = st ? getStopNameHe(st) : stripRawCoordinates(localizePlaceName(point.label, point.stop_id));
    return name || `תחנה ${point.stop_id}`;
  }

  const lat = Number(point.lat);
  const lon = Number(point.lon);
  const cleanedRaw = stripRawCoordinates(point.label);
  const isGenericPin = !cleanedRaw || GENERIC_PIN_LABELS.has(cleanedRaw);

  if (Number.isFinite(lat) && Number.isFinite(lon)) {
    if (isGenericPin) {
      return resolveNearbyGeneralLabel(lat, lon);
    }
    const localized = stripRawCoordinates(localizePlaceName(cleanedRaw, point.stop_id, { lat, lon }));
    if (localized && !GENERIC_PIN_LABELS.has(localized)) {
      return localized;
    }
    return resolveNearbyGeneralLabel(lat, lon);
  }

  const localized = stripRawCoordinates(localizePlaceName(cleanedRaw, point.stop_id));
  return localized && !GENERIC_PIN_LABELS.has(localized) ? localized : "אזור ירושלים";
}

function formatHistoryPointLabelHtml(point) {
  return escapeHtml(formatHistoryPointLabelText(point));
}

function removeHistoryEntry(pairKey) {
  if (!pairKey) return;
  const keyStr = String(pairKey);
  state.routeHistory = state.routeHistory.filter((item) => String(item.pair_key) !== keyStr);
  writeLocalHistoryMirror(state.routeHistory);
  removeLocalRoutePayload(keyStr);

  const deletedKeys = readDeletedHistoryKeys();
  deletedKeys.add(keyStr);
  writeDeletedHistoryKeys(deletedKeys);

  renderRouteHistory();

  // If all history entries were cleared and online, sync clear with backend without ever failing offline
  if (navigator.onLine && state.routeHistory.length === 0) {
    fetch("/api/history", { method: "DELETE" }).catch(() => {});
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
      const oHtml = formatHistoryPointLabelHtml(entry.origin);
      const dHtml = formatHistoryPointLabelHtml(entry.destination);
      const clicks = Math.max(1, Number(entry.click_count || 1));
      const clickBadge = `<span class="history-click-badge nowrap" dir="ltr" title="מספר לחיצות">${clicks}</span>`;
      return `
        <div class="history-item-row">
          <button type="button" class="history-item-btn" data-hist-idx="${idx}">
            <span class="history-route-label">${oHtml} <span class="history-arrow" aria-hidden="true">&larr;</span> ${dHtml}</span>
            ${clickBadge}
          </button>
          <button
            type="button"
            class="history-remove-btn"
            data-hist-remove-key="${escapeHtml(entry.pair_key)}"
            aria-label="הסר מסלול מההיסטוריה"
            title="הסר מההיסטוריה"
          >&times;</button>
        </div>
      `;
    })
    .join("");

  els.historyList.querySelectorAll(".history-remove-btn").forEach((rmBtn) => {
    rmBtn.addEventListener("click", (evt) => {
      evt.stopPropagation();
      evt.preventDefault();
      const key = rmBtn.getAttribute("data-hist-remove-key");
      removeHistoryEntry(key);
    });
  });

  els.historyList.querySelectorAll(".history-item-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const idx = Number(btn.getAttribute("data-hist-idx"));
      const entry = state.routeHistory[idx];
      if (!entry) return;

      const oLabelHe = localizePlaceName(entry.origin.label, entry.origin.stop_id, {
        lat: entry.origin.lat,
        lon: entry.origin.lon,
      });
      const dLabelHe = localizePlaceName(entry.destination.label, entry.destination.stop_id, {
        lat: entry.destination.lat,
        lon: entry.destination.lon,
      });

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

function localizePlaceName(rawName, stopId, coords = null) {
  if (stopId && state.stopsById[stopId]) {
    return getStopNameHe(state.stopsById[stopId]);
  }
  const trimmed = String(rawName || "").trim();
  if (coords && coords.lat != null && coords.lon != null && GENERIC_PIN_LABELS.has(trimmed)) {
    return resolveNearbyGeneralLabel(coords.lat, coords.lon);
  }
  if (!trimmed) return "";
  if (state.stopsByNameEn[trimmed]) {
    return state.stopsByNameEn[trimmed];
  }
  const stopMatch = /^Stop\s+(\d+)\s+\((.+)\)$/.exec(trimmed);
  if (stopMatch) {
    const matchedStop = state.stopsById[stopMatch[1]];
    if (matchedStop) {
      return `תחנה ${matchedStop.stop_id} (${getStopNameHe(matchedStop)})`;
    }
  }
  const knownLabels = {
    Origin: "מוצא",
    Destination: "יעד",
    "Selected Origin": "מיקום מוצא",
    "Selected Destination": "מיקום יעד",
    "My GPS Location": "המיקום שלי (GPS)",
    "Safra Campus Center": CAMPUS_CENTER.label,
  };
  return knownLabels[trimmed] || trimmed;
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

async function applyUserLocation(lat, lon, label, markAsUserSelected = true) {
  state.userLocation = { lat, lon, label };
  if (markAsUserSelected) {
    state.hasCustomUserLocation = true;
  }
  state.customOrigin = null;
  await fetchStops();
  if (GENERIC_PIN_LABELS.has(String(label || "").trim())) {
    state.userLocation.label = resolveNearbyGeneralLabel(lat, lon);
    populateRouteSelects();
  }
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
      const hasCoords = /\(\d+\.\d+,\s*\d+\.\d+\)/.test(String(state.userLocation.label || ""));
      gpsOpt.textContent = hasCoords
        ? state.userLocation.label
        : `${state.userLocation.label} (${state.userLocation.lat.toFixed(4)}, ${state.userLocation.lon.toFixed(4)})`;
      selectEl.appendChild(gpsOpt);
    }
    if (customPoint) {
      const customOpt = document.createElement("option");
      customOpt.value = "custom";
      const hasCoords = /\(\d+\.\d+,\s*\d+\.\d+\)/.test(String(customPoint.label || ""));
      customOpt.textContent = hasCoords
        ? customPoint.label
        : `${customPoint.label} (${customPoint.lat.toFixed(4)}, ${customPoint.lon.toFixed(4)})`;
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
      .bindTooltip(`מוצא: ${escapeHtml(state.customOrigin.label)}`, { direction: "top" })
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
      .bindTooltip(`יעד: ${escapeHtml(state.customDest.label)}`, { direction: "top" })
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

  state.lastStopLines = Array.isArray(data.lines) ? data.lines : [];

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
  const startCoord =
    Array.isArray(leg.coords) && leg.coords.length >= 1 && Array.isArray(leg.coords[0])
      ? { lat: leg.coords[0][0], lon: leg.coords[0][1] }
      : null;
  const endCoord =
    Array.isArray(leg.coords) && leg.coords.length >= 2 && Array.isArray(leg.coords[leg.coords.length - 1])
      ? { lat: leg.coords[leg.coords.length - 1][0], lon: leg.coords[leg.coords.length - 1][1] }
      : null;
  const fromHe = localizePlaceName(leg.from_name, leg.from_stop_id, startCoord);
  const toHe = localizePlaceName(leg.to_name, leg.to_stop_id, endCoord);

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

/* ============================================================================
 * OSRM Pedestrian Walking Path Fetch + Offline localStorage Cache
 * ============================================================================ */

function buildWalkCacheKey(ptA, ptB) {
  if (!Array.isArray(ptA) || !Array.isArray(ptB) || ptA.length < 2 || ptB.length < 2) {
    return "";
  }
  return `${Number(ptA[0]).toFixed(5)},${Number(ptA[1]).toFixed(5)}->${Number(ptB[0]).toFixed(5)},${Number(ptB[1]).toFixed(5)}`;
}

function readOsrmWalkCache() {
  try {
    const raw = window.localStorage.getItem(LOCAL_OSRM_WALK_CACHE_KEY);
    if (!raw) return { order: [], paths: {} };
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object" || !parsed.paths || !Array.isArray(parsed.order)) {
      return { order: [], paths: {} };
    }
    return parsed;
  } catch (err) {
    return { order: [], paths: {} };
  }
}

function getCachedOsrmWalkPath(key) {
  if (!key) return null;
  const cache = readOsrmWalkCache();
  const coords = cache.paths[key];
  return Array.isArray(coords) && coords.length >= 2 ? coords : null;
}

function saveOsrmWalkPath(key, coords) {
  if (!key || !Array.isArray(coords) || coords.length < 2) return;
  try {
    const cache = readOsrmWalkCache();
    cache.paths[key] = coords;
    cache.order = cache.order.filter((k) => k !== key);
    cache.order.push(key);
    while (cache.order.length > MAX_CACHED_WALK_LEGS) {
      const oldest = cache.order.shift();
      if (oldest) delete cache.paths[oldest];
    }
    window.localStorage.setItem(LOCAL_OSRM_WALK_CACHE_KEY, JSON.stringify(cache));
  } catch (err) {
    // Ignore storage quota / privacy-mode errors silently
  }
}

async function fetchOsrmFootGeometry(ptA, ptB) {
  const key = buildWalkCacheKey(ptA, ptB);
  if (!key) return null;

  const cached = getCachedOsrmWalkPath(key);
  if (cached) return cached;

  if (!navigator.onLine) return null;

  // Skip negligible micro-walks (< ~5 meters)
  const dLat = Math.abs(Number(ptA[0]) - Number(ptB[0]));
  const dLon = Math.abs(Number(ptA[1]) - Number(ptB[1]));
  if (dLat < 0.00004 && dLon < 0.00004) return null;

  const url = `${OSRM_FOOT_BASE_URL}/${Number(ptA[1]).toFixed(6)},${Number(ptA[0]).toFixed(6)};${Number(ptB[1]).toFixed(6)},${Number(ptB[0]).toFixed(6)}?overview=full&geometries=geojson`;
  const controller = typeof AbortController !== "undefined" ? new AbortController() : null;
  const timerId = controller ? setTimeout(() => controller.abort(), OSRM_TIMEOUT_MS) : null;

  try {
    const resp = await fetch(url, controller ? { signal: controller.signal } : undefined);
    if (!resp || !resp.ok) return null;
    const data = await resp.json();
    const rawCoords =
      data &&
      data.code === "Ok" &&
      Array.isArray(data.routes) &&
      data.routes[0] &&
      data.routes[0].geometry &&
      Array.isArray(data.routes[0].geometry.coordinates)
        ? data.routes[0].geometry.coordinates
        : null;

    if (!rawCoords || rawCoords.length < 2) return null;
    // OSRM GeoJSON returns [lon, lat]; Leaflet expects [lat, lon]
    const leafletCoords = rawCoords
      .filter((p) => Array.isArray(p) && p.length >= 2)
      .map((p) => [Number(p[1]), Number(p[0])]);
    if (leafletCoords.length < 2) return null;

    saveOsrmWalkPath(key, leafletCoords);
    return leafletCoords;
  } catch (err) {
    // Silent fallback to straight dashed line on timeout / offline / CORS / network error
    return null;
  } finally {
    if (timerId) clearTimeout(timerId);
  }
}

function drawSelectedRoute(route) {
  routeLayer.clearLayers();
  state.drawRouteNonce += 1;
  const drawNonce = state.drawRouteNonce;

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
      const startPt = polyCoords[0];
      const endPt = polyCoords[polyCoords.length - 1];
      const cachedWalkCoords = getCachedOsrmWalkPath(buildWalkCacheKey(startPt, endPt));
      const initialCoords = cachedWalkCoords || polyCoords;
      if (cachedWalkCoords) {
        cachedWalkCoords.forEach((pt) => bounds.push(pt));
      }

      const walkPoly = L.polyline(initialCoords, {
        pane: "selectedRouteLinePane",
        color: "#111827",
        weight: route.is_walk_only ? 5.5 : 4.5,
        dashArray: "6, 8",
        opacity: 0.92,
      })
        .bindTooltip(`${walkTitle}: ${leg.distance_m} מ' (${leg.duration_min} דק')`)
        .addTo(routeLayer);

      // Fetch real pedestrian sidewalk geometry in parallel without blocking initial render
      if (!cachedWalkCoords) {
        fetchOsrmFootGeometry(startPt, endPt).then((pedCoords) => {
          if (
            pedCoords &&
            pedCoords.length >= 2 &&
            state.drawRouteNonce === drawNonce &&
            routeLayer.hasLayer(walkPoly)
          ) {
            walkPoly.setLatLngs(pedCoords);
          }
        });
      }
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
 * Interactive C Sorting Animation Modal (Mirrors sort_bus_lines.c Verbatim)
 * ============================================================================ */

const SORT_CRITERION_META = {
  duration: {
    algo: "quick_sort",
    algoBadge: "Quick Sort — C",
    labelHe: "זמן נסיעה (DURATION)",
    unit: "דק'",
  },
  distance: {
    algo: "quick_sort",
    algoBadge: "Quick Sort — C",
    labelHe: "מרחק (DISTANCE)",
    unit: "מ'",
  },
  frequency: {
    algo: "quick_sort",
    algoBadge: "Quick Sort — C",
    labelHe: "תדירות (FREQUENCY)",
    unit: "דק'",
  },
  name: {
    algo: "bubble_sort",
    algoBadge: "Bubble Sort — C",
    labelHe: "שם קו (NAME)",
    unit: "",
  },
};

const sortAnimState = {
  isOpen: false,
  isPlaying: false,
  speed: 1,
  timerId: null,
  steps: [],
  currentIndex: 0,
  criterion: "duration",
  algo: "quick_sort",
  maxVal: 1,
  minVal: 0,
};

function cStrcmp(a, b) {
  const s1 = String(a ?? "");
  const s2 = String(b ?? "");
  const len = Math.min(s1.length, s2.length);
  for (let idx = 0; idx < len; idx += 1) {
    const diff = s1.charCodeAt(idx) - s2.charCodeAt(idx);
    if (diff !== 0) return diff;
  }
  return s1.length - s2.length;
}

function cleanAnimLabel(raw) {
  return String(raw ?? "")
    .replace(/[\u2066\u2069]/g, "")
    .trim();
}

function recordQuickSortSteps(initialItems, unitLabel) {
  const arr = initialItems.map((it) => ({ ...it }));
  const n = arr.length;
  const steps = [];
  const finalized = new Set();
  let comparisons = 0;
  let swaps = 0;

  function pushStep(opts) {
    steps.push({
      items: arr.map((it) => ({ ...it })),
      range: opts.range || null,
      pivot: typeof opts.pivot === "number" ? opts.pivot : -1,
      iPtr: typeof opts.iPtr === "number" ? opts.iPtr : -1,
      jPtr: typeof opts.jPtr === "number" ? opts.jPtr : -1,
      lastPtr: -1,
      compare: opts.compare || [],
      swap: opts.swap || [],
      sorted: Array.from(finalized),
      comparisons,
      swaps,
      message: opts.message,
    });
  }

  pushStep({
    range: [0, n - 1],
    message: `מתחיל bus_quick_sort על ${n} פריטים (טווח אינדקסים 0..${n - 1}).`,
  });

  function partition(start, end) {
    const pivotIdx = end;
    const pivotItem = arr[pivotIdx];
    let i = start;

    pushStep({
      range: [start, end],
      pivot: pivotIdx,
      iPtr: i,
      message: `חלוקה (partition) על טווח [${start}..${end}]: ציר (pivot) = ${pivotItem.label} (${pivotItem.val} ${unitLabel}), מצביע i = ${i}.`,
    });

    for (let j = start; j < pivotIdx; j += 1) {
      comparisons += 1;
      const curItem = arr[j];
      const isSmaller = curItem.val < pivotItem.val;
      pushStep({
        range: [start, end],
        pivot: pivotIdx,
        iPtr: i,
        jPtr: j,
        compare: [j, pivotIdx],
        message: isSmaller
          ? `השוואה: ${curItem.label} (${curItem.val}) < ציר ${pivotItem.label} (${pivotItem.val}) — יוחלף אל מיקום i=${i}.`
          : `השוואה: ${curItem.label} (${curItem.val}) >= ציר ${pivotItem.label} (${pivotItem.val}) — נשאר בצד ימין.`,
      });

      if (isSmaller) {
        if (i !== j) {
          const tmp = arr[i];
          arr[i] = arr[j];
          arr[j] = tmp;
          swaps += 1;
          pushStep({
            range: [start, end],
            pivot: pivotIdx,
            iPtr: i,
            jPtr: j,
            swap: [i, j],
            message: `החלפה (swap): ${arr[i].label} ↔ ${arr[j].label} באינדקסים (${i}, ${j}), ולאחר מכן i++.`,
          });
        }
        i += 1;
      }
    }

    if (i !== pivotIdx) {
      const tmp = arr[i];
      arr[i] = arr[pivotIdx];
      arr[pivotIdx] = tmp;
      swaps += 1;
      pushStep({
        range: [start, end],
        pivot: i,
        iPtr: i,
        swap: [i, pivotIdx],
        message: `מיקום הציר (pivot): החלפת ${arr[i].label} למקומו הסופי באינדקס ${i}.`,
      });
    }

    finalized.add(i);
    pushStep({
      range: [start, end],
      pivot: i,
      message: `הציר ${arr[i].label} (${arr[i].val} ${unitLabel}) קובע במקומו הסופי באינדקס ${i}.`,
    });

    return i;
  }

  function quickSortRec(start, end) {
    if (start >= end) {
      if (start === end && start >= 0 && start < n) {
        finalized.add(start);
      }
      return;
    }
    const p = partition(start, end);
    if (p > start) {
      quickSortRec(start, p - 1);
    }
    if (p < end) {
      quickSortRec(p + 1, end);
    }
  }

  quickSortRec(0, n - 1);
  for (let idx = 0; idx < n; idx += 1) finalized.add(idx);
  pushStep({
    message: `המיון הסתיים! bus_quick_sort השלים ${comparisons} השוואות ו-${swaps} החלפות.`,
  });

  return steps;
}

function recordBubbleSortSteps(initialItems) {
  const arr = initialItems.map((it) => ({ ...it }));
  const n = arr.length;
  const steps = [];
  const finalized = new Set();
  let comparisons = 0;
  let swaps = 0;

  function pushStep(opts) {
    steps.push({
      items: arr.map((it) => ({ ...it })),
      range: opts.range || null,
      pivot: -1,
      iPtr: -1,
      jPtr: typeof opts.jPtr === "number" ? opts.jPtr : -1,
      lastPtr: typeof opts.lastPtr === "number" ? opts.lastPtr : -1,
      compare: opts.compare || [],
      swap: opts.swap || [],
      sorted: Array.from(finalized),
      comparisons,
      swaps,
      message: opts.message,
    });
  }

  pushStep({
    range: [0, n - 1],
    lastPtr: n - 1,
    message: `מתחיל bus_bubble_sort על ${n} קווים לפי strcmp(ptr->name, (ptr+1)->name).`,
  });

  for (let last = n - 1; last > 0; last -= 1) {
    for (let ptr = 0; ptr < last; ptr += 1) {
      comparisons += 1;
      const left = arr[ptr];
      const right = arr[ptr + 1];
      const needsSwap = cStrcmp(left.sortKey, right.sortKey) > 0;

      pushStep({
        range: [0, last],
        jPtr: ptr,
        lastPtr: last,
        compare: [ptr, ptr + 1],
        message: needsSwap
          ? `השוואה: strcmp("${left.sortKey}", "${right.sortKey}") > 0 — נדרשת החלפה.`
          : `השוואה: strcmp("${left.sortKey}", "${right.sortKey}") <= 0 — הסדר תקין.`,
      });

      if (needsSwap) {
        arr[ptr] = right;
        arr[ptr + 1] = left;
        swaps += 1;
        pushStep({
          range: [0, last],
          jPtr: ptr,
          lastPtr: last,
          swap: [ptr, ptr + 1],
          message: `החלפה (swap): ${arr[ptr].label} ↔ ${arr[ptr + 1].label} באינדקסים (${ptr}, ${ptr + 1}).`,
        });
      }
    }
    finalized.add(last);
    pushStep({
      range: [0, last - 1],
      lastPtr: last - 1,
      message: `סוף מעבר: הקו ${arr[last].label} התמקם סופית באינדקס ${last}.`,
    });
  }

  for (let idx = 0; idx < n; idx += 1) finalized.add(idx);
  pushStep({
    message: `המיון הסתיים! bus_bubble_sort השלים ${comparisons} השוואות ו-${swaps} החלפות.`,
  });

  return steps;
}

function buildAnimationItemsForTab(tabMode, criterion) {
  let rawItems = [];

  if (tabMode === "route") {
    const routes = Array.isArray(state.lastRoutes) ? state.lastRoutes.slice(0, MAX_ANIM_ITEMS) : [];
    rawItems = routes.map((r, idx) => {
      const label = r.is_walk_only
        ? "הליכה"
        : cleanAnimLabel((r.lines || []).join("→")) || `מסלול ${idx + 1}`;
      let val = Number(r.total_duration_min || 0);
      let displayVal = `${val} דק'`;
      if (criterion === "distance") {
        val = Number(r.total_walk_distance_m || 0);
        displayVal = `${val} מ'`;
      } else if (criterion === "frequency") {
        val = Number(r.bottleneck_frequency_min || 0);
        displayVal = `${val} דק'`;
      }
      return {
        label,
        sortKey: label.toLowerCase(),
        val,
        displayVal,
      };
    });
  } else if (tabMode === "nearby") {
    let sourceLines = [];
    if (state.nearbyView === "flat") {
      sourceLines = Array.isArray(state.nearbyFlatLines) ? state.nearbyFlatLines : [];
    } else {
      const activeGroups = (state.nearbyGroups || []).filter(
        (g) => state.nearbyEnabledStops[g.stop.stop_id] !== false
      );
      const expandedWithLines = activeGroups.find(
        (g) => !state.nearbyCollapsedStops[g.stop.stop_id] && Array.isArray(g.lines) && g.lines.length >= 2
      );
      const anyWithLines = activeGroups.find((g) => Array.isArray(g.lines) && g.lines.length >= 2);
      const chosenGroup = expandedWithLines || anyWithLines;
      if (chosenGroup) {
        sourceLines = chosenGroup.lines.map((ln) => ({
          ...ln,
          stop_walk_distance_m: chosenGroup.stop.user_walk_distance_m,
        }));
      } else {
        sourceLines = Array.isArray(state.nearbyFlatLines) ? state.nearbyFlatLines : [];
      }
    }

    rawItems = sourceLines.slice(0, MAX_ANIM_ITEMS).map((ln) => {
      const label = cleanAnimLabel(ln.display_name || ln.name);
      const sortKey = String(ln.name || label).toLowerCase();
      let val = Number(ln.duration || 0);
      let displayVal = `${val} דק'`;
      if (criterion === "distance") {
        val = Number(
          typeof ln.stop_walk_distance_m === "number" && state.nearbyView === "flat"
            ? ln.stop_walk_distance_m
            : ln.distance ?? ln.stop_walk_distance_m ?? 0
        );
        displayVal = `${val} מ'`;
      } else if (criterion === "frequency") {
        val = Number(ln.frequency || 0);
        displayVal = `${val} דק'`;
      } else if (criterion === "name") {
        displayVal = label;
      }
      return { label, sortKey, val, displayVal };
    });
  } else if (tabMode === "stop") {
    const stopLines = Array.isArray(state.lastStopLines)
      ? state.lastStopLines.slice(0, MAX_ANIM_ITEMS)
      : [];
    rawItems = stopLines.map((ln) => {
      const label = cleanAnimLabel(ln.display_name || ln.name);
      const sortKey = String(ln.name || label).toLowerCase();
      let val = Number(ln.duration || 0);
      let displayVal = `${val} דק'`;
      if (criterion === "distance") {
        val = Number(ln.distance || 0);
        displayVal = `${val} מ'`;
      } else if (criterion === "frequency") {
        val = Number(ln.frequency || 0);
        displayVal = `${val} דק'`;
      } else if (criterion === "name") {
        displayVal = label;
      }
      return { label, sortKey, val, displayVal };
    });
  }

  // Assign lexicographical rank heights for Bubble Sort (NAME) so bar heights clearly reflect ASCII order
  if (criterion === "name" && rawItems.length > 0) {
    const uniqueKeys = Array.from(new Set(rawItems.map((it) => it.sortKey))).sort(cStrcmp);
    const rankMap = new Map(uniqueKeys.map((k, idx) => [k, idx + 1]));
    rawItems.forEach((it) => {
      it.val = rankMap.get(it.sortKey) || 1;
    });
  }

  return rawItems;
}

function updateSortPlayButtonUi() {
  if (!els.btnSortPlay) return;
  els.btnSortPlay.textContent = sortAnimState.isPlaying ? "השהה" : "נגן";
}

function stopSortPlaybackTimer() {
  if (sortAnimState.timerId) {
    clearInterval(sortAnimState.timerId);
    sortAnimState.timerId = null;
  }
  sortAnimState.isPlaying = false;
  updateSortPlayButtonUi();
}

function startSortPlaybackTimer() {
  stopSortPlaybackTimer();
  if (!sortAnimState.isOpen || !sortAnimState.steps.length) return;
  if (sortAnimState.currentIndex >= sortAnimState.steps.length - 1) {
    sortAnimState.currentIndex = 0;
    renderSortAnimationStep();
  }
  sortAnimState.isPlaying = true;
  updateSortPlayButtonUi();

  const delayMs = Math.max(120, Math.round(700 / sortAnimState.speed));
  sortAnimState.timerId = setInterval(() => {
    if (sortAnimState.currentIndex < sortAnimState.steps.length - 1) {
      sortAnimState.currentIndex += 1;
      renderSortAnimationStep();
    } else {
      stopSortPlaybackTimer();
    }
  }, delayMs);
}

function renderSortAnimationStep() {
  if (!els.sortBarsStage || !sortAnimState.steps.length) return;
  const step = sortAnimState.steps[sortAnimState.currentIndex];
  const totalSteps = sortAnimState.steps.length;

  if (els.sortStatComparisons) els.sortStatComparisons.textContent = String(step.comparisons);
  if (els.sortStatSwaps) els.sortStatSwaps.textContent = String(step.swaps);
  if (els.sortStatStep) {
    els.sortStatStep.textContent = `${sortAnimState.currentIndex + 1} / ${totalSteps}`;
  }
  if (els.sortStepStatus) {
    els.sortStepStatus.textContent = step.message;
  }

  const compareSet = new Set(step.compare || []);
  const swapSet = new Set(step.swap || []);
  const sortedSet = new Set(step.sorted || []);
  const span = Math.max(1, sortAnimState.maxVal - sortAnimState.minVal);

  els.sortBarsStage.innerHTML = step.items
    .map((item, idx) => {
      const classes = ["sort-bar-col"];
      if (step.range && idx >= step.range[0] && idx <= step.range[1]) {
        classes.push("bar-in-range");
      }
      if (sortedSet.has(idx)) classes.push("bar-sorted");
      if (idx === step.pivot) classes.push("bar-pivot");
      if (compareSet.has(idx)) classes.push("bar-compare");
      if (swapSet.has(idx)) classes.push("bar-swap");

      const ratio =
        sortAnimState.maxVal === sortAnimState.minVal
          ? 0.65
          : (item.val - sortAnimState.minVal) / span;
      const heightPct = Math.round(22 + ratio * 78);

      const ptrTags = [];
      if (idx === step.pivot) ptrTags.push(`<span class="ptr-tag ptr-pivot">pivot</span>`);
      if (idx === step.iPtr) ptrTags.push(`<span class="ptr-tag ptr-i">i</span>`);
      if (idx === step.jPtr) {
        ptrTags.push(
          `<span class="ptr-tag ptr-j">${sortAnimState.algo === "bubble_sort" ? "ptr" : "j"}</span>`
        );
      }
      if (sortAnimState.algo === "bubble_sort" && idx === step.jPtr + 1 && step.jPtr >= 0) {
        ptrTags.push(`<span class="ptr-tag ptr-j">ptr+1</span>`);
      }
      if (idx === step.lastPtr) ptrTags.push(`<span class="ptr-tag ptr-last">last</span>`);

      return `
        <div class="${classes.join(" ")}">
          <div class="sort-bar-val">${escapeHtml(item.displayVal)}</div>
          <div class="sort-bar-track">
            <div class="sort-bar-fill" style="height: ${heightPct}%;"></div>
          </div>
          <div class="sort-bar-label" title="${escapeHtml(item.label)}">${escapeHtml(item.label)}</div>
          <div class="sort-bar-ptrs">${ptrTags.join("")}</div>
        </div>
      `;
    })
    .join("");
}

function openSortAnimationModal(tabMode, criterion) {
  if (!els.sortAnimModal) return;
  const items = buildAnimationItemsForTab(tabMode, criterion);
  if (items.length < 2) {
    showToast("אין מספיק פריטים להנפשת מיון (נדרשים לפחות 2 פריטים).", 2800);
    return;
  }

  const meta = SORT_CRITERION_META[criterion] || SORT_CRITERION_META.duration;
  const steps =
    meta.algo === "bubble_sort"
      ? recordBubbleSortSteps(items)
      : recordQuickSortSteps(items, meta.unit);

  const vals = items.map((it) => it.val);
  sortAnimState.criterion = criterion;
  sortAnimState.algo = meta.algo;
  sortAnimState.steps = steps;
  sortAnimState.currentIndex = 0;
  sortAnimState.minVal = Math.min(...vals);
  sortAnimState.maxVal = Math.max(...vals);
  sortAnimState.isOpen = true;

  if (els.sortModalAlgoBadge) els.sortModalAlgoBadge.textContent = meta.algoBadge;
  if (els.sortModalCriterion) els.sortModalCriterion.textContent = `מיון לפי ${meta.labelHe}`;

  els.sortAnimModal.classList.remove("hidden");
  renderSortAnimationStep();
  startSortPlaybackTimer();
}

function closeSortAnimationModal() {
  stopSortPlaybackTimer();
  sortAnimState.isOpen = false;
  if (els.sortAnimModal) {
    els.sortAnimModal.classList.add("hidden");
  }
}

function updateSortAnimToggleUi() {
  if (!els.btnSortAnimToggle) return;
  els.btnSortAnimToggle.classList.toggle("anim-on", state.sortAnimEnabled);
  els.btnSortAnimToggle.classList.toggle("anim-off", !state.sortAnimEnabled);
  els.btnSortAnimToggle.setAttribute("aria-pressed", String(state.sortAnimEnabled));
  // Fixed label text: NEVER changes between ON and OFF
  els.btnSortAnimToggle.textContent = "הנפשה";
}

/* ============================================================================
 * Event Wiring
 * ============================================================================ */

if (els.btnSortAnimToggle) {
  updateSortAnimToggleUi();
  els.btnSortAnimToggle.addEventListener("click", () => {
    state.sortAnimEnabled = !state.sortAnimEnabled;
    updateSortAnimToggleUi();
  });
}

if (els.btnSortModalClose) {
  els.btnSortModalClose.addEventListener("click", closeSortAnimationModal);
}

if (els.sortAnimModal) {
  els.sortAnimModal.addEventListener("click", (evt) => {
    if (evt.target === els.sortAnimModal) {
      closeSortAnimationModal();
    }
  });
}

document.addEventListener("keydown", (evt) => {
  if (evt.key === "Escape" && sortAnimState.isOpen) {
    closeSortAnimationModal();
  }
});

if (els.btnSortPlay) {
  els.btnSortPlay.addEventListener("click", () => {
    if (sortAnimState.isPlaying) {
      stopSortPlaybackTimer();
    } else {
      startSortPlaybackTimer();
    }
  });
}

if (els.btnSortPrev) {
  els.btnSortPrev.addEventListener("click", () => {
    stopSortPlaybackTimer();
    if (sortAnimState.currentIndex > 0) {
      sortAnimState.currentIndex -= 1;
      renderSortAnimationStep();
    }
  });
}

if (els.btnSortNext) {
  els.btnSortNext.addEventListener("click", () => {
    stopSortPlaybackTimer();
    if (sortAnimState.currentIndex < sortAnimState.steps.length - 1) {
      sortAnimState.currentIndex += 1;
      renderSortAnimationStep();
    }
  });
}

if (els.btnSortReplay) {
  els.btnSortReplay.addEventListener("click", () => {
    sortAnimState.currentIndex = 0;
    renderSortAnimationStep();
    startSortPlaybackTimer();
  });
}

if (els.sortSpeedSlider) {
  els.sortSpeedSlider.addEventListener("input", () => {
    const rawSpeed = Number(els.sortSpeedSlider.value);
    const clampedSpeed = Math.min(4, Math.max(0.5, Number.isFinite(rawSpeed) ? rawSpeed : 1));
    sortAnimState.speed = clampedSpeed;
    if (els.sortSpeedLabel) {
      els.sortSpeedLabel.textContent = `${clampedSpeed}x`;
    }
    if (sortAnimState.isPlaying) {
      startSortPlaybackTimer();
    }
  });
}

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
    const criterion = btn.getAttribute("data-sort");
    state.routeSort = criterion;
    if (state.sortAnimEnabled) {
      openSortAnimationModal("route", criterion);
    }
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
    const criterion = btn.getAttribute("data-sort");
    state.nearbySort = criterion;
    if (state.sortAnimEnabled) {
      openSortAnimationModal("nearby", criterion);
    }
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
    const criterion = btn.getAttribute("data-sort");
    state.stopSort = criterion;
    if (state.sortAnimEnabled) {
      openSortAnimationModal("stop", criterion);
    }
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
    state.customOrigin = { lat, lon: lng, label: resolveNearbyGeneralLabel(lat, lng) };
    populateRouteSelects();
    els.originSelect.value = "custom";
  } else if (activePick === "dest") {
    state.customDest = { lat, lon: lng, label: resolveNearbyGeneralLabel(lat, lng) };
    populateRouteSelects();
    els.destSelect.value = "custom";
  }
  renderUserMarker();
  switchMode("route");
});

/* ============================================================================
 * Zero-Dependency First-Visit Interactive Guided Tour (6 Panel Steps)
 * ============================================================================ */

const GUIDED_TOUR_STEPS = [
  {
    getTarget: () => document.getElementById("mode-tabs-nav"),
    title: "פאנל הטאבים (מסלול / קווים / תחנה)",
    body: "שלוש תצוגות עיקריות: \"מסלול\" לתכנון נסיעה מלא ממוצא ליעד על המפה, \"קווים\" להצגת כל התחנות והקווים ברדיוס 500 מ' מהמיקום שבחרת, ו\"תחנה\" לבדיקת כל הקווים והזמנים בתחנה בודדת.",
  },
  {
    getTarget: () => els.demoModeBar,
    getSecondaryHighlight: () => els.sourceStatusPill,
    title: "זמן אמת / לא מקוון והסמן העליון",
    body: "מכאן עוברים בין \"זמן אמת\" לבין \"לא מקוון / שיבוש GPS\" (הפועל על מטמון C מקומי). שים לב לסמן המצב בראש הכותרת: ירוק מציין מצב זמן אמת לפי לו\"ז GTFS, ואדום מציין מצב לא מקוון — והוא מתעדכן אוטומטית אם החיבור לאינטרנט מתנתק.",
  },
  {
    revealOfflineSlotBar: true,
    getTarget: () => els.offlineSlotBar,
    title: "פרופיל היסטורי (יום ושעה ללא אינטרנט)",
    body: "מה הבחירה מייצגת: בחירת יום בשבוע (ראשון–שישי) וחלון זמן (בוקר / צהריים / ערב) כפרופיל תנועה היסטורי, לחישוב זמני נסיעה ותדירויות מותאמות גם בלי אינטרנט. איך זה נראה תחת כל קו: מתחת לכל כרטיס קו או מסלול מוצגים התדירות (כל X דק'), זמן הנסיעה המעודכן ותגית ההיסטוריה המותאמת לפרופיל שבחרת.",
  },
  {
    ensureMode: "route",
    getTarget: () =>
      document.getElementById("route-history-wrap") ||
      document.getElementById("panel-route"),
    title: "תכנון מסלול, מפה והיסטוריה ל-Offline",
    body: "לחיצה על כל כרטיס מסלול מציגה אותו על המפה ושומרת את כל אפשרויות הנסיעה שלו ב\"היסטוריית מסלולים\" (Top 10 לפי מספר לחיצות, עם אפשרות הסרה לכל פריט) — כך שתוכל לפתוח אותם מיידית גם במצב \"לא מקוון / שיבוש GPS\".",
  },
  {
    getTarget: () => {
      if (state.mode === "nearby") return els.nearbySortBar;
      if (state.mode === "stop") return els.stopSortBar;
      return els.routeSortBar;
    },
    title: "פאנל המיון — 100% מנוע C",
    body: "כל המיון של המסלולים, התחנות והקווים (זמן נסיעה, מרחק, תדירות ושם קו) מתבצע ישירות בספריית ה-C המקומפלת (libbus.so): אלגוריתם Quick Sort למדדים מספריים ו-Bubble Sort למיון לפי שם קו.",
  },
  {
    getTarget: () => els.btnSortAnimToggle,
    title: 'כפתור "הנפשה" — ויזואליזציית מיון',
    body: 'הפעלת כפתור "הנפשה" (צבע ירוק) פותחת חלון הנפשה אינטראקטיבי צעד-אחר-צעד של אלגוריתם המיון ב-C (Quick Sort או Bubble Sort) על הנתונים שעל המסך בכל לחיצה על כפתור מיון.',
  },
];

const tourState = {
  isOpen: false,
  stepIndex: 0,
  tempRevealedSlotBar: false,
  secondaryHighlightEl: null,
};

function cleanupTourTemporaryState() {
  if (tourState.tempRevealedSlotBar && els.offlineSlotBar) {
    if (state.appMode !== "offline") {
      els.offlineSlotBar.classList.add("hidden");
    }
    tourState.tempRevealedSlotBar = false;
  }
  if (tourState.secondaryHighlightEl) {
    tourState.secondaryHighlightEl.classList.remove("tour-secondary-highlight");
    tourState.secondaryHighlightEl = null;
  }
}

function hasSeenGuidedTour() {
  try {
    return window.localStorage.getItem(LOCAL_TOUR_SEEN_KEY) === "1";
  } catch (err) {
    return false;
  }
}

function markGuidedTourSeen() {
  try {
    window.localStorage.setItem(LOCAL_TOUR_SEEN_KEY, "1");
  } catch (err) {
    // Ignore storage restrictions
  }
}

function isElementVisibleForTour(el) {
  if (!el || typeof el.getBoundingClientRect !== "function") return false;
  const rect = el.getBoundingClientRect();
  return rect.width > 4 && rect.height > 4;
}

function positionGuidedTourOverlay(targetEl) {
  if (!els.guidedTourCard || !els.guidedTourSpotlight || !els.guidedTourBackdrop) return;

  const vw = window.innerWidth;
  const vh = window.innerHeight;
  const cardRect = els.guidedTourCard.getBoundingClientRect();
  const cardW = cardRect.width || Math.min(355, vw - 24);
  const cardH = cardRect.height || 180;
  const margin = 12;

  if (!isElementVisibleForTour(targetEl)) {
    els.guidedTourSpotlight.classList.add("hidden");
    els.guidedTourBackdrop.classList.remove("spotlight-active");
    els.guidedTourCard.style.top = `${Math.max(margin, Math.round((vh - cardH) / 2))}px`;
    els.guidedTourCard.style.left = `${Math.max(margin, Math.round((vw - cardW) / 2))}px`;
    return;
  }

  const rect = targetEl.getBoundingClientRect();
  const pad = 5;
  const spotTop = Math.max(4, Math.round(rect.top - pad));
  const spotLeft = Math.max(4, Math.round(rect.left - pad));
  const spotW = Math.min(vw - spotLeft - 4, Math.round(rect.width + pad * 2));
  const spotH = Math.min(vh - spotTop - 4, Math.round(rect.height + pad * 2));

  els.guidedTourSpotlight.style.top = `${spotTop}px`;
  els.guidedTourSpotlight.style.left = `${spotLeft}px`;
  els.guidedTourSpotlight.style.width = `${spotW}px`;
  els.guidedTourSpotlight.style.height = `${spotH}px`;
  els.guidedTourSpotlight.classList.remove("hidden");
  els.guidedTourBackdrop.classList.add("spotlight-active");

  let top;
  let left;
  // On desktop RTL, sidebar sits on the right; place tooltip cleanly to its left over the map
  if (vw > 900 && spotLeft >= cardW + 24) {
    left = spotLeft - cardW - 16;
    top = spotTop;
  } else if (spotTop + spotH + cardH + 20 <= vh) {
    // Below target
    top = spotTop + spotH + 12;
    left = Math.min(vw - cardW - margin, Math.max(margin, spotLeft + spotW - cardW));
  } else if (spotTop - cardH - 20 >= margin) {
    // Above target
    top = spotTop - cardH - 12;
    left = Math.min(vw - cardW - margin, Math.max(margin, spotLeft + spotW - cardW));
  } else {
    // Fallback center
    top = Math.round((vh - cardH) / 2);
    left = Math.round((vw - cardW) / 2);
  }

  top = Math.min(vh - cardH - margin, Math.max(margin, Math.round(top)));
  left = Math.min(vw - cardW - margin, Math.max(margin, Math.round(left)));
  els.guidedTourCard.style.top = `${top}px`;
  els.guidedTourCard.style.left = `${left}px`;
}

function renderGuidedTourStep() {
  if (!tourState.isOpen || !els.guidedTourRoot) return;
  const step = GUIDED_TOUR_STEPS[tourState.stepIndex];
  if (!step) return;

  cleanupTourTemporaryState();

  if (step.ensureMode && state.mode !== step.ensureMode) {
    switchMode(step.ensureMode);
  }

  if (step.revealOfflineSlotBar && els.offlineSlotBar && els.offlineSlotBar.classList.contains("hidden")) {
    els.offlineSlotBar.classList.remove("hidden");
    tourState.tempRevealedSlotBar = true;
  }

  if (typeof step.getSecondaryHighlight === "function") {
    const secEl = step.getSecondaryHighlight();
    if (secEl) {
      secEl.classList.add("tour-secondary-highlight");
      tourState.secondaryHighlightEl = secEl;
    }
  }

  const total = GUIDED_TOUR_STEPS.length;
  if (els.tourStepTitle) els.tourStepTitle.textContent = step.title;
  if (els.tourStepBody) els.tourStepBody.textContent = step.body;
  if (els.tourStepCounter) els.tourStepCounter.textContent = `${tourState.stepIndex + 1} / ${total}`;
  if (els.btnTourPrev) els.btnTourPrev.disabled = tourState.stepIndex === 0;
  if (els.btnTourNext) {
    els.btnTourNext.textContent = tourState.stepIndex === total - 1 ? "סיום" : "הבא";
  }

  const targetEl = typeof step.getTarget === "function" ? step.getTarget() : null;
  if (targetEl && typeof targetEl.scrollIntoView === "function") {
    try {
      targetEl.scrollIntoView({ block: "nearest", inline: "nearest" });
    } catch (err) {
      // Ignore unsupported scrollIntoView options
    }
  }

  // Defer one frame so card height reflects updated text before clamping position
  window.requestAnimationFrame(() => {
    if (tourState.isOpen) {
      positionGuidedTourOverlay(targetEl);
    }
  });
}

function startGuidedTour(stepIdx = 0) {
  if (!els.guidedTourRoot) return;
  tourState.isOpen = true;
  tourState.stepIndex = Math.max(0, Math.min(GUIDED_TOUR_STEPS.length - 1, stepIdx));
  els.guidedTourRoot.classList.remove("hidden");
  els.guidedTourRoot.setAttribute("aria-hidden", "false");
  renderGuidedTourStep();
}

function closeGuidedTour() {
  cleanupTourTemporaryState();
  tourState.isOpen = false;
  markGuidedTourSeen();
  if (els.guidedTourRoot) {
    els.guidedTourRoot.classList.add("hidden");
    els.guidedTourRoot.setAttribute("aria-hidden", "true");
  }
  if (els.guidedTourSpotlight) {
    els.guidedTourSpotlight.classList.add("hidden");
  }
}

if (els.btnStartTour) {
  els.btnStartTour.addEventListener("click", () => startGuidedTour(0));
}

if (els.btnTourSkip) {
  els.btnTourSkip.addEventListener("click", closeGuidedTour);
}

if (els.guidedTourBackdrop) {
  els.guidedTourBackdrop.addEventListener("click", closeGuidedTour);
}

if (els.btnTourPrev) {
  els.btnTourPrev.addEventListener("click", () => {
    if (tourState.stepIndex > 0) {
      tourState.stepIndex -= 1;
      renderGuidedTourStep();
    }
  });
}

if (els.btnTourNext) {
  els.btnTourNext.addEventListener("click", () => {
    if (tourState.stepIndex < GUIDED_TOUR_STEPS.length - 1) {
      tourState.stepIndex += 1;
      renderGuidedTourStep();
    } else {
      closeGuidedTour();
    }
  });
}

document.addEventListener("keydown", (evt) => {
  if (evt.key === "Escape" && tourState.isOpen) {
    closeGuidedTour();
  }
});

window.addEventListener("resize", () => {
  if (tourState.isOpen) {
    const step = GUIDED_TOUR_STEPS[tourState.stepIndex];
    const targetEl = step && typeof step.getTarget === "function" ? step.getTarget() : null;
    positionGuidedTourOverlay(targetEl);
  }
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

  if (!hasSeenGuidedTour()) {
    setTimeout(() => {
      if (!sortAnimState.isOpen && !tourState.isOpen) {
        startGuidedTour(0);
      }
    }, 450);
  }
})();
