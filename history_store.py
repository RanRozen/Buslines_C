"""
Lightweight automatic route history store persisted to `route_history.json`.

Integrated with Offline Mode so recent Route Planner searches can be reopened
in one click even when the network is unavailable.
"""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
import threading

HISTORY_FILE = Path(__file__).resolve().parent / "route_history.json"
FALLBACK_TMP_HISTORY_FILE = Path(tempfile.gettempdir()) / "route_history.json"
MAX_HISTORY_ITEMS = 10


def _resolve_default_history_file():
    env_path = os.environ.get("ROUTE_HISTORY_PATH")
    if env_path and env_path.strip():
        return Path(env_path.strip())
    return HISTORY_FILE


class RouteHistoryStore:
    """Thread-safe JSON persistence for recent Route Planner queries (capped at 10)."""

    def __init__(self, history_file=None, max_items=MAX_HISTORY_ITEMS):
        self._file = Path(history_file) if history_file is not None else _resolve_default_history_file()
        self._max_items = int(max_items)
        self._lock = threading.Lock()

    def _read_items_unlocked(self):
        if not self._file.exists():
            return []
        try:
            with open(self._file, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            return data if isinstance(data, list) else []
        except (OSError, json.JSONDecodeError):
            return []

    def _write_items_unlocked(self, items):
        try:
            self._file.parent.mkdir(parents=True, exist_ok=True)
            with open(self._file, "w", encoding="utf-8") as handle:
                json.dump(items, handle, ensure_ascii=False, indent=2)
            return
        except OSError:
            pass

        # Automatic fallback to /tmp/route_history.json on read-only container filesystems
        if self._file != FALLBACK_TMP_HISTORY_FILE:
            self._file = FALLBACK_TMP_HISTORY_FILE
            try:
                self._file.parent.mkdir(parents=True, exist_ok=True)
                with open(self._file, "w", encoding="utf-8") as handle:
                    json.dump(items, handle, ensure_ascii=False, indent=2)
            except OSError:
                pass

    def list_history(self):
        with self._lock:
            return list(self._read_items_unlocked())

    def record_route(
        self,
        origin,
        destination,
        sort_by,
        top_route=None,
        source="offline_gtfs",
        origin_stop_id=None,
        dest_stop_id=None,
    ):
        """
        Save a route search, deduplicating by (origin, destination) and keeping
        the most recent `MAX_HISTORY_ITEMS` entries.
        """
        o_key = (
            f"stop:{origin_stop_id}"
            if origin_stop_id
            else f"{round(float(origin['lat']), 4)},{round(float(origin['lon']), 4)}"
        )
        d_key = (
            f"stop:{dest_stop_id}"
            if dest_stop_id
            else f"{round(float(destination['lat']), 4)},{round(float(destination['lon']), 4)}"
        )
        pair_key = f"{o_key}->{d_key}"

        entry = {
            "pair_key": pair_key,
            "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "sort_by": str(sort_by),
            "source": str(source),
            "origin": {
                "lat": float(origin["lat"]),
                "lon": float(origin["lon"]),
                "label": str(origin.get("label", "מוצא")),
                "stop_id": str(origin_stop_id) if origin_stop_id else None,
            },
            "destination": {
                "lat": float(destination["lat"]),
                "lon": float(destination["lon"]),
                "label": str(destination.get("label", "יעד")),
                "stop_id": str(dest_stop_id) if dest_stop_id else None,
            },
            "top_summary": None,
        }

        if top_route:
            entry["top_summary"] = {
                "is_walk_only": bool(top_route.get("is_walk_only", False)),
                "lines": list(top_route.get("lines", [])),
                "transfers": int(top_route.get("transfers", 0)),
                "total_duration_min": int(top_route.get("total_duration_min", 0)),
                "total_walk_distance_m": int(top_route.get("total_walk_distance_m", 0)),
                "bottleneck_frequency_min": int(top_route.get("bottleneck_frequency_min", 0)),
            }

        with self._lock:
            items = self._read_items_unlocked()
            filtered = [item for item in items if item.get("pair_key") != pair_key]
            updated = [entry] + filtered[: self._max_items - 1]
            self._write_items_unlocked(updated)
            return entry

    def clear(self):
        with self._lock:
            self._write_items_unlocked([])
