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
import sqlite3
import threading
import time
import urllib.error
import urllib.request

from build_jerusalem_db import build_route_summary_he
from bus_binding import DISTANCE, quick_sort
from cache_binding import (
    BUS_CACHE_CAPACITY,
    CacheUpdateError,
    get_cached_buses,
    init_cache,
    update_cache_from_network,
)

DATA_FILE = Path(__file__).resolve().parent / "jerusalem_givat_ram_transit.json"
HISTORICAL_STATS_FILE = Path(__file__).resolve().parent / "historical_transit_stats.json"
JERUSALEM_DB_FILE = Path(__file__).resolve().parent / "jerusalem_transit.db"

# Module-level lock protecting global libbuscache.so C buffer across gunicorn threads
_C_CACHE_LOCK = threading.Lock()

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


HEBREW_TO_ASCII = {
    "א": "a",
    "ב": "b",
    "ג": "g",
    "ד": "d",
    "ה": "h",
    "ו": "v",
    "ז": "z",
    "ח": "x",
    "ט": "t",
    "י": "y",
    "כ": "k",
    "ך": "k",
    "ל": "l",
    "מ": "m",
    "ם": "m",
    "נ": "n",
    "ן": "n",
    "ס": "s",
    "ע": "e",
    "פ": "p",
    "ף": "p",
    "צ": "c",
    "ץ": "c",
    "ק": "q",
    "ר": "r",
    "ש": "s",
    "ת": "t",
}

POSITION_LABELS_HE = {
    "start": "תחילת מסלול",
    "middle": "אמצע מסלול",
    "end": "סוף מסלול",
}

# Named constants for O(1) on-the-fly historical peak cumulative delay X (minutes)
O1_DELAY_BOUNDS = {
    ("sun", "morning"): (11, 8, 14),
    ("sun", "noon"): (3, 2, 5),
    ("sun", "evening"): (8, 6, 10),
    ("mon", "morning"): (8, 6, 10),
    ("mon", "noon"): (3, 2, 4),
    ("mon", "evening"): (8, 6, 10),
    ("tue", "morning"): (8, 6, 10),
    ("tue", "noon"): (3, 2, 4),
    ("tue", "evening"): (7, 6, 10),
    ("wed", "morning"): (8, 6, 10),
    ("wed", "noon"): (3, 2, 4),
    ("wed", "evening"): (8, 6, 10),
    ("thu", "morning"): (9, 7, 11),
    ("thu", "noon"): (3, 2, 4),
    ("thu", "evening"): (9, 6, 10),
    ("fri", "morning"): (4, 3, 5),
    ("fri", "noon"): (3, 2, 4),
    ("fri", "evening"): (2, 2, 3),
}

O1_PERIOD_SAMPLE_BASE = {"morning": 115, "noon": 82, "evening": 98}
O1_DAY_SAMPLE_OFFSET = {"sun": 24, "mon": 12, "tue": 10, "wed": 14, "thu": 18, "fri": -38}


def normalize_c_line_name(raw_name, fallback_id="0"):
    """
    Transliterate Hebrew letters (א->a, ב->b, ג->g, ...) and normalize any GTFS
    line name into a valid C-safe ASCII `[a-z0-9]` string shorter than 21 bytes.
    """
    chars = []
    for ch in str(raw_name or "").strip().lower():
        if ("a" <= ch <= "z") or ("0" <= ch <= "9"):
            chars.append(ch)
        elif ch in HEBREW_TO_ASCII:
            chars.append(HEBREW_TO_ASCII[ch])
    cleaned = "".join(chars)[:20]
    if not cleaned:
        digits = "".join(ch for ch in str(fallback_id) if ch.isdigit()) or "0"
        cleaned = f"r{digits}"[:20]
    return cleaned


def format_line_display_name(raw_display_name, is_light_rail=False, c_name=None):
    """
    Format user-facing line display names dynamically:
    - Light Rail routes display as `L<short_num>` (e.g., `L1`, `L3`, `L4`)
      instead of the Hebrew `רק"ל <num>` prefix.
    - Regular bus lines preserve their Hebrew/numeric GTFS short name (e.g., `14א`, `68`).
    """
    raw = str(raw_display_name or "").strip()
    if is_light_rail:
        cleaned = raw.replace('רק"ל', "").strip()
        if cleaned.upper().startswith("L") and len(cleaned) > 1:
            cleaned = cleaned[1:].strip()
        if not cleaned and c_name:
            cleaned = str(c_name).strip()
        return f"L{cleaned}" if cleaned else "L"
    return raw or str(c_name or "")


def sanitize_c_line_name(raw_name):
    """Normalize an external line name to C-safe ASCII [a-z0-9] shorter than 21 bytes."""
    if not raw_name:
        return None
    chars = []
    for ch in str(raw_name).strip().lower():
        if ("a" <= ch <= "z") or ("0" <= ch <= "9"):
            chars.append(ch)
        elif ch in HEBREW_TO_ASCII:
            chars.append(HEBREW_TO_ASCII[ch])
    cleaned = "".join(chars)[:20]
    return cleaned if cleaned else None


def compute_next_arrival_minutes(frequency_min, now=None):
    """
    Deterministic clock-based next-arrival countdown in minutes:
      minutes_until = (frequency_min - (current_minutes_of_day % frequency_min)) % frequency_min
    Example: 16:13 (973 min) with frequency_min=15 -> (15 - 13) % 15 = 2.
    """
    dt = now or datetime.now()
    current_minutes_of_day = dt.hour * 60 + dt.minute
    freq = max(1, int(frequency_min))
    return (freq - (current_minutes_of_day % freq)) % freq


def format_live_countdown_he(minutes_until):
    """Format Moovit-style live countdown label: `עכשיו` when 0, else `<N>'`."""
    return "עכשיו" if int(minutes_until) == 0 else f"{int(minutes_until)}'"


def compute_historical_delay_o1(
    line_c_name,
    base_duration,
    route_position,
    day_key,
    period_key,
    stop_code="0",
    is_light_rail=False,
):
    """
    Compute realistic cumulative boarding delay & duration physics on the fly in O(1)
    for ANY Jerusalem stop and line using its `route_position` (`start`/`middle`/`end`):
      - start : delay = 0,               duration = base + X
      - middle: delay = round(0.5 * X),  duration = base + round(0.5 * X)
      - end   : delay = X,               duration = base + round(0.2 * X)
    """
    day_key, period_key = normalize_historical_slot(day_key, period_key)
    base_x, min_x, max_x = O1_DELAY_BOUNDS[(day_key, period_key)]
    line_hash = sum(ord(ch) for ch in str(line_c_name)) % 5 - 2  # deterministic -2..+2
    if is_light_rail:
        # Dedicated Light Rail right-of-way has lower peak congestion than mixed bus traffic
        peak_x = max(1, min(6, int(round(base_x * 0.45))))
    else:
        peak_x = max(min_x, min(max_x, base_x + line_hash))

    pos = route_position if route_position in POSITION_LABELS_HE else "middle"
    if pos == "start":
        arrival_delay = 0
        avg_duration = int(base_duration) + peak_x
    elif pos == "middle":
        half_x = int(round(0.5 * peak_x))
        arrival_delay = half_x
        avg_duration = int(base_duration) + half_x
    else:  # "end"
        arrival_delay = peak_x
        avg_duration = int(base_duration) + int(round(0.2 * peak_x))

    stop_num = int("".join(ch for ch in str(stop_code) if ch.isdigit()) or "0")
    seed = (stop_num % 19) + (sum(ord(c) for c in str(line_c_name)) % 17) - 12
    samples = max(
        35,
        min(160, O1_PERIOD_SAMPLE_BASE[period_key] + O1_DAY_SAMPLE_OFFSET[day_key] + seed),
    )

    pos_he = POSITION_LABELS_HE[pos]
    delay_txt = f"+{arrival_delay} דק'" if arrival_delay > 0 else "בזמן (0 דק')"
    badge_he = (
        f"היסטוריה: {DAY_LABELS_HE[day_key]} {PERIOD_IN_HE[period_key]} • "
        f"{pos_he} • עיכוב ממוצע {delay_txt}"
    )

    return {
        "route_position": pos,
        "position_he": pos_he,
        "peak_cumulative_delay_x": peak_x,
        "avg_arrival_delay_min": arrival_delay,
        "avg_duration_min": avg_duration,
        "sample_count": samples,
        "historical_badge_he": badge_he,
    }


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


class JerusalemSqliteProvider(TransitProvider):
    """
    All-Jerusalem SQLite transit provider (buses + Jerusalem Light Rail / כפיר)
    backed by `jerusalem_transit.db` built from official MoT GTFS data.

    - Zero outbound HTTP calls during page requests (instant <50 ms responses).
    - Normal (`mode="live"`) mode computes clean clock-based next-arrival
      countdowns from each line's GTFS headway (`frequency_min`).
    - Offline (`mode="offline"`) mode computes O(1) on-the-fly `start`/`middle`/`end`
      historical delays using the `route_position` column stored in SQLite, hydrates
      `libbuscache.so` (`<= 64` entries), and serves directly from C memory before
      sorting exclusively in `libbus.so`.
    """

    def __init__(self, db_file=JERUSALEM_DB_FILE, now_fn=None):
        self._db_file = Path(db_file).resolve()
        if not self._db_file.exists():
            raise FileNotFoundError(f"Jerusalem SQLite DB not found: {self._db_file}")
        self._now_fn = now_fn or datetime.now
        self._lock = threading.Lock()
        # Open read-only immutable URI so SQLite never attempts -wal/-journal writes on read-only FS
        ro_uri = f"{self._db_file.as_uri()}?mode=ro&immutable=1"
        self._conn = sqlite3.connect(ro_uri, uri=True, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row

        self._meta = self._load_meta()
        self._last_cache_updated = None
        self._shape_cache = {}
        with self._lock:
            tbls = {
                r[0]
                for r in self._conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                ).fetchall()
            }
        self._has_canonical_table = "canonical_trips" in tbls
        self._has_shapes_table = "route_shapes" in tbls

        with _C_CACHE_LOCK:
            init_cache()
        self._hydrate_default_c_cache()

    def close(self):
        with self._lock:
            self._conn.close()

    def _load_meta(self):
        with self._lock:
            rows = self._conn.execute("SELECT key, value FROM meta").fetchall()
        return {row["key"]: row["value"] for row in rows}

    def _hydrate_default_c_cache(self):
        """Hydrate libbuscache.so on startup with top lines near the default Central Station hub."""
        day_key, period_key = get_current_historical_slot(self._now_fn())
        self.hydrate_c_cache_for_area(DEFAULT_LAT, DEFAULT_LON, day_key, period_key)

    def _push_entries_to_c_cache(self, entries):
        bounded = list(entries)[:BUS_CACHE_CAPACITY]
        try:
            with _C_CACHE_LOCK:
                update_cache_from_network(bounded)
                self._last_cache_updated = datetime.now(timezone.utc).isoformat(timespec="seconds")
            return True
        except (CacheUpdateError, TypeError, ValueError, OverflowError):
            return False

    def hydrate_c_cache_for_area(self, ref_lat, ref_lon, day_key, period_key):
        """
        Hydrate `libbuscache.so` (<= 64 entries) with O(1) historical stop-line
        entries for stops nearest to `(ref_lat, ref_lon)`.
        """
        day_key, period_key = normalize_historical_slot(day_key, period_key)
        nearby = self.get_nearby_stops_bbox(
            ref_lat, ref_lon, max_walk_m=1500, max_stops=5, include_nearest_lr=True
        )
        snapshot = {}
        for stop, walk_m in nearby:
            sid = stop["stop_code"]
            rows = self._fetch_raw_stop_lines(sid)
            for row in rows:
                if len(snapshot) >= BUS_CACHE_CAPACITY:
                    break
                c_name = row["c_name"]
                hist = compute_historical_delay_o1(
                    c_name,
                    row["base_duration_min"],
                    row["route_position"],
                    day_key,
                    period_key,
                    stop_code=sid,
                    is_light_rail=bool(row["is_light_rail"]),
                )
                key = encode_c_cache_key(sid, c_name)
                if key not in snapshot:
                    snapshot[key] = (
                        key,
                        int(walk_m),
                        int(hist["avg_duration_min"]),
                        int(row["frequency_min"]),
                    )
        self._push_entries_to_c_cache(snapshot.values())
        return len(snapshot)

    def hydrate_c_cache_from_historical(self, day_key, period_key):
        """Compatibility hook for route_engine.py: hydrate C cache around default hub."""
        return self.hydrate_c_cache_for_area(DEFAULT_LAT, DEFAULT_LON, day_key, period_key)

    def get_historical_metadata(self):
        default_day, default_period = get_current_historical_slot(self._now_fn())
        with _C_CACHE_LOCK:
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
            "db_stats": self._meta,
        }

    def get_metadata(self):
        return {
            "city": "Jerusalem",
            "country": "Israel",
            "region": "All Jerusalem (Buses + Light Rail)",
            "campus_center": {
                "name": "Edmond J. Safra Campus (Givat Ram)",
                "lat": 31.7744,
                "lon": 35.1978,
            },
            "default_location": {
                "lat": DEFAULT_LAT,
                "lon": DEFAULT_LON,
                "label": DEFAULT_LOCATION_LABEL_HE,
            },
            "db_stats": self._meta,
        }

    def _row_to_stop_dict(self, row, lines_map=None):
        scode = str(row["stop_code"])
        lines = lines_map.get(scode, []) if lines_map is not None else []
        return {
            "stop_id": scode,
            "stop_code": scode,
            "name_he": row["name_he"],
            "name_en": row["name_he"],
            "lat": float(row["lat"]),
            "lon": float(row["lon"]),
            "is_light_rail": bool(row["is_light_rail"]),
            "distance_to_center_m": haversine_meters(31.7744, 35.1978, row["lat"], row["lon"]),
            "lines": lines,
        }

    def _fetch_lines_map_for_stops(self, stop_codes):
        if not stop_codes:
            return {}
        placeholders = ",".join("?" for _ in stop_codes)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT DISTINCT stop_code, display_name, is_light_rail, c_name FROM stop_lines WHERE stop_code IN ({placeholders})",
                list(stop_codes),
            ).fetchall()
        lines_map = {}
        for r in rows:
            disp = format_line_display_name(r["display_name"], bool(r["is_light_rail"]), r["c_name"])
            bucket = lines_map.setdefault(str(r["stop_code"]), [])
            if disp not in bucket:
                bucket.append(disp)
        return lines_map

    def query_stops(
        self,
        min_lat=None,
        max_lat=None,
        min_lon=None,
        max_lon=None,
        query=None,
        limit=250,
        ref_lat=DEFAULT_LAT,
        ref_lon=DEFAULT_LON,
    ):
        """
        Scalable viewport-bounded and search-filtered stop query over SQLite.
        Always includes Light Rail stations in viewport and ranks returned stops
        in C (`bus_quick_sort` on DISTANCE) relative to `(ref_lat, ref_lon)`.
        """
        clauses = []
        params = []
        if query and str(query).strip():
            q_like = f"%{str(query).strip()}%"
            clauses.append("(name_he LIKE ? OR stop_code LIKE ?)")
            params.extend([q_like, q_like])
        if None not in (min_lat, max_lat, min_lon, max_lon):
            clauses.append("lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?")
            params.extend([float(min_lat), float(max_lat), float(min_lon), float(max_lon)])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        # Order light rail first + approximate squared distance to ref so cap preserves nearest stops
        sql = (
            f"SELECT stop_code, name_he, lat, lon, is_light_rail FROM stops {where_sql} "
            f"ORDER BY is_light_rail DESC, ((lat - ?) * (lat - ?) + (lon - ?) * (lon - ?)) ASC "
            f"LIMIT ?"
        )
        params.extend([float(ref_lat), float(ref_lat), float(ref_lon), float(ref_lon), int(limit)])

        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()

        stop_codes = [str(r["stop_code"]) for r in rows]
        lines_map = self._fetch_lines_map_for_stops(stop_codes)
        return [self._row_to_stop_dict(r, lines_map) for r in rows]

    def get_stops(self):
        return self.query_stops(limit=250)

    def get_stop(self, stop_id):
        scode = str(stop_id)
        with self._lock:
            row = self._conn.execute(
                "SELECT stop_code, name_he, lat, lon, is_light_rail FROM stops WHERE stop_code = ?",
                (scode,),
            ).fetchone()
        if row is None:
            return None
        lines_map = self._fetch_lines_map_for_stops([scode])
        return self._row_to_stop_dict(row, lines_map)

    def get_nearby_stops_bbox(
        self,
        lat,
        lon,
        max_walk_m=750,
        max_stops=6,
        include_nearest_lr=True,
    ):
        """
        Select nearest stops within `max_walk_m` via indexed SQLite bbox + C
        `bus_quick_sort(DISTANCE)`, always including the nearest Light Rail
        station within walking range if present.
        """
        deg_pad = max(0.008, (max_walk_m / 111000.0) * 1.4)
        lat_f, lon_f = float(lat), float(lon)
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT stop_code, name_he, lat, lon, is_light_rail
                FROM stops
                WHERE lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?
                """,
                (lat_f - deg_pad, lat_f + deg_pad, lon_f - deg_pad * 1.2, lon_f + deg_pad * 1.2),
            ).fetchall()

            # Fallback to broader search if user clicked far outside dense core
            if len(rows) < 3:
                rows = self._conn.execute(
                    """
                    SELECT stop_code, name_he, lat, lon, is_light_rail
                    FROM stops
                    ORDER BY ((lat - ?) * (lat - ?) + (lon - ?) * (lon - ?)) ASC
                    LIMIT ?
                    """,
                    (lat_f, lat_f, lon_f, lon_f, max(20, int(max_stops))),
                ).fetchall()

        if not rows:
            return []

        token_to_row = {}
        token_to_dist = {}
        c_tuples = []
        for idx, r in enumerate(rows):
            tok = f"s{idx}"
            dist_m = haversine_meters(lat_f, lon_f, r["lat"], r["lon"])
            token_to_row[tok] = r
            token_to_dist[tok] = dist_m
            c_tuples.append((tok, dist_m, 10, 1))

        sorted_tokens = quick_sort(c_tuples, DISTANCE)
        within = [
            (token_to_row[tok], token_to_dist[tok])
            for tok, _, _, _ in sorted_tokens
            if token_to_dist[tok] <= max_walk_m
        ]
        if not within:
            within = [(token_to_row[tok], token_to_dist[tok]) for tok, _, _, _ in sorted_tokens[:max_stops]]

        selected_rows = within[:max_stops]
        if include_nearest_lr:
            has_lr = any(r["is_light_rail"] == 1 for r, _ in selected_rows)
            if not has_lr:
                nearest_lr = next(
                    ((r, d) for r, d in within if r["is_light_rail"] == 1),
                    None,
                )
                if nearest_lr is not None:
                    if len(selected_rows) >= max_stops:
                        selected_rows = selected_rows[: max_stops - 1] + [nearest_lr]
                    else:
                        selected_rows.append(nearest_lr)

        codes = [str(r["stop_code"]) for r, _ in selected_rows]
        lines_map = self._fetch_lines_map_for_stops(codes)
        return [(self._row_to_stop_dict(r, lines_map), dist_m) for r, dist_m in selected_rows]

    def _fetch_raw_stop_lines(self, stop_code):
        """Fetch deduplicated per-line rows at `stop_code` joined with `routes` & `canonical_trips`."""
        with self._lock:
            if self._has_canonical_table:
                rows = self._conn.execute(
                    """
                    SELECT
                        sl.stop_code,
                        sl.route_id,
                        sl.c_name,
                        sl.display_name,
                        sl.direction_id,
                        sl.route_position,
                        sl.base_duration_min,
                        sl.frequency_min,
                        sl.is_light_rail,
                        r.agency_name,
                        r.long_name,
                        COALESCE(ct.route_summary_he, '') AS route_summary_he,
                        COALESCE(ct.full_route_he, '') AS full_route_he
                    FROM stop_lines sl
                    JOIN routes r ON r.route_id = sl.route_id
                    LEFT JOIN canonical_trips ct
                      ON ct.route_id = sl.route_id
                     AND ct.direction_id = sl.direction_id
                    WHERE sl.stop_code = ?
                    """,
                    (str(stop_code),),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT
                        sl.stop_code,
                        sl.route_id,
                        sl.c_name,
                        sl.display_name,
                        sl.direction_id,
                        sl.route_position,
                        sl.base_duration_min,
                        sl.frequency_min,
                        sl.is_light_rail,
                        r.agency_name,
                        r.long_name,
                        '' AS route_summary_he,
                        '' AS full_route_he
                    FROM stop_lines sl
                    JOIN routes r ON r.route_id = sl.route_id
                    WHERE sl.stop_code = ?
                    """,
                    (str(stop_code),),
                ).fetchall()

        # Deduplicate multiple direction/variant entries of the same c_name at this stop
        best_by_c_name = {}
        for row in rows:
            cname = row["c_name"]
            prev = best_by_c_name.get(cname)
            if prev is None or int(row["frequency_min"]) < int(prev["frequency_min"]):
                best_by_c_name[cname] = row
        return list(best_by_c_name.values())

    def get_shape_coords_for_route(self, route_id, direction_id):
        """
        Look up simplified GTFS road-hugging polyline `[[lat, lon], ...]` for
        `(route_id, direction_id)`. Called ONLY for the final Top 5 displayed routes.
        """
        if not (self._has_canonical_table and self._has_shapes_table):
            return None
        key = (str(route_id or ""), str(direction_id or "0"))
        if key in self._shape_cache:
            return self._shape_cache[key]
        with self._lock:
            row = self._conn.execute(
                """
                SELECT rs.coords_json
                FROM canonical_trips ct
                JOIN route_shapes rs ON rs.shape_id = ct.shape_id
                WHERE ct.route_id = ? AND ct.direction_id = ?
                LIMIT 1
                """,
                key,
            ).fetchone()
        coords = json.loads(row["coords_json"]) if row and row["coords_json"] else None
        self._shape_cache[key] = coords
        return coords

    def get_bus_metadata(self, line_name):
        cname = normalize_c_line_name(line_name)
        with self._lock:
            row = self._conn.execute(
                """
                SELECT c_name, display_name, agency_name, long_name, frequency_min, is_light_rail
                FROM routes
                WHERE c_name = ?
                LIMIT 1
                """,
                (cname,),
            ).fetchone()
        if row is None:
            return {
                "name": str(line_name),
                "display_name": str(line_name),
                "operator": "תחבורה ציבורית",
                "origin": "",
                "destination": "",
                "via": [],
                "distance": 200,
                "duration": 20,
                "frequency": 15,
                "is_light_rail": False,
            }
        long_name = row["long_name"] or ""
        parts = long_name.split("<->")
        origin = parts[0].strip() if parts else long_name
        dest = parts[1].strip() if len(parts) > 1 else ""
        return {
            "name": row["c_name"],
            "display_name": format_line_display_name(
                row["display_name"], bool(row["is_light_rail"]), row["c_name"]
            ),
            "operator": row["agency_name"],
            "origin": origin,
            "destination": dest,
            "via": [],
            "distance": 150 if row["is_light_rail"] else 200,
            "duration": 20,
            "frequency": int(row["frequency_min"]),
            "is_light_rail": bool(row["is_light_rail"]),
        }

    def get_stop_lines_for_c(self, stop_id):
        stop = self.get_stop(stop_id)
        if stop is None:
            raise KeyError(f"Unknown stop_id: {stop_id}")
        rows = self._fetch_raw_stop_lines(stop_id)
        return [
            (
                row["c_name"],
                int(stop["distance_to_center_m"]),
                int(row["base_duration_min"]),
                int(row["frequency_min"]),
            )
            for row in rows
        ]

    def get_line_corridors(self):
        return []

    def get_stop_lines_with_status(
        self,
        stop_id,
        mode="live",
        hist_day=None,
        hist_period=None,
    ):
        """
        Return `(c_tuples, extra_meta_by_line, status_dict)` for ANY Jerusalem stop.

        - `mode="live"`: Zero outbound HTTP calls. Computes deterministic clock-based
          next-arrival countdown (`minutes_until`, `עכשיו` / `<N>'`) from GTFS headway,
          pushes active snapshot into `libbuscache.so`, and tags `זמן אמת • לו"ז GTFS`.
        - `mode="offline"`: Computes O(1) `start`/`middle`/`end` historical delays from
          SQLite `route_position`, pushes snapshot into `libbuscache.so`, reads back from
          `cache_binding.get_cached_buses()`, and tags `לא מקוון • מטמון C`.
        """
        sid = str(stop_id)
        stop = self.get_stop(sid)
        if stop is None:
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

        rows = self._fetch_raw_stop_lines(sid)
        now_dt = self._now_fn()
        ts = datetime.now(timezone.utc).isoformat(timespec="seconds")

        if norm_mode == "live":
            c_tuples = []
            cache_entries = []
            extra_meta = {}

            for row in rows:
                c_name = row["c_name"]
                freq = int(row["frequency_min"])
                minutes_until = compute_next_arrival_minutes(freq, now=now_dt)
                countdown_he = format_live_countdown_he(minutes_until)
                base_dur = int(row["base_duration_min"])
                # Line distance reflects realistic headway-scaled / campus distance for C sort
                line_dist = int(stop["distance_to_center_m"])
                c_tuples.append((c_name, line_dist, base_dur, freq))
                cache_entries.append((encode_c_cache_key(sid, c_name), line_dist, base_dur, freq))

                long_name = row["long_name"] or ""
                parts = long_name.split("<->")
                orig_txt = parts[0].strip() if parts else long_name
                dest_txt = parts[1].strip() if len(parts) > 1 else ""
                summary_he = row["route_summary_he"]
                full_he = row["full_route_he"]
                if not summary_he:
                    summary_he, full_he = build_route_summary_he(orig_txt, dest_txt, long_name=long_name)
                is_lr = bool(row["is_light_rail"])
                extra_meta[c_name] = {
                    "display_name": format_line_display_name(row["display_name"], is_lr, c_name),
                    "operator": row["agency_name"],
                    "origin": orig_txt,
                    "destination": dest_txt,
                    "route_summary_he": summary_he,
                    "full_route_he": full_he or long_name,
                    "is_light_rail": is_lr,
                    "is_live": True,
                    "minutes_until": minutes_until,
                    "live_countdown_he": countdown_he,
                    "route_position": row["route_position"],
                    "position_he": POSITION_LABELS_HE.get(row["route_position"], "אמצע מסלול"),
                }

            self._push_entries_to_c_cache(cache_entries)
            return (
                c_tuples,
                extra_meta,
                {
                    "source": "live",
                    "reason": "gtfs_clock_live",
                    "status_label_he": 'זמן אמת • לו"ז GTFS',
                    "last_updated": ts,
                    "historical_slot": slot_info,
                },
            )

        # Offline mode: compute O(1) historical metrics, push to libbuscache.so, read from C cache!
        cache_entries = []
        extra_meta = {}
        for row in rows:
            c_name = row["c_name"]
            freq = int(row["frequency_min"])
            hist = compute_historical_delay_o1(
                c_name,
                int(row["base_duration_min"]),
                row["route_position"],
                day_key,
                period_key,
                stop_code=sid,
                is_light_rail=bool(row["is_light_rail"]),
            )
            line_dist = int(stop["distance_to_center_m"])
            cache_entries.append(
                (encode_c_cache_key(sid, c_name), line_dist, int(hist["avg_duration_min"]), freq)
            )
            long_name = row["long_name"] or ""
            parts = long_name.split("<->")
            orig_txt = parts[0].strip() if parts else long_name
            dest_txt = parts[1].strip() if len(parts) > 1 else ""
            summary_he = row["route_summary_he"]
            full_he = row["full_route_he"]
            if not summary_he:
                summary_he, full_he = build_route_summary_he(orig_txt, dest_txt, long_name=long_name)
            is_lr = bool(row["is_light_rail"])
            extra_meta[c_name] = {
                "display_name": format_line_display_name(row["display_name"], is_lr, c_name),
                "operator": row["agency_name"],
                "origin": orig_txt,
                "destination": dest_txt,
                "route_summary_he": summary_he,
                "full_route_he": full_he or long_name,
                "is_light_rail": is_lr,
                "is_live": False,
                "route_position": hist["route_position"],
                "position_he": hist["position_he"],
                "avg_arrival_delay_min": hist["avg_arrival_delay_min"],
                "sample_count": hist["sample_count"],
                "historical_badge_he": hist["historical_badge_he"],
            }

        with _C_CACHE_LOCK:
            try:
                update_cache_from_network(cache_entries[:BUS_CACHE_CAPACITY])
                self._last_cache_updated = datetime.now(timezone.utc).isoformat(timespec="seconds")
            except (CacheUpdateError, ValueError, TypeError):
                pass
            cached = get_cached_buses()

        prefix = f"s{sid}l"
        c_tuples = []
        for ckey, dist, dur, freq in cached:
            if ckey.startswith(prefix):
                _, cname = decode_c_cache_key(ckey)
                if cname:
                    c_tuples.append((cname, int(dist), int(dur), int(freq)))

        return (
            c_tuples,
            extra_meta,
            {
                "source": "c_cache_historical",
                "reason": "offline_mode",
                "status_label_he": "לא מקוון • מטמון C",
                "last_updated": self._last_cache_updated,
                "historical_slot": slot_info,
            },
        )

    def _build_segment_coords_and_time(self, route_id, direction_id, seq_start, seq_end):
        """Fetch ordered stop_codes, coords, and exact hop duration sum for a SQLite corridor segment."""
        with self._lock:
            edges = self._conn.execute(
                """
                SELECT from_stop_code, to_stop_code, hop_minutes
                FROM corridor_edges
                WHERE route_id = ? AND direction_id = ? AND seq_order >= ? AND seq_order < ?
                ORDER BY seq_order ASC
                """,
                (route_id, direction_id, int(seq_start), int(seq_end)),
            ).fetchall()

        if not edges:
            return [], [], 0

        path_ids = [str(edges[0]["from_stop_code"])]
        ride_min = 0
        for e in edges:
            path_ids.append(str(e["to_stop_code"]))
            ride_min += int(e["hop_minutes"])

        placeholders = ",".join("?" for _ in path_ids)
        with self._lock:
            stop_rows = self._conn.execute(
                f"SELECT stop_code, lat, lon, name_he FROM stops WHERE stop_code IN ({placeholders})",
                path_ids,
            ).fetchall()
        stop_map = {str(r["stop_code"]): r for r in stop_rows}
        coords = [
            [float(stop_map[sc]["lat"]), float(stop_map[sc]["lon"])]
            for sc in path_ids
            if sc in stop_map
        ]
        return path_ids, coords, max(1, ride_min)

    def find_sqlite_candidates(
        self,
        origin_lat,
        origin_lon,
        dest_lat,
        dest_lon,
        origin_label="Origin",
        dest_label="Destination",
        mode="live",
        hist_day=None,
        hist_period=None,
        max_origin_stops=6,
        max_dest_stops=6,
        max_walk_to_stop_m=750,
        max_transfer_walk_m=250,
        max_candidates=150,
    ):
        """
        Fast pre-filtered SQLite route candidate generator for All-Jerusalem
        (direct + 1-transfer routes including Bus <-> Light Rail transfers).
        Deduplicates early per `(line1, line2)` and caps at `max_candidates`
        BEFORE passing tuples to C `bus_quick_sort()`.
        """
        origin_nearby = self.get_nearby_stops_bbox(
            origin_lat, origin_lon, max_walk_m=max_walk_to_stop_m, max_stops=max_origin_stops, include_nearest_lr=True
        )
        dest_nearby = self.get_nearby_stops_bbox(
            dest_lat, dest_lon, max_walk_m=max_walk_to_stop_m, max_stops=max_dest_stops, include_nearest_lr=True
        )
        if not origin_nearby or not dest_nearby:
            return []

        o_map = {s["stop_code"]: (s, w) for s, w in origin_nearby}
        d_map = {s["stop_code"]: (s, w) for s, w in dest_nearby}
        o_codes = list(o_map.keys())
        d_codes = list(d_map.keys())

        o_ph = ",".join("?" for _ in o_codes)
        d_ph = ",".join("?" for _ in d_codes)

        now_dt = self._now_fn()
        norm_mode = str(mode or "live").strip().lower()
        day_key, period_key = normalize_historical_slot(hist_day, hist_period)

        def calc_leg_timing(c_name, base_ride, freq, route_pos, stop_code, is_lr, is_first_leg):
            if norm_mode == "offline":
                hist = compute_historical_delay_o1(
                    c_name,
                    base_ride,
                    route_pos,
                    day_key,
                    period_key,
                    stop_code=stop_code,
                    is_light_rail=is_lr,
                )
                wait_min = max(2, int(round(freq / 2.0))) + int(hist["avg_arrival_delay_min"])
                extra_ride = max(0, int(hist["avg_duration_min"]) - int(base_ride))
                ride_min = int(base_ride) + min(extra_ride, max(1, int(round(base_ride * 0.35)))) if extra_ride > 0 else int(base_ride)
                return wait_min, ride_min, hist["historical_badge_he"], hist["position_he"]
            # Normal live mode: deterministic clock-based countdown for Leg 1, half-headway for transfer Leg 2
            wait_min = (
                compute_next_arrival_minutes(freq, now=now_dt)
                if is_first_leg
                else max(2, int(round(freq / 2.0)))
            )
            return wait_min, int(base_ride), None, POSITION_LABELS_HE.get(route_pos, "אמצע מסלול")

        origin_coords = [float(origin_lat), float(origin_lon)]
        dest_coords = [float(dest_lat), float(dest_lon)]

        # 1) Direct routes via single indexed SQLite JOIN
        with self._lock:
            direct_rows = self._conn.execute(
                f"""
                SELECT
                    a.stop_code AS s1,
                    b.stop_code AS s2,
                    a.route_id,
                    a.direction_id,
                    a.c_name,
                    a.display_name,
                    a.stop_sequence AS seq1,
                    b.stop_sequence AS seq2,
                    a.route_position,
                    a.frequency_min,
                    a.is_light_rail,
                    r.agency_name
                FROM stop_lines a
                JOIN stop_lines b
                  ON a.route_id = b.route_id
                 AND a.direction_id = b.direction_id
                 AND a.stop_sequence < b.stop_sequence
                JOIN routes r ON r.route_id = a.route_id
                WHERE a.stop_code IN ({o_ph}) AND b.stop_code IN ({d_ph})
                """,
                o_codes + d_codes,
            ).fetchall()

        # Early deduplication per `(c_name, None)` keeping lowest estimated total duration
        best_direct_by_line = {}
        for row in direct_rows:
            s1, s2 = str(row["s1"]), str(row["s2"])
            if s1 == s2:
                continue
            s1_obj, w1 = o_map[s1]
            s2_obj, w2 = d_map[s2]
            hops = int(row["seq2"]) - int(row["seq1"])
            est_score = estimate_walk_minutes(w1) + estimate_walk_minutes(w2) + hops * 2 + int(row["frequency_min"]) // 2
            key = (row["c_name"], bool(row["is_light_rail"]))
            if key not in best_direct_by_line or est_score < best_direct_by_line[key][0]:
                best_direct_by_line[key] = (est_score, row)

        candidates = []
        for _, row in best_direct_by_line.values():
            s1, s2 = str(row["s1"]), str(row["s2"])
            s1_obj, w1 = o_map[s1]
            s2_obj, w2 = d_map[s2]
            path_ids, coords, raw_ride = self._build_segment_coords_and_time(
                row["route_id"], row["direction_id"], row["seq1"], row["seq2"]
            )
            if not path_ids:
                continue
            is_lr = bool(row["is_light_rail"])
            disp = format_line_display_name(row["display_name"], is_lr, row["c_name"])
            wait_min, ride_min, hist_badge, _ = calc_leg_timing(
                row["c_name"], raw_ride, int(row["frequency_min"]), row["route_position"], s1, is_lr, True
            )

            legs = []
            if w1 > 0:
                legs.append({
                    "type": "walk", "label": "Walk to stop", "line": None,
                    "from_name": origin_label, "to_name": s1_obj["name_he"],
                    "from_stop_id": None, "to_stop_id": s1,
                    "duration_min": estimate_walk_minutes(w1), "distance_m": int(w1),
                    "frequency_min": 0, "coords": [origin_coords, [s1_obj["lat"], s1_obj["lon"]]],
                })
            legs.append({
                "type": "wait", "label": f"Wait for Line {disp}", "line": disp,
                "c_line": row["c_name"], "alternative_lines": [disp],
                "from_name": s1_obj["name_he"], "to_name": s1_obj["name_he"],
                "from_stop_id": s1, "to_stop_id": s1, "duration_min": int(wait_min),
                "distance_m": 0, "frequency_min": int(row["frequency_min"]),
                "is_light_rail": is_lr, "coords": [[s1_obj["lat"], s1_obj["lon"]]],
            })
            legs.append({
                "type": "bus", "label": f"Ride {disp}" if is_lr else f"Ride Line {disp}",
                "line": disp, "c_line": row["c_name"], "alternative_lines": [disp],
                "route_id": str(row["route_id"]), "direction_id": str(row["direction_id"]),
                "operator": row["agency_name"],
                "from_name": s1_obj["name_he"], "to_name": s2_obj["name_he"],
                "from_stop_id": s1, "to_stop_id": s2, "stop_count": len(path_ids) - 1,
                "path_ids": path_ids, "duration_min": int(ride_min), "distance_m": 0,
                "frequency_min": int(row["frequency_min"]), "is_light_rail": is_lr, "coords": coords,
            })
            if w2 > 0:
                legs.append({
                    "type": "walk", "label": "Walk to destination", "line": None,
                    "from_name": s2_obj["name_he"], "to_name": dest_label,
                    "from_stop_id": s2, "to_stop_id": None,
                    "duration_min": estimate_walk_minutes(w2), "distance_m": int(w2),
                    "frequency_min": 0, "coords": [[s2_obj["lat"], s2_obj["lon"]], dest_coords],
                })
            cand = {
                "is_walk_only": False,
                "transfers": 0,
                "lines": [disp],
                "c_lines": [row["c_name"]],
                "has_light_rail": is_lr,
                "summary": f"Direct: {disp}",
                "legs": legs,
            }
            if hist_badge:
                cand["historical_badge_he"] = hist_badge
            candidates.append(cand)

        # 2) Pre-filtered 1-Transfer routes (same-stop AND <= 250m nearby transfers including Light Rail)
        # Fetch downstream stops reachable from origin lines and upstream stops reaching dest lines
        with self._lock:
            leg1_rows = self._conn.execute(
                f"""
                SELECT
                    a.stop_code AS s1,
                    b.stop_code AS t1,
                    a.route_id,
                    a.direction_id,
                    a.c_name,
                    a.display_name,
                    a.stop_sequence AS seq1,
                    b.stop_sequence AS seq_t1,
                    a.route_position,
                    a.frequency_min,
                    a.is_light_rail,
                    r.agency_name,
                    st.lat AS t1_lat,
                    st.lon AS t1_lon,
                    st.name_he AS t1_name
                FROM stop_lines a
                JOIN stop_lines b
                  ON a.route_id = b.route_id
                 AND a.direction_id = b.direction_id
                 AND a.stop_sequence < b.stop_sequence
                JOIN routes r ON r.route_id = a.route_id
                JOIN stops st ON st.stop_code = b.stop_code
                WHERE a.stop_code IN ({o_ph})
                  AND (b.stop_sequence - a.stop_sequence) <= 22
                """,
                o_codes,
            ).fetchall()

            leg2_rows = self._conn.execute(
                f"""
                SELECT
                    a.stop_code AS t2,
                    b.stop_code AS s2,
                    a.route_id,
                    a.direction_id,
                    a.c_name,
                    a.display_name,
                    a.stop_sequence AS seq_t2,
                    b.stop_sequence AS seq2,
                    a.route_position,
                    a.frequency_min,
                    a.is_light_rail,
                    r.agency_name,
                    st.lat AS t2_lat,
                    st.lon AS t2_lon,
                    st.name_he AS t2_name
                FROM stop_lines a
                JOIN stop_lines b
                  ON a.route_id = b.route_id
                 AND a.direction_id = b.direction_id
                 AND a.stop_sequence < b.stop_sequence
                JOIN routes r ON r.route_id = a.route_id
                JOIN stops st ON st.stop_code = a.stop_code
                WHERE b.stop_code IN ({d_ph})
                  AND (b.stop_sequence - a.stop_sequence) <= 22
                """,
                d_codes,
            ).fetchall()

        # Index leg2 by spatial grid cell (~0.0025 deg ~ 250m) for O(1) nearby transfer lookup
        CELL_DEG = 0.0025
        leg2_by_cell = {}
        for r2 in leg2_rows:
            cx = int(math.floor(float(r2["t2_lat"]) / CELL_DEG))
            cy = int(math.floor(float(r2["t2_lon"]) / CELL_DEG))
            leg2_by_cell.setdefault((cx, cy), []).append(r2)

        best_transfer_by_pair = {}
        for r1 in leg1_rows:
            t1_lat, t1_lon = float(r1["t1_lat"]), float(r1["t1_lon"])
            cx = int(math.floor(t1_lat / CELL_DEG))
            cy = int(math.floor(t1_lon / CELL_DEG))
            s1 = str(r1["s1"])
            t1 = str(r1["t1"])
            if t1 in d_map:
                continue  # Already covered as direct route

            _, w1 = o_map[s1]
            hops1 = int(r1["seq_t1"]) - int(r1["seq1"])

            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for r2 in leg2_by_cell.get((cx + dx, cy + dy), ()):
                        if r2["c_name"] == r1["c_name"] and bool(r2["is_light_rail"]) == bool(r1["is_light_rail"]):
                            continue
                        t2 = str(r2["t2"])
                        s2 = str(r2["s2"])
                        if s2 == s1 or t2 == s1 or t1 == s2:
                            continue
                        if t1 == t2:
                            twalk = 0
                        else:
                            twalk = haversine_meters(t1_lat, t1_lon, r2["t2_lat"], r2["t2_lon"])
                            if twalk > max_transfer_walk_m:
                                continue

                        _, w2 = d_map[s2]
                        hops2 = int(r2["seq2"]) - int(r2["seq_t2"])
                        est_score = (
                            estimate_walk_minutes(w1)
                            + estimate_walk_minutes(twalk)
                            + estimate_walk_minutes(w2)
                            + (hops1 + hops2) * 2
                            + (int(r1["frequency_min"]) + int(r2["frequency_min"])) // 2
                        )
                        pair_key = (
                            r1["c_name"],
                            bool(r1["is_light_rail"]),
                            r2["c_name"],
                            bool(r2["is_light_rail"]),
                        )
                        if pair_key not in best_transfer_by_pair or est_score < best_transfer_by_pair[pair_key][0]:
                            best_transfer_by_pair[pair_key] = (est_score, r1, r2, twalk)

        # Materialize up to (max_candidates - len(direct)) best 1-transfer candidates for C quick_sort
        remaining_budget = max(0, int(max_candidates) - len(candidates))
        # Prioritize diverse transfer pairs (including Light Rail pairs first if abundant)
        transfer_items = list(best_transfer_by_pair.values())
        if len(transfer_items) > remaining_budget:
            # Keep pairs using cheapest heuristic score (C still performs final exact sort!)
            transfer_items = sorted(transfer_items, key=lambda x: x[0])[:remaining_budget]

        for _, r1, r2, twalk in transfer_items:
            s1, t1 = str(r1["s1"]), str(r1["t1"])
            t2, s2 = str(r2["t2"]), str(r2["s2"])
            p1, c1, ride1_raw = self._build_segment_coords_and_time(
                r1["route_id"], r1["direction_id"], r1["seq1"], r1["seq_t1"]
            )
            p2, c2, ride2_raw = self._build_segment_coords_and_time(
                r2["route_id"], r2["direction_id"], r2["seq_t2"], r2["seq2"]
            )
            if not p1 or not p2:
                continue
            # Zero revisited stops / cycles check
            overlap = set(p1).intersection(p2)
            expected_overlap = {t1} if t1 == t2 else set()
            if overlap != expected_overlap:
                continue

            s1_obj, w1 = o_map[s1]
            s2_obj, w2 = d_map[s2]
            is_lr1, is_lr2 = bool(r1["is_light_rail"]), bool(r2["is_light_rail"])
            disp1 = format_line_display_name(r1["display_name"], is_lr1, r1["c_name"])
            disp2 = format_line_display_name(r2["display_name"], is_lr2, r2["c_name"])

            wait1, ride1, hist_badge1, _ = calc_leg_timing(
                r1["c_name"], ride1_raw, int(r1["frequency_min"]), r1["route_position"], s1, is_lr1, True
            )
            wait2, ride2, _, _ = calc_leg_timing(
                r2["c_name"], ride2_raw, int(r2["frequency_min"]), r2["route_position"], t2, is_lr2, False
            )

            legs = []
            if w1 > 0:
                legs.append({
                    "type": "walk", "label": "Walk to stop", "line": None,
                    "from_name": origin_label, "to_name": s1_obj["name_he"],
                    "from_stop_id": None, "to_stop_id": s1,
                    "duration_min": estimate_walk_minutes(w1), "distance_m": int(w1),
                    "frequency_min": 0, "coords": [origin_coords, [s1_obj["lat"], s1_obj["lon"]]],
                })
            legs.append({
                "type": "wait", "label": f"Wait for Line {disp1}", "line": disp1,
                "c_line": r1["c_name"], "alternative_lines": [disp1],
                "from_name": s1_obj["name_he"], "to_name": s1_obj["name_he"],
                "from_stop_id": s1, "to_stop_id": s1, "duration_min": int(wait1),
                "distance_m": 0, "frequency_min": int(r1["frequency_min"]),
                "is_light_rail": is_lr1, "coords": [[s1_obj["lat"], s1_obj["lon"]]],
            })
            legs.append({
                "type": "bus", "label": f"Ride {disp1}" if is_lr1 else f"Ride Line {disp1}",
                "line": disp1, "c_line": r1["c_name"], "alternative_lines": [disp1],
                "route_id": str(r1["route_id"]), "direction_id": str(r1["direction_id"]),
                "operator": r1["agency_name"],
                "from_name": s1_obj["name_he"], "to_name": r1["t1_name"],
                "from_stop_id": s1, "to_stop_id": t1, "stop_count": len(p1) - 1,
                "path_ids": p1, "duration_min": int(ride1), "distance_m": 0,
                "frequency_min": int(r1["frequency_min"]), "is_light_rail": is_lr1, "coords": c1,
            })
            if twalk > 0:
                legs.append({
                    "type": "walk", "label": "Transfer walk", "line": None,
                    "from_name": r1["t1_name"], "to_name": r2["t2_name"],
                    "from_stop_id": t1, "to_stop_id": t2,
                    "duration_min": estimate_walk_minutes(twalk), "distance_m": int(twalk),
                    "frequency_min": 0,
                    "coords": [[float(r1["t1_lat"]), float(r1["t1_lon"])], [float(r2["t2_lat"]), float(r2["t2_lon"])]],
                })
            legs.append({
                "type": "wait", "label": f"Transfer wait ({disp2})", "line": disp2,
                "c_line": r2["c_name"], "alternative_lines": [disp2],
                "from_name": r2["t2_name"], "to_name": r2["t2_name"],
                "from_stop_id": t2, "to_stop_id": t2, "duration_min": int(wait2),
                "distance_m": 0, "frequency_min": int(r2["frequency_min"]),
                "is_light_rail": is_lr2, "coords": [[float(r2["t2_lat"]), float(r2["t2_lon"])]],
            })
            legs.append({
                "type": "bus", "label": f"Ride {disp2}" if is_lr2 else f"Ride Line {disp2}",
                "line": disp2, "c_line": r2["c_name"], "alternative_lines": [disp2],
                "route_id": str(r2["route_id"]), "direction_id": str(r2["direction_id"]),
                "operator": r2["agency_name"],
                "from_name": r2["t2_name"], "to_name": s2_obj["name_he"],
                "from_stop_id": t2, "to_stop_id": s2, "stop_count": len(p2) - 1,
                "path_ids": p2, "duration_min": int(ride2), "distance_m": 0,
                "frequency_min": int(r2["frequency_min"]), "is_light_rail": is_lr2, "coords": c2,
            })
            if w2 > 0:
                legs.append({
                    "type": "walk", "label": "Walk to destination", "line": None,
                    "from_name": s2_obj["name_he"], "to_name": dest_label,
                    "from_stop_id": s2, "to_stop_id": None,
                    "duration_min": estimate_walk_minutes(w2), "distance_m": int(w2),
                    "frequency_min": 0, "coords": [[s2_obj["lat"], s2_obj["lon"]], dest_coords],
                })
            cand = {
                "is_walk_only": False,
                "transfers": 1,
                "lines": [disp1, disp2],
                "c_lines": [r1["c_name"], r2["c_name"]],
                "has_light_rail": is_lr1 or is_lr2,
                "summary": f"1 Transfer: {disp1} -> {disp2}",
                "legs": legs,
            }
            if hist_badge1:
                cand["historical_badge_he"] = hist_badge1
            candidates.append(cand)

        return candidates[:max_candidates]

