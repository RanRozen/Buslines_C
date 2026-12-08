"""
Modular transit data provider for Stage 1 (local/temporary data only).

Isolates all dataset loading, geographic distance math, and local transit graph
definitions behind `TransitProvider` so Stage 2 can plug in live Jerusalem
transit APIs and C-cache offline fallback without modifying the C bridge,
route engine, or web UI.
"""

from abc import ABC, abstractmethod
import json
import math
from pathlib import Path

DATA_FILE = Path(__file__).resolve().parent / "jerusalem_givat_ram_transit.json"
EARTH_RADIUS_M = 6371000.0
WALK_SPEED_M_PER_MIN = 80.0

# Ordered local corridors built strictly from the 10 real Givat Ram stops and
# 12 real bus lines in jerusalem_givat_ram_transit.json.
# Each entry defines an ordered stop sequence and adjacent-hop ride minutes.
# Corridors are traversed in both directions for local Stage 1 routing.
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


class TransitProvider(ABC):
    """Abstract provider interface for local (Stage 1) and future live/cached (Stage 2) data."""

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
        return dict(self._data.get("metadata", {}))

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
        (falling back to the stop entry's distance) so sorting by DISTANCE within a
        single stop meaningfully distinguishes lines rather than tying them all to the
        same user-to-stop walking distance.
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
        """Return local directed stop corridors (forward + reverse) for Stage 1 routing."""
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
