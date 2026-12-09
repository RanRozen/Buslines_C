"""
Deterministic one-time generator for `historical_transit_stats.json`.

Produces realistic historical transit statistics across:
- All 10 stops and 12 lines from `jerusalem_givat_ram_transit.json`
- Days of week: Sunday (`sun`) through Friday (`fri`)
- Time windows: Morning (`morning`), Midday (`noon`), Evening (`evening`)
- Corridor stop positions: `start` (תחילת מסלול), `middle` (אמצע מסלול), `end` (סוף מסלול)

Cumulative boarding delay & duration physics (peak cumulative delay = X):
- start : avg_arrival_delay_min = 0,               avg_duration_min = base + X
- middle: avg_arrival_delay_min = round(0.5 * X),  avg_duration_min = base + round(0.5 * X)
- end   : avg_arrival_delay_min = X,               avg_duration_min = base + round(0.2 * X)
"""

import json
from pathlib import Path

from transit_provider import DATA_FILE, LOCAL_LINE_CORRIDORS

OUTPUT_FILE = Path(__file__).resolve().parent / "historical_transit_stats.json"

DAYS = [
    ("sun", "ראשון"),
    ("mon", "שני"),
    ("tue", "שלישי"),
    ("wed", "רביעי"),
    ("thu", "חמישי"),
    ("fri", "שישי"),
]

PERIODS = [
    ("morning", "בוקר"),
    ("noon", "צהריים"),
    ("evening", "ערב"),
]

POSITION_LABELS_HE = {
    "start": "תחילת מסלול",
    "middle": "אמצע מסלול",
    "end": "סוף מסלול",
}

# Named constants for peak cumulative delay X (minutes) by (day, period):
# Each value is (base_x, min_x, max_x) to keep per-line offsets within realistic bounds.
DELAY_PROFILE_BOUNDS = {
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

# Deterministic per-line congestion offset reflecting corridor length / city-center traffic
LINE_DELAY_OFFSET = {
    "68": 2,
    "66": 3,
    "7": 2,
    "19": 2,
    "14": 1,
    "9": 0,
    "42": 1,
    "100": 1,
    "504": 2,
    "35": -1,
    "69": -1,
    "16": -1,
}

# Base sample counts per period (realistic historical observation volume in 35..160)
PERIOD_SAMPLE_BASE = {
    "morning": 115,
    "noon": 82,
    "evening": 98,
}

DAY_SAMPLE_OFFSET = {
    "sun": 24,
    "mon": 12,
    "tue": 10,
    "wed": 14,
    "thu": 18,
    "fri": -38,
}

MIN_SAMPLE_COUNT = 35
MAX_SAMPLE_COUNT = 160


def classify_route_position(line_name, stop_id):
    """Classify a (line, stop) pair as 'start', 'middle', or 'end' along its corridor."""
    corridor = LOCAL_LINE_CORRIDORS.get(str(line_name))
    if corridor is None:
        return "end" if str(stop_id) == "1953" else "middle"

    stops = corridor["stops"]
    if str(stop_id) not in stops:
        return "middle"

    idx = stops.index(str(stop_id))
    last_idx = len(stops) - 1
    if last_idx <= 0:
        return "end"
    if idx == 0:
        return "start"
    if idx == last_idx:
        return "end"

    ratio = idx / float(last_idx)
    if ratio <= 0.25:
        return "start"
    if ratio >= 0.75:
        return "end"
    return "middle"


def compute_position_metrics(base_duration, peak_x, position):
    """Apply cumulative boarding delay & duration physics for start/middle/end."""
    if position == "start":
        arrival_delay = 0
        duration = base_duration + peak_x
    elif position == "middle":
        half_x = int(round(0.5 * peak_x))
        arrival_delay = half_x
        duration = base_duration + half_x
    else:  # "end"
        arrival_delay = peak_x
        duration = base_duration + int(round(0.2 * peak_x))
    return arrival_delay, duration


def compute_peak_x(line_name, day_key, period_key):
    base_x, min_x, max_x = DELAY_PROFILE_BOUNDS[(day_key, period_key)]
    offset = LINE_DELAY_OFFSET.get(str(line_name), 0)
    raw = base_x + offset
    return max(min_x, min(max_x, raw))


def compute_sample_count(line_name, stop_id, day_key, period_key):
    seed_val = (int(stop_id) % 19) + (sum(ord(c) for c in str(line_name)) % 17) - 12
    raw = PERIOD_SAMPLE_BASE[period_key] + DAY_SAMPLE_OFFSET[day_key] + seed_val
    return max(MIN_SAMPLE_COUNT, min(MAX_SAMPLE_COUNT, raw))


def generate_historical_stats(data_file=DATA_FILE, output_file=OUTPUT_FILE):
    with open(data_file, "r", encoding="utf-8") as handle:
        transit_data = json.load(handle)

    buses_by_name = {str(b["name"]): b for b in transit_data.get("buses", [])}
    stops = transit_data.get("stops", [])

    stop_positions = {}
    for stop in stops:
        sid = str(stop["stop_id"])
        stop_positions[sid] = {}
        for entry in stop.get("buses_c_format", []):
            line_name = str(entry[0])
            pos = classify_route_position(line_name, sid)
            stop_positions[sid][line_name] = {
                "route_position": pos,
                "position_he": POSITION_LABELS_HE[pos],
            }

    profiles = {}
    line_defaults = {}

    for day_key, day_he in DAYS:
        profiles[day_key] = {}
        line_defaults[day_key] = {}
        for period_key, period_he in PERIODS:
            profiles[day_key][period_key] = {}
            line_defaults[day_key][period_key] = {}

            for stop in stops:
                sid = str(stop["stop_id"])
                profiles[day_key][period_key][sid] = {}
                for entry in stop.get("buses_c_format", []):
                    line_name, stop_dist, base_dur, base_freq = entry
                    line_name = str(line_name)
                    bus_meta = buses_by_name.get(line_name)
                    line_dist = int(bus_meta["distance"]) if bus_meta else int(stop_dist)
                    pos = stop_positions[sid][line_name]["route_position"]
                    peak_x = compute_peak_x(line_name, day_key, period_key)
                    arrival_delay, avg_dur = compute_position_metrics(
                        int(base_dur), peak_x, pos
                    )
                    samples = compute_sample_count(line_name, sid, day_key, period_key)

                    profiles[day_key][period_key][sid][line_name] = {
                        "line": line_name,
                        "distance": line_dist,
                        "base_duration_min": int(base_dur),
                        "peak_cumulative_delay_x": peak_x,
                        "route_position": pos,
                        "position_he": POSITION_LABELS_HE[pos],
                        "avg_arrival_delay_min": arrival_delay,
                        "avg_duration_min": avg_dur,
                        "avg_frequency_min": int(base_freq),
                        "sample_count": samples,
                    }

            # Also cover all 12 lines at line level (including lines like 16)
            for line_name, bus_meta in buses_by_name.items():
                peak_x = compute_peak_x(line_name, day_key, period_key)
                pos = "end" if line_name == "69" else "middle"
                arrival_delay, avg_dur = compute_position_metrics(
                    int(bus_meta["duration"]), peak_x, pos
                )
                line_defaults[day_key][period_key][line_name] = {
                    "line": line_name,
                    "distance": int(bus_meta["distance"]),
                    "base_duration_min": int(bus_meta["duration"]),
                    "peak_cumulative_delay_x": peak_x,
                    "route_position": pos,
                    "position_he": POSITION_LABELS_HE[pos],
                    "avg_arrival_delay_min": arrival_delay,
                    "avg_duration_min": avg_dur,
                    "avg_frequency_min": int(bus_meta["frequency"]),
                    "sample_count": compute_sample_count(line_name, "4190", day_key, period_key),
                }

    payload = {
        "metadata": {
            "description": (
                "Pre-generated realistic historical transit profile for Jerusalem / Givat Ram "
                "covering 10 stops, 12 bus lines, Sunday-Friday, and Morning/Noon/Evening windows."
            ),
            "days": [{"key": k, "label_he": lbl} for k, lbl in DAYS],
            "periods": [{"key": k, "label_he": lbl} for k, lbl in PERIODS],
            "positions_he": POSITION_LABELS_HE,
            "physics": {
                "start": "avg_arrival_delay_min = 0; avg_duration_min = base_duration + X",
                "middle": "avg_arrival_delay_min = round(0.5 * X); avg_duration_min = base_duration + round(0.5 * X)",
                "end": "avg_arrival_delay_min = X; avg_duration_min = base_duration + round(0.2 * X)",
            },
        },
        "stop_positions": stop_positions,
        "profiles": profiles,
        "line_defaults": line_defaults,
    }

    with open(output_file, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)

    return payload


if __name__ == "__main__":
    result = generate_historical_stats()
    stop_count = len(result["stop_positions"])
    line_count = len(result["line_defaults"]["sun"]["morning"])
    slot_count = len(DAYS) * len(PERIODS)
    print(
        f"Generated {OUTPUT_FILE.name}: {stop_count} stops, {line_count} lines, "
        f"{slot_count} (day, period) slots."
    )
