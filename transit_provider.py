"""
Modular transit data provider for Stage 1 (local GTFS) and Stage 2
(Live Jerusalem APIs + Circuit Breaker + libbuscache.so + Historical Profiles).

Uses Python stdlib (`urllib.request`, `concurrent.futures`) with zero extra pip
packages and keeps `jerusalem_givat_ram_transit.json`, `bus_cache.c`, and
`cache_binding.py` completely untouched.
"""

from abc import ABC, abstractmethod
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import threading
import time
import urllib.error
import urllib.request

from cache_binding import (
    BUS_CACHE_CAPACITY,
    CacheUpdateError,
    get_cached_buses,
    init_cache,
    update_cache_from_network,
)

DATA_FILE = Path(__file__).resolve().parent / "jerusalem_givat_ram_transit.json"
HISTORICAL_STATS_FILE = Path(__file__).resolve().parent / "historical_transit_stats.json"

EARTH_RADIUS_M = 6371000.0
WALK_SPEED_M_PER_MIN = 80.0

# Default location & safe GPS-disruption fallback (Central Station Light Rail)
DEFAULT_LAT = 31.788481
DEFAULT_LON = 35.202605
DEFAULT_LOCATION_LABEL_HE = "תחנת רכבת קלה - תחנה מרכזית"

# Simple Jerusalem bounding-box constants for modular GPS disruption detection
JERUSALEM_MIN_LAT = 31.68
JERUSALEM_MAX_LAT = 31.86
JERUSALEM_MIN_LON = 35.10
JERUSALEM_MAX_LON = 35.30

# Demo spoofed GPS coordinate outside Jerusalem (Beirut)
SPOOFED_DEMO_GPS = {
    "lat": 33.8938,
    "lon": 35.5018,
    "label": "ביירות (סימולציית שיבוש GPS)",
}

# Live API timeouts, TTL cache, and per-host circuit breaker constants
LIVE_TIMEOUT_SEC = 3
LIVE_TTL_SEC = 45
CIRCUIT_COOLDOWN_SEC = 60
CURLBUS_BASE_URL = "https://curlbus.app"
STRIDE_BASE_URL = "https://open-bus-stride-api.hasadna.org.il"

VALID_HIST_DAYS = ("sun", "mon", "tue", "wed", "thu", "fri")
VALID_HIST_PERIODS = ("morning", "noon", "evening")

DAY_LABELS_HE = {
    "sun": "ראשון",
    "mon": "שני",
    "tue": "שלישי",
    "wed": "רביעי",
    "thu": "חמישי",
    "fri": "שישי",
}

PERIOD_LABELS_HE = {
    "morning": "בוקר",
    "noon": "צהריים",
    "evening": "ערב",
}

PERIOD_IN_HE = {
    "morning": "בבוקר",
    "noon": "בצהריים",
    "evening": "בערב",
}

# Ordered local corridors built strictly from the 10 real Givat Ram stops and
# 12 real bus lines in jerusalem_givat_ram_transit.json.
LOCAL_LINE_CORRIDORS = {
    "68": {
        "stops": ["1678", "6133", "3609", "4190", "1699", "1302", "1954", "1953"],
        "hop_minutes": [4, 3, 2, 3, 3, 2, 2],
    },
    "9": {
        "stops": ["1678", "6133", "4190", "1699", "1302", "1954", "1953"],
        "hop_minutes": [3, 3, 2, 3, 2, 2],
    },
    "66": {
        "stops": ["1678", "6133", "2406", "981", "4190", "1699", "1302", "1954", "1953"],
        "hop_minutes": [4, 4, 3, 4, 3, 3, 2, 2],
    },
    "7": {
        "stops": ["6133", "2406", "981", "4190", "1699", "1302", "1954", "1953"],
        "hop_minutes": [4, 3, 4, 3, 3, 2, 2],
    },
    "14": {
        "stops": ["1678", "6133", "3609", "4190", "2406", "981"],
        "hop_minutes": [4, 3, 2, 4, 3],
    },
    "19": {
        "stops": ["1678", "3609", "4190"],
        "hop_minutes": [5, 2],
    },
    "35": {
        "stops": ["6133", "2406"],
        "hop_minutes": [4],
    },
    "42": {
        "stops": ["3609", "4190"],
        "hop_minutes": [2],
    },
    "100": {
        "stops": ["6133", "4190", "1699", "1302", "1953"],
        "hop_minutes": [4, 3, 3, 3],
    },
    "504": {
        "stops": ["4190", "1953"],
        "hop_minutes": [6],
    },
}


def haversine_meters(lat1, lon1, lat2, lon2):
    """Return rounded great-circle distance in integer meters between two WGS84 points."""
    phi1 = math.radians(float(lat1))
    phi2 = math.radians(float(lat2))
    delta_phi = math.radians(float(lat2) - float(lat1))
    delta_lambda = math.radians(float(lon2) - float(lon1))

    a = (
        math.sin(delta_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2.0) ** 2
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    return int(round(EARTH_RADIUS_M * c))


def estimate_walk_minutes(distance_m, speed_m_per_min=WALK_SPEED_M_PER_MIN):
    """Estimate walking duration in integer minutes (~80 m/min)."""
    if distance_m <= 0:
        return 0
    return max(1, int(round(distance_m / float(speed_m_per_min))))


def check_gps_disruption(lat, lon):
    """
    Modular GPS disruption check (Stage 2: strictly Jerusalem bounding-box check).

    Flags disruption ONLY when coordinates fall outside Jerusalem:
    lat in [31.68, 31.86], lon in [35.10, 35.30].
    Designed as a clean extension point for future accuracy/speed heuristics.
    """
    lat_val = float(lat)
    lon_val = float(lon)
    inside_jerusalem = (
        JERUSALEM_MIN_LAT <= lat_val <= JERUSALEM_MAX_LAT
        and JERUSALEM_MIN_LON <= lon_val <= JERUSALEM_MAX_LON
    )

    fallback = {
        "lat": DEFAULT_LAT,
        "lon": DEFAULT_LON,
        "label": DEFAULT_LOCATION_LABEL_HE,
    }

    if inside_jerusalem:
        return {
            "disrupted": False,
            "reason": "ok",
            "message_he": "מיקום GPS תקין בתחום ירושלים.",
            "coordinates": {"lat": lat_val, "lon": lon_val},
            "fallback": fallback,
        }

    return {
        "disrupted": True,
        "reason": "outside_jerusalem_bounds",
        "message_he": (
            f"זוהה שיבוש GPS: הקואורדינטות ({lat_val:.4f}, {lon_val:.4f}) "
            f"מחוץ לגבולות ירושלים. עובר למצב לא מקוון ולמיקום ברירת המחדל ({DEFAULT_LOCATION_LABEL_HE})."
        ),
        "coordinates": {"lat": lat_val, "lon": lon_val},
        "fallback": fallback,
    }


def get_current_historical_slot(now=None):
    """Map current local wall-clock time to (day_key, period_key)."""
    dt = now or datetime.now()
    # Python weekday(): Mon=0..Fri=4, Sat=5, Sun=6
    weekday_map = {
        6: "sun",
        0: "mon",
        1: "tue",
        2: "wed",
        3: "thu",
        4: "fri",
        5: "sun",  # Saturday falls back to Sunday profile for active service
    }
    day_key = weekday_map.get(dt.weekday(), "sun")
    hour = dt.hour
    if 5 <= hour < 11:
        period_key = "morning"
    elif 11 <= hour < 16:
        period_key = "noon"
    else:
        period_key = "evening"
    return day_key, period_key


def normalize_historical_slot(hist_day=None, hist_period=None):
    """Validate/normalize optional (hist_day, hist_period), defaulting to current time slot."""
    default_day, default_period = get_current_historical_slot()
    day_key = (hist_day or default_day).strip().lower()
    period_key = (hist_period or default_period).strip().lower()
    if day_key not in VALID_HIST_DAYS:
        raise ValueError(f"hist_day must be one of: {', '.join(VALID_HIST_DAYS)}")
    if period_key not in VALID_HIST_PERIODS:
        raise ValueError(f"hist_period must be one of: {', '.join(VALID_HIST_PERIODS)}")
    return day_key, period_key


def sanitize_c_line_name(raw_name):
    """Normalize an external line name to C-safe ASCII [a-z0-9] shorter than 21 bytes."""
    if not raw_name:
        return None
    cleaned = "".join(
        ch for ch in str(raw_name).strip().lower() if ("a" <= ch <= "z") or ("0" <= ch <= "9")
    )
    if not cleaned or len(cleaned) >= 21:
        return None
    return cleaned


def encode_c_cache_key(stop_id, line_name):
    """Encode (stop_id, line_name) into a C-safe ASCII key (< 21 bytes) for libbuscache.so."""
    return f"s{stop_id}l{line_name}"


def decode_c_cache_key(cache_key):
    """Decode `s<stop_id>l<line_name>` back to `(stop_id, line_name)` or `(None, cache_key)`."""
    if cache_key.startswith("s") and "l" in cache_key[1:]:
        idx = cache_key.index("l", 1)
        return cache_key[1:idx], cache_key[idx + 1 :]
    return None, cache_key


class TransitProvider(ABC):
    """Abstract provider interface for local (Stage 1) and live/cached (Stage 2) data."""

    @abstractmethod
    def get_metadata(self):
        raise NotImplementedError

    @abstractmethod
    def get_stops(self):
        raise NotImplementedError

    @abstractmethod
    def get_stop(self, stop_id):
        raise NotImplementedError

    @abstractmethod
    def get_bus_metadata(self, line_name):
        raise NotImplementedError

    @abstractmethod
    def get_stop_lines_for_c(self, stop_id):
        raise NotImplementedError

    @abstractmethod
    def get_line_corridors(self):
        raise NotImplementedError


class LocalTransitProvider(TransitProvider):
    """
    Stage 1 local/temporary transit provider backed by jerusalem_givat_ram_transit.json.
    Performs zero external network calls and keeps the JSON file strictly read-only.
    """

    def __init__(self, data_file=DATA_FILE):
        with open(data_file, "r", encoding="utf-8") as handle:
            self._data = json.load(handle)

        self._stops_by_id = {
            str(stop["stop_id"]): stop for stop in self._data.get("stops", [])
        }
        self._buses_by_name = {
            str(bus["name"]): bus for bus in self._data.get("buses", [])
        }

    def get_metadata(self):
        meta = dict(self._data.get("metadata", {}))
        meta["default_location"] = {
            "lat": DEFAULT_LAT,
            "lon": DEFAULT_LON,
            "label": DEFAULT_LOCATION_LABEL_HE,
        }
        return meta

    def get_stops(self):
        return [
            {
                "stop_id": str(stop["stop_id"]),
                "name_he": stop["name_he"],
                "name_en": stop["name_en"],
                "lat": float(stop["lat"]),
                "lon": float(stop["lon"]),
                "distance_to_center_m": int(stop["distance_to_center_m"]),
                "lines": list(stop["lines"]),
            }
            for stop in self._data.get("stops", [])
        ]

    def get_stop(self, stop_id):
        stop = self._stops_by_id.get(str(stop_id))
        if stop is None:
            return None
        return {
            "stop_id": str(stop["stop_id"]),
            "name_he": stop["name_he"],
            "name_en": stop["name_en"],
            "lat": float(stop["lat"]),
            "lon": float(stop["lon"]),
            "distance_to_center_m": int(stop["distance_to_center_m"]),
            "lines": list(stop["lines"]),
        }

    def get_bus_metadata(self, line_name):
        bus = self._buses_by_name.get(str(line_name))
        if bus is None:
            return {
                "name": str(line_name),
                "operator": "Unknown",
                "origin": "",
                "destination": "",
                "via": [],
                "distance": 0,
                "duration": 0,
                "frequency": 15,
            }
        return dict(bus)

    def get_stop_lines_for_c(self, stop_id):
        """
        Return C-compatible (name, distance, duration, frequency) tuples for Mode A.

        Uses each line's own `distance` from `buses` in jerusalem_givat_ram_transit.json
        (falling back to the stop entry's distance).
        """
        stop = self._stops_by_id.get(str(stop_id))
        if stop is None:
            raise KeyError(f"Unknown stop_id: {stop_id}")

        tuples = []
        for entry in stop.get("buses_c_format", []):
            name, stop_dist, duration, frequency = entry
            bus_meta = self._buses_by_name.get(str(name))
            line_distance = int(bus_meta["distance"]) if bus_meta else int(stop_dist)
            tuples.append((str(name), line_distance, int(duration), int(frequency)))
        return tuples

    def get_line_corridors(self):
        """Return local directed stop corridors (forward + reverse) for Stage 1/2 routing."""
        corridors = []
        for line_name, cfg in LOCAL_LINE_CORRIDORS.items():
            stops = list(cfg["stops"])
            hops = list(cfg["hop_minutes"])
            bus_meta = self.get_bus_metadata(line_name)
            frequency = int(bus_meta.get("frequency", 15))
            operator = bus_meta.get("operator", "Local")

            corridors.append(
                {
                    "line": line_name,
                    "direction": "outbound",
                    "operator": operator,
                    "frequency_min": frequency,
                    "stops": stops,
                    "hop_minutes": hops,
                }
            )
            corridors.append(
                {
                    "line": line_name,
                    "direction": "inbound",
                    "operator": operator,
                    "frequency_min": frequency,
                    "stops": list(reversed(stops)),
                    "hop_minutes": list(reversed(hops)),
                }
            )
        return corridors


class LiveTransitProvider(LocalTransitProvider):
    """
    Stage 2 Real-Time + C-Cache Historical Transit Provider.

    - Primary live source: `https://curlbus.app/<stop_id>` (Accept: application/json)
    - Secondary live source: HaSadna Open Bus Stride API
    - Strict short timeout (`LIVE_TIMEOUT_SEC = 3`), parallel multi-stop prefetch,
      per-host circuit breaker (`CIRCUIT_COOLDOWN_SEC = 60`), and TTL cache (`45s`).
    - Safe `libbuscache.so` single-buffer integration: maintains a merged <= 64 entry
      Givat Ram snapshot keyed as `s<stop_id>l<line>` so Stop 1 never overwrites Stop 5.
    - Hydrates `libbuscache.so` on startup and whenever switching into offline mode or
      changing the (day, period) historical slot from `historical_transit_stats.json`.
    """

    def __init__(
        self,
        data_file=DATA_FILE,
        historical_file=HISTORICAL_STATS_FILE,
        http_opener=None,
        timeout_sec=LIVE_TIMEOUT_SEC,
        ttl_sec=LIVE_TTL_SEC,
        cooldown_sec=CIRCUIT_COOLDOWN_SEC,
    ):
        super().__init__(data_file=data_file)
        self._http_opener = http_opener or urllib.request.urlopen
        self._timeout_sec = float(timeout_sec)
        self._ttl_sec = float(ttl_sec)
        self._cooldown_sec = float(cooldown_sec)

        self._lock = threading.Lock()
        self._circuit_open_until = {}  # host_key -> monotonic timestamp
        self._live_ttl_cache = {}      # stop_id -> (expires_at, tuples, meta_by_line, last_updated)

        self._historical_data = {}
        if Path(historical_file).exists():
            with open(historical_file, "r", encoding="utf-8") as handle:
                self._historical_data = json.load(handle)

        # Single merged snapshot mirrored inside libbuscache.so (53 entries <= 64 capacity)
        self._merged_snapshot = {}  # cache_key -> (cache_key, distance, duration, frequency)
        self._active_c_cache_slot = None
        self._last_cache_updated = None

        init_cache()
        default_day, default_period = get_current_historical_slot()
        self.hydrate_c_cache_from_historical(default_day, default_period)

    def get_historical_metadata(self):
        default_day, default_period = get_current_historical_slot()
        with self._lock:
            cached_count = len(get_cached_buses())
        return {
            "days": [{"key": k, "label_he": DAY_LABELS_HE[k]} for k in VALID_HIST_DAYS],
            "periods": [{"key": k, "label_he": PERIOD_LABELS_HE[k]} for k in VALID_HIST_PERIODS],
            "default_slot": {
                "day": default_day,
                "period": default_period,
                "day_he": DAY_LABELS_HE[default_day],
                "period_he": PERIOD_LABELS_HE[default_period],
            },
            "c_cache_entries": cached_count,
            "c_cache_capacity": BUS_CACHE_CAPACITY,
        }

    def _is_circuit_open(self, host_key):
        with self._lock:
            return time.monotonic() < self._circuit_open_until.get(host_key, 0.0)

    def _trip_circuit(self, host_key):
        with self._lock:
            self._circuit_open_until[host_key] = time.monotonic() + self._cooldown_sec

    def reset_circuit_breakers(self):
        with self._lock:
            self._circuit_open_until.clear()
            self._live_ttl_cache.clear()

    def _push_merged_snapshot_to_c_cache_unlocked(self):
        entries = list(self._merged_snapshot.values())[:BUS_CACHE_CAPACITY]
        try:
            update_cache_from_network(entries)
            self._last_cache_updated = datetime.now(timezone.utc).isoformat(timespec="seconds")
            return True
        except (CacheUpdateError, TypeError, ValueError, OverflowError):
            return False

    def hydrate_c_cache_from_historical(self, day_key, period_key):
        """
        Load all 10 stops' historical entries for (day_key, period_key) into the
        merged snapshot and push atomically into `libbuscache.so` (<= 64 entries).
        """
        day_key, period_key = normalize_historical_slot(day_key, period_key)
        profiles = self._historical_data.get("profiles", {})
        slot_stops = profiles.get(day_key, {}).get(period_key, {})

        with self._lock:
            new_snapshot = {}
            for stop in self.get_stops():
                sid = stop["stop_id"]
                stop_hist = slot_stops.get(sid, {})
                for name, dist, base_dur, base_freq in super().get_stop_lines_for_c(sid):
                    rec = stop_hist.get(name)
                    dur = int(rec["avg_duration_min"]) if rec else int(base_dur)
                    freq = int(rec["avg_frequency_min"]) if rec else int(base_freq)
                    key = encode_c_cache_key(sid, name)
                    new_snapshot[key] = (key, int(dist), dur, freq)

            self._merged_snapshot = new_snapshot
            self._active_c_cache_slot = (day_key, period_key)
            self._push_merged_snapshot_to_c_cache_unlocked()
            return len(self._merged_snapshot)

    def _read_stop_tuples_from_c_cache(self, stop_id):
        """Read stop-specific `(line_name, distance, duration, frequency)` directly from libbuscache.so."""
        prefix = f"s{stop_id}l"
        with self._lock:
            cached = get_cached_buses()
        result = []
        for cache_key, dist, dur, freq in cached:
            if cache_key.startswith(prefix):
                _, line_name = decode_c_cache_key(cache_key)
                if line_name:
                    result.append((line_name, int(dist), int(dur), int(freq)))
        return result

    def get_historical_stop_entry(self, stop_id, line_name, day_key, period_key):
        profiles = self._historical_data.get("profiles", {})
        return (
            profiles.get(day_key, {})
            .get(period_key, {})
            .get(str(stop_id), {})
            .get(str(line_name))
        )

    def get_historical_line_default(self, line_name, day_key, period_key):
        defaults = self._historical_data.get("line_defaults", {})
        return defaults.get(day_key, {}).get(period_key, {}).get(str(line_name))

    def _build_historical_badge_he(self, rec, day_key, period_key):
        day_he = DAY_LABELS_HE[day_key]
        period_in_he = PERIOD_IN_HE[period_key]
        pos_he = rec["position_he"]
        delay = int(rec["avg_arrival_delay_min"])
        delay_txt = f"+{delay} דק'" if delay > 0 else "בזמן (0 דק')"
        return f"היסטוריה: {day_he} {period_in_he} • {pos_he} • עיכוב ממוצע {delay_txt}"

    def _http_get_json(self, url, host_key):
        if self._is_circuit_open(host_key):
            return None, "circuit_open"

        req = urllib.request.Request(
            url,
            headers={
                "Accept": "application/json",
                "User-Agent": "givat-ram-transit-c-router/2.0",
            },
        )
        try:
            with self._http_opener(req, timeout=self._timeout_sec) as response:
                raw = response.read().decode("utf-8")
            return json.loads(raw), "ok"
        except (urllib.error.URLError, TimeoutError, OSError):
            self._trip_circuit(host_key)
            return None, "timeout_or_network_error"
        except (json.JSONDecodeError, ValueError):
            return None, "invalid_json"

    def _parse_eta_minutes(self, raw_eta):
        if raw_eta is None:
            return None
        if isinstance(raw_eta, (int, float)):
            return max(1, int(round(raw_eta)))
        if isinstance(raw_eta, str):
            text = raw_eta.strip()
            if text.isdigit():
                return max(1, int(text))
            try:
                iso_str = text.replace("Z", "+00:00")
                eta_dt = datetime.fromisoformat(iso_str)
                now_dt = datetime.now(eta_dt.tzinfo or timezone.utc)
                diff_min = int(round((eta_dt - now_dt).total_seconds() / 60.0))
                return max(1, diff_min)
            except ValueError:
                return None
        return None

    def _parse_curlbus_visits(self, payload, stop_id):
        """Parse curlbus.app JSON response into normalized C-safe tuples & line metadata."""
        if not isinstance(payload, dict):
            return [], {}

        raw_visits = payload.get("visits", {})
        if isinstance(raw_visits, dict):
            visits = raw_visits.get(str(stop_id))
            if visits is None:
                visits = []
                for val in raw_visits.values():
                    if isinstance(val, list):
                        visits.extend(val)
        elif isinstance(raw_visits, list):
            visits = raw_visits
        else:
            visits = []

        if not visits:
            return [], {}

        best_eta_by_line = {}
        eta_list_by_line = {}
        for visit in visits:
            if not isinstance(visit, dict):
                continue
            raw_line = visit.get("line_name") or visit.get("line") or visit.get("route_short_name")
            line_name = sanitize_c_line_name(raw_line)
            if not line_name:
                continue
            eta_min = self._parse_eta_minutes(visit.get("eta") or visit.get("minutes"))
            if eta_min is None:
                continue
            eta_list_by_line.setdefault(line_name, []).append(eta_min)
            if line_name not in best_eta_by_line or eta_min < best_eta_by_line[line_name]:
                best_eta_by_line[line_name] = eta_min

        if not best_eta_by_line:
            return [], {}

        base_map = {
            name: (dist, dur, freq)
            for name, dist, dur, freq in super().get_stop_lines_for_c(stop_id)
        }
        tuples = []
        meta_by_line = {}
        for line_name, eta_min in best_eta_by_line.items():
            bus_meta = self.get_bus_metadata(line_name)
            base_dist, base_dur, base_freq = base_map.get(
                line_name,
                (int(bus_meta.get("distance", 200)), int(bus_meta.get("duration", 20)), int(bus_meta.get("frequency", 15))),
            )
            etas_sorted = sorted(eta_list_by_line[line_name])
            if len(etas_sorted) >= 2:
                headway = max(1, etas_sorted[1] - etas_sorted[0])
            else:
                headway = base_freq
            live_duration = max(1, int(eta_min) + max(4, int(base_dur) // 2))
            tuples.append((line_name, int(base_dist), live_duration, int(headway)))
            meta_by_line[line_name] = {
                "is_live": True,
                "live_eta_min": int(eta_min),
                "historical_badge_he": f"זמן אמת (curlbus): הגעה בעוד {int(eta_min)} דק'",
            }
        return tuples, meta_by_line

    def _fetch_stop_live(self, stop_id):
        """
        Try primary live API (curlbus.app), then secondary (Open Bus Stride) with
        per-host circuit breakers and 45s TTL cache.
        """
        sid = str(stop_id)
        now_mono = time.monotonic()

        with self._lock:
            cached = self._live_ttl_cache.get(sid)
            if cached and now_mono < cached[0]:
                return cached[1], cached[2], "live", "ttl_cache_hit", cached[3]

        # 1) Primary: curlbus.app
        payload, reason = self._http_get_json(f"{CURLBUS_BASE_URL}/{sid}", "curlbus")
        if payload is not None:
            tuples, meta_by_line = self._parse_curlbus_visits(payload, sid)
            if tuples:
                ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
                with self._lock:
                    self._live_ttl_cache[sid] = (now_mono + self._ttl_sec, tuples, meta_by_line, ts)
                    # Update ONLY this stop's keys in the merged C-cache snapshot
                    for line_name, dist, dur, freq in tuples:
                        key = encode_c_cache_key(sid, line_name)
                        self._merged_snapshot[key] = (key, dist, dur, freq)
                    self._push_merged_snapshot_to_c_cache_unlocked()
                return tuples, meta_by_line, "live", "curlbus_ok", ts
            reason = "off_hours_empty_visits"

        # 2) Secondary: HaSadna Open Bus Stride API (real free Israeli GTFS/SIRI REST API)
        stride_url = f"{STRIDE_BASE_URL}/gtfs_stops/list?code={sid}&limit=1"
        stride_payload, stride_reason = self._http_get_json(stride_url, "stride")
        if isinstance(stride_payload, list) and len(stride_payload) > 0:
            # Stride confirmed stop is live/active, but off-hours SIRI visits are empty ->
            # use historical/C-cache clearly tagged with `stride_stop_verified_off_hours`
            reason = "off_hours_fallback"
        elif reason == "circuit_open" and stride_reason != "ok":
            reason = "circuit_open"

        return None, None, "fallback", reason, self._last_cache_updated

    def prefetch_stops_live(self, stop_ids):
        """Concurrently prefetch multiple stops so 5-stop queries never serialize timeouts."""
        unique_ids = list(dict.fromkeys(str(sid) for sid in stop_ids))
        if not unique_ids:
            return
        with ThreadPoolExecutor(max_workers=min(5, len(unique_ids))) as pool:
            futures = [pool.submit(self._fetch_stop_live, sid) for sid in unique_ids]
            for fut in as_completed(futures):
                try:
                    fut.result()
                except Exception:
                    pass

    def get_stop_lines_with_status(
        self,
        stop_id,
        mode="live",
        hist_day=None,
        hist_period=None,
    ):
        """
        Return `(c_tuples, extra_meta_by_line, status_dict)` for `stop_id`.

        - In `mode="live"`: tries live APIs (parallel-safe, circuit-breaker protected).
          If live succeeds -> `source="live"`.
          If live fails/off-hours -> falls back seamlessly to `libbuscache.so` hydrated
          with the active historical slot (`source="c_cache_historical"`).
        - In `mode="offline"`: skips all network calls, hydrates `libbuscache.so` for
          `(hist_day, hist_period)` if needed, and serves directly from `get_cached_buses()`.
        """
        sid = str(stop_id)
        if self.get_stop(sid) is None:
            raise KeyError(f"Unknown stop_id: {stop_id}")

        norm_mode = str(mode or "live").strip().lower()
        if norm_mode not in ("live", "offline"):
            raise ValueError("mode must be either 'live' or 'offline'")

        day_key, period_key = normalize_historical_slot(hist_day, hist_period)
        slot_info = {
            "day": day_key,
            "period": period_key,
            "day_he": DAY_LABELS_HE[day_key],
            "period_he": PERIOD_LABELS_HE[period_key],
            "period_in_he": PERIOD_IN_HE[period_key],
        }

        if norm_mode == "live":
            live_tuples, live_meta, source, reason, ts = self._fetch_stop_live(sid)
            if source == "live" and live_tuples:
                return (
                    live_tuples,
                    live_meta,
                    {
                        "source": "live",
                        "reason": reason,
                        "last_updated": ts,
                        "historical_slot": slot_info,
                    },
                )
            fallback_reason = reason
        else:
            fallback_reason = "offline_mode"

        # Hydrate libbuscache.so if requested historical slot differs from active C-cache slot
        if self._active_c_cache_slot != (day_key, period_key):
            self.hydrate_c_cache_from_historical(day_key, period_key)

        c_tuples = self._read_stop_tuples_from_c_cache(sid)
        if not c_tuples:
            c_tuples = super().get_stop_lines_for_c(sid)
            source_name = "offline_gtfs"
        else:
            source_name = "c_cache_historical"

        extra_meta = {}
        for line_name, _, _, _ in c_tuples:
            rec = self.get_historical_stop_entry(sid, line_name, day_key, period_key)
            if rec:
                extra_meta[line_name] = {
                    "is_live": False,
                    "route_position": rec["route_position"],
                    "position_he": rec["position_he"],
                    "avg_arrival_delay_min": int(rec["avg_arrival_delay_min"]),
                    "sample_count": int(rec["sample_count"]),
                    "historical_badge_he": self._build_historical_badge_he(
                        rec, day_key, period_key
                    ),
                }
            else:
                extra_meta[line_name] = {
                    "is_live": False,
                    "route_position": "middle",
                    "position_he": "אמצע מסלול",
                    "avg_arrival_delay_min": 0,
                    "sample_count": 0,
                    "historical_badge_he": f"לוח זמנים מקומי ({DAY_LABELS_HE[day_key]} {PERIOD_IN_HE[period_key]})",
                }

        return (
            c_tuples,
            extra_meta,
            {
                "source": source_name,
                "reason": fallback_reason,
                "last_updated": self._last_cache_updated,
                "historical_slot": slot_info,
            },
        )
