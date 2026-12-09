"""
Routing & C-sorting orchestrator for Stage 1 (Mode A: Stop View, Mode B: Route Planner).

CRITICAL INVARIANT:
Every sorted output returned to the API/UI is sorted exclusively by the compiled
C library (`libbus.so`) via `bus_binding.quick_sort` or `bus_binding.bubble_sort`.
No sorting is rewritten in Python.
"""

import math

from build_jerusalem_db import build_route_summary_he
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
MAX_ORIGIN_STOPS = 6
MAX_DEST_STOPS = 6
MAX_WALK_TO_STOP_M = 750
MAX_C_CANDIDATES = 150
MAX_VIEWPORT_STOPS = 250
MAX_DISPLAY_ROUTES = 5
MAX_MERGED_LINES_DISPLAY = 4
MAX_WALK_ONLY_METERS = 1500
SHAPE_SNAP_MAX_METERS = 350
LIGHT_RAIL_SIBLING_RADIUS_M = 80
BACKTRACK_STOP_RADIUS_M = 120
BACKTRACK_DEST_MARGIN_M = 50
UTURN_COS_THRESHOLD = -0.5
LR_REVERSAL_MARGIN_M = 100
DEFAULT_NEARBY_STOPS_COUNT = 5
NEARBY_LINES_RADIUS_M = 500
MAX_NEARBY_RADIUS_STOPS = 25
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


def get_stops_with_proximity(
    provider,
    user_lat=None,
    user_lon=None,
    min_lat=None,
    max_lat=None,
    min_lon=None,
    max_lon=None,
    query=None,
    limit=MAX_VIEWPORT_STOPS,
):
    """
    Return stops enriched with Haversine walking distance & time, ordered by
    proximity in C (`bus_quick_sort` on DISTANCE).
    Supports viewport bounding box and Hebrew/code search when backed by SQLite.
    """
    metadata = provider.get_metadata()
    campus = metadata.get("campus_center", {"lat": 31.7744, "lon": 35.1978})

    if user_lat is not None and user_lon is not None:
        ref_lat, ref_lon = float(user_lat), float(user_lon)
        walk_ref = "user"
    else:
        ref_lat, ref_lon = float(campus["lat"]), float(campus["lon"])
        walk_ref = "campus_center"

    if hasattr(provider, "query_stops"):
        stops = provider.query_stops(
            min_lat=min_lat,
            max_lat=max_lat,
            min_lon=min_lon,
            max_lon=max_lon,
            query=query,
            limit=limit,
            ref_lat=ref_lat,
            ref_lon=ref_lon,
        )
    else:
        stops = provider.get_stops()
        if query and str(query).strip():
            q_low = str(query).strip().lower()
            stops = [
                s
                for s in stops
                if q_low in str(s.get("stop_id", "")).lower()
                or q_low in str(s.get("name_he", "")).lower()
                or q_low in str(s.get("name_en", "")).lower()
            ]
        if None not in (min_lat, max_lat, min_lon, max_lon):
            stops = [
                s
                for s in stops
                if float(min_lat) <= s["lat"] <= float(max_lat)
                and float(min_lon) <= s["lon"] <= float(max_lon)
            ]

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
        dedup_key = (item["name"], bool(item.get("is_light_rail", False)))
        if sort_key == "duration":
            rank_key = (item["duration"], item["stop_walk_distance_m"])
        elif sort_key == "distance":
            rank_key = (item["stop_walk_distance_m"], item["duration"])
        elif sort_key == "frequency":
            rank_key = (item["frequency"], item["stop_walk_distance_m"])
        else:  # "name"
            rank_key = (item["stop_walk_distance_m"], item["duration"])

        if dedup_key not in best_key_by_line or rank_key < best_key_by_line[dedup_key]:
            best_key_by_line[dedup_key] = rank_key
            best_by_line[dedup_key] = item

    return list(best_by_line.values())


def _sort_flat_nearby_lines_in_c(flat_items, sort_key):
    """
    Deduplicate by active sort key (one entry per unique bus/light-rail line)
    and sort the resulting lines exclusively in C:
    - duration / distance / frequency -> bus_quick_sort via deterministic C-safe IDs.
      For `distance`, passes real `stop_walk_distance_m` into C `BusLine.distance`
      so C ranks lines by real walking distance to the winning boarding stop.
    - name -> bus_bubble_sort (strcmp) directly on line names.
    """
    deduped = _deduplicate_flat_lines_by_sort_key(flat_items, sort_key)
    if not deduped:
        return []

    if sort_key == "name":
        queues = {}
        c_tuples = []
        for item in deduped:
            sig = (item["name"], item["stop_walk_distance_m"], item["duration"], item["frequency"])
            queues.setdefault(sig, []).append(item)
            c_tuples.append(sig)
        sorted_tuples = bubble_sort(c_tuples)
        return [queues[sig].pop(0) for sig in sorted_tuples]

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
    radius_m=None,
):
    """
    Tab 2 (קווים): Select nearby stops using C `bus_quick_sort` (DISTANCE) —
    either up to `count` nearest stops or all stops within `radius_m` (e.g., 500 m,
    capped at `count`) — assign high-contrast colors, and return:
    - `groups`: each stop's bus lines sorted exclusively in C.
    - `flat_lines`: unified flat list across active stops sorted globally in C.
    """
    sort_key = str(sort_by).strip().lower()
    if sort_key not in ("duration", "distance", "frequency", "name"):
        raise ValueError("sort_by must be one of: duration, distance, frequency, name")
    if isinstance(count, bool) or not isinstance(count, int) or count <= 0:
        raise ValueError("count must be a positive integer")
    if radius_m is not None:
        if isinstance(radius_m, bool) or not isinstance(radius_m, (int, float)) or radius_m <= 0:
            raise ValueError("radius_m must be a positive number")

    active_stop_filter = (
        {str(sid).strip() for sid in stop_ids if str(sid).strip()}
        if stop_ids is not None
        else None
    )

    metadata = provider.get_metadata()
    campus = metadata.get("campus_center", {"lat": 31.7744, "lon": 35.1978})

    if user_lat is not None and user_lon is not None:
        ref_lat, ref_lon = float(user_lat), float(user_lon)
        walk_ref = "user"
    else:
        ref_lat, ref_lon = float(campus["lat"]), float(campus["lon"])
        walk_ref = "campus_center"

    effective_walk_m = int(radius_m) if radius_m is not None else 2000

    if hasattr(provider, "get_nearby_stops_bbox"):
        top_stops = provider.get_nearby_stops_bbox(
            ref_lat, ref_lon, max_walk_m=effective_walk_m, max_stops=count, include_nearest_lr=True
        )
    else:
        stops = provider.get_stops()
        ranked_stops = _rank_stops_by_distance_in_c(stops, ref_lat, ref_lon)
        if radius_m is not None:
            within_radius = [(s, d) for s, d in ranked_stops if d <= effective_walk_m]
            top_stops = (within_radius or ranked_stops[:DEFAULT_NEARBY_STOPS_COUNT])[:count]
        else:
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
        "radius_m": int(radius_m) if radius_m is not None else None,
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
        origin_txt = extra.get("origin") or bus_meta.get("origin", "")
        dest_txt = extra.get("destination") or bus_meta.get("destination", "")
        summary_he = extra.get("route_summary_he")
        full_he = extra.get("full_route_he")
        if not summary_he:
            summary_he, full_he = build_route_summary_he(origin_txt, dest_txt)
        line_dict = {
            "name": name,
            "display_name": extra.get("display_name") or bus_meta.get("display_name") or name,
            "distance": distance,
            "duration": duration,
            "frequency": frequency,
            "operator": extra.get("operator") or bus_meta.get("operator", ""),
            "origin": origin_txt,
            "destination": dest_txt,
            "route_summary_he": summary_he,
            "full_route_he": full_he or f"{origin_txt} ← {dest_txt}".strip(" ←"),
            "via": bus_meta.get("via", []),
            "is_light_rail": bool(extra.get("is_light_rail", bus_meta.get("is_light_rail", False))),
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


def compute_harmonic_headway(freqs):
    """
    Effective combined headway (minutes) when multiple alternative lines serve
    the exact same stop pair: `max(1, round(1 / sum(1 / f_i)))`.
    """
    valid = [max(1, int(f)) for f in freqs if f is not None and int(f) > 0]
    if not valid:
        return 1
    inv_sum = sum(1.0 / f for f in valid)
    return max(1, int(round(1.0 / inv_sum)))


LRI = "\u2066"  # Unicode Left-to-Right Isolate
PDI = "\u2069"  # Unicode Pop Directional Isolate


def _contains_hebrew(text):
    return any("\u0590" <= ch <= "\u05ff" for ch in str(text or ""))


def _base_numeric_prefix(token):
    digits = []
    for ch in str(token or "").strip():
        if ch.isdigit():
            digits.append(ch)
        else:
            break
    return "".join(digits)


def _order_base_lines_before_hebrew_variants(tokens):
    """
    Keep natural ordering while ensuring that when a base numeric line and its
    Hebrew-suffixed variant (e.g., '66' and '66א') appear together, the base
    numeric line appears cleanly before the Hebrew-suffixed variant.
    """
    ordered = list(tokens)
    # Bubble any exact base numeric token immediately ahead of its Hebrew-suffixed sibling
    idx = 0
    while idx < len(ordered):
        tok = ordered[idx]
        if tok.isdigit():
            # Check if a Hebrew-suffixed sibling (e.g. '66א') sits earlier in the list
            earlier_variant = next(
                (
                    j
                    for j in range(idx)
                    if _contains_hebrew(ordered[j]) and _base_numeric_prefix(ordered[j]) == tok
                ),
                None,
            )
            if earlier_variant is not None:
                ordered.pop(idx)
                ordered.insert(earlier_variant, tok)
        idx += 1
    return ordered


def isolate_bidi_line_token(token):
    """Wrap tokens containing Hebrew characters in Unicode LRI..PDI so BiDi never scrambles merged labels."""
    s = str(token or "").strip()
    if _contains_hebrew(s):
        return f"{LRI}{s}{PDI}"
    return s


def format_merged_lines_label(alt_lines, max_display=MAX_MERGED_LINES_DISPLAY):
    """
    Format deduplicated alternative lines cleanly (e.g., 'L1 / L3', '66 / \u206666א\u2069',
    or '7 / 9 / 14 / 68 +1').
    Isolates Hebrew-containing tokens with Unicode LRI/PDI whenever multiple tokens
    are joined so plain-text tooltips & labels never visually reorder digits and letters.
    """
    unique = []
    seen = set()
    for ln in alt_lines:
        s = str(ln).replace(LRI, "").replace(PDI, "").strip()
        if s and s not in seen:
            seen.add(s)
            unique.append(s)
    if not unique:
        return ""
    if len(unique) == 1:
        return unique[0]

    ordered = _order_base_lines_before_hebrew_variants(unique)
    shown_tokens = [isolate_bidi_line_token(t) for t in ordered[:max_display]]
    shown = " / ".join(shown_tokens)
    if len(ordered) <= max_display:
        return shown
    return f"{shown} +{len(ordered) - max_display}"


def _extract_bus_and_wait_indices(legs):
    """Return lists of indices of `bus` legs and `wait` legs in `legs`."""
    bus_idxs = [i for i, leg in enumerate(legs) if leg.get("type") == "bus"]
    wait_idxs = [i for i, leg in enumerate(legs) if leg.get("type") == "wait"]
    return bus_idxs, wait_idxs


def _leg_alt_lines(leg):
    alts = leg.get("alternative_lines")
    if alts:
        return [str(x) for x in alts]
    return [str(leg.get("line", ""))] if leg.get("line") else []


def _leg_freq_map(leg):
    fmap = leg.get("_line_freqs")
    if isinstance(fmap, dict) and fmap:
        return dict(fmap)
    alts = _leg_alt_lines(leg)
    freq = max(1, int(leg.get("frequency_min") or 1))
    return {ln: freq for ln in alts}


def _merge_candidate_group_on_leg(group, target_leg_idx):
    """
    Merge a group of equivalent candidates that share identical corridor stops
    and identical non-target transit legs into a single combined candidate route.
    """
    if len(group) == 1:
        single = dict(group[0])
        single["legs"] = [dict(leg) for leg in group[0]["legs"]]
        bus_idxs, _ = _extract_bus_and_wait_indices(single["legs"])
        single["leg_alternatives"] = [_leg_alt_lines(single["legs"][i]) for i in bus_idxs]
        return single

    # Pick the fastest physical candidate on the merged leg as the representative corridor
    def leg_total_time(cand):
        b_idxs, w_idxs = _extract_bus_and_wait_indices(cand["legs"])
        b_dur = int(cand["legs"][b_idxs[target_leg_idx]]["duration_min"])
        w_dur = int(cand["legs"][w_idxs[target_leg_idx]]["duration_min"]) if target_leg_idx < len(w_idxs) else 0
        return w_dur + b_dur

    ordered_group = sorted(group, key=leg_total_time)
    rep = ordered_group[0]

    merged = dict(rep)
    merged_legs = [dict(leg) for leg in rep["legs"]]
    rep_bus_idxs, rep_wait_idxs = _extract_bus_and_wait_indices(merged_legs)

    alt_lines = []
    seen_lines = set()
    freq_by_line = {}
    min_wait = None
    min_ride = None
    all_lr = True
    any_lr_route = bool(rep.get("has_light_rail", False))

    for cand in ordered_group:
        if cand.get("has_light_rail"):
            any_lr_route = True
        b_idxs, w_idxs = _extract_bus_and_wait_indices(cand["legs"])
        b_leg = cand["legs"][b_idxs[target_leg_idx]]
        w_leg = cand["legs"][w_idxs[target_leg_idx]] if target_leg_idx < len(w_idxs) else None

        if not b_leg.get("is_light_rail", False):
            all_lr = False

        ride_d = int(b_leg["duration_min"])
        min_ride = ride_d if min_ride is None else min(min_ride, ride_d)

        if w_leg is not None:
            wait_d = int(w_leg["duration_min"])
            min_wait = wait_d if min_wait is None else min(min_wait, wait_d)

        fmap = _leg_freq_map(b_leg)
        for ln in _leg_alt_lines(b_leg):
            if ln not in seen_lines:
                seen_lines.add(ln)
                alt_lines.append(ln)
            ln_freq = fmap.get(ln, max(1, int(b_leg.get("frequency_min") or 1)))
            if ln not in freq_by_line or ln_freq < freq_by_line[ln]:
                freq_by_line[ln] = ln_freq

    combined_freq = compute_harmonic_headway(freq_by_line.values())
    display_label = format_merged_lines_label(alt_lines, MAX_MERGED_LINES_DISPLAY)

    # Update merged bus leg
    target_bus = merged_legs[rep_bus_idxs[target_leg_idx]]
    target_bus["alternative_lines"] = list(alt_lines)
    target_bus["line"] = display_label
    target_bus["duration_min"] = int(min_ride) if min_ride is not None else int(target_bus["duration_min"])
    target_bus["frequency_min"] = combined_freq
    target_bus["is_light_rail"] = all_lr
    target_bus["label"] = f"Ride {display_label}" if all_lr else f"Ride Line {display_label}"
    target_bus["_line_freqs"] = dict(freq_by_line)

    # Update matching wait leg
    if target_leg_idx < len(rep_wait_idxs):
        target_wait = merged_legs[rep_wait_idxs[target_leg_idx]]
        target_wait["alternative_lines"] = list(alt_lines)
        target_wait["line"] = display_label
        if min_wait is not None:
            target_wait["duration_min"] = int(min_wait)
        target_wait["frequency_min"] = combined_freq
        target_wait["is_light_rail"] = all_lr
        target_wait["label"] = (
            f"Transfer wait ({display_label})"
            if target_leg_idx > 0
            else f"Wait for Line {display_label}"
        )
        target_wait["_line_freqs"] = dict(freq_by_line)

    merged["legs"] = merged_legs
    merged["lines"] = [merged_legs[i]["line"] for i in rep_bus_idxs]
    merged["leg_alternatives"] = [_leg_alt_lines(merged_legs[i]) for i in rep_bus_idxs]
    merged["has_light_rail"] = any_lr_route
    if merged.get("transfers", 0) == 0:
        merged["summary"] = f"Direct: {merged['lines'][0]}"
    else:
        merged["summary"] = f"1 Transfer: {' -> '.join(merged['lines'])}"
    return merged


def merge_equivalent_route_candidates(candidates):
    """
    Merge equivalent alternative-line route candidates BEFORE C `bus_quick_sort()`:
    - Direct routes sharing exact `(boarding_stop, alighting_stop)` merge into one option
      (e.g., `L1 / L3`).
    - 1-transfer routes sharing exact `(s1, t1, t2, s2)` and one matching transit leg
      merge alternatives on the other leg (both `30 -> L1 / L3` and `L1 / L3 -> 30`).
    Combined metrics use min wait, min ride, and harmonic combined headway.
    """
    walk_only = []
    direct_groups = {}
    transfer_routes = []

    for cand in candidates:
        if cand.get("is_walk_only"):
            walk_only.append(cand)
            continue
        bus_idxs, _ = _extract_bus_and_wait_indices(cand.get("legs", []))
        if cand.get("transfers") == 0 and len(bus_idxs) == 1:
            b0 = cand["legs"][bus_idxs[0]]
            key = (str(b0.get("from_stop_id")), str(b0.get("to_stop_id")))
            direct_groups.setdefault(key, []).append(cand)
        elif cand.get("transfers") == 1 and len(bus_idxs) == 2:
            transfer_routes.append(cand)
        else:
            walk_only.append(cand)

    merged_direct = [
        _merge_candidate_group_on_leg(grp, 0) for grp in direct_groups.values()
    ]

    # Pass 1 for 1-transfer routes: fix Leg 1, merge Leg 2 alternatives on identical 4 stops
    pass1_groups = {}
    for cand in transfer_routes:
        bus_idxs, _ = _extract_bus_and_wait_indices(cand["legs"])
        b1 = cand["legs"][bus_idxs[0]]
        b2 = cand["legs"][bus_idxs[1]]
        leg1_sig = tuple(sorted(_leg_alt_lines(b1)))
        key = (
            str(b1.get("from_stop_id")),
            str(b1.get("to_stop_id")),
            str(b2.get("from_stop_id")),
            str(b2.get("to_stop_id")),
            leg1_sig,
        )
        pass1_groups.setdefault(key, []).append(cand)

    after_pass1 = [
        _merge_candidate_group_on_leg(grp, 1) for grp in pass1_groups.values()
    ]

    # Pass 2 for 1-transfer routes: fix Leg 2, merge Leg 1 alternatives on identical 4 stops
    pass2_groups = {}
    for cand in after_pass1:
        bus_idxs, _ = _extract_bus_and_wait_indices(cand["legs"])
        b1 = cand["legs"][bus_idxs[0]]
        b2 = cand["legs"][bus_idxs[1]]
        leg2_sig = tuple(sorted(_leg_alt_lines(b2)))
        key = (
            str(b1.get("from_stop_id")),
            str(b1.get("to_stop_id")),
            str(b2.get("from_stop_id")),
            str(b2.get("to_stop_id")),
            leg2_sig,
        )
        pass2_groups.setdefault(key, []).append(cand)

    merged_transfers = [
        _merge_candidate_group_on_leg(grp, 0) for grp in pass2_groups.values()
    ]

    result = walk_only + merged_direct + merged_transfers
    # Strip internal scratch frequency maps before returning JSON-serializable candidates
    for cand in result:
        for leg in cand.get("legs", []):
            leg.pop("_line_freqs", None)
    return result


def slice_shape_between_stops(shape_coords, board_pt, alight_pt, fallback_coords):
    """
    Slice a road-hugging GTFS shape polyline strictly between the closest vertex
    to `board_pt` and the closest forward vertex to `alight_pt` (`idx_start <= idx_end`).
    Falls back cleanly to `fallback_coords` if the shape is missing, reversed,
    or outside `SHAPE_SNAP_MAX_METERS`.
    """
    if not shape_coords or len(shape_coords) < 2 or not board_pt or not alight_pt:
        return fallback_coords

    b_lat, b_lon = float(board_pt[0]), float(board_pt[1])
    a_lat, a_lon = float(alight_pt[0]), float(alight_pt[1])
    # cos(31.78 deg) ~ 0.85 for accurate Euclidean degree weighting around Jerusalem
    lon_scale = 0.85

    def dist_sq(pt, t_lat, t_lon):
        dlat = pt[0] - t_lat
        dlon = (pt[1] - t_lon) * lon_scale
        return dlat * dlat + dlon * dlon

    idx_start = min(range(len(shape_coords)), key=lambda i: dist_sq(shape_coords[i], b_lat, b_lon))
    # Search forward from idx_start for the closest vertex to the alighting stop
    idx_end = min(
        range(idx_start, len(shape_coords)),
        key=lambda i: dist_sq(shape_coords[i], a_lat, a_lon),
    )

    if idx_end <= idx_start:
        return fallback_coords

    snap_start_m = haversine_meters(b_lat, b_lon, shape_coords[idx_start][0], shape_coords[idx_start][1])
    snap_end_m = haversine_meters(a_lat, a_lon, shape_coords[idx_end][0], shape_coords[idx_end][1])
    if snap_start_m > SHAPE_SNAP_MAX_METERS or snap_end_m > SHAPE_SNAP_MAX_METERS:
        return fallback_coords

    sliced = [list(pt) for pt in shape_coords[idx_start : idx_end + 1]]
    # Anchor exact stop coordinates at both ends so the road line meets station rings seamlessly
    board_r = [round(b_lat, 5), round(b_lon, 5)]
    alight_r = [round(a_lat, 5), round(a_lon, 5)]
    if sliced[0] != board_r:
        sliced.insert(0, board_r)
    if sliced[-1] != alight_r:
        sliced.append(alight_r)
    return sliced if len(sliced) >= 2 else fallback_coords


def enrich_top_routes_with_shape_geometries(provider, routes):
    """
    Attach road-hugging GTFS `geometry` polylines to ONLY the final Top 5 routes
    (after C sorting & Top 5 selection, keeping routing sub-second).
    """
    if not hasattr(provider, "get_shape_coords_for_route"):
        return

    for route in routes:
        if route.get("is_walk_only"):
            continue
        for leg in route.get("legs", []):
            if leg.get("type") != "bus":
                continue
            stop_coords = leg.get("coords") or []
            if len(stop_coords) < 2:
                continue
            rid = leg.get("route_id")
            did = leg.get("direction_id", "0")
            if not rid:
                leg["geometry"] = stop_coords
                continue
            shape_coords = provider.get_shape_coords_for_route(rid, did)
            leg["geometry"] = slice_shape_between_stops(
                shape_coords, stop_coords[0], stop_coords[-1], stop_coords
            )


def _normalize_stop_base_name(name):
    """Normalize a stop name for sibling/opposite-platform comparison across directions."""
    txt = str(name or "").strip().lower()
    for ch in ("'", '"', "׳", "״", "–", "-", "/"):
        txt = txt.replace(ch, " ")
    return " ".join(txt.split())


def _vector_cosine(p1, p2, q1, q2):
    """Cosine of angle between vector (p1 -> p2) and vector (q1 -> q2) in scaled Jerusalem degrees."""
    lon_scale = 0.85
    v1x = float(p2[0]) - float(p1[0])
    v1y = (float(p2[1]) - float(p1[1])) * lon_scale
    v2x = float(q2[0]) - float(q1[0])
    v2y = (float(q2[1]) - float(q1[1])) * lon_scale
    n1 = math.hypot(v1x, v1y)
    n2 = math.hypot(v2x, v2y)
    if n1 <= 1e-9 or n2 <= 1e-9:
        return 0.0
    return (v1x * v2x + v1y * v2y) / (n1 * n2)


def _find_missing_light_rail_siblings(provider, ref_lat, ref_lon, max_stops):
    """
    When the nearest Light Rail station within `MAX_WALK_TO_STOP_M` only had one
    direction/platform inside the initial `max_stops` slice, find its opposite-direction
    sibling platform(s) (same base name or within `LIGHT_RAIL_SIBLING_RADIUS_M` = 80m).
    """
    if not (hasattr(provider, "get_nearby_stops_bbox") and hasattr(provider, "query_stops")):
        return []

    initial = provider.get_nearby_stops_bbox(
        ref_lat, ref_lon, max_walk_m=MAX_WALK_TO_STOP_M, max_stops=max_stops, include_nearest_lr=True
    )
    existing_codes = {str(s["stop_code"]) for s, _ in initial}
    lr_stops = [s for s, _ in initial if s.get("is_light_rail")]
    if not lr_stops:
        return []

    missing = []
    seen_missing = set()
    for lr in lr_stops:
        lr_base = _normalize_stop_base_name(lr.get("name_he"))
        nearby_box = provider.query_stops(
            min_lat=float(lr["lat"]) - 0.0012,
            max_lat=float(lr["lat"]) + 0.0012,
            min_lon=float(lr["lon"]) - 0.0014,
            max_lon=float(lr["lon"]) + 0.0014,
            limit=20,
            ref_lat=ref_lat,
            ref_lon=ref_lon,
        )
        for cand_stop in nearby_box:
            scode = str(cand_stop["stop_code"])
            if not cand_stop.get("is_light_rail") or scode in existing_codes or scode in seen_missing:
                continue
            dist_to_lr = haversine_meters(lr["lat"], lr["lon"], cand_stop["lat"], cand_stop["lon"])
            same_station = lr_base and _normalize_stop_base_name(cand_stop.get("name_he")) == lr_base
            if dist_to_lr <= LIGHT_RAIL_SIBLING_RADIUS_M or same_station:
                dist_to_ref = haversine_meters(ref_lat, ref_lon, cand_stop["lat"], cand_stop["lon"])
                if dist_to_ref <= MAX_WALK_TO_STOP_M + LIGHT_RAIL_SIBLING_RADIUS_M:
                    seen_missing.add(scode)
                    missing.append(cand_stop)
    return missing


def _rewrite_initial_walk_leg(cand, origin_lat, origin_lon, origin_label, board_stop):
    """Replace or prepend the initial walk leg so sibling-platform routes reflect true user walk."""
    walk_m = haversine_meters(origin_lat, origin_lon, board_stop["lat"], board_stop["lon"])
    legs = [dict(leg) for leg in cand["legs"]]
    if legs and legs[0].get("type") == "walk" and legs[0].get("label") == "Walk to stop":
        legs.pop(0)
    if walk_m > 0:
        legs.insert(
            0,
            {
                "type": "walk",
                "label": "Walk to stop",
                "line": None,
                "from_name": origin_label,
                "to_name": board_stop["name_he"],
                "from_stop_id": None,
                "to_stop_id": str(board_stop["stop_code"]),
                "duration_min": estimate_walk_minutes(walk_m),
                "distance_m": int(walk_m),
                "frequency_min": 0,
                "coords": [
                    [float(origin_lat), float(origin_lon)],
                    [float(board_stop["lat"]), float(board_stop["lon"])],
                ],
            },
        )
    updated = dict(cand)
    updated["legs"] = legs
    return updated


def _rewrite_final_walk_leg(cand, dest_lat, dest_lon, dest_label, alight_stop):
    """Replace or append the final walk leg so destination sibling-platform routes reflect true walk."""
    walk_m = haversine_meters(alight_stop["lat"], alight_stop["lon"], dest_lat, dest_lon)
    legs = [dict(leg) for leg in cand["legs"]]
    if legs and legs[-1].get("type") == "walk" and legs[-1].get("label") == "Walk to destination":
        legs.pop()
    if walk_m > 0:
        legs.append(
            {
                "type": "walk",
                "label": "Walk to destination",
                "line": None,
                "from_name": alight_stop["name_he"],
                "to_name": dest_label,
                "from_stop_id": str(alight_stop["stop_code"]),
                "to_stop_id": None,
                "duration_min": estimate_walk_minutes(walk_m),
                "distance_m": int(walk_m),
                "frequency_min": 0,
                "coords": [
                    [float(alight_stop["lat"]), float(alight_stop["lon"])],
                    [float(dest_lat), float(dest_lon)],
                ],
            }
        )
    updated = dict(cand)
    updated["legs"] = legs
    return updated


def _augment_candidates_with_light_rail_siblings(
    provider,
    candidates,
    origin_lat,
    origin_lon,
    dest_lat,
    dest_lon,
    origin_label,
    dest_label,
    mode,
    day_key,
    period_key,
):
    """
    Ensure both opposite-direction platforms of the nearest origin/destination
    Light Rail station are evaluated so direct northbound/southbound trains are
    never missed just because the opposite platform was 10m closer.
    """
    if not hasattr(provider, "find_sqlite_candidates"):
        return candidates

    def cand_sig(c):
        bus_legs = [leg for leg in c.get("legs", []) if leg.get("type") == "bus"]
        return (
            c.get("transfers"),
            tuple(leg.get("line") for leg in bus_legs),
            tuple((str(leg.get("from_stop_id")), str(leg.get("to_stop_id"))) for leg in bus_legs),
        )

    existing_sigs = {cand_sig(c) for c in candidates}
    extra = []

    origin_siblings = _find_missing_light_rail_siblings(provider, origin_lat, origin_lon, MAX_ORIGIN_STOPS)
    for sib in origin_siblings:
        sib_code = str(sib["stop_code"])
        sib_cands = provider.find_sqlite_candidates(
            origin_lat=sib["lat"],
            origin_lon=sib["lon"],
            dest_lat=dest_lat,
            dest_lon=dest_lon,
            origin_label=origin_label,
            dest_label=dest_label,
            mode=mode,
            hist_day=day_key,
            hist_period=period_key,
            max_origin_stops=2,
            max_dest_stops=MAX_DEST_STOPS,
            max_walk_to_stop_m=MAX_WALK_TO_STOP_M,
            max_candidates=24,
        )
        for c in sib_cands:
            bus_legs = [leg for leg in c.get("legs", []) if leg.get("type") == "bus"]
            if not bus_legs or str(bus_legs[0].get("from_stop_id")) != sib_code:
                continue
            fixed = _rewrite_initial_walk_leg(c, origin_lat, origin_lon, origin_label, sib)
            sig = cand_sig(fixed)
            if sig not in existing_sigs:
                existing_sigs.add(sig)
                extra.append(fixed)

    dest_siblings = _find_missing_light_rail_siblings(provider, dest_lat, dest_lon, MAX_DEST_STOPS)
    for sib in dest_siblings:
        sib_code = str(sib["stop_code"])
        sib_cands = provider.find_sqlite_candidates(
            origin_lat=origin_lat,
            origin_lon=origin_lon,
            dest_lat=sib["lat"],
            dest_lon=sib["lon"],
            origin_label=origin_label,
            dest_label=dest_label,
            mode=mode,
            hist_day=day_key,
            hist_period=period_key,
            max_origin_stops=MAX_ORIGIN_STOPS,
            max_dest_stops=2,
            max_walk_to_stop_m=MAX_WALK_TO_STOP_M,
            max_candidates=24,
        )
        for c in sib_cands:
            bus_legs = [leg for leg in c.get("legs", []) if leg.get("type") == "bus"]
            if not bus_legs or str(bus_legs[-1].get("to_stop_id")) != sib_code:
                continue
            fixed = _rewrite_final_walk_leg(c, dest_lat, dest_lon, dest_label, sib)
            sig = cand_sig(fixed)
            if sig not in existing_sigs:
                existing_sigs.add(sig)
                extra.append(fixed)

    if not extra:
        return candidates
    # Prepend sibling direct/transfer routes ahead of excess tail while respecting MAX_C_CANDIDATES
    return (extra + candidates)[:MAX_C_CANDIDATES]


def filter_backtracking_transfer_candidates(provider, candidates, dest_lat, dest_lon):
    """
    Pre-C filter rejecting nonsensical 1-transfer backtracking / U-turn routes:
    1. Revisited Origin / Overshot Destination: any stop on leg2 matches s1's base
       name or lies within `BACKTRACK_STOP_RADIUS_M` (120m) of s1, OR any stop on
       leg1 matches s2's base name or lies within 120m of s2.
    2. Geometric U-Turn Away from Destination: `dist(t1, dest) > dist(s1, dest) + 50m`
       AND `cos(angle(s1->t1, t2->s2)) < -0.5` (> 120 deg reversal).
    3. Redundant Light-Rail-to-Light-Rail Reversal: both legs are Light Rail and
       `dist(s1, s2) + LR_REVERSAL_MARGIN_M < dist(s1, t1) + dist(t2, s2)` while
       reversing direction (`cos < 0`).
    """
    stop_name_cache = {}

    def get_stop_base_name(stop_id, fallback_name=""):
        if not stop_id:
            return _normalize_stop_base_name(fallback_name)
        sid = str(stop_id)
        if sid not in stop_name_cache:
            st = provider.get_stop(sid) if hasattr(provider, "get_stop") else None
            stop_name_cache[sid] = _normalize_stop_base_name(
                (st.get("name_he") if st else "") or fallback_name
            )
        return stop_name_cache[sid]

    # Direct (s1, s2, c_line) index so we reject redundant transfers when the same
    # line already goes directly from s1 to s2 without getting off mid-corridor.
    direct_line_pairs = set()
    for cand in candidates:
        if not cand.get("is_walk_only") and cand.get("transfers", 0) == 0:
            bus_legs = [leg for leg in cand.get("legs", []) if leg.get("type") == "bus"]
            if len(bus_legs) == 1:
                b0 = bus_legs[0]
                direct_line_pairs.add(
                    (str(b0.get("from_stop_id")), str(b0.get("to_stop_id")), str(b0.get("c_line") or b0.get("line")))
                )

    filtered = []
    for cand in candidates:
        if cand.get("is_walk_only") or cand.get("transfers", 0) != 1:
            filtered.append(cand)
            continue

        bus_legs = [leg for leg in cand.get("legs", []) if leg.get("type") == "bus"]
        if len(bus_legs) != 2:
            filtered.append(cand)
            continue

        leg1, leg2 = bus_legs[0], bus_legs[1]
        s1_id, s2_id = str(leg1.get("from_stop_id")), str(leg2.get("to_stop_id"))
        l1_key = str(leg1.get("c_line") or leg1.get("line"))
        l2_key = str(leg2.get("c_line") or leg2.get("line"))
        if (s1_id, s2_id, l1_key) in direct_line_pairs or (s1_id, s2_id, l2_key) in direct_line_pairs:
            continue
        c1 = leg1.get("coords") or []
        c2 = leg2.get("coords") or []
        if len(c1) < 2 or len(c2) < 2:
            filtered.append(cand)
            continue

        s1_pt, t1_pt = c1[0], c1[-1]
        t2_pt, s2_pt = c2[0], c2[-1]
        s1_base = get_stop_base_name(leg1.get("from_stop_id"), leg1.get("from_name"))
        s2_base = get_stop_base_name(leg2.get("to_stop_id"), leg2.get("to_name"))

        # Rule 1a: Any stop along leg2 revisits origin boarding stop s1 (by proximity or base name)
        p2_ids = leg2.get("path_ids") or []
        revisits_origin = False
        for idx, pt in enumerate(c2):
            if haversine_meters(s1_pt[0], s1_pt[1], pt[0], pt[1]) <= BACKTRACK_STOP_RADIUS_M:
                revisits_origin = True
                break
            sid = p2_ids[idx] if idx < len(p2_ids) else None
            if s1_base and sid and get_stop_base_name(sid) == s1_base:
                revisits_origin = True
                break
        if revisits_origin:
            continue

        # Rule 1b: Any stop along leg1 already passes/overshoots destination alighting stop s2
        p1_ids = leg1.get("path_ids") or []
        overshoots_dest = False
        for idx, pt in enumerate(c1):
            if haversine_meters(s2_pt[0], s2_pt[1], pt[0], pt[1]) <= BACKTRACK_STOP_RADIUS_M:
                overshoots_dest = True
                break
            sid = p1_ids[idx] if idx < len(p1_ids) else None
            if s2_base and sid and get_stop_base_name(sid) == s2_base:
                overshoots_dest = True
                break
        if overshoots_dest:
            continue

        cos_angle = _vector_cosine(s1_pt, t1_pt, t2_pt, s2_pt)

        # Rule 2: Geometric U-turn away from destination (> 120 deg reversal)
        dist_s1_dest = haversine_meters(s1_pt[0], s1_pt[1], dest_lat, dest_lon)
        dist_t1_dest = haversine_meters(t1_pt[0], t1_pt[1], dest_lat, dest_lon)
        if dist_t1_dest > dist_s1_dest + BACKTRACK_DEST_MARGIN_M and cos_angle < UTURN_COS_THRESHOLD:
            continue

        # Rule 3: Redundant Light-Rail-to-Light-Rail ping-pong reversal along the same track
        if leg1.get("is_light_rail") and leg2.get("is_light_rail"):
            direct_s1_s2 = haversine_meters(s1_pt[0], s1_pt[1], s2_pt[0], s2_pt[1])
            leg1_span = haversine_meters(s1_pt[0], s1_pt[1], t1_pt[0], t1_pt[1])
            leg2_span = haversine_meters(t2_pt[0], t2_pt[1], s2_pt[0], s2_pt[1])
            if direct_s1_s2 + LR_REVERSAL_MARGIN_M < (leg1_span + leg2_span) and cos_angle < 0.0:
                continue

        filtered.append(cand)

    return filtered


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

    direct_walk_m = haversine_meters(origin_lat, origin_lon, dest_lat, dest_lon)

    if hasattr(provider, "find_sqlite_candidates"):
        candidates = provider.find_sqlite_candidates(
            origin_lat=origin_lat,
            origin_lon=origin_lon,
            dest_lat=dest_lat,
            dest_lon=dest_lon,
            origin_label=origin_label,
            dest_label=dest_label,
            mode=norm_mode,
            hist_day=day_key,
            hist_period=period_key,
            max_origin_stops=MAX_ORIGIN_STOPS,
            max_dest_stops=MAX_DEST_STOPS,
            max_walk_to_stop_m=MAX_WALK_TO_STOP_M,
            max_candidates=MAX_C_CANDIDATES,
        )
        candidates = _augment_candidates_with_light_rail_siblings(
            provider=provider,
            candidates=candidates,
            origin_lat=origin_lat,
            origin_lon=origin_lon,
            dest_lat=dest_lat,
            dest_lon=dest_lon,
            origin_label=origin_label,
            dest_label=dest_label,
            mode=norm_mode,
            day_key=day_key,
            period_key=period_key,
        )
        if direct_walk_m < MAX_WALK_ONLY_METERS:
            candidates.insert(
                0,
                _build_walk_only_route(
                    origin_coords=[float(origin_lat), float(origin_lon)],
                    dest_coords=[float(dest_lat), float(dest_lon)],
                    origin_label=origin_label,
                    dest_label=dest_label,
                    direct_walk_m=direct_walk_m,
                ),
            )

        if norm_mode == "offline":
            provider.hydrate_c_cache_for_area(origin_lat, origin_lon, day_key, period_key)
            data_status = {
                "source": "c_cache_historical",
                "reason": "offline_mode",
                "status_label_he": "לא מקוון • מטמון C",
                "last_updated": getattr(provider, "_last_cache_updated", None),
                "historical_slot": slot_info,
            }
        else:
            data_status = {
                "source": "live",
                "reason": "gtfs_clock_live",
                "status_label_he": 'זמן אמת • לו"ז GTFS',
                "last_updated": getattr(provider, "_last_cache_updated", None),
                "historical_slot": slot_info,
            }
    else:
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
                    "status_label_he": "לא מקוון • מטמון C",
                    "last_updated": getattr(provider, "_last_cache_updated", None),
                    "historical_slot": slot_info,
                }
            else:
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

    clean_candidates = filter_backtracking_transfer_candidates(
        provider, candidates, dest_lat=dest_lat, dest_lon=dest_lon
    )
    merged_candidates = merge_equivalent_route_candidates(clean_candidates)
    ranked = rank_candidate_routes_in_c(merged_candidates, sort_by=sort_by)
    selected_routes = _select_top_routes(ranked, limit=limit)
    enrich_top_routes_with_shape_geometries(provider, selected_routes)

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
