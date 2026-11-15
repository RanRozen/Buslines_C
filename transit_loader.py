import json
from pathlib import Path
from bus_binding import quick_sort, DISTANCE, DURATION, FREQUENCY

DATA_FILE = Path(__file__).resolve().parent / "jerusalem_givat_ram_transit.json"


def load_transit_data(file_path=DATA_FILE):
    """Load the full JSON transit data."""
    with open(file_path, "r", encoding="utf-8") as f:
        return json.load(f)


def get_all_c_buses(data=None):
    """
    Returns the pre-formatted list of tuples (name, distance, duration, frequency)
    ready for immediate, zero-conversion sorting in the C library.
    """
    if data is None:
        data = load_transit_data()
    return [tuple(bus) for bus in data["c_bus_lines"]]


def get_buses_for_stop(stop_id, data=None):
    """
    Returns the C-compatible bus list for a specific stop near Givat Ram.
    """
    if data is None:
        data = load_transit_data()
    for stop in data["stops"]:
        if str(stop["stop_id"]) == str(stop_id):
            return [tuple(bus) for bus in stop["buses_c_format"]]
    return []


def print_buses(title, buses):
    print(f"\n=== {title} ===")
    print(f"{'Line':<8}{'Distance (m)':<15}{'Duration (min)':<18}{'Frequency (min)':<15}")
    print("-" * 56)
    for name, distance, duration, frequency in buses:
        print(f"{name:<8}{distance:<15}{duration:<18}{frequency:<15}")


def main():
    data = load_transit_data()
    print("Loaded Jerusalem / Givat Ram transit data.")
    print(f"Total stops in dataset: {len(data['stops'])}")
    print(f"Total bus lines: {len(data['buses'])}")

    # 1. Sort all campus lines by DURATION using C quick_sort
    all_buses = get_all_c_buses(data)
    sorted_by_duration = quick_sort(all_buses, DURATION)
    print_buses("All Givat Ram Lines Sorted by DURATION (C quick_sort)", sorted_by_duration)

    # 2. Sort all campus lines by DISTANCE using C quick_sort
    sorted_by_distance = quick_sort(all_buses, DISTANCE)
    print_buses("All Givat Ram Lines Sorted by DISTANCE (C quick_sort)", sorted_by_distance)

    # 3. Sort all campus lines by FREQUENCY using C quick_sort
    sorted_by_frequency = quick_sort(all_buses, FREQUENCY)
    print_buses("All Givat Ram Lines Sorted by FREQUENCY (C quick_sort)", sorted_by_frequency)

    # 4. Demonstrate querying a specific stop: Stop 4190 (Entrance Terminal / Balfour)
    stop_4190_buses = get_buses_for_stop("4190", data)
    recommended_4190 = quick_sort(stop_4190_buses, DURATION)
    print_buses("Stop 4190 (Safra Entrance Terminal) - Recommended by DURATION", recommended_4190)

    # 5. Demonstrate querying Stop 1302 (Zweig Dorms)
    stop_1302_buses = get_buses_for_stop("1302", data)
    recommended_1302 = quick_sort(stop_1302_buses, DURATION)
    print_buses("Stop 1302 (Zweig Dormitories) - Recommended by DURATION", recommended_1302)


if __name__ == "__main__":
    main()
