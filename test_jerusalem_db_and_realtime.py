#!/usr/bin/env python3
"""
test_jerusalem_db_and_realtime.py

Automated tests for the All-Jerusalem SQLite GTFS database, C-safe Hebrew line
normalization, clock-based green live countdown, O(1) on-the-fly offline
historical delays, Light Rail + Bus routing, and viewport/search queries.

Run directly with:
    python test_jerusalem_db_and_realtime.py
"""

import datetime
import os
import re
import sqlite3
import sys
import tempfile
import time
import zipfile
from pathlib import Path

from build_jerusalem_db import (
    SHAPE_SIMPLIFY_TOLERANCE_DEG,
    build_jerusalem_db,
    build_route_summary_he,
    douglas_peucker_simplify,
    shorten_hebrew_place,
)
from bus_binding import DURATION, bubble_sort, quick_sort
from cache_binding import BUS_CACHE_CAPACITY, get_cached_buses
from route_engine import (
    LRI,
    MAX_C_CANDIDATES,
    MAX_DISPLAY_ROUTES,
    MAX_MERGED_LINES_DISPLAY,
    PDI,
    _sort_flat_nearby_lines_in_c,
    compute_harmonic_headway,
    filter_backtracking_transfer_candidates,
    format_merged_lines_label,
    get_nearby_stops_grouped_lines,
    get_sorted_stop_lines,
    get_stops_with_proximity,
    isolate_bidi_line_token,
    merge_equivalent_route_candidates,
    plan_routes,
    rank_candidate_routes_in_c,
    slice_shape_between_stops,
)
from transit_provider import (
    JERUSALEM_DB_FILE,
    JerusalemSqliteProvider,
    compute_historical_delay_o1,
    compute_next_arrival_minutes,
    format_line_display_name,
    format_live_countdown_he,
    normalize_c_line_name,
)
from web_app import app


def test_clock_based_live_countdown():
    """
    Verify exact clock-based arrival countdown math:
    - 16:13 with freq=15 -> 2 min ("2'")
    - 16:15 with freq=15 -> 0 min ("עכשיו")
    - 16:00 with freq=10 -> 0 min ("עכשיו")
    - 23:58 with freq=15 -> 2 min ("2'")
    """
    t_1613 = datetime.datetime(2026, 12, 9, 16, 13)
    m1 = compute_next_arrival_minutes(15, now=t_1613)
    assert m1 == 2, f"Expected 2, got {m1}"
    assert format_live_countdown_he(m1) == "2'"

    t_1615 = datetime.datetime(2026, 12, 9, 16, 15)
    m2 = compute_next_arrival_minutes(15, now=t_1615)
    assert m2 == 0, f"Expected 0, got {m2}"
    assert format_live_countdown_he(m2) == "עכשיו"

    t_1600 = datetime.datetime(2026, 12, 9, 16, 0)
    m3 = compute_next_arrival_minutes(10, now=t_1600)
    assert m3 == 0
    assert format_live_countdown_he(m3) == "עכשיו"

    t_2358 = datetime.datetime(2026, 12, 9, 23, 58)
    m4 = compute_next_arrival_minutes(15, now=t_2358)
    assert m4 == 2
    assert format_live_countdown_he(m4) == "2'"


def test_c_safe_hebrew_line_normalization_and_c_sort():
    """
    Verify Hebrew suffixes and punctuation normalize cleanly into C-safe ASCII
    [a-z0-9] (< 21 chars) and pass directly through libbus.so quick_sort & bubble_sort.
    """
    assert normalize_c_line_name("14א") == "14a"
    assert normalize_c_line_name("74ב") == "74b"
    assert normalize_c_line_name("14ג") == "14g"
    assert normalize_c_line_name("  74-א! ") == "74a"
    assert normalize_c_line_name("רק\"ל 1") != ""
    assert len(normalize_c_line_name("א" * 50)) <= 20

    raw_names = ["14א", "74ב", "14ג", "68", "1", "999-ד/ה", "!!!"]
    c_names = [normalize_c_line_name(n) for n in raw_names]
    for cn in c_names:
        assert re.fullmatch(r"[a-z0-9]{1,20}", cn), f"Invalid C name: {cn}"

    tuples = [(cn, 200 + idx * 50, 15 + idx * 3, 10 + idx) for idx, cn in enumerate(c_names)]
    q_sorted = quick_sort(tuples, DURATION)
    assert [t[2] for t in q_sorted] == sorted(t[2] for t in tuples)

    b_sorted = bubble_sort(tuples)
    assert [t[0] for t in b_sorted] == sorted(t[0] for t in tuples)


def test_o1_on_the_fly_historical_delay_physics():
    """
    Verify O(1) historical delay calculation follows exact start/middle/end
    cumulative boarding physics and Sunday morning > Tuesday noon congestion.
    """
    # Compare start / middle / end for identical line/day/period
    base_dur = 25
    start_rec = compute_historical_delay_o1("14a", base_dur, "start", "sun", "morning")
    mid_rec = compute_historical_delay_o1("14a", base_dur, "middle", "sun", "morning")
    end_rec = compute_historical_delay_o1("14a", base_dur, "end", "sun", "morning")

    peak_x = end_rec["avg_arrival_delay_min"]
    assert peak_x >= 8  # Sunday morning rush range 8..14

    assert start_rec["avg_arrival_delay_min"] == 0
    assert start_rec["avg_duration_min"] == base_dur + peak_x
    assert start_rec["position_he"] == "תחילת מסלול"

    assert mid_rec["avg_arrival_delay_min"] == int(round(0.5 * peak_x))
    assert mid_rec["avg_duration_min"] == base_dur + int(round(0.5 * peak_x))
    assert mid_rec["position_he"] == "אמצע מסלול"

    assert end_rec["avg_arrival_delay_min"] == peak_x
    assert end_rec["avg_duration_min"] == base_dur + int(round(0.2 * peak_x))
    assert end_rec["position_he"] == "סוף מסלול"

    # Sunday morning strictly heavier than Tuesday noon
    tue_noon_end = compute_historical_delay_o1("14a", base_dur, "end", "tue", "noon")
    assert end_rec["avg_arrival_delay_min"] > tue_noon_end["avg_arrival_delay_min"]
    assert start_rec["avg_duration_min"] > compute_historical_delay_o1("14a", base_dur, "start", "tue", "noon")["avg_duration_min"]

    # Deterministic across repeated calls
    assert compute_historical_delay_o1("14a", base_dur, "middle", "sun", "morning") == mid_rec


def _create_synthetic_gtfs_zip(zip_path: Path):
    """Build a small realistic MoT-style GTFS zip with Bus 14א + Light Rail 1 + Tel Aviv stop."""
    agency_csv = (
        "agency_id,agency_name,agency_url,agency_timezone\n"
        "3,אגד,https://egged.co.il,Asia/Jerusalem\n"
        "21,כפיר,https://cfir.co.il,Asia/Jerusalem\n"
    )
    stops_csv = (
        "stop_id,stop_code,stop_name,stop_desc,stop_lat,stop_lon\n"
        "S1,1001,קמפוס ספרא כניסה,,31.7745,35.1975\n"
        "S2,1002,שדרות הרצל מרכז,,31.7820,35.2000\n"
        "S3,1003,תחנה מרכזית ירושלים,,31.7885,35.2026\n"
        "S4,2001,תחנה מרכזית רקל,,31.7889,35.2031\n"
        "S5,2002,מחנה יהודה,,31.7852,35.2123\n"
        "S6,2003,יפו מרכז,,31.7815,35.2195\n"
        "STLV,9999,תל אביב עזריאלי,,32.0741,34.7922\n"
    )
    routes_csv = (
        "route_id,agency_id,route_short_name,route_long_name,route_desc,route_type\n"
        "R14A,3,14א,קמפוס ספרא-תחנה מרכזית,,3\n"
        "RLR1,21,1,חיל האוויר-הר הרצל,,0\n"
    )
    trips_csv = (
        "route_id,service_id,trip_id,direction_id,shape_id\n"
        "R14A,W,T14_SHORT,0,SH_14A\n"
        "R14A,W,T14_LONG1,0,SH_14A\n"
        "R14A,W,T14_LONG2,0,SH_14A\n"
        "RLR1,W,TLR_1,0,SH_LR1\n"
        "RLR1,W,TLR_2,0,SH_LR1\n"
        "RLR1,W,TLR_3,0,SH_LR1\n"
    )
    shapes_csv = (
        "shape_id,shape_pt_lat,shape_pt_lon,shape_pt_sequence\n"
        # Curved road shape for Bus 14א from S1 (31.7745,35.1975) -> S2 -> S3 (31.7885,35.2026)
        "SH_14A,31.7745,35.1975,1\n"
        "SH_14A,31.7768,35.1994,2\n"
        "SH_14A,31.7795,35.1981,3\n"
        "SH_14A,31.7820,35.2000,4\n"
        "SH_14A,31.7852,35.2022,5\n"
        "SH_14A,31.7871,35.2009,6\n"
        "SH_14A,31.7885,35.2026,7\n"
        # Curved rail track shape for Light Rail L1 from S4 -> S5 -> S6
        "SH_LR1,31.7889,35.2031,1\n"
        "SH_LR1,31.7875,35.2060,2\n"
        "SH_LR1,31.7868,35.2095,3\n"
        "SH_LR1,31.7852,35.2123,4\n"
        "SH_LR1,31.7836,35.2162,5\n"
        "SH_LR1,31.7815,35.2195,6\n"
        # Unrelated shape outside Jerusalem (must be skipped in O(1))
        "SH_OTHER,32.0741,34.7922,1\n"
        "SH_OTHER,32.0800,34.7950,2\n"
    )
    stop_times_csv = (
        "trip_id,arrival_time,departure_time,stop_id,stop_sequence\n"
        # Short trip (2 stops) — should lose canonical selection to T14_LONG1 (3 stops)
        "T14_SHORT,07:00:00,07:00:00,S1,1\n"
        "T14_SHORT,07:06:00,07:06:00,S2,2\n"
        # Longest canonical bus trip: S1 (start) -> S2 (middle) -> S3 (end)
        "T14_LONG1,08:00:00,08:00:00,S1,1\n"
        "T14_LONG1,08:07:00,08:07:00,S2,2\n"
        "T14_LONG1,08:15:00,08:15:00,S3,3\n"
        "T14_LONG2,08:15:00,08:15:00,S1,1\n"
        "T14_LONG2,08:22:00,08:22:00,S2,2\n"
        "T14_LONG2,08:30:00,08:30:00,S3,3\n"
        # Light Rail trips: S4 (start) -> S5 (middle) -> S6 (end)
        "TLR_1,08:00:00,08:00:00,S4,1\n"
        "TLR_1,08:05:00,08:05:00,S5,2\n"
        "TLR_1,08:10:00,08:10:00,S6,3\n"
        "TLR_2,08:06:00,08:06:00,S4,1\n"
        "TLR_2,08:11:00,08:11:00,S5,2\n"
        "TLR_2,08:16:00,08:16:00,S6,3\n"
        "TLR_3,08:12:00,08:12:00,S4,1\n"
        "TLR_3,08:17:00,08:17:00,S5,2\n"
        "TLR_3,08:22:00,08:22:00,S6,3\n"
        # Out-of-Jerusalem stop row (should be ignored during streaming)
        "T14_LONG1,09:00:00,09:00:00,STLV,99\n"
    )

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("agency.txt", agency_csv)
        zf.writestr("stops.txt", stops_csv)
        zf.writestr("routes.txt", routes_csv)
        zf.writestr("trips.txt", trips_csv)
        zf.writestr("stop_times.txt", stop_times_csv)
        zf.writestr("shapes.txt", shapes_csv)


def test_streaming_builder_synthetic_gtfs_light_rail_and_c_routing():
    """
    End-to-end offline test of build_jerusalem_db + JerusalemSqliteProvider:
    - Excludes out-of-Jerusalem stops (Tel Aviv).
    - Keeps Hebrew Bus 14א (c_name='14a', display_name='14א') & Light Rail 1 ('רק"ל 1').
    - Selects longest canonical trip & classifies start/middle/end route_position.
    - Plans 1-transfer Bus 14א -> Light Rail 1 route ranked exclusively in C.
    - Hydrates libbuscache.so in Offline mode with O(1) Sunday morning > Tuesday noon delays.
    """
    with tempfile.TemporaryDirectory() as tmpdir:
        zip_path = Path(tmpdir) / "synthetic_gtfs.zip"
        db_path = Path(tmpdir) / "synthetic_jerusalem.db"
        _create_synthetic_gtfs_zip(zip_path)

        stats = build_jerusalem_db(zip_path, db_path)
        assert stats["stops_count"] == 6, f"Expected 6 Jerusalem stops, got {stats['stops_count']}"
        assert stats["light_rail_stops_count"] == 3
        assert stats["routes_count"] == 2
        assert stats["light_rail_routes_count"] == 1
        assert stats["shapes_count"] == 2, f"Expected 2 Jerusalem shapes, got {stats.get('shapes_count')}"

        provider = JerusalemSqliteProvider(db_file=db_path)
        try:
            assert provider.get_stop("9999") is None  # Tel Aviv filtered out
            assert provider.get_stop("1001") is not None
            assert provider.get_stop("2001")["is_light_rail"] is True

            # Verify route_position stored along canonical trip S1 -> S2 -> S3
            con = sqlite3.connect(str(db_path))
            pos_rows = dict(
                con.execute(
                    "SELECT stop_code, route_position FROM stop_lines WHERE c_name = '14a'"
                ).fetchall()
            )
            con.close()
            assert pos_rows == {"1001": "start", "1002": "middle", "1003": "end"}

            # Mode A live clock countdown at stop 1001
            res_live = get_sorted_stop_lines(provider, "1001", sort_by="name", mode="live")
            assert res_live["c_function"] == "bus_bubble_sort"
            assert res_live["data_status"]["source"] == "live"
            assert res_live["data_status"]["reason"] == "gtfs_clock_live"
            assert len(res_live["lines"]) == 1
            line_14a = res_live["lines"][0]
            assert line_14a["name"] == "14a"
            assert line_14a["display_name"] == "14א"
            assert line_14a["is_live"] is True
            assert line_14a["live_countdown_he"] in ("עכשיו",) or line_14a["live_countdown_he"].endswith("'")

            # Mode A offline O(1) delays + libbuscache.so hydration: sun/morning > tue/noon
            res_sun = get_sorted_stop_lines(
                provider, "1003", sort_by="duration", mode="offline", hist_day="sun", hist_period="morning"
            )
            res_tue = get_sorted_stop_lines(
                provider, "1003", sort_by="duration", mode="offline", hist_day="tue", hist_period="noon"
            )
            assert res_sun["data_status"]["source"] == "c_cache_historical"
            assert res_sun["lines"][0]["route_position"] == "end"
            assert res_sun["lines"][0]["avg_arrival_delay_min"] > res_tue["lines"][0]["avg_arrival_delay_min"]
            cached = get_cached_buses()
            assert 1 <= len(cached) <= BUS_CACHE_CAPACITY

            # Mode B: S1 (Safra) -> S6 (Jaffa Center) requires 1-transfer Bus 14א -> Light Rail 1
            plan = plan_routes(
                provider,
                origin_lat=31.7745,
                origin_lon=35.1975,
                dest_lat=31.7815,
                dest_lon=35.2195,
                sort_by="duration",
                mode="live",
            )
            assert plan["c_function"] == "bus_quick_sort"
            assert 1 <= len(plan["routes"]) <= MAX_DISPLAY_ROUTES
            lr_transfer_routes = [
                r for r in plan["routes"] if r["transfers"] == 1 and r.get("has_light_rail")
            ]
            assert len(lr_transfer_routes) >= 1, f"Expected Bus->LightRail transfer route, got {plan['routes']}"
            best_lr = lr_transfer_routes[0]
            assert best_lr["total_duration_min"] == sum(leg["duration_min"] for leg in best_lr["legs"])
            bus_legs = [leg for leg in best_lr["legs"] if leg["type"] == "bus"]
            assert bus_legs[0]["line"] == "14א"
            assert bus_legs[0]["c_line"] == "14a"
            assert bus_legs[1]["line"] == "L1"
            assert bus_legs[1]["is_light_rail"] is True
            # Verify road-hugging GTFS shapes sliced onto Top 5 displayed routes (> 2 vertices)
            assert len(bus_legs[0].get("geometry", [])) > len(bus_legs[0]["coords"])
            assert len(bus_legs[1].get("geometry", [])) > len(bus_legs[1]["coords"])
            # Verify compact Hebrew route summary stored in canonical_trips & returned in stop view
            assert line_14a["route_summary_he"] == "גבעת רם ← ת. מרכזית"
        finally:
            provider.close()


def test_bus_vs_light_rail_flat_dedup_no_collision():
    """
    Verify Bus Line 1 and Light Rail 1 (both c_name='1') do NOT collide inside
    flat smart deduplication and C bubble_sort / quick_sort.
    """
    sample_items = [
        {
            "name": "1",
            "display_name": "1",
            "is_light_rail": False,
            "distance": 150,
            "duration": 22,
            "frequency": 12,
            "stop_walk_distance_m": 110,
            "stop_id": "1001",
        },
        {
            "name": "1",
            "display_name": "L1",
            "is_light_rail": True,
            "distance": 80,
            "duration": 14,
            "frequency": 6,
            "stop_walk_distance_m": 90,
            "stop_id": "2001",
        },
    ]
    for sort_key in ("duration", "distance", "frequency", "name"):
        sorted_flat = _sort_flat_nearby_lines_in_c(sample_items, sort_key)
        assert len(sorted_flat) == 2, f"Collision occurred for sort_key={sort_key}"
        assert {x["is_light_rail"] for x in sorted_flat} == {False, True}


def test_real_jerusalem_db_integration_and_viewport():
    """
    Integration verification against the built real All-Jerusalem SQLite DB
    (skipped cleanly only if jerusalem_transit.db has not been built yet).
    """
    if not JERUSALEM_DB_FILE.exists():
        print("  [SKIP] jerusalem_transit.db not present — skipping real DB integration check")
        return

    con = sqlite3.connect(str(JERUSALEM_DB_FILE))
    stops_n = con.execute("SELECT COUNT(*) FROM stops").fetchone()[0]
    lr_stops_n = con.execute("SELECT COUNT(*) FROM stops WHERE is_light_rail = 1").fetchone()[0]
    routes_n = con.execute("SELECT COUNT(*) FROM routes").fetchone()[0]
    bad_c_names = [
        r[0]
        for r in con.execute("SELECT DISTINCT c_name FROM routes").fetchall()
        if not re.fullmatch(r"[a-z0-9]{1,20}", r[0])
    ]
    con.close()

    assert stops_n >= 2000, f"Expected >=2000 Jerusalem stops, got {stops_n}"
    assert lr_stops_n >= 50, f"Expected >=50 Light Rail stops, got {lr_stops_n}"
    assert routes_n >= 500, f"Expected >=500 routes, got {routes_n}"
    assert bad_c_names == [], f"Found non-C-safe route names: {bad_c_names[:5]}"

    client = app.test_client()

    # Search outside Givat Ram: Mahane Yehuda (should find both bus & Light Rail stations)
    my_resp = client.get("/api/stops?q=%D7%9E%D7%97%D7%A0%D7%94%20%D7%99%D7%94%D7%95%D7%93%D7%94")
    assert my_resp.status_code == 200
    my_stops = my_resp.get_json()["stops"]
    assert len(my_stops) >= 2
    assert any(s.get("is_light_rail") for s in my_stops)

    # Viewport-bounded query around Central Station -> strictly inside bbox & C-sorted
    vp_resp = client.get(
        "/api/stops?lat=31.788481&lon=35.202605"
        "&min_lat=31.784&max_lat=31.793&min_lon=35.198&max_lon=35.208&limit=100"
    )
    assert vp_resp.status_code == 200
    vp_stops = vp_resp.get_json()["stops"]
    assert 5 <= len(vp_stops) <= 100
    for s in vp_stops:
        assert 31.784 <= s["lat"] <= 31.793
        assert 35.198 <= s["lon"] <= 35.208
    walks = [s["user_walk_distance_m"] for s in vp_stops]
    assert walks == sorted(walks)

    # Sub-second All-Jerusalem Route Planner (Givat Ram -> Mahane Yehuda) with C candidate cap
    t0 = time.perf_counter()
    rt_resp = client.get(
        "/api/routes?origin_lat=31.7744&origin_lon=35.1978"
        "&dest_lat=31.7851&dest_lon=35.2123&sort=duration"
    )
    elapsed_sec = time.perf_counter() - t0
    assert rt_resp.status_code == 200
    rt_data = rt_resp.get_json()
    assert rt_data["c_function"] == "bus_quick_sort"
    assert 1 <= len(rt_data["routes"]) <= MAX_DISPLAY_ROUTES
    assert rt_data["total_candidates_ranked"] <= MAX_C_CANDIDATES + 1
    assert elapsed_sec < 3.0, f"Route query took too long: {elapsed_sec:.2f}s"
    durations = [r["total_duration_min"] for r in rt_data["routes"]]
    assert durations == sorted(durations)


def test_light_rail_L_prefix_formatting():
    """
    Verify Light Rail lines dynamically format as L1 / L3 / L4 (zero 'רק"ל' prefix),
    while regular bus lines keep their GTFS display names.
    """
    assert format_line_display_name('רק"ל 1', is_light_rail=True, c_name="1") == "L1"
    assert format_line_display_name('רק"ל 3', is_light_rail=True, c_name="3") == "L3"
    assert format_line_display_name('רק"ל 4', is_light_rail=True, c_name="4") == "L4"
    assert format_line_display_name("1", is_light_rail=True, c_name="1") == "L1"
    assert format_line_display_name("L3", is_light_rail=True, c_name="3") == "L3"
    assert format_line_display_name("14א", is_light_rail=False, c_name="14a") == "14א"
    assert format_line_display_name("68", is_light_rail=False, c_name="68") == "68"

    if JERUSALEM_DB_FILE.exists():
        client = app.test_client()
        my_stops = client.get(
            "/api/stops?q=%D7%9E%D7%97%D7%A0%D7%94%20%D7%99%D7%94%D7%95%D7%93%D7%94"
        ).get_json()["stops"]
        lr_stops = [s for s in my_stops if s.get("is_light_rail")]
        assert len(lr_stops) >= 1
        for st in lr_stops:
            assert all('רק"ל' not in ln for ln in st["lines"])
            assert any(re.fullmatch(r"L\d+", ln) for ln in st["lines"])

        stop_lines = client.get(f"/api/stop/{lr_stops[0]['stop_id']}/lines?sort=name").get_json()["lines"]
        assert len(stop_lines) >= 1
        for ln in stop_lines:
            if ln["is_light_rail"]:
                assert re.fullmatch(r"L\d+", ln["display_name"]), f"Unexpected LR display_name: {ln['display_name']}"
                assert 'רק"ל' not in ln["display_name"]


def test_merge_equivalent_alternatives_and_harmonic_headway():
    """
    Verify equivalent alternative lines on identical stop pairs merge cleanly
    before C `bus_quick_sort()`:
    - Direct routes: L1 + L3 on (S1 -> S2) merge into 'L1 / L3' with min wait & harmonic headway.
    - 1-Transfer routes: '30 -> L1' + '30 -> L3' on identical 4 stops merge into '30 -> L1 / L3'.
    - Symmetric 1-Transfer: 'L1 -> 30' + 'L3 -> 30' merge into 'L1 / L3 -> 30'.
    - Display cap at MAX_MERGED_LINES_DISPLAY (4) with '+N'.
    """
    assert compute_harmonic_headway([10, 10]) == 5
    assert compute_harmonic_headway([6, 6]) == 3
    assert compute_harmonic_headway([12]) == 12
    assert format_merged_lines_label(["7", "9", "14", "68", "42"], MAX_MERGED_LINES_DISPLAY) == "7 / 9 / 14 / 68 +1"

    def make_direct(line_disp, c_line, wait_min, ride_min, freq, s1="6172", s2="6173", is_lr=True):
        return {
            "is_walk_only": False,
            "transfers": 0,
            "lines": [line_disp],
            "c_lines": [c_line],
            "has_light_rail": is_lr,
            "summary": f"Direct: {line_disp}",
            "legs": [
                {"type": "wait", "line": line_disp, "c_line": c_line, "alternative_lines": [line_disp],
                 "from_stop_id": s1, "to_stop_id": s1, "duration_min": wait_min, "distance_m": 0,
                 "frequency_min": freq, "is_light_rail": is_lr, "coords": [[31.78, 35.20]]},
                {"type": "bus", "line": line_disp, "c_line": c_line, "alternative_lines": [line_disp],
                 "from_stop_id": s1, "to_stop_id": s2, "stop_count": 2, "path_ids": [s1, s2],
                 "duration_min": ride_min, "distance_m": 0, "frequency_min": freq,
                 "is_light_rail": is_lr, "coords": [[31.78, 35.20], [31.785, 35.212]]},
            ],
        }

    def make_transfer(l1, c1, f1, w1, r1, lr1, l2, c2, f2, w2, r2, lr2, stops=("100", "200", "201", "300")):
        s1, t1, t2, s2 = stops
        return {
            "is_walk_only": False,
            "transfers": 1,
            "lines": [l1, l2],
            "c_lines": [c1, c2],
            "has_light_rail": lr1 or lr2,
            "summary": f"1 Transfer: {l1} -> {l2}",
            "legs": [
                {"type": "wait", "line": l1, "c_line": c1, "alternative_lines": [l1],
                 "from_stop_id": s1, "to_stop_id": s1, "duration_min": w1, "distance_m": 0,
                 "frequency_min": f1, "is_light_rail": lr1, "coords": [[31.77, 35.19]]},
                {"type": "bus", "line": l1, "c_line": c1, "alternative_lines": [l1],
                 "from_stop_id": s1, "to_stop_id": t1, "stop_count": 2, "path_ids": [s1, t1],
                 "duration_min": r1, "distance_m": 0, "frequency_min": f1,
                 "is_light_rail": lr1, "coords": [[31.77, 35.19], [31.78, 35.20]]},
                {"type": "wait", "line": l2, "c_line": c2, "alternative_lines": [l2],
                 "from_stop_id": t2, "to_stop_id": t2, "duration_min": w2, "distance_m": 0,
                 "frequency_min": f2, "is_light_rail": lr2, "coords": [[31.78, 35.20]]},
                {"type": "bus", "line": l2, "c_line": c2, "alternative_lines": [l2],
                 "from_stop_id": t2, "to_stop_id": s2, "stop_count": 2, "path_ids": [t2, s2],
                 "duration_min": r2, "distance_m": 0, "frequency_min": f2,
                 "is_light_rail": lr2, "coords": [[31.78, 35.20], [31.79, 35.22]]},
            ],
        }

    raw_candidates = [
        # Direct L1 + L3 on identical stops -> should merge to 1 route ('L1 / L3', wait=2, ride=6, freq=3)
        make_direct("L1", "1", wait_min=4, ride_min=6, freq=6),
        make_direct("L3", "3", wait_min=2, ride_min=7, freq=6),
        # 1-Transfer 30 -> L1 and 30 -> L3 -> should merge to 1 route ('30' -> 'L1 / L3', leg2 freq=3)
        make_transfer("30", "30", 12, 5, 10, False, "L1", "1", 6, 4, 8, True),
        make_transfer("30", "30", 12, 5, 10, False, "L3", "3", 6, 2, 9, True),
        # Symmetric 1-Transfer L1 -> 30 and L3 -> 30 on different stops -> should merge to 'L1 / L3' -> '30'
        make_transfer("L1", "1", 6, 3, 7, True, "30", "30", 12, 6, 11, False, stops=("400", "500", "501", "600")),
        make_transfer("L3", "3", 6, 1, 8, True, "30", "30", 12, 6, 11, False, stops=("400", "500", "501", "600")),
    ]

    merged = merge_equivalent_route_candidates(raw_candidates)
    assert len(merged) == 3, f"Expected 6 candidates merged into 3 unique options, got {len(merged)}"

    # Rank merged pool exclusively inside C bus_quick_sort
    ranked_dur = rank_candidate_routes_in_c(merged, sort_by="duration")
    assert [r["total_duration_min"] for r in ranked_dur] == sorted(r["total_duration_min"] for r in ranked_dur)

    # Verify direct merged option
    direct_opt = next(r for r in ranked_dur if r["transfers"] == 0)
    assert direct_opt["lines"] == ["L3 / L1"] or direct_opt["lines"] == ["L1 / L3"]
    assert set(direct_opt["leg_alternatives"][0]) == {"L1", "L3"}
    assert direct_opt["total_duration_min"] == 2 + 6  # min_wait(2) + min_ride(6)
    assert direct_opt["bottleneck_frequency_min"] == 3  # harmonic(6, 6) = 3

    # Verify 30 -> L1 / L3 merged option
    t_30_lr = next(r for r in ranked_dur if r["transfers"] == 1 and r["lines"][0] == "30")
    assert set(t_30_lr["leg_alternatives"][1]) == {"L1", "L3"}
    assert t_30_lr["total_duration_min"] == 5 + 10 + 2 + 8  # min leg2 wait(2) + min leg2 ride(8)
    bus_legs_30 = [leg for leg in t_30_lr["legs"] if leg["type"] == "bus"]
    assert bus_legs_30[1]["frequency_min"] == 3
    assert bus_legs_30[1]["is_light_rail"] is True

    # Verify symmetric L1 / L3 -> 30 merged option
    t_lr_30 = next(r for r in ranked_dur if r["transfers"] == 1 and r["lines"][1] == "30")
    assert set(t_lr_30["leg_alternatives"][0]) == {"L1", "L3"}
    assert t_lr_30["total_duration_min"] == 1 + 7 + 6 + 11


def test_hebrew_route_summary_shortener():
    """
    Verify compact Hebrew origin -> destination abbreviations (`ת. מרכזית`, `גבעת רם`,
    `הדסה ע"כ`, `ק. הממשלה`, `הר הצופים`) and stripping of city/platform suffixes.
    """
    assert shorten_hebrew_place("תחנה מרכזית ירושלים/הורדה-ירושלים-10") == "ת. מרכזית"
    assert shorten_hebrew_place("קמפוס ספרא/מסוף כפר ההייטק-ירושלים") == "גבעת רם"
    assert shorten_hebrew_place("האוניברסיטה העברית גבעת רם") == "גבעת רם"
    assert shorten_hebrew_place("האוניברסיטה העברית הר הצופים") == "הר הצופים"
    assert shorten_hebrew_place("ביה\"ח הדסה עין כרם-ירושלים") == 'הדסה ע"כ'
    assert shorten_hebrew_place("קריית הממשלה/בנק ישראל") == "ק. הממשלה"
    assert shorten_hebrew_place("שוק מחנה יהודה/אגריפס") == "מחנה יהודה"

    summary, full_txt = build_route_summary_he(
        "ת. מרכזית ירושלים/רציף 4",
        "קמפוס ספרא/מסוף כפר ההייטק-ירושלים",
    )
    assert summary == "ת. מרכזית ← גבעת רם"
    assert "←" in full_txt


def test_shapes_simplification_and_slicing():
    """
    Verify iterative Douglas-Peucker simplification reduces collinear points while
    preserving curves, and shape slicing returns forward road vertices between stops.
    """
    # Straight line of 10 collinear points should simplify down to 2 endpoints
    straight = [(31.77 + i * 0.001, 35.19 + i * 0.001) for i in range(10)]
    simp_straight = douglas_peucker_simplify(straight, SHAPE_SIMPLIFY_TOLERANCE_DEG)
    assert len(simp_straight) == 2

    # Curved polyline with pronounced bend must retain the bend (> 2 points)
    curved = [
        (31.7700, 35.1900),
        (31.7730, 35.1920),
        (31.7750, 35.1965),  # prominent bend
        (31.7780, 35.1970),
        (31.7820, 35.2000),
    ]
    simp_curved = douglas_peucker_simplify(curved, SHAPE_SIMPLIFY_TOLERANCE_DEG)
    assert len(simp_curved) > 2

    fallback = [[31.7700, 35.1900], [31.7820, 35.2000]]
    sliced = slice_shape_between_stops(simp_curved, [31.7700, 35.1900], [31.7820, 35.2000], fallback)
    assert len(sliced) > 2
    assert sliced[0] == [31.77, 35.19]
    assert sliced[-1] == [31.782, 35.2]

    # Reversed stop order -> clean fallback to stop coordinates
    rev = slice_shape_between_stops(simp_curved, [31.7820, 35.2000], [31.7700, 35.1900], fallback)
    assert rev == fallback

    # Real DB integration check: Top 5 routes carry road-hugging geometries (> 2 vertices)
    if JERUSALEM_DB_FILE.exists():
        client = app.test_client()
        rt = client.get(
            "/api/routes?origin_lat=31.7744&origin_lon=35.1978"
            "&dest_lat=31.7851&dest_lon=35.2123&sort=duration"
        ).get_json()
        bus_legs = [
            leg
            for r in rt["routes"]
            for leg in r["legs"]
            if leg["type"] == "bus"
        ]
        assert any(len(leg.get("geometry", [])) > 2 for leg in bus_legs)

        s4190 = client.get("/api/stop/4190/lines?sort=duration").get_json()["lines"]
        assert all(bool(ln.get("route_summary_he")) for ln in s4190)


def test_bidi_isolation_for_merged_hebrew_lines():
    """
    Verify merged Hebrew bus lines ('66א / 66', '42א / 9', 'L1 / 14א') isolate
    Hebrew tokens with Unicode LRI/PDI, order base numeric lines before Hebrew
    variants ('66' before '66א'), and keep per-token <bdi dir='ltr'> in app.js.
    """
    # Base numeric line '66' ordered cleanly before '66א', with LRI..PDI on Hebrew token
    lbl_66 = format_merged_lines_label(["66א", "66"])
    assert lbl_66 == f"66 / {LRI}66א{PDI}", f"Unexpected label: {lbl_66!r}"

    # '42א' + '9': Hebrew token isolated so '42א / 9' never scrambles into '429 / א'
    lbl_42 = format_merged_lines_label(["42א", "9"])
    assert lbl_42 == f"{LRI}42א{PDI} / 9", f"Unexpected label: {lbl_42!r}"

    # Light Rail + Hebrew bus line
    lbl_lr = format_merged_lines_label(["L1", "14א"])
    assert lbl_lr == f"L1 / {LRI}14א{PDI}"

    # Single Hebrew token stays plain (no unnecessary control chars)
    assert format_merged_lines_label(["14א"]) == "14א"
    assert isolate_bidi_line_token("66א") == f"{LRI}66א{PDI}"
    assert isolate_bidi_line_token("66") == "66"

    # Verify overflow suffix +N preserves LRI/PDI isolation
    lbl_overflow = format_merged_lines_label(["66א", "66", "39", "74", "27א"], MAX_MERGED_LINES_DISPLAY)
    assert lbl_overflow == f"66 / {LRI}66א{PDI} / 39 / 74 +1"

    # Confirm frontend HTML renderer isolates each token individually with <bdi dir="ltr">
    app_js = (Path(__file__).resolve().parent / "static" / "app.js").read_text(encoding="utf-8")
    assert "formatIsolatedLineTokensHtml" in app_js
    assert '<bdi dir="ltr" class="line-token">' in app_js


def test_no_backtracking_uturn_and_light_rail_sibling_platforms():
    """
    Regression test for 1-transfer backtracking / U-turn routing bug:
    - Unit test on filter_backtracking_transfer_candidates rejects revisited origin,
      overshot destination, >120 deg geometric U-turns, and Light Rail ping-pong.
    - Real-DB integration test from (31.7688, 35.1941) to Safra Campus
      (31.7744, 35.1978) and (31.7767, 35.1977) confirms:
      1) Direct northbound Light Rail (L3 / L4) is found cleanly.
      2) ZERO returned Top 5 routes ride south to גבעת מרדכי and back north through הגן הבוטני.
    """
    # Synthetic unit test of U-turn candidate (Botanical Garden -> Givat Mordechai -> back north via Botanical Garden -> Hebrew Park)
    uturn_cand = {
        "is_walk_only": False,
        "transfers": 1,
        "lines": ["L4", "L3"],
        "has_light_rail": True,
        "legs": [
            {
                "type": "bus",
                "line": "L4",
                "c_line": "4",
                "is_light_rail": True,
                "from_stop_id": "2764",
                "to_stop_id": "2769",
                "from_name": "הגן הבוטני",
                "to_name": "גבעת מרדכי",
                "path_ids": ["2764", "2769"],
                "coords": [[31.7712, 35.1960], [31.7665, 35.1950]],
                "duration_min": 2,
                "frequency_min": 6,
            },
            {
                "type": "bus",
                "line": "L3",
                "c_line": "3",
                "is_light_rail": True,
                "from_stop_id": "2765",
                "to_stop_id": "2746",
                "from_name": "גבעת מרדכי",
                "to_name": "פארק העברית",
                "path_ids": ["2765", "2756", "2746"],
                "coords": [[31.7666, 35.1951], [31.7713, 35.1961], [31.7748, 35.1972]],
                "duration_min": 4,
                "frequency_min": 6,
            },
        ],
    }
    cleaned = filter_backtracking_transfer_candidates(
        provider=None,
        candidates=[uturn_cand],
        dest_lat=31.7767,
        dest_lon=35.1977,
    )
    assert cleaned == [], "Expected southbound U-turn backtracking route to be rejected"

    if not JERUSALEM_DB_FILE.exists():
        return

    client = app.test_client()
    for dest_lat, dest_lon in ((31.7744, 35.1978), (31.7767, 35.1977)):
        resp = client.get(
            f"/api/routes?origin_lat=31.7688&origin_lon=35.1941"
            f"&dest_lat={dest_lat}&dest_lon={dest_lon}&sort=duration"
        )
        assert resp.status_code == 200
        routes = resp.get_json()["routes"]
        assert 1 <= len(routes) <= MAX_DISPLAY_ROUTES

        # Direct northbound Light Rail (L3 / L4) MUST be found via opposite-direction sibling platform
        direct_lr = [
            r
            for r in routes
            if not r.get("is_walk_only")
            and r["transfers"] == 0
            and r.get("has_light_rail")
            and any("L3" in ln or "L4" in ln for ln in r["lines"])
        ]
        assert len(direct_lr) >= 1, f"Expected direct northbound L3/L4 route to ({dest_lat}, {dest_lon}), got {[r['lines'] for r in routes]}"

        # ZERO returned Top 5 routes may perform a southbound U-turn to גבעת מרדכי and back north through הגן הבוטני
        for r in routes:
            if r.get("transfers", 0) == 1:
                bus_legs = [leg for leg in r["legs"] if leg["type"] == "bus"]
                assert len(bus_legs) == 2
                assert not (
                    "הגן הבוטני" in str(bus_legs[0].get("from_name", ""))
                    and "גבעת מרדכי" in str(bus_legs[0].get("to_name", ""))
                ), f"Found forbidden southbound U-turn route: {r['lines']} -> {bus_legs}"


def test_click_counter_top10_history_and_offline_badge():
    """
    Verify click-counter Top 10 route history (`POST /api/history/click` sorted by
    click_count DESC, last_clicked DESC, capped at 10) and frontend offline status
    badge + click-only history recording.
    """
    from history_store import MAX_HISTORY_ITEMS, RouteHistoryStore

    with tempfile.TemporaryDirectory() as tmpdir:
        store = RouteHistoryStore(history_file=Path(tmpdir) / "hist.json", max_items=MAX_HISTORY_ITEMS)
        # Insert 11 routes once each, then click Route 2 three times and Route 5 twice
        for i in range(11):
            store.record_route(
                origin={"lat": 31.77 + i * 0.001, "lon": 35.19, "label": f"O{i}"},
                destination={"lat": 31.78, "lon": 35.20, "label": "D"},
                sort_by="duration",
                top_route={"lines": [str(10 + i)], "transfers": 0, "total_duration_min": 15},
            )
        for _ in range(2):
            store.record_route(
                origin={"lat": 31.77 + 2 * 0.001, "lon": 35.19, "label": "O2"},
                destination={"lat": 31.78, "lon": 35.20, "label": "D"},
                sort_by="duration",
                top_route={"lines": ["12"], "transfers": 0, "total_duration_min": 15},
            )
        store.record_route(
            origin={"lat": 31.77 + 5 * 0.001, "lon": 35.19, "label": "O5"},
            destination={"lat": 31.78, "lon": 35.20, "label": "D"},
            sort_by="duration",
            top_route={"lines": ["15"], "transfers": 0, "total_duration_min": 15},
        )
        ranked = store.list_history()
        assert len(ranked) == MAX_HISTORY_ITEMS
        assert ranked[0]["origin"]["label"] == "O2" and ranked[0]["click_count"] == 3
        assert ranked[1]["origin"]["label"] == "O5" and ranked[1]["click_count"] == 2

    # Flask POST /api/history/click endpoint validation & click increment
    client = app.test_client()
    assert client.post("/api/history/click", json={}).status_code == 400
    from web_app import history_store as app_hs

    prev_file = app_hs._file
    with tempfile.TemporaryDirectory() as tmpdir:
        app_hs._file = Path(tmpdir) / "api_hist.json"
        try:
            body = {
                "origin": {"lat": 31.7885, "lon": 35.2026, "label": "תחנה מרכזית"},
                "destination": {"lat": 31.7744, "lon": 35.1978, "label": "גבעת רם"},
                "sort_by": "duration",
                "top_summary": {"lines": ["L3 / L4"], "transfers": 0, "total_duration_min": 12},
            }
            r1 = client.post("/api/history/click", json=body)
            r2 = client.post("/api/history/click", json=body)
            assert r1.status_code == 200 and r2.status_code == 200
            assert r2.get_json()["entry"]["click_count"] == 2
        finally:
            app_hs._file = prev_file

    # Frontend checks: unified status badge + click-only history (no auto-save on /api/routes)
    app_js = (Path(__file__).resolve().parent / "static" / "app.js").read_text(encoding="utf-8")
    assert "function updateConnectionStatusBadge(" in app_js
    assert "function recordRouteClick(" in app_js
    assert 'save_history: "0"' in app_js


def run_all_tests():
    tests = [
        test_clock_based_live_countdown,
        test_c_safe_hebrew_line_normalization_and_c_sort,
        test_o1_on_the_fly_historical_delay_physics,
        test_streaming_builder_synthetic_gtfs_light_rail_and_c_routing,
        test_bus_vs_light_rail_flat_dedup_no_collision,
        test_light_rail_L_prefix_formatting,
        test_merge_equivalent_alternatives_and_harmonic_headway,
        test_hebrew_route_summary_shortener,
        test_shapes_simplification_and_slicing,
        test_bidi_isolation_for_merged_hebrew_lines,
        test_no_backtracking_uturn_and_light_rail_sibling_platforms,
        test_click_counter_top10_history_and_offline_badge,
        test_real_jerusalem_db_integration_and_viewport,
    ]
    print(f"Running {len(tests)} All-Jerusalem DB & real-time tests...")
    passed = 0
    failed = 0
    for test_fn in tests:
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
        sys.exit(1)


if __name__ == "__main__":
    run_all_tests()
