import json
import random
from pathlib import Path

from bus_binding import quick_sort, DURATION
from cache_binding import get_cached_buses, init_cache, update_cache_from_network

# Last timetable saved on campus, used when the live feed drops.
CACHED_GIVAT_RAM_BUSES = [
    ("9", 190, 16, 9),
    ("14", 230, 22, 10),
    ("19", 360, 31, 6),
]

# Live feed for lines that stop at Givat Ram / Hebrew University Edmond J. Safra campus.
LIVE_GIVAT_RAM_BUSES = [
    ("14", 220, 18, 12),
    ("68", 280, 24, 6),
    ("19", 340, 27, 8),
    ("34", 510, 36, 5),
]

# Load real Givat Ram live transit data if available
DATA_PATH = Path(__file__).resolve().parent / "jerusalem_givat_ram_transit.json"
if DATA_PATH.exists():
    try:
        with open(DATA_PATH, "r", encoding="utf-8") as f:
            transit_data = json.load(f)
            if "c_bus_lines" in transit_data and transit_data["c_bus_lines"]:
                LIVE_GIVAT_RAM_BUSES = [tuple(b) for b in transit_data["c_bus_lines"]]
    except Exception:
        pass


def fetch_buses_from_api():
    if random.random() < 0.5:
        raise ConnectionError("transit API unreachable")
    return list(LIVE_GIVAT_RAM_BUSES)


def load_active_buses():
    try:
        buses = fetch_buses_from_api()
    except ConnectionError as error:
        print(f"warning: network drop ({error}); using the last cached buses")
        return get_cached_buses()

    update_cache_from_network(buses)
    return get_cached_buses()


def sort_buses(buses):
    print("sorting via C")
    return quick_sort(buses, DURATION)


def show_route(title, buses):
    print(title)
    for name, distance, duration, frequency in buses:
        print(f"line {name}: {duration} min, {distance} m, every {frequency} min")


def main():
    init_cache()
    update_cache_from_network(CACHED_GIVAT_RAM_BUSES)

    active_buses = load_active_buses()
    recommended = sort_buses(active_buses)
    show_route("recommended route", recommended)


if __name__ == "__main__":
    main()
