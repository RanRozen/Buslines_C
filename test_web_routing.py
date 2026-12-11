"""
Automated test suite for Stage 1 Web Map UI, Mode A (Stop View),
Mode B (Multi-Leg Chained Route Planner), and C-sorting integration.

Works with pytest (`pytest test_web_routing.py`) and standalone Python
(`python test_web_routing.py`).
"""

try:
    import pytest
except ImportError:
    import re

    class _MockPytest:
        class raises:
            def __init__(self, expected_exception, match=None):
                self.expected = expected_exception
                self.match = match

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc_val, exc_tb):
                if exc_type is None:
                    raise AssertionError(
                        f"Expected {self.expected.__name__} but no exception was raised."
                    )
                if not issubclass(exc_type, self.expected):
                    return False
                if self.match and not re.search(self.match, str(exc_val)):
                    raise AssertionError(
                        f"Exception message '{exc_val}' did not match pattern '{self.match}'."
                    )
                return True

    pytest = _MockPytest()

from route_engine import (
    DEFAULT_NEARBY_STOPS_COUNT,
    MAX_DISPLAY_ROUTES,
    MAX_NEARBY_RADIUS_STOPS,
    MAX_TRANSFER_WALK_M,
    MAX_WALK_ONLY_METERS,
    NEARBY_LINES_RADIUS_M,
    NEARBY_STOP_COLORS,
    aggregate_route_metrics,
    format_duration_breakdown,
    get_nearby_stops_grouped_lines,
    get_sorted_stop_lines,
    plan_routes,
    rank_candidate_routes_in_c,
)
from transit_provider import (
    LocalTransitProvider,
    estimate_walk_minutes,
    haversine_meters,
)
from web_app import app

PROVIDER = LocalTransitProvider()


def test_haversine_and_walk_time():
    """Verify Haversine distance and ~80 m/min walking time estimation."""
    assert haversine_meters(31.7744, 35.1978, 31.7744, 35.1978) == 0
    assert estimate_walk_minutes(0) == 0
    assert estimate_walk_minutes(160) == 2
    assert estimate_walk_minutes(40) == 1

    stop_4190 = PROVIDER.get_stop("4190")
    stop_3609 = PROVIDER.get_stop("3609")
    short_walk = haversine_meters(
        stop_4190["lat"], stop_4190["lon"], stop_3609["lat"], stop_3609["lon"]
    )
    assert 40 <= short_walk <= 120


def test_mode_a_all_four_c_sorts():
    """Mode A must support all 4 C sorts and distinguish line distances cleanly."""
    # Stop 1953 has lines with distinct distances (68: 120m, others: 180m, 69: 450m)
    res_dist = get_sorted_stop_lines(PROVIDER, "1953", sort_by="distance")
    assert res_dist["c_function"] == "bus_quick_sort"
    distances = [line["distance"] for line in res_dist["lines"]]
    assert distances == sorted(distances)
    assert distances[0] == 120 and distances[-1] == 450

    res_dur = get_sorted_stop_lines(PROVIDER, "4190", sort_by="duration")
    assert res_dur["c_function"] == "bus_quick_sort"
    durations = [line["duration"] for line in res_dur["lines"]]
    assert durations == sorted(durations)

    res_freq = get_sorted_stop_lines(PROVIDER, "4190", sort_by="frequency")
    assert res_freq["c_function"] == "bus_quick_sort"
    freqs = [line["frequency"] for line in res_freq["lines"]]
    assert freqs == sorted(freqs)

    res_name = get_sorted_stop_lines(PROVIDER, "4190", sort_by="name")
    assert res_name["c_function"] == "bus_bubble_sort"
    names = [line["name"] for line in res_name["lines"]]
    assert names == sorted(names)


def test_mode_a_separate_user_walk_header():
    """User GPS walking distance appears in stop header without overwriting line distance."""
    stop_1699 = PROVIDER.get_stop("1699")
    res = get_sorted_stop_lines(
        PROVIDER,
        "1953",
        sort_by="distance",
        user_lat=stop_1699["lat"],
        user_lon=stop_1699["lon"],
    )
    assert res["stop"]["walk_reference"] == "user"
    assert res["stop"]["user_walk_distance_m"] > 400
    assert res["stop"]["user_walk_minutes"] >= 5
    # Line distances remain the line's own JSON distance (not tied to user_walk_distance_m)
    distances = [line["distance"] for line in res["lines"]]
    assert distances[0] == 120 and distances[-1] == 450


def test_chained_duration_10_30_15_5_equals_60():
    """Verify chained duration aggregation: 10m wait + 30m ride + 15m transfer wait + 5m ride = 60m."""
    legs = [
        {"type": "wait", "label": "Wait", "line": "14", "duration_min": 10, "distance_m": 0, "frequency_min": 10},
        {"type": "bus", "label": "Ride Line 14", "line": "14", "duration_min": 30, "distance_m": 0, "frequency_min": 10},
        {"type": "wait", "label": "Transfer wait", "line": "68", "duration_min": 15, "distance_m": 0, "frequency_min": 8},
        {"type": "bus", "label": "Ride Line 68", "line": "68", "duration_min": 5, "distance_m": 0, "frequency_min": 8},
    ]
    metrics = aggregate_route_metrics(legs)
    assert metrics["total_duration_min"] == 60
    assert metrics["total_walk_distance_m"] == 0
    assert metrics["bottleneck_frequency_min"] == 10

    formula = format_duration_breakdown(legs, metrics["total_duration_min"])
    assert "= 60 min" in formula


def test_chained_walk_distance_and_bottleneck_frequency():
    """Verify walking meters sum across all walk legs and bottleneck frequency takes max()."""
    legs = [
        {"type": "walk", "label": "Walk to stop", "line": None, "duration_min": 2, "distance_m": 150, "frequency_min": 0},
        {"type": "wait", "label": "Wait", "line": "68", "duration_min": 4, "distance_m": 0, "frequency_min": 8},
        {"type": "bus", "label": "Ride Line 68", "line": "68", "duration_min": 9, "distance_m": 0, "frequency_min": 8},
        {"type": "walk", "label": "Transfer walk", "line": None, "duration_min": 2, "distance_m": 120, "frequency_min": 0},
        {"type": "wait", "label": "Transfer wait", "line": "504", "duration_min": 12, "distance_m": 0, "frequency_min": 25},
        {"type": "bus", "label": "Ride Line 504", "line": "504", "duration_min": 6, "distance_m": 0, "frequency_min": 25},
        {"type": "walk", "label": "Walk to dest", "line": None, "duration_min": 1, "distance_m": 80, "frequency_min": 0},
    ]
    metrics = aggregate_route_metrics(legs)
    assert metrics["total_duration_min"] == 36
    assert metrics["total_walk_distance_m"] == 350
    assert metrics["bottleneck_frequency_min"] == 25


def test_rank_candidate_routes_in_c_and_reject_name_sort():
    """Verify C quick_sort ranks deterministic C-safe route IDs and rejects NAME sort."""
    candidates = [
        {
            "transfers": 1,
            "lines": ["14", "68"],
            "summary": "1 Transfer: Line 14 -> Line 68",
            "legs": [
                {"type": "walk", "label": "Walk", "line": None, "duration_min": 1, "distance_m": 100, "frequency_min": 0},
                {"type": "wait", "label": "Wait", "line": "14", "duration_min": 10, "distance_m": 0, "frequency_min": 10},
                {"type": "bus", "label": "Ride", "line": "14", "duration_min": 30, "distance_m": 0, "frequency_min": 10},
                {"type": "wait", "label": "Transfer wait", "line": "68", "duration_min": 15, "distance_m": 0, "frequency_min": 8},
                {"type": "bus", "label": "Ride", "line": "68", "duration_min": 5, "distance_m": 0, "frequency_min": 8},
            ],
        },
        {
            "transfers": 0,
            "lines": ["35"],
            "summary": "Direct: Line 35",
            "legs": [
                {"type": "walk", "label": "Walk", "line": None, "duration_min": 5, "distance_m": 400, "frequency_min": 0},
                {"type": "wait", "label": "Wait", "line": "35", "duration_min": 10, "distance_m": 0, "frequency_min": 20},
                {"type": "bus", "label": "Ride", "line": "35", "duration_min": 12, "distance_m": 0, "frequency_min": 20},
            ],
        },
        {
            "transfers": 0,
            "lines": ["68"],
            "summary": "Direct: Line 68",
            "legs": [
                {"type": "walk", "label": "Walk", "line": None, "duration_min": 3, "distance_m": 240, "frequency_min": 0},
                {"type": "wait", "label": "Wait", "line": "68", "duration_min": 4, "distance_m": 0, "frequency_min": 8},
                {"type": "bus", "label": "Ride", "line": "68", "duration_min": 14, "distance_m": 0, "frequency_min": 8},
            ],
        },
    ]

    by_dur = rank_candidate_routes_in_c(candidates, sort_by="duration")
    assert [r["route_id"] for r in by_dur] == ["r2", "r1", "r0"]
    assert [r["total_duration_min"] for r in by_dur] == [21, 27, 61]

    by_walk = rank_candidate_routes_in_c(candidates, sort_by="distance")
    assert [r["route_id"] for r in by_walk] == ["r0", "r2", "r1"]
    assert [r["total_walk_distance_m"] for r in by_walk] == [100, 240, 400]

    by_freq = rank_candidate_routes_in_c(candidates, sort_by="frequency")
    assert [r["route_id"] for r in by_freq] == ["r2", "r0", "r1"]
    assert [r["bottleneck_frequency_min"] for r in by_freq] == [8, 10, 20]

    with pytest.raises(ValueError, match="NAME sorting is not applicable"):
        rank_candidate_routes_in_c(candidates, sort_by="name")


def test_mode_b_one_transfer_filtering_and_integrity():
    """Verify Mode B generates both direct and clean non-cyclic 1-transfer routes."""
    origin = PROVIDER.get_stop("1678")
    dest = PROVIDER.get_stop("1953")
    res = plan_routes(
        PROVIDER,
        origin_lat=origin["lat"],
        origin_lon=origin["lon"],
        dest_lat=dest["lat"],
        dest_lon=dest["lon"],
        sort_by="duration",
        limit=50,
    )

    assert res["c_function"] == "bus_quick_sort"
    assert res["total_candidates_sorted_in_c"] > 0
    routes = res["routes"]

    # Sorted ascending by total_duration_min
    durations = [r["total_duration_min"] for r in routes]
    assert durations == sorted(durations)

    has_direct = any(r["transfers"] == 0 for r in routes)
    has_transfer = any(r["transfers"] == 1 for r in routes)
    assert has_direct and has_transfer

    for route in routes:
        # Chained sum matches exact sum of leg durations
        assert route["total_duration_min"] == sum(leg["duration_min"] for leg in route["legs"])
        bus_legs = [leg for leg in route["legs"] if leg["type"] == "bus"]

        if route["transfers"] == 1:
            assert len(bus_legs) == 2
            # Refinement 2: line_b != line_a
            assert bus_legs[0]["line"] != bus_legs[1]["line"]
            # No revisited stops / cycles
            p1 = set(bus_legs[0]["path_ids"])
            p2 = set(bus_legs[1]["path_ids"])
            t1 = bus_legs[0]["to_stop_id"]
            t2 = bus_legs[1]["from_stop_id"]
            expected_overlap = {t1} if t1 == t2 else set()
            assert p1.intersection(p2) == expected_overlap

            # Transfer walk <= 300m
            for leg in route["legs"]:
                if leg["type"] == "walk" and leg["label"] == "Transfer walk":
                    assert leg["distance_m"] <= MAX_TRANSFER_WALK_M


def test_flask_api_endpoints():
    """Verify Flask endpoints for UI HTML, stops proximity, Mode A, and Mode B."""
    client = app.test_client()

    # Main UI page (Hebrew RTL + 3-tab compact layout, waypoints UI hidden)
    home = client.get("/")
    assert home.status_code == 200
    html_text = home.data.decode("utf-8")
    assert 'lang="he" dir="rtl"' in html_text
    assert "leaflet" in html_text.lower()
    assert 'id="tab-route"' in html_text and "מסלול" in html_text
    assert 'id="tab-nearby"' in html_text and "קווים" in html_text
    assert 'id="btn-nearby-view-grouped"' in html_text and 'title="קיבוץ לפי תחנה"' in html_text
    assert 'id="btn-nearby-view-flat"' in html_text and 'title="תצוגת רשימה (בודדים)"' in html_text
    assert 'id="tab-stop"' in html_text and "תחנה" in html_text
    assert "הפעלת GPS" in html_text
    assert "מיקום ידני במפה" in html_text
    assert "חפש תחנה לפי שם או מספר..." in html_text
    assert "+ הוסף עצירה בדרך" not in html_text
    assert 'id="btn-find-routes"' not in html_text
    assert 'rel="manifest"' in html_text
    assert 'id="route-c-badge"' not in html_text
    assert 'id="stop-c-badge"' not in html_text
    assert 'id="c-engine-pill"' not in html_text
    assert 'id="btn-sort-anim-toggle"' in html_text
    assert 'title="מנפיש את אלגוריתם המיון"' in html_text
    assert ">הנפשה<" in html_text
    assert 'id="sort-anim-modal"' in html_text
    assert 'id="sort-speed-slider"' in html_text
    assert 'min="0.5"' in html_text and 'max="4"' in html_text
    assert "<title>דרך הבירה</title>" in html_text
    assert "<h1>דרך הבירה</h1>" in html_text
    assert 'href="/static/Jerusalem_emblem.svg"' in html_text
    assert 'src="/static/Jerusalem_emblem.svg"' in html_text
    assert 'id="btn-start-tour"' in html_text
    assert 'title="הדרכה קצרה"' in html_text
    assert 'id="guided-tour-root"' in html_text
    assert 'id="guided-tour-card"' in html_text
    assert ">1 / 6<" in html_text
    assert ">דילוג<" in html_text and ">הקודם<" in html_text and ">הבא<" in html_text

    # Favicon & PWA manifest branding (official Jerusalem_emblem.svg)
    fav_resp = client.get("/static/Jerusalem_emblem.svg")
    assert fav_resp.status_code == 200
    assert b"<svg" in fav_resp.data

    manifest_resp = client.get("/static/manifest.json")
    assert manifest_resp.status_code == 200
    manifest_json = manifest_resp.get_json()
    assert manifest_json["name"] == "דרך הבירה"
    assert manifest_json["short_name"] == "דרך הבירה"
    assert manifest_json["icons"][0]["src"] == "/static/Jerusalem_emblem.svg"

    # PWA Service Worker served from root scope
    sw_resp = client.get("/sw.js")
    assert sw_resp.status_code == 200
    assert sw_resp.headers.get("Service-Worker-Allowed") == "/"
    assert "no-cache" in (sw_resp.headers.get("Cache-Control") or "")
    sw_text = sw_resp.data.decode("utf-8")
    assert "/static/Jerusalem_emblem.svg" in sw_text
    assert "jlm-transit-shell-v6" in sw_text

    # Stops proximity (C-sorted ascending by distance to user)
    stop_1699 = PROVIDER.get_stop("1699")
    stops_resp = client.get(f"/api/stops?lat={stop_1699['lat']}&lon={stop_1699['lon']}")
    assert stops_resp.status_code == 200
    stops_json = stops_resp.get_json()
    assert len(stops_json["stops"]) >= 10
    assert stops_json["nearest_stop_id"] == stops_json["stops"][0]["stop_id"]
    stop_walks = [s["user_walk_distance_m"] for s in stops_json["stops"]]
    assert stop_walks == sorted(stop_walks)

    # Tab 2 (קווים): /api/nearby/lines across all 4 C sort modes (500 m radius, up to 25 stops)
    last_nearby_data = None
    for sort_key, expected_fn in (
        ("duration", "bus_quick_sort"),
        ("distance", "bus_quick_sort"),
        ("frequency", "bus_quick_sort"),
        ("name", "bus_bubble_sort"),
    ):
        n_resp = client.get(
            f"/api/nearby/lines?sort={sort_key}&lat={stop_1699['lat']}&lon={stop_1699['lon']}"
        )
        assert n_resp.status_code == 200
        n_data = n_resp.get_json()
        last_nearby_data = n_data
        assert n_data["c_function"] == expected_fn
        assert n_data["radius_m"] == NEARBY_LINES_RADIUS_M
        assert 1 <= n_data["stops_count"] <= MAX_NEARBY_RADIUS_STOPS
        assert len(n_data["groups"]) == n_data["stops_count"]

    assert client.get("/api/nearby/lines?sort=invalid").status_code == 400
    assert client.get("/api/nearby/lines?count=0").status_code == 400
    assert client.get("/api/nearby/lines?view=invalid").status_code == 400

    # Tab 2 flat view + stop_ids filter (deduplicated per unique bus line)
    chosen_ids = [g["stop"]["stop_id"] for g in last_nearby_data["groups"][:2]]
    chosen_csv = ",".join(chosen_ids)
    flat_resp = client.get(
        f"/api/nearby/lines?sort=name&view=flat&stop_ids={chosen_csv}&lat={stop_1699['lat']}&lon={stop_1699['lon']}"
    )
    assert flat_resp.status_code == 200
    flat_data = flat_resp.get_json()
    assert flat_data["view"] == "flat"
    assert flat_data["c_function"] == "bus_bubble_sort"
    assert len(flat_data["flat_lines"]) > 0
    assert {item["stop_id"] for item in flat_data["flat_lines"]} <= set(chosen_ids)
    # Explicitly empty stop_ids returns 0 flat lines
    empty_flat = client.get("/api/nearby/lines?sort=duration&view=flat&stop_ids=")
    assert empty_flat.status_code == 200
    assert empty_flat.get_json()["flat_lines"] == []

    # Tab 3 (תחנה): /api/stop/<id>/lines across all 4 C sort modes
    for sort_key, expected_fn in (
        ("duration", "bus_quick_sort"),
        ("distance", "bus_quick_sort"),
        ("frequency", "bus_quick_sort"),
        ("name", "bus_bubble_sort"),
    ):
        s_resp = client.get(f"/api/stop/4190/lines?sort={sort_key}")
        assert s_resp.status_code == 200
        assert s_resp.get_json()["c_function"] == expected_fn

    # Unknown stop -> 404
    assert client.get("/api/stop/99999/lines").status_code == 404

    # Mode B: valid numeric sort returns at most 5 routes
    r_ok = client.get("/api/routes?origin_stop_id=1678&dest_stop_id=981&sort=duration")
    assert r_ok.status_code == 200
    r_data = r_ok.get_json()
    assert r_data["c_function"] == "bus_quick_sort"
    assert 0 < len(r_data["routes"]) <= MAX_DISPLAY_ROUTES
    assert r_data["total_candidates_ranked"] >= len(r_data["routes"])
    assert r_data["waypoints"] == []

    # Mode B: optional waypoints scaffold accepted gracefully
    r_wp = client.get(
        '/api/routes?origin_stop_id=1678&dest_stop_id=981&sort=duration&waypoints=[{"lat":31.778,"lon":35.196}]'
    )
    assert r_wp.status_code == 200
    assert len(r_wp.get_json()["waypoints"]) == 1

    # Mode B: malformed waypoints rejected cleanly
    assert (
        client.get("/api/routes?origin_stop_id=1678&dest_stop_id=981&waypoints=not-json").status_code
        == 400
    )

    # Mode B: NAME sort explicitly rejected with 400
    r_bad = client.get("/api/routes?origin_stop_id=1678&dest_stop_id=981&sort=name")
    assert r_bad.status_code == 400


def test_mode_b_top_5_limit_and_walk_only_under_1500m():
    """
    When direct distance < 1500m, Route Planner returns at most 5 routes and
    guarantees exactly one walking-only route inside the top 5 across all 3 sort keys.
    """
    # 4190 (Safra Entrance) -> 1953 (Hi-Tech Village) is ~1010m (< 1500m)
    origin = PROVIDER.get_stop("4190")
    dest = PROVIDER.get_stop("1953")
    direct_m = haversine_meters(origin["lat"], origin["lon"], dest["lat"], dest["lon"])
    assert direct_m < MAX_WALK_ONLY_METERS

    for sort_key in ("duration", "distance", "frequency"):
        res = plan_routes(
            PROVIDER,
            origin_lat=origin["lat"],
            origin_lon=origin["lon"],
            dest_lat=dest["lat"],
            dest_lon=dest["lon"],
            sort_by=sort_key,
        )
        routes = res["routes"]
        assert len(routes) <= MAX_DISPLAY_ROUTES
        assert res["total_candidates_ranked"] > MAX_DISPLAY_ROUTES

        walk_only_routes = [r for r in routes if r.get("is_walk_only")]
        assert len(walk_only_routes) == 1
        walk_route = walk_only_routes[0]
        assert walk_route["lines"] == []
        assert walk_route["total_walk_distance_m"] == direct_m
        assert walk_route["bottleneck_frequency_min"] == 0
        assert len(walk_route["legs"]) == 1 and walk_route["legs"][0]["type"] == "walk"

        # When sorted by distance, transit routes have 0m walking while direct walk is ~1010m,
        # so the walking-only route must appear in the guaranteed 5th slot after top 4 transit routes.
        if sort_key == "distance":
            assert len(routes) == MAX_DISPLAY_ROUTES
            assert routes[-1]["is_walk_only"] is True
            transit_walks = [r["total_walk_distance_m"] for r in routes[:-1]]
            assert transit_walks == sorted(transit_walks)


def test_mode_b_excludes_walk_only_at_or_above_1500m():
    """When direct distance >= 1500m, Route Planner excludes the walking-only route."""
    # 1678 (Binyanei HaUma) -> 1953 (Hi-Tech Village) is ~1891m (>= 1500m)
    origin = PROVIDER.get_stop("1678")
    dest = PROVIDER.get_stop("1953")
    direct_m = haversine_meters(origin["lat"], origin["lon"], dest["lat"], dest["lon"])
    assert direct_m >= MAX_WALK_ONLY_METERS

    for sort_key in ("duration", "distance", "frequency"):
        res = plan_routes(
            PROVIDER,
            origin_lat=origin["lat"],
            origin_lon=origin["lon"],
            dest_lat=dest["lat"],
            dest_lon=dest["lon"],
            sort_by=sort_key,
            waypoints=[{"stop_id": "4190"}],
        )
        routes = res["routes"]
        assert 0 < len(routes) <= MAX_DISPLAY_ROUTES
        assert all(not r.get("is_walk_only") for r in routes)
        assert res["waypoints"] == [{"stop_id": "4190"}]


def test_tab2_nearby_five_stops_grouped_and_c_sorted():
    """
    Tab 2 (קווים) returns the 5 nearest stops with the exact 5 high-contrast colors,
    C-sorted grouped lines (all lines per stop preserved), and smartly deduplicated
    C-sorted flat_lines (at most one entry per bus line) across all 4 C sort modes.
    """
    expected_colors = ["#1D4ED8", "#DC2626", "#15803D", "#CA8A04", "#111827"]
    assert list(NEARBY_STOP_COLORS) == expected_colors

    stop_4190 = PROVIDER.get_stop("4190")
    for sort_key, expected_fn, group_field, flat_field in (
        ("duration", "bus_quick_sort", "duration", "duration"),
        ("distance", "bus_quick_sort", "distance", "stop_walk_distance_m"),
        ("frequency", "bus_quick_sort", "frequency", "frequency"),
        ("name", "bus_bubble_sort", "name", "name"),
    ):
        res = get_nearby_stops_grouped_lines(
            PROVIDER,
            sort_by=sort_key,
            user_lat=stop_4190["lat"],
            user_lon=stop_4190["lon"],
        )
        assert res["c_function"] == expected_fn
        assert res["stops_count"] == DEFAULT_NEARBY_STOPS_COUNT
        groups = res["groups"]
        assert len(groups) == DEFAULT_NEARBY_STOPS_COUNT

        # Nearest stop to 4190 is 4190 itself, and stops are in ascending proximity order
        assert groups[0]["stop"]["stop_id"] == "4190"
        walk_dists = [g["stop"]["user_walk_distance_m"] for g in groups]
        assert walk_dists == sorted(walk_dists)

        # Exact 5 high-contrast colors assigned in order
        colors = [g["color"] for g in groups]
        assert colors == expected_colors

        # Grouped view preserves all lines per stop and sorts each group in C
        unique_lines_in_groups = set()
        for g in groups:
            values = [line[group_field] for line in g["lines"]]
            assert values == sorted(values)
            for line in g["lines"]:
                unique_lines_in_groups.add(line["name"])

        # Flat view deduplicates to exactly 1 entry per unique line and sorts in C
        flat_lines = res["flat_lines"]
        flat_names = [item["name"] for item in flat_lines]
        assert len(flat_names) == len(set(flat_names))
        assert set(flat_names) == unique_lines_in_groups

        flat_values = [item[flat_field] for item in flat_lines]
        assert flat_values == sorted(flat_values)


def test_tab2_flat_smart_deduplication_and_chip_filtering():
    """
    Verify sort-aware smart deduplication for Line 68 across stops 1699 (25m),
    1678 (18m), and 6133 (21m), and verify toggling off the winning stop via
    stop_ids promotes the next-best active stop.
    """
    stop_6133 = PROVIDER.get_stop("6133")
    active_three = ["1699", "1678", "6133"]

    # 1) duration: picks lowest duration stop -> 1678 (18 min)
    res_dur = get_nearby_stops_grouped_lines(
        PROVIDER,
        sort_by="duration",
        user_lat=stop_6133["lat"],
        user_lon=stop_6133["lon"],
        stop_ids=active_three,
    )
    line_68_dur = next(item for item in res_dur["flat_lines"] if item["name"] == "68")
    assert line_68_dur["stop_id"] == "1678"
    assert line_68_dur["duration"] == 18

    # 2) distance: picks closest walking stop -> 6133 (0 m), sorted in C by walk distance
    res_dist = get_nearby_stops_grouped_lines(
        PROVIDER,
        sort_by="distance",
        user_lat=stop_6133["lat"],
        user_lon=stop_6133["lon"],
        stop_ids=active_three,
    )
    line_68_dist = next(item for item in res_dist["flat_lines"] if item["name"] == "68")
    assert line_68_dist["stop_id"] == "6133"
    assert line_68_dist["stop_walk_distance_m"] == 0
    assert [i["stop_walk_distance_m"] for i in res_dist["flat_lines"]] == sorted(
        i["stop_walk_distance_m"] for i in res_dist["flat_lines"]
    )

    # 3) frequency & name: break ties by closest walking stop -> 6133 (0 m)
    for key in ("frequency", "name"):
        res_tie = get_nearby_stops_grouped_lines(
            PROVIDER,
            sort_by=key,
            user_lat=stop_6133["lat"],
            user_lon=stop_6133["lon"],
            stop_ids=active_three,
        )
        line_68_tie = next(item for item in res_tie["flat_lines"] if item["name"] == "68")
        assert line_68_tie["stop_id"] == "6133"

    # 4) Filtering out winning stop 1678 (duration mode) promotes next-best stop 6133 (21 min)
    res_dur_no_1678 = get_nearby_stops_grouped_lines(
        PROVIDER,
        sort_by="duration",
        user_lat=stop_6133["lat"],
        user_lon=stop_6133["lon"],
        stop_ids=["1699", "6133"],
    )
    line_68_next = next(item for item in res_dur_no_1678["flat_lines"] if item["name"] == "68")
    assert line_68_next["stop_id"] == "6133"
    assert line_68_next["duration"] == 21

    # 5) Filtering out winning stop 6133 (distance mode) promotes next-closest stop (1699 vs 1678)
    res_dist_no_6133 = get_nearby_stops_grouped_lines(
        PROVIDER,
        sort_by="distance",
        user_lat=stop_6133["lat"],
        user_lon=stop_6133["lon"],
        stop_ids=["1699", "1678"],
    )
    line_68_next_dist = next(
        item for item in res_dist_no_6133["flat_lines"] if item["name"] == "68"
    )
    d_1699 = haversine_meters(
        stop_6133["lat"],
        stop_6133["lon"],
        PROVIDER.get_stop("1699")["lat"],
        PROVIDER.get_stop("1699")["lon"],
    )
    d_1678 = haversine_meters(
        stop_6133["lat"],
        stop_6133["lon"],
        PROVIDER.get_stop("1678")["lat"],
        PROVIDER.get_stop("1678")["lon"],
    )
    expected_closer = "1699" if d_1699 < d_1678 else "1678"
    assert line_68_next_dist["stop_id"] == expected_closer


if __name__ == "__main__":
    import inspect

    test_functions = [
        obj
        for name, obj in list(globals().items())
        if name.startswith("test_") and inspect.isfunction(obj)
    ]

    print(f"Running {len(test_functions)} Stage 1 web & routing tests...")
    passed = 0
    failed = 0

    for test_fn in test_functions:
        try:
            test_fn()
            print(f"  [PASS] {test_fn.__name__}")
            passed += 1
        except Exception as exc:
            print(f"  [FAIL] {test_fn.__name__}: {exc}")
            failed += 1

    print("\n" + "=" * 50)
    print(f"Results: {passed} passed, {failed} failed.")
    print("=" * 50)
    if failed > 0:
        exit(1)
