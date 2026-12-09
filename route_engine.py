"""
Routing & C-sorting orchestrator for Stage 1 (Mode A: Stop View, Mode B: Route Planner).

CRITICAL INVARIANT:
Every sorted output returned to the API/UI is sorted exclusively by the compiled
C library (`libbus.so`) via `bus_binding.quick_sort` or `bus_binding.bubble_sort`.
No sorting is rewritten in Python.
"""

from bus_binding import (
    DISTANCE,
    DURATION,
    FREQUENCY,
    bubble_sort,
    quick_sort,
)
from transit_provider import (
    DAY_LABELS_HE,
    DEFAULT_LAT,
    DEFAULT_LOCATION_LABEL_HE,
    DEFAULT_LON,
    PERIOD_IN_HE,
    PERIOD_LABELS_HE,
    estimate_walk_minutes,
    haversine_meters,
    normalize_historical_slot,
)

NUMERIC_SORT_MAP = {
    "distance": DISTANCE,
    "duration": DURATION,
    "frequency": FREQUENCY,
}

MAX_TRANSFER_WALK_M = 300
MAX_NEARBY_STOPS = 4
NEARBY_STOP_RADIUS_M = 1500
MAX_DISPLAY_ROUTES = 5
MAX_WALK_ONLY_METERS = 1500
DEFAULT_NEARBY_STOPS_COUNT = 5
NEARBY_STOP_COLORS = (
    "#1D4ED8",  # Royal Blue
    "#DC2626",  # Crimson Red
    "#15803D",  # Emerald Green
    "#CA8A04",  # Gold / Mustard Yellow
    "#111827",  # Charcoal Black
)


def _rank_stops_by_distance_in_c(stops, ref_lat, ref_lon):
    """Rank stops in ascending Haversine walking distance using C bus_quick_sort."""
    if not stops:
        return []

    token_to_stop = {}
    token_to_dist = {}
    c_tuples = []
    for idx, stop in enumerate(stops):
        token = f"s{idx}"
        walk_m = haversine_meters(ref_lat, ref_lon, stop["lat"], stop["lon"])
        token_to_stop[token] = stop
        token_to_dist[token] = walk_m
        c_tuples.append((token, walk_m, 10, 1))

    sorted_tokens = quick_sort(c_tuples, DISTANCE)
    return [(token_to_stop[tok], token_to_dist[tok]) for tok, _, _, _ in sorted_tokens]


def get_stops_with_proximity(provider, user_lat=None, user_lon=None):
    """
    Return all stops enriched with Haversine walking distance & time, ordered by
    proximity in C (`bus_quick_sort` on DISTANCE).
    Identifies the nearest stop when user coordinates are provided.
    """
    stops = provider.get_stops()
    metadata = provider.get_metadata()
    campus = metadata.get("campus_center", {"lat": 31.7744, "lon": 35.1978})

    if user_lat is not None and user_lon is not None:
        ref_lat, ref_lon = float(user_lat), float(user_lon)
        walk_ref = "user"
    else:
        ref_lat, ref_lon = float(campus["lat"]), float(campus["lon"])
        walk_ref = "campus_center"

    ranked_stops = _rank_stops_by_distance_in_c(stops, ref_lat, ref_lon)
    nearest_stop_id = ranked_stops[0][0]["stop_id"] if (walk_ref == "user" and ranked_stops) else None

    enriched = []
    for stop, walk_m in ranked_stops:
        item = dict(stop)
        item["user_walk_distance_m"] = walk_m
        item["user_walk_minutes"] = estimate_walk_minutes(walk_m)
        item["walk_reference"] = walk_ref
        enriched.append(item)

    return {
        "campus_center": campus,
        "default_location": {
            "lat": DEFAULT_LAT,
            "lon": DEFAULT_LON,
            "label": DEFAULT_LOCATION_LABEL_HE,
        },
        "nearest_stop_id": nearest_stop_id,
        "stops": enriched,
    }


def _deduplicate_flat_lines_by_sort_key(flat_items, sort_key):
    """
    Smart deduplication for Tab 2 Flat / Individual view:
    Keep at most ONE entry per unique bus line across currently active stops,
    selecting the single most relevant stop instance for `sort_key`:
    - duration  -> min (line.duration, stop.walk_distance_m)
    - distance  -> min (stop.walk_distance_m, line.duration)
    - frequency -> min (line.frequency, stop.walk_distance_m)
    - name      -> min (stop.walk_distance_m, line.duration)
    """
    best_by_line = {}
    best_key_by_line = {}

    for item in flat_items:
        line_name = item["name"]
        if sort_key == "duration":
            rank_key = (item["duration"], item["stop_walk_distance_m"])
        elif sort_key == "distance":
            rank_key = (item["stop_walk_distance_m"], item["duration"])
        elif sort_key == "frequency":
            rank_key = (item["frequency"], item["stop_walk_distance_m"])
        else:  # "name"
            rank_key = (item["stop_walk_distance_m"], item["duration"])

        if line_name not in best_key_by_line or rank_key < best_key_by_line[line_name]:
            best_key_by_line[line_name] = rank_key
            best_by_line[line_name] = item

    return list(best_by_line.values())


def _sort_flat_nearby_lines_in_c(flat_items, sort_key):
    """
    Deduplicate by active sort key (one entry per unique bus line) and sort the
    resulting lines exclusively in C:
    - duration / distance / frequency -> bus_quick_sort via deterministic C-safe IDs.
      For `distance`, passes real `stop_walk_distance_m` into C `BusLine.distance`
      so C ranks lines by real walking distance to the winning boarding stop.
    - name -> bus_bubble_sort (strcmp) directly on unique bus line names.
    """
    deduped = _deduplicate_flat_lines_by_sort_key(flat_items, sort_key)
    if not deduped:
        return []

    if sort_key == "name":
        by_name = {}
        c_tuples = []
        for item in deduped:
            by_name[item["name"]] = item
            c_tuples.append(
                (item["name"], item["stop_walk_distance_m"], item["duration"], item["frequency"])
            )
        sorted_tuples = bubble_sort(c_tuples)
        return [by_name[name] for name, _, _, _ in sorted_tuples]

    token_to_item = {}
    c_tuples = []
    for idx, item in enumerate(deduped):
        token = f"f{idx}"
        token_to_item[token] = item
        c_distance = (
            item["stop_walk_distance_m"] if sort_key == "distance" else item["distance"]
        )
        c_tuples.append((token, c_distance, item["duration"], item["frequency"]))

    sorted_tuples = quick_sort(c_tuples, NUMERIC_SORT_MAP[sort_key])
    return [token_to_item[token] for token, _, _, _ in sorted_tuples]


def get_nearby_stops_grouped_lines(
    provider,
    sort_by="duration",
    user_lat=None,
    user_lon=None,
    count=DEFAULT_NEARBY_STOPS_COUNT,
    stop_ids=None,
    mode="live",
    hist_day=None,
    hist_period=None,
):
    """
    Tab 2 (קווים): Select the `count` (default 5) nearest stops using C
    `bus_quick_sort` (DISTANCE), assign 5 high-contrast colors, and return:
    - `groups`: each stop's bus lines sorted exclusively in C.
    - `flat_lines`: unified flat list across active stops sorted globally in C.
    """
    sort_key = str(sort_by).strip().lower()
    if sort_key not in ("duration", "distance", "frequency", "name"):
        raise ValueError("sort_by must be one of: duration, distance, frequency, name")
    if isinstance(count, bool) or not isinstance(count, int) or count <= 0:
        raise ValueError("count must be a positive integer")

    active_stop_filter = (
        {str(sid).strip() for sid in stop_ids if str(sid).strip()}
        if stop_ids is not None
        else None
    )

    stops = provider.get_stops()
    metadata = provider.get_metadata()
    campus = metadata.get("campus_center", {"lat": 31.7744, "lon": 35.1978})

    if user_lat is not None and user_lon is not None:
        ref_lat, ref_lon = float(user_lat), float(user_lon)
        walk_ref = "user"
    else:
        ref_lat, ref_lon = float(campus["lat"]), float(campus["lon"])
        walk_ref = "campus_center"

    ranked_stops = _rank_stops_by_distance_in_c(stops, ref_lat, ref_lon)
    top_stops = ranked_stops[:count]

    # Parallel prefetch when in live mode so 5 stops never serialize timeouts
    if str(mode).strip().lower() == "live" and hasattr(provider, "prefetch_stops_live"):
        provider.prefetch_stops_live([s["stop_id"] for s, _ in top_stops])

    c_function = "bus_bubble_sort" if sort_key == "name" else "bus_quick_sort"
    groups = []
    flat_candidates = []
    data_status = None

    for idx, (stop, _) in enumerate(top_stops):
        stop_result = get_sorted_stop_lines(
            provider,
            stop_id=stop["stop_id"],
            sort_by=sort_key,
            user_lat=user_lat,
            user_lon=user_lon,
            mode=mode,
            hist_day=hist_day,
            hist_period=hist_period,
        )
        if data_status is None:
            data_status = stop_result.get("data_status")
        elif stop_result.get("data_status", {}).get("source") == "live":
            data_status = stop_result.get("data_status")

        color = NEARBY_STOP_COLORS[idx % len(NEARBY_STOP_COLORS)]
        stop_header = stop_result["stop"]
        groups.append(
            {
                "rank": idx + 1,
                "color": color,
                "stop": stop_header,
                "lines": stop_result["lines"],
            }
        )

        if active_stop_filter is None or stop_header["stop_id"] in active_stop_filter:
            for line in stop_result["lines"]:
                flat_item = dict(line)
                flat_item["stop_id"] = stop_header["stop_id"]
                flat_item["stop_name_he"] = stop_header["name_he"]
                flat_item["stop_name_en"] = stop_header["name_en"]
                flat_item["stop_walk_distance_m"] = stop_header["user_walk_distance_m"]
                flat_item["stop_walk_minutes"] = stop_header["user_walk_minutes"]
                flat_item["stop_color"] = color
                flat_candidates.append(flat_item)

    flat_lines = _sort_flat_nearby_lines_in_c(flat_candidates, sort_key)

    return {
        "mode": "nearby_lines",
        "sort_by": sort_key,
        "c_function": c_function,
        "walk_reference": walk_ref,
        "reference_coords": {"lat": ref_lat, "lon": ref_lon},
        "stops_count": len(groups),
        "data_status": data_status,
        "groups": groups,
        "flat_lines": flat_lines,
    }


def get_sorted_stop_lines(
    provider,
    stop_id,
    sort_by="duration",
    user_lat=None,
    user_lon=None,
    mode="live",
    hist_day=None,
    hist_period=None,
):
    """
    Mode A (Stop View): Return all lines serving `stop_id`, sorted in C.

    Supports all 4 C sorting modes:
    - duration  -> bus_quick_sort (DURATION)
    - distance  -> bus_quick_sort (DISTANCE)
    - frequency -> bus_quick_sort (FREQUENCY)
    - name      -> bus_bubble_sort (lexicographical strcmp)
    """
    sort_key = str(sort_by).strip().lower()
    if sort_key not in ("duration", "distance", "frequency", "name"):
        raise ValueError("sort_by must be one of: duration, distance, frequency, name")

    stop = provider.get_stop(stop_id)
    if stop is None:
        raise KeyError(f"Unknown stop_id: {stop_id}")

    extra_meta_by_line = {}
    data_status = {
        "source": "offline_gtfs",
        "reason": "local_provider",
        "last_updated": None,
        "historical_slot": None,
    }

    if hasattr(provider, "get_stop_lines_with_status"):
        c_tuples, extra_meta_by_line, data_status = provider.get_stop_lines_with_status(
            stop_id,
            mode=mode,
            hist_day=hist_day,
            hist_period=hist_period,
        )
    else:
        c_tuples = provider.get_stop_lines_for_c(stop_id)

    if sort_key == "name":
        sorted_tuples = bubble_sort(c_tuples)
        c_function = "bus_bubble_sort"
    else:
        sorted_tuples = quick_sort(c_tuples, NUMERIC_SORT_MAP[sort_key])
        c_function = "bus_quick_sort"

    metadata = provider.get_metadata()
    campus = metadata.get("campus_center", {"lat": 31.7744, "lon": 35.1978})
    if user_lat is not None and user_lon is not None:
        walk_m = haversine_meters(user_lat, user_lon, stop["lat"], stop["lon"])
        walk_ref = "user"
    else:
        walk_m = haversine_meters(campus["lat"], campus["lon"], stop["lat"], stop["lon"])
        walk_ref = "campus_center"

    stop_header = dict(stop)
    stop_header["user_walk_distance_m"] = walk_m
    stop_header["user_walk_minutes"] = estimate_walk_minutes(walk_m)
    stop_header["walk_reference"] = walk_ref

    lines = []
    for name, distance, duration, frequency in sorted_tuples:
        bus_meta = provider.get_bus_metadata(name)
        extra = extra_meta_by_line.get(name, {})
        line_dict = {
            "name": name,
            "distance": distance,
            "duration": duration,
            "frequency": frequency,
            "operator": bus_meta.get("operator", ""),
            "origin": bus_meta.get("origin", ""),
            "destination": bus_meta.get("destination", ""),
            "via": bus_meta.get("via", []),
        }
        line_dict.update(extra)
        lines.append(line_dict)

    return {
        "mode": "stop_view",
        "sort_by": sort_key,
        "c_function": c_function,
        "data_status": data_status,
        "stop": stop_header,
        "lines": lines,
    }


def aggregate_route_metrics(legs):
    """
    Compute chained route metrics across all legs for C `bus_quick_sort`:
    - total_duration_min: sum of every leg's duration (walk + wait + bus).
    - total_walk_distance_m: sum of walking meters across all walk legs.
    - bottleneck_frequency_min: max(frequency_min) across all bus legs.
    """
    total_duration_min = 0
    total_walk_distance_m = 0
    bus_frequencies = []

    for leg in legs:
        total_duration_min += int(leg["duration_min"])
        if leg["type"] == "walk":
            total_walk_distance_m += int(leg["distance_m"])
        elif leg["type"] == "bus":
            bus_frequencies.append(int(leg["frequency_min"]))

    bottleneck_frequency_min = max(bus_frequencies) if bus_frequencies else 0
    return {
        "total_duration_min": total_duration_min,
        "total_walk_distance_m": total_walk_distance_m,
        "bottleneck_frequency_min": bottleneck_frequency_min,
    }


def format_duration_breakdown(legs, total_duration_min):
    """Build a human-readable sum string verifying chained duration math."""
    parts = []
    for leg in legs:
        mins = int(leg["duration_min"])
        leg_type = leg["type"]
        if leg_type == "walk":
            parts.append(f"Walk {mins}m")
        elif leg_type == "wait":
            label = leg.get("label", "Wait")
            parts.append(f"{label} {mins}m")
        elif leg_type == "bus":
            parts.append(f"Line {leg['line']} ({mins}m)")
    return " + ".join(parts) + f" = {total_duration_min} min"


def rank_candidate_routes_in_c(candidates, sort_by="duration"):
    """
    Rank Mode B candidate routes using C `bus_quick_sort` via deterministic
    C-safe ASCII route IDs (`r0`, `r1`, `r2`, ...).

    NAME sorting is explicitly rejected in Route Planner mode.
    """
    sort_key = str(sort_by).strip().lower()
    if sort_key == "name":
        raise ValueError(
            "NAME sorting is not applicable in Route Planner mode; "
            "use duration, distance, or frequency"
        )
    if sort_key not in NUMERIC_SORT_MAP:
        raise ValueError("sort_by must be one of: duration, distance, frequency")

    if not candidates:
        return []

    id_to_route = {}
    c_tuples = []
    for index, route in enumerate(candidates):
        route_id = f"r{index}"
        metrics = aggregate_route_metrics(route["legs"])
        enriched = dict(route)
        enriched["route_id"] = route_id
        enriched["total_duration_min"] = metrics["total_duration_min"]
        enriched["total_walk_distance_m"] = metrics["total_walk_distance_m"]
        enriched["bottleneck_frequency_min"] = metrics["bottleneck_frequency_min"]
        enriched["duration_breakdown"] = format_duration_breakdown(
            enriched["legs"], metrics["total_duration_min"]
        )
        id_to_route[route_id] = enriched
        c_tuples.append(
            (
                route_id,
                metrics["total_walk_distance_m"],
                metrics["total_duration_min"],
                metrics["bottleneck_frequency_min"],
            )
        )

    sorted_tuples = quick_sort(c_tuples, NUMERIC_SORT_MAP[sort_key])
    return [id_to_route[route_id] for route_id, _, _, _ in sorted_tuples]


def _select_nearby_stops(stops, lat, lon, max_stops=MAX_NEARBY_STOPS):
    """Select closest stops to (lat, lon) using C quick_sort by DISTANCE."""
    if not stops:
        return []

    id_to_stop = {}
    walk_by_id = {}
    c_tuples = []
    for idx, stop in enumerate(stops):
        token = f"s{idx}"
        dist_m = haversine_meters(lat, lon, stop["lat"], stop["lon"])
        id_to_stop[token] = stop
        walk_by_id[token] = dist_m
        c_tuples.append((token, dist_m, 10, 1))

    sorted_tokens = quick_sort(c_tuples, DISTANCE)
    within_radius = [
        (id_to_stop[tok], walk_by_id[tok])
        for tok, _, _, _ in sorted_tokens
        if walk_by_id[tok] <= NEARBY_STOP_RADIUS_M
    ]
    if len(within_radius) >= 2:
        return within_radius[:max_stops]
    return [(id_to_stop[tok], walk_by_id[tok]) for tok, _, _, _ in sorted_tokens[:max_stops]]


def _extract_bus_segments(corridors, stops_by_id):
    """
    Build all forward directed bus segments `(start_stop -> end_stop)` from corridors.
    Returns a dict keyed by start_stop_id -> list of segment dicts.
    """
    segments_by_start = {}
    for corridor in corridors:
        stop_seq = corridor["stops"]
        hop_mins = corridor["hop_minutes"]
        line = corridor["line"]
        freq = corridor["frequency_min"]
        operator = corridor["operator"]

        for i in range(len(stop_seq)):
            ride_sum = 0
            for j in range(i + 1, len(stop_seq)):
                ride_sum += int(hop_mins[j - 1])
                path_ids = stop_seq[i : j + 1]
                coords = [
                    [stops_by_id[sid]["lat"], stops_by_id[sid]["lon"]]
                    for sid in path_ids
                ]
                seg = {
                    "line": line,
                    "operator": operator,
                    "frequency_min": freq,
                    "from_stop_id": path_ids[0],
                    "to_stop_id": path_ids[-1],
                    "path_ids": path_ids,
                    "ride_min": ride_sum,
                    "coords": coords,
                }
                segments_by_start.setdefault(path_ids[0], []).append(seg)
    return segments_by_start


def _estimate_wait_minutes(frequency_min):
    """Estimated temporary wait time (half headway, minimum 2 min)."""
    return max(2, int(round(frequency_min / 2.0)))


def _build_walk_leg(label, from_name, to_name, from_coords, to_coords, distance_m):
    return {
        "type": "walk",
        "label": label,
        "line": None,
        "from_name": from_name,
        "to_name": to_name,
        "from_stop_id": None,
        "to_stop_id": None,
        "duration_min": estimate_walk_minutes(distance_m),
        "distance_m": int(distance_m),
        "frequency_min": 0,
        "coords": [list(from_coords), list(to_coords)],
    }


def _build_wait_leg(label, line, stop_obj, wait_min, frequency_min):
    return {
        "type": "wait",
        "label": label,
        "line": line,
        "from_name": stop_obj["name_en"],
        "to_name": stop_obj["name_en"],
        "from_stop_id": stop_obj["stop_id"],
        "to_stop_id": stop_obj["stop_id"],
        "duration_min": int(wait_min),
        "distance_m": 0,
        "frequency_min": int(frequency_min),
        "coords": [[stop_obj["lat"], stop_obj["lon"]]],
    }


def _build_bus_leg(seg, stops_by_id):
    from_stop = stops_by_id[seg["from_stop_id"]]
    to_stop = stops_by_id[seg["to_stop_id"]]
    return {
        "type": "bus",
        "label": f"Ride Line {seg['line']}",
        "line": seg["line"],
        "operator": seg["operator"],
        "from_name": from_stop["name_en"],
        "to_name": to_stop["name_en"],
        "from_stop_id": seg["from_stop_id"],
        "to_stop_id": seg["to_stop_id"],
        "stop_count": len(seg["path_ids"]) - 1,
        "path_ids": list(seg["path_ids"]),
        "duration_min": int(seg["ride_min"]),
        "distance_m": 0,
        "frequency_min": int(seg["frequency_min"]),
        "coords": list(seg["coords"]),
    }


def _build_walk_only_route(origin_coords, dest_coords, origin_label, dest_label, direct_walk_m):
    """Build a single-leg walking-only route candidate (used when distance < MAX_WALK_ONLY_METERS)."""
    walk_leg = _build_walk_leg(
        "Direct walk",
        origin_label,
        dest_label,
        origin_coords,
        dest_coords,
        direct_walk_m,
    )
    return {
        "is_walk_only": True,
        "transfers": 0,
        "lines": [],
        "summary": "Walk only",
        "legs": [walk_leg],
    }


def _select_top_routes(ranked_routes, limit=MAX_DISPLAY_ROUTES):
    """
    Return at most `limit` routes from the C-sorted list while guaranteeing the
    walking-only route (when present) appears within the returned slots:
    - If already in top `limit`, keep its exact C-sorted position.
    - Otherwise, return top `limit - 1` C-sorted transit routes + walking-only route.
    """
    if limit <= 0 or not ranked_routes:
        return []

    top = ranked_routes[:limit]
    if any(route.get("is_walk_only") for route in top):
        return top

    walk_only = next((route for route in ranked_routes if route.get("is_walk_only")), None)
    if walk_only is None:
        return top

    if limit == 1:
        return [walk_only]
    return ranked_routes[: limit - 1] + [walk_only]


def generate_candidate_routes(
    provider,
    origin_lat,
    origin_lon,
    dest_lat,
    dest_lon,
    origin_label="Origin",
    dest_label="Destination",
):
    """
    Generate deduplicated direct, 1-transfer, and (when < MAX_WALK_ONLY_METERS)
    walking-only candidate routes from the local transit graph. Strictly enforces:
    - 1-transfer routes require line_b != line_a.
    - No revisited stops and zero cyclic/backtracking paths.
    - Transfer walks capped at MAX_TRANSFER_WALK_M (300 m).
    """
    stops = provider.get_stops()
    stops_by_id = {stop["stop_id"]: stop for stop in stops}
    corridors = provider.get_line_corridors()
    segments_by_start = _extract_bus_segments(corridors, stops_by_id)

    origin_candidates = _select_nearby_stops(stops, origin_lat, origin_lon)
    dest_candidates = _select_nearby_stops(stops, dest_lat, dest_lon)
    dest_walk_map = {stop["stop_id"]: dist_m for stop, dist_m in dest_candidates}

    origin_coords = [float(origin_lat), float(origin_lon)]
    dest_coords = [float(dest_lat), float(dest_lon)]

    # Precompute allowed transfer stop pairs (same stop or <= 300m walk)
    transfer_neighbors = {}
    for s_a in stops:
        neighbors = []
        for s_b in stops:
            if s_a["stop_id"] == s_b["stop_id"]:
                neighbors.append((s_b["stop_id"], 0))
            else:
                walk_m = haversine_meters(s_a["lat"], s_a["lon"], s_b["lat"], s_b["lon"])
                if walk_m <= MAX_TRANSFER_WALK_M:
                    neighbors.append((s_b["stop_id"], walk_m))
        transfer_neighbors[s_a["stop_id"]] = neighbors

    seen_signatures = set()
    candidates = []

    direct_walk_m = haversine_meters(origin_lat, origin_lon, dest_lat, dest_lon)
    if direct_walk_m < MAX_WALK_ONLY_METERS:
        candidates.append(
            _build_walk_only_route(
                origin_coords=origin_coords,
                dest_coords=dest_coords,
                origin_label=origin_label,
                dest_label=dest_label,
                direct_walk_m=direct_walk_m,
            )
        )

    for start_stop, init_walk_m in origin_candidates:
        s1 = start_stop["stop_id"]
        first_legs = segments_by_start.get(s1, [])

        for seg1 in first_legs:
            t1 = seg1["to_stop_id"]

            # 1) Direct route candidate
            if t1 in dest_walk_map and s1 != t1:
                sig = ("direct", s1, seg1["line"], t1)
                if sig not in seen_signatures:
                    seen_signatures.add(sig)
                    end_stop = stops_by_id[t1]
                    final_walk_m = dest_walk_map[t1]
                    legs = []
                    if init_walk_m > 0:
                        legs.append(
                            _build_walk_leg(
                                "Walk to stop",
                                origin_label,
                                start_stop["name_en"],
                                origin_coords,
                                [start_stop["lat"], start_stop["lon"]],
                                init_walk_m,
                            )
                        )
                    legs.append(
                        _build_wait_leg(
                            f"Wait for Line {seg1['line']}",
                            seg1["line"],
                            start_stop,
                            _estimate_wait_minutes(seg1["frequency_min"]),
                            seg1["frequency_min"],
                        )
                    )
                    legs.append(_build_bus_leg(seg1, stops_by_id))
                    if final_walk_m > 0:
                        legs.append(
                            _build_walk_leg(
                                "Walk to destination",
                                end_stop["name_en"],
                                dest_label,
                                [end_stop["lat"], end_stop["lon"]],
                                dest_coords,
                                final_walk_m,
                            )
                        )
                    candidates.append(
                        {
                            "is_walk_only": False,
                            "transfers": 0,
                            "lines": [seg1["line"]],
                            "summary": f"Direct: Line {seg1['line']}",
                            "legs": legs,
                        }
                    )

            # 2) 1-Transfer chained route candidates
            path1_set = set(seg1["path_ids"])
            for t2, transfer_walk_m in transfer_neighbors.get(t1, []):
                # Do not transfer-walk back to a stop already traversed on leg 1
                if t2 != t1 and t2 in path1_set:
                    continue

                for seg2 in segments_by_start.get(t2, []):
                    s2 = seg2["to_stop_id"]
                    if s2 not in dest_walk_map:
                        continue

                    # Strict Refinement 2 checks:
                    # - Must change to a different bus line
                    if seg2["line"] == seg1["line"]:
                        continue
                    # - Disallow returning to origin stop or passing destination on leg 1
                    if s2 in path1_set or s1 in seg2["path_ids"]:
                        continue
                    # - Disallow revisiting any intermediate stop (zero cycles)
                    overlap = path1_set.intersection(seg2["path_ids"])
                    expected_overlap = {t1} if t1 == t2 else set()
                    if overlap != expected_overlap:
                        continue

                    sig = ("transfer", s1, seg1["line"], t1, t2, seg2["line"], s2)
                    if sig in seen_signatures:
                        continue
                    seen_signatures.add(sig)

                    t1_stop = stops_by_id[t1]
                    t2_stop = stops_by_id[t2]
                    end_stop = stops_by_id[s2]
                    final_walk_m = dest_walk_map[s2]

                    legs = []
                    if init_walk_m > 0:
                        legs.append(
                            _build_walk_leg(
                                "Walk to stop",
                                origin_label,
                                start_stop["name_en"],
                                origin_coords,
                                [start_stop["lat"], start_stop["lon"]],
                                init_walk_m,
                            )
                        )
                    legs.append(
                        _build_wait_leg(
                            f"Wait for Line {seg1['line']}",
                            seg1["line"],
                            start_stop,
                            _estimate_wait_minutes(seg1["frequency_min"]),
                            seg1["frequency_min"],
                        )
                    )
                    legs.append(_build_bus_leg(seg1, stops_by_id))
                    if transfer_walk_m > 0:
                        legs.append(
                            _build_walk_leg(
                                "Transfer walk",
                                t1_stop["name_en"],
                                t2_stop["name_en"],
                                [t1_stop["lat"], t1_stop["lon"]],
                                [t2_stop["lat"], t2_stop["lon"]],
                                transfer_walk_m,
                            )
                        )
                    legs.append(
                        _build_wait_leg(
                            f"Transfer wait (Line {seg2['line']})",
                            seg2["line"],
                            t2_stop,
                            _estimate_wait_minutes(seg2["frequency_min"]),
                            seg2["frequency_min"],
                        )
                    )
                    legs.append(_build_bus_leg(seg2, stops_by_id))
                    if final_walk_m > 0:
                        legs.append(
                            _build_walk_leg(
                                "Walk to destination",
                                end_stop["name_en"],
                                dest_label,
                                [end_stop["lat"], end_stop["lon"]],
                                dest_coords,
                                final_walk_m,
                            )
                        )

                    candidates.append(
                        {
                            "is_walk_only": False,
                            "transfers": 1,
                            "lines": [seg1["line"], seg2["line"]],
                            "summary": f"1 Transfer: Line {seg1['line']} -> Line {seg2['line']}",
                            "legs": legs,
                        }
                    )

    return candidates


def _apply_historical_adjustments_to_candidates(
    provider, candidates, day_key, period_key
):
    """
    Apply historical arrival delay & congestion duration adjustments from
    `historical_transit_stats.json` to Route Planner legs so switching Offline
    day/period immediately updates C-sorted route durations and rankings.
    """
    if not hasattr(provider, "get_historical_stop_entry"):
        return

    day_he = DAY_LABELS_HE[day_key]
    period_in_he = PERIOD_IN_HE[period_key]

    for route in candidates:
        if route.get("is_walk_only"):
            continue
        positions_used = []
        total_delay_added = 0
        for leg in route["legs"]:
            if leg["type"] == "wait" and leg.get("from_stop_id") and leg.get("line"):
                rec = provider.get_historical_stop_entry(
                    leg["from_stop_id"], leg["line"], day_key, period_key
                )
                if rec:
                    delay = int(rec["avg_arrival_delay_min"])
                    leg["duration_min"] = int(leg["duration_min"]) + delay
                    leg["avg_arrival_delay_min"] = delay
                    leg["position_he"] = rec["position_he"]
                    total_delay_added += delay
                    positions_used.append(rec["position_he"])
            elif leg["type"] == "bus" and leg.get("from_stop_id") and leg.get("line"):
                rec = provider.get_historical_stop_entry(
                    leg["from_stop_id"], leg["line"], day_key, period_key
                )
                if rec:
                    extra_ride = max(0, int(rec["avg_duration_min"]) - int(rec["base_duration_min"]))
                    # Scale corridor congestion proportionally to segment hops (at least +1 if extra > 0)
                    scaled_extra = (
                        max(1, int(round(extra_ride * min(1.0, leg.get("stop_count", 1) / 4.0))))
                        if extra_ride > 0
                        else 0
                    )
                    leg["duration_min"] = int(leg["duration_min"]) + scaled_extra
                    leg["position_he"] = rec["position_he"]
                    leg["sample_count"] = int(rec["sample_count"])

        if positions_used:
            delay_txt = f"+{total_delay_added} דק'" if total_delay_added > 0 else "בזמן"
            route["historical_badge_he"] = (
                f"היסטוריה: {day_he} {period_in_he} • {positions_used[0]} • עיכוב הגעה {delay_txt}"
            )


def plan_routes(
    provider,
    origin_lat,
    origin_lon,
    dest_lat,
    dest_lon,
    sort_by="duration",
    origin_label="Origin",
    dest_label="Destination",
    waypoints=None,
    limit=MAX_DISPLAY_ROUTES,
    mode="live",
    hist_day=None,
    hist_period=None,
):
    """
    Mode B (Route Planner): Generate direct, 1-transfer, and (when < 1.5 km)
    walking-only candidates, sort the entire candidate pool exclusively inside
    C (`bus_quick_sort`), and return at most `limit` routes (default 5) with a
    guaranteed slot for the walking-only option when under MAX_WALK_ONLY_METERS.

    `waypoints` is accepted as a future-ready scaffold (defaults to []).
    """
    normalized_waypoints = list(waypoints) if waypoints else []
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

    candidates = generate_candidate_routes(
        provider=provider,
        origin_lat=origin_lat,
        origin_lon=origin_lon,
        dest_lat=dest_lat,
        dest_lon=dest_lon,
        origin_label=origin_label,
        dest_label=dest_label,
    )

    data_status = {
        "source": "offline_gtfs",
        "reason": "local_provider",
        "last_updated": None,
        "historical_slot": slot_info,
    }
    if hasattr(provider, "hydrate_c_cache_from_historical"):
        if norm_mode == "offline":
            provider.hydrate_c_cache_from_historical(day_key, period_key)
            _apply_historical_adjustments_to_candidates(
                provider, candidates, day_key, period_key
            )
            data_status = {
                "source": "c_cache_historical",
                "reason": "offline_mode",
                "last_updated": getattr(provider, "_last_cache_updated", None),
                "historical_slot": slot_info,
            }
        else:
            # Check primary boarding stop live status without blocking UI
            stops = provider.get_stops()
            nearest = _rank_stops_by_distance_in_c(stops, origin_lat, origin_lon)
            if nearest:
                _, _, probe_status = provider.get_stop_lines_with_status(
                    nearest[0][0]["stop_id"],
                    mode="live",
                    hist_day=day_key,
                    hist_period=period_key,
                )
                data_status = probe_status
                if probe_status["source"] != "live":
                    _apply_historical_adjustments_to_candidates(
                        provider, candidates, day_key, period_key
                    )

    ranked = rank_candidate_routes_in_c(candidates, sort_by=sort_by)
    selected_routes = _select_top_routes(ranked, limit=limit)

    direct_walk_m = haversine_meters(origin_lat, origin_lon, dest_lat, dest_lon)
    return {
        "mode": "route_planner",
        "sort_by": str(sort_by).strip().lower(),
        "c_function": "bus_quick_sort",
        "data_status": data_status,
        "total_candidates_ranked": len(ranked),
        "total_candidates_sorted_in_c": len(ranked),
        "max_display_routes": limit,
        "waypoints": normalized_waypoints,
        "origin": {"lat": float(origin_lat), "lon": float(origin_lon), "label": origin_label},
        "destination": {"lat": float(dest_lat), "lon": float(dest_lon), "label": dest_label},
        "direct_walk_distance_m": direct_walk_m,
        "direct_walk_minutes": estimate_walk_minutes(direct_walk_m),
        "routes": selected_routes,
    }
