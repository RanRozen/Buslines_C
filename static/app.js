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

const LOCAL_HISTORY_STORAGE_KEY = "givat_ram_route_history_v1";

const OPERATOR_HE = {
  Egged: "אגד",
  Extra: "אקסטרה ירושלים",
  Superbus: "סופרבוס",
  Tnufa: "תנופה",
};

const state = {
  mode: "route", // "route" | "nearby" | "stop"
  appMode: "live", // "live" | "offline" | "gps_disruption"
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

  toastTimer: null,
};

const map = L.map("map").setView([CAMPUS_CENTER.lat, CAMPUS_CENTER.lon], 15);
L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
  maxZoom: 19,
  attribution: "&copy; OpenStreetMap contributors",
}).addTo(map);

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
  btnFindRoutes: document.getElementById("btn-find-routes"),
  routeHistoryWrap: document.getElementById("route-history-wrap"),
  btnToggleHistory: document.getElementById("btn-toggle-history"),
  historyCount: document.getElementById("history-count"),
  historyList: document.getElementById("history-list"),
  routeResults: document.getElementById("route-results"),

  // Tab 2: קווים
  nearbySortBar: document.getElementById("nearby-sort-bar"),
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
  if (state.appMode === "offline" || state.appMode === "gps_disruption" || !navigator.onLine) {
    return "offline";
  }
  return "live";
}

function appendStage2QueryParams(params) {
  params.set("mode", getApiModeParam());
  if (state.histDay) params.set("hist_day", state.histDay);
  if (state.histPeriod) params.set("hist_period", state.histPeriod);
}

function updateSourceStatusPill(dataStatus) {
  els.sourceStatusPill.classList.remove("source-offline", "source-gps-alert");
  if (state.appMode === "gps_disruption") {
    els.sourceStatusPill.textContent = "שיבוש GPS • מטמון C";
    els.sourceStatusPill.classList.add("source-gps-alert");
    els.sourceStatusPill.title = "זוהה שיבוש GPS מחוץ לירושלים — מציג נתונים ממטמון C והיסטוריה";
    els.offlineSlotBar.classList.remove("hidden");
    return;
  }

  const src = dataStatus && dataStatus.source ? dataStatus.source : getApiModeParam();
  if (src === "live") {
    els.sourceStatusPill.textContent = "זמן אמת";
    els.sourceStatusPill.title = `נתוני זמן אמת (${(dataStatus && dataStatus.reason) || "ok"})`;
    els.offlineSlotBar.classList.toggle("hidden", state.appMode === "live");
  } else {
    const slot = dataStatus && dataStatus.historical_slot;
    const slotTxt = slot ? `${slot.day_he} ${slot.period_in_he}` : "היסטוריה";
    els.sourceStatusPill.textContent = `לא מקוון • מטמון C`;
    els.sourceStatusPill.classList.add("source-offline");
    els.sourceStatusPill.title = `מקור: ${src} (${(dataStatus && dataStatus.reason) || "offline"}) | ${slotTxt}`;
    els.offlineSlotBar.classList.remove("hidden");
  }
}

function setAppDemoMode(nextMode) {
  state.appMode = nextMode;
  els.demoModeBar.querySelectorAll(".demo-mode-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.getAttribute("data-demo-mode") === nextMode);
  });
  els.offlineSlotBar.classList.toggle("hidden", nextMode === "live");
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
  setAppDemoMode("gps_disruption");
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

async function refreshRouteHistory() {
  try {
    const resp = await fetch("/api/history");
    if (resp.ok) {
      const data = await resp.json();
      state.routeHistory = data.history || [];
      writeLocalHistoryMirror(state.routeHistory);
      renderRouteHistory();
      return;
    }
  } catch (err) {
    // Fall back to localStorage mirror when offline
  }
  state.routeHistory = readLocalHistoryMirror();
  renderRouteHistory();
}

function renderRouteHistory() {
  els.historyCount.textContent = String(state.routeHistory.length);
  if (!state.routeHistory.length) {
    els.historyList.innerHTML = `<div style="font-size:0.72rem;color:#64748b;padding:4px;">אין עדיין מסלולים שמורים בהיסטוריה.</div>`;
    return;
  }

  els.historyList.innerHTML = state.routeHistory
    .map((entry, idx) => {
      const oLabel = localizePlaceName(entry.origin.label, entry.origin.stop_id);
      const dLabel = localizePlaceName(entry.destination.label, entry.destination.stop_id);
      const top = entry.top_summary;
      const summary = top
        ? top.is_walk_only
          ? `הליכה (${top.total_duration_min}\u00A0דק')`
          : `קו ${escapeHtml(top.lines.join(" ← "))} (${top.total_duration_min}\u00A0דק')`
        : "";
      return `
        <button type="button" class="history-item-btn" data-hist-idx="${idx}">
          <span>${escapeHtml(oLabel)} &larr; ${escapeHtml(dLabel)}</span>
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

      if (entry.origin.stop_id) {
        state.customOrigin = null;
        populateRouteSelects();
        els.originSelect.value = `stop:${entry.origin.stop_id}`;
      } else {
        state.customOrigin = {
          lat: entry.origin.lat,
          lon: entry.origin.lon,
          label: localizePlaceName(entry.origin.label),
        };
        populateRouteSelects();
        els.originSelect.value = "custom";
      }

      if (entry.destination.stop_id) {
        state.customDest = null;
        populateRouteSelects();
        els.destSelect.value = `stop:${entry.destination.stop_id}`;
      } else {
        state.customDest = {
          lat: entry.destination.lat,
          lon: entry.destination.lon,
          label: localizePlaceName(entry.destination.label),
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

      renderUserMarker();
      loadRoutes(false);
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

async function fetchStops() {
  const params = new URLSearchParams();
  if (state.userLocation) {
    params.set("lat", state.userLocation.lat);
    params.set("lon", state.userLocation.lon);
  }
  const url = params.toString() ? `/api/stops?${params}` : "/api/stops";
  const resp = await fetch(url);
  const data = await resp.json();

  state.stops = data.stops || [];
  state.stopsById = {};
  state.stopsByNameEn = {};
  state.nearestStopId = data.nearest_stop_id;

  state.stops.forEach((s) => {
    state.stopsById[s.stop_id] = s;
    if (s.name_en) {
      state.stopsByNameEn[s.name_en] = getStopNameHe(s);
    }
  });

  populateRouteSelects();
  updateViewportStopDropdown();
  renderStopMarkers();
}

function populateRouteSelects() {
  const prevOrigin = els.originSelect.value || "gps";
  const prevDest = els.destSelect.value || "stop:1953";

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
    const centerOpt = document.createElement("option");
    centerOpt.value = "campus";
    centerOpt.textContent = CAMPUS_CENTER.label;
    selectEl.appendChild(centerOpt);

    state.stops.forEach((stop) => {
      const opt = document.createElement("option");
      opt.value = `stop:${stop.stop_id}`;
      opt.textContent = `תחנה ${stop.stop_id} — ${getStopNameHe(stop)}`;
      selectEl.appendChild(opt);
    });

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
    } else {
      let radius = 7;
      let fillColor = "#0f766e";
      let fillOpacity = 0.9;
      let weight = 2;

      if (isNearbyMode) {
        fillColor = "#94a3b8";
        radius = 5;
        fillOpacity = 0.45;
        weight = 1.5;
      } else if (state.mode === "stop") {
        radius = isSelected ? 10 : 7;
        fillColor = isSelected ? "#ea580c" : isNearest ? "#1D4ED8" : "#0f766e";
      } else {
        radius = isNearest ? 8 : 6.5;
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

    marker.bindTooltip(
      `<strong>תחנה ${escapeHtml(stop.stop_id)}</strong><br>${escapeHtml(getStopNameHe(stop))}<br>קווים: <span dir="ltr">${escapeHtml(stop.lines.join(", "))}</span>`,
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
        els.originSelect.value = `stop:${stop.stop_id}`;
        setMapPickMode(null);
        switchMode("route");
        return;
      }
      if (state.mapPickMode === "dest") {
        state.customDest = null;
        els.destSelect.value = `stop:${stop.stop_id}`;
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
    els.nearbyResults.innerHTML = `<div class="empty-state">שגיאת תקשורת בטעינת הקווים הקרובים.</div>`;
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

  state.nearbyGroups.forEach((group) => {
    const sid = group.stop.stop_id;
    state.nearbyColorByStopId[sid] = group.color;
    // Preserve previous toggle state if the stop was already present; default ON
    nextEnabled[sid] =
      Object.prototype.hasOwnProperty.call(state.nearbyEnabledStops, sid)
        ? state.nearbyEnabledStops[sid]
        : true;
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
  console.info("[C Engine | Nearby 5 Stops]", {
    c_function: data.c_function,
    view: state.nearbyView,
    sort_by: data.sort_by,
    stops_count: data.stops_count,
    flat_lines_count: state.nearbyFlatLines.length,
    walk_reference: data.walk_reference,
    elapsed_ms: elapsedMs,
  });
  updateCEnginePill(
    data.c_function,
    `${data.stops_count} תחנות קרובות (${state.nearbyView === "flat" ? "רשימה מאוחדת" : "קיבוץ לפי תחנה"}) לפי ${data.sort_by}`
  );
  updateSourceStatusPill(data.data_status);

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
            <span class="line-badge" style="background: ${escapeHtml(item.stop_color)};">${escapeHtml(item.name)}</span>
            <span class="compact-line-op">${escapeHtml(localizeOperator(item.operator))}</span>
          </div>
          <div class="compact-line-metrics">
            <span class="metric-chip">${item.duration}\u00A0דק'</span>
            <span class="metric-chip">${formatMetersHe(item.stop_walk_distance_m)}</span>
            <span class="metric-chip">כל ${item.frequency}\u00A0דק'</span>
          </div>
        </div>
        <div class="flat-stop-meta">
          <span class="color-dot" style="background: ${escapeHtml(item.stop_color)}; width:7px; height:7px;"></span>
          <span>${escapeHtml(item.stop_name_he || item.stop_name_en)} • תחנה ${escapeHtml(item.stop_id)} • ${formatMetersHe(item.stop_walk_distance_m)}</span>
        </div>
        ${item.historical_badge_he ? `<div class="hist-micro-badge">${escapeHtml(item.historical_badge_he)}</div>` : ""}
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
              <span class="line-badge" style="background: ${escapeHtml(group.color)};">${escapeHtml(line.name)}</span>
              <span class="compact-line-op">${escapeHtml(localizeOperator(line.operator))}</span>
            </div>
            <div class="compact-line-metrics">
              <span class="metric-chip">${line.duration}\u00A0דק'</span>
              <span class="metric-chip">${formatMetersHe(line.distance)}</span>
              <span class="metric-chip">כל ${line.frequency}\u00A0דק'</span>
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
          <div class="inline-row">
            <span class="line-badge">${escapeHtml(line.name)}</span>
            <strong>${escapeHtml(localizeOperator(line.operator))}</strong>
          </div>
          <span class="pill pill-direct">${line.duration} דק'</span>
        </div>
        <div class="metrics-row">
          <span class="metric-chip">זמן: ${line.duration} דק'</span>
          <span class="metric-chip">מרחק קו: ${line.distance} מ'</span>
          <span class="metric-chip">כל ${line.frequency} דק'</span>
        </div>
        <div class="card-meta" dir="ltr" style="text-align:right;">
          ${escapeHtml(line.origin)} &rarr; ${escapeHtml(line.destination)}
        </div>
        ${line.historical_badge_he ? `<div class="hist-micro-badge">${escapeHtml(line.historical_badge_he)}</div>` : ""}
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
  if (selectVal === "campus") {
    return {
      originOrDest: "coords",
      lat: CAMPUS_CENTER.lat,
      lon: CAMPUS_CENTER.lon,
      label: CAMPUS_CENTER.label,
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
    return `קו ${escapeHtml(leg.line)} (${mins} דק')`;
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

  if (leg.type === "wait") {
    if (waitIndex > 1) {
      return `החלפה בתחנת ${escapeHtml(fromHe)} — המתנה לקו ${escapeHtml(leg.line)}`;
    }
    return `המתנה לקו ${escapeHtml(leg.line)} בתחנת ${escapeHtml(fromHe)}`;
  }

  return `נסיעה בקו ${escapeHtml(leg.line)} (${escapeHtml(fromHe)} &larr; ${escapeHtml(toHe)}, ${leg.stop_count} תחנות, כל ${leg.frequency_min} דק')`;
}

async function loadRoutes(saveToHistory = true) {
  const origin = resolvePointSelection(els.originSelect.value, state.customOrigin, "מוצא");
  const dest = resolvePointSelection(els.destSelect.value, state.customDest, "יעד");

  const t0 = performance.now();
  const params = new URLSearchParams({
    sort: state.routeSort,
    save_history: saveToHistory ? "1" : "0",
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

  let resp;
  let data;
  try {
    resp = await fetch(`/api/routes?${params}`);
    data = await resp.json();
  } catch (err) {
    els.routeResults.innerHTML = `<div class="empty-state">שגיאת תקשורת בחישוב המסלולים.</div>`;
    return;
  }

  if (!resp.ok) {
    els.routeResults.innerHTML = `<div class="empty-state">לא ניתן לחשב מסלולים: ${escapeHtml(data.error || "שגיאה בבקשה")}</div>`;
    return;
  }

  const elapsedMs = Number((performance.now() - t0).toFixed(1));
  state.lastRoutes = data.routes || [];
  console.info("[C Engine | Route Planner]", {
    c_function: data.c_function,
    sort_by: data.sort_by,
    total_candidates_ranked: data.total_candidates_ranked,
    displayed_routes: state.lastRoutes.length,
    direct_walk_distance_m: data.direct_walk_distance_m,
    elapsed_ms: elapsedMs,
  });
  updateCEnginePill(
    data.c_function,
    `דורגו ${data.total_candidates_ranked} מסלולים לפי ${data.sort_by} (מוצגים ${state.lastRoutes.length})`
  );
  updateSourceStatusPill(data.data_status);
  if (saveToHistory) {
    refreshRouteHistory();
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
          .map((ln, i) => `<span class="line-badge ${i > 0 ? "line-badge-alt" : ""}">${escapeHtml(ln)}</span>`)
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
          if (leg.type === "bus") {
            busLegIdx += 1;
            cls = busLegIdx === 1 ? "leg-bus" : "leg-bus-2";
          } else if (leg.type === "wait") {
            waitIdx += 1;
          }

          const detail = describeLegHebrew(leg, waitIdx);
          const stat =
            leg.type === "walk"
              ? `${leg.duration_min} דק' (${leg.distance_m} מ')`
              : `${leg.duration_min} דק'`;

          return `<div class="leg-item ${cls}"><span>${detail}</span><span class="leg-stat">${stat}</span></div>`;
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
      }
    });
  });
}

function drawSelectedRoute(route) {
  routeLayer.clearLayers();
  const bounds = [];
  let busCount = 0;

  route.legs.forEach((leg) => {
    if (!leg.coords || leg.coords.length < 2) return;
    leg.coords.forEach((pt) => bounds.push(pt));

    if (leg.type === "walk") {
      const walkTitle =
        leg.label === "Direct walk"
          ? "הליכה בלבד"
          : leg.label === "Transfer walk"
          ? "הליכת החלפה"
          : "הליכה";
      L.polyline(leg.coords, {
        color: "#475569",
        weight: route.is_walk_only ? 5 : 4,
        dashArray: "6, 8",
        opacity: 0.92,
      })
        .bindTooltip(`${walkTitle}: ${leg.distance_m} מ' (${leg.duration_min} דק')`)
        .addTo(routeLayer);
    } else if (leg.type === "bus") {
      busCount += 1;
      const color = busCount === 1 ? "#0f766e" : "#ea580c";
      L.polyline(leg.coords, {
        color,
        weight: 6,
        opacity: 0.92,
      })
        .bindTooltip(`קו ${escapeHtml(leg.line)}: ${leg.duration_min} דק' (כל ${leg.frequency_min} דק')`)
        .addTo(routeLayer);
    }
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

els.btnFindRoutes.addEventListener("click", () => loadRoutes());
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

/* Tab 3 events */
els.stopSearchInput.addEventListener("input", () => {
  state.stopSearchQuery = els.stopSearchInput.value;
  updateViewportStopDropdown();
  if (els.stopSelect.value && els.stopSelect.value !== state.selectedStopId) {
    state.selectedStopId = els.stopSelect.value;
    renderStopMarkers();
    loadStopLines();
  }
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

/* Map viewport sync for Tab 3 dropdown */
map.on("moveend zoomend", () => {
  if (state.stops.length > 0) {
    updateViewportStopDropdown();
  }
});

/* Location toolbar & map click */
els.btnManualLoc.addEventListener("click", () => setMapPickMode("user_location"));
els.btnPickOrigin.addEventListener("click", () => setMapPickMode("origin"));
els.btnPickDest.addEventListener("click", () => setMapPickMode("dest"));

/* Stage 2 Demo Mode & Historical Slot Controls */
els.demoModeBar.querySelectorAll(".demo-mode-btn").forEach((btn) => {
  btn.addEventListener("click", async () => {
    const nextMode = btn.getAttribute("data-demo-mode");
    if (nextMode === "gps_disruption") {
      await handleGpsDisruptionFallback(SPOOFED_DEMO_GPS.lat, SPOOFED_DEMO_GPS.lon);
      return;
    }
    setAppDemoMode(nextMode);
    if (nextMode === "offline") {
      showToast("מצב לא מקוון פעיל — נטען פרופיל היסטורי מתוך מטמון C.", 3000);
    } else {
      showToast("מצב זמן אמת פעיל (עם גיבוי אוטומטי למטמון C בעת תקלה).", 2800);
    }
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
  setAppDemoMode("offline");
  showToast("החיבור לאינטרנט נותק — עובר אוטומטית למצב לא מקוון ומטמון C.", 4500);
  reloadActiveTab();
});

window.addEventListener("online", () => {
  if (state.appMode === "offline") {
    showToast("החיבור לרשת חזר — ניתן לחזור למצב 'זמן אמת' בסרגל העליון.", 3500);
  }
});

els.btnGps.addEventListener("click", () => {
  if (!navigator.geolocation) {
    showToast("הדפדפן אינו תומך באיתור מיקום (GPS). השתמש במיקום ידני במפה.");
    return;
  }
  showToast("מאתר מיקום GPS...", 2500);
  navigator.geolocation.getCurrentPosition(
    async (pos) => {
      const { latitude, longitude } = pos.coords;
      if (isOutsideJerusalemBounds(latitude, longitude)) {
        await handleGpsDisruptionFallback(latitude, longitude);
        return;
      }
      if (state.appMode === "gps_disruption") {
        setAppDemoMode("live");
      }
      await applyUserLocation(latitude, longitude, "המיקום שלי (GPS)");
      showToast("מיקום GPS תקין עודכן והוזן אוטומטית כמוצא.");
    },
    () => {
      showToast("לא ניתן לאתר GPS — ניתן לבחור 'מיקום ידני במפה'.", 4500);
    },
    { enableHighAccuracy: true, timeout: 8000 }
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

/* אתחול ראשוני */
(async function init() {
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

  if (!navigator.onLine) {
    setAppDemoMode("offline");
  }

  await fetchStops();
  renderUserMarker();
  await refreshRouteHistory();
  loadRoutes(false);
})();
