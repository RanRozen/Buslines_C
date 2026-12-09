"""
Pure offline automated test suite for Stage 2:
- Pre-generated historical profile physics (`start`, `middle`, `end`)
- Safe `libbuscache.so` single-buffer hydration (53 entries <= 64, zero stop overwrite)
- Mocked `curlbus.app` + HaSadna Open Bus Stride live fetch, TTL cache, and circuit breaker
- Automatic route history store (dedup, cap=10, persistence)
- Simple Jerusalem bounding-box GPS disruption detection & fallback to 31.788481, 35.202605
- Stage 2 Flask API endpoints & Hebrew RTL UI controls

Uses mocked `urllib.request` openers — zero external network calls or flakiness.
"""

from contextlib import contextmanager
import json
from pathlib import Path
import tempfile

from cache_binding import BUS_CACHE_CAPACITY, get_cached_buses
from history_store import MAX_HISTORY_ITEMS, RouteHistoryStore
from route_engine import (
    get_nearby_stops_grouped_lines,
    get_sorted_stop_lines,
    plan_routes,
)
from transit_provider import (
    DEFAULT_LAT,
    DEFAULT_LOCATION_LABEL_HE,
    DEFAULT_LON,
    HISTORICAL_STATS_FILE,
    LiveTransitProvider,
    SPOOFED_DEMO_GPS,
    check_gps_disruption,
)
from web_app import app, history_store as app_history_store


class _FakeHttpResponse:
    def __init__(self, payload):
        self._bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    def read(self):
        return self._bytes

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        return False


def test_historical_stats_physics_start_middle_end():
    """Verify historical_transit_stats.json covers 10 stops, 12 lines, and exact delay physics."""
    assert HISTORICAL_STATS_FILE.exists()
    with open(HISTORICAL_STATS_FILE, "r", encoding="utf-8") as handle:
        data = json.load(handle)

    assert len(data["stop_positions"]) == 10
    assert len(data["line_defaults"]["sun"]["morning"]) == 12
    assert set(data["profiles"].keys()) == {"sun", "mon", "tue", "wed", "thu", "fri"}

    # Check exact physics across start (1678), middle (4190), end (1953) for Line 68 on Sun morning
    sun_morn = data["profiles"]["sun"]["morning"]
    r_start = sun_morn["1678"]["68"]
    r_mid = sun_morn["4190"]["68"]
    r_end = sun_morn["1953"]["68"]

    assert r_start["route_position"] == "start"
    assert r_start["position_he"] == "תחילת מסלול"
    assert r_start["avg_arrival_delay_min"] == 0
    assert r_start["avg_duration_min"] == r_start["base_duration_min"] + r_start["peak_cumulative_delay_x"]

    assert r_mid["route_position"] == "middle"
    assert r_mid["position_he"] == "אמצע מסלול"
    x_mid = r_mid["peak_cumulative_delay_x"]
    assert r_mid["avg_arrival_delay_min"] == int(round(0.5 * x_mid))
    assert r_mid["avg_duration_min"] == r_mid["base_duration_min"] + int(round(0.5 * x_mid))

    assert r_end["route_position"] == "end"
    assert r_end["position_he"] == "סוף מסלול"
    x_end = r_end["peak_cumulative_delay_x"]
    assert r_end["avg_arrival_delay_min"] == x_end
    assert r_end["avg_duration_min"] == r_end["base_duration_min"] + int(round(0.2 * x_end))

    # Sunday morning rush must be strictly heavier than Tuesday noon
    tue_noon_mid = data["profiles"]["tue"]["noon"]["4190"]["68"]
    assert r_mid["peak_cumulative_delay_x"] > tue_noon_mid["peak_cumulative_delay_x"]
    assert r_mid["avg_duration_min"] > tue_noon_mid["avg_duration_min"]
    assert 35 <= r_mid["sample_count"] <= 160


def test_libbuscache_single_buffer_hydration_no_overwrite():
    """Verify libbuscache.so holds all 53 (stop, line) entries without Stop 1 overwriting Stop 5."""
    provider = LiveTransitProvider(http_opener=lambda req, timeout=3: (_ for _ in ()).throw(TimeoutError()))

    count_sun = provider.hydrate_c_cache_from_historical("sun", "morning")
    assert 50 <= count_sun <= BUS_CACHE_CAPACITY
    cached_sun = get_cached_buses()
    assert len(cached_sun) == count_sun

    # Both stop 4190 and stop 1953 exist simultaneously in libbuscache.so
    res_4190_sun = get_sorted_stop_lines(
        provider, "4190", sort_by="duration", mode="offline", hist_day="sun", hist_period="morning"
    )
    res_1953_sun = get_sorted_stop_lines(
        provider, "1953", sort_by="duration", mode="offline", hist_day="sun", hist_period="morning"
    )
    assert res_4190_sun["data_status"]["source"] == "c_cache_historical"
    assert res_1953_sun["data_status"]["source"] == "c_cache_historical"

    dur_68_sun = next(l["duration"] for l in res_4190_sun["lines"] if l["name"] == "68")

    # Switching to Tuesday noon re-hydrates libbuscache.so and lowers duration immediately
    res_4190_tue = get_sorted_stop_lines(
        provider, "4190", sort_by="duration", mode="offline", hist_day="tue", hist_period="noon"
    )
    dur_68_tue = next(l["duration"] for l in res_4190_tue["lines"] if l["name"] == "68")
    assert dur_68_sun > dur_68_tue
    assert "ראשון בבוקר" in next(l["historical_badge_he"] for l in res_4190_sun["lines"] if l["name"] == "68")
    assert "שלישי בצהריים" in next(l["historical_badge_he"] for l in res_4190_tue["lines"] if l["name"] == "68")


def test_live_curlbus_parse_ttl_and_safe_c_cache_merge():
    """Mocked curlbus.app response normalizes to C-safe names, merges into libbuscache.so, and uses TTL."""
    calls = []

    def fake_opener(req, timeout=3):
        calls.append(req.full_url)
        if "curlbus.app/4190" in req.full_url:
            return _FakeHttpResponse(
                {
                    "stop_info": {"code": "4190"},
                    "visits": {
                        "4190": [
                            {"line_name": "68", "eta": 4},
                            {"line_name": "68", "eta": 12},
                            {"line_name": "14A!", "eta": 7},
                        ]
                    },
                }
            )
        raise TimeoutError("unexpected host")

    provider = LiveTransitProvider(http_opener=fake_opener)
    res1 = get_sorted_stop_lines(provider, "4190", sort_by="duration", mode="live")
    assert res1["data_status"]["source"] == "live"
    assert res1["c_function"] == "bus_quick_sort"
    line_names = [l["name"] for l in res1["lines"]]
    assert "68" in line_names and "14a" in line_names  # "14A!" sanitized to C-safe "14a"
    assert len(calls) == 1

    # Second call within TTL must NOT hit network again
    res2 = get_sorted_stop_lines(provider, "4190", sort_by="name", mode="live")
    assert res2["data_status"]["source"] == "live"
    assert res2["data_status"]["reason"] == "ttl_cache_hit"
    assert res2["c_function"] == "bus_bubble_sort"
    assert len(calls) == 1

    # Other stops (e.g. 1953) must still be intact in libbuscache.so (no blind overwrite)
    cached_keys = [entry[0] for entry in get_cached_buses()]
    assert any(k.startswith("s1953l") for k in cached_keys)


def test_circuit_breaker_and_stride_secondary_fallback():
    """Timeout on curlbus.app trips its circuit breaker and falls back cleanly without freezing."""
    curlbus_attempts = []
    stride_attempts = []

    def fake_opener(req, timeout=3):
        if "curlbus.app" in req.full_url:
            curlbus_attempts.append(req.full_url)
            raise TimeoutError("curlbus timeout")
        if "open-bus-stride-api" in req.full_url:
            stride_attempts.append(req.full_url)
            return _FakeHttpResponse([{"id": 1, "code": 4190, "city": "ירושלים"}])
        raise TimeoutError("other")

    provider = LiveTransitProvider(http_opener=fake_opener, cooldown_sec=60)
    res1 = get_sorted_stop_lines(provider, "4190", sort_by="duration", mode="live")
    assert res1["data_status"]["source"] == "c_cache_historical"
    assert res1["data_status"]["reason"] == "off_hours_fallback"
    assert len(curlbus_attempts) == 1
    assert len(stride_attempts) == 1

    # Next stop query must skip curlbus immediately because its circuit breaker is open!
    res2 = get_sorted_stop_lines(provider, "1699", sort_by="duration", mode="live")
    assert res2["data_status"]["source"] == "c_cache_historical"
    assert len(curlbus_attempts) == 1  # Still 1 — circuit breaker prevented another slow timeout!


def test_offline_route_planner_historical_slot_impact():
    """Route Planner in Offline Mode reflects Sunday morning vs. Tuesday noon C-sorted durations."""
    provider = LiveTransitProvider(http_opener=lambda req, timeout=3: (_ for _ in ()).throw(TimeoutError()))
    origin = provider.get_stop("1678")
    dest = provider.get_stop("1953")

    sun_routes = plan_routes(
        provider,
        origin["lat"],
        origin["lon"],
        dest["lat"],
        dest["lon"],
        sort_by="duration",
        mode="offline",
        hist_day="sun",
        hist_period="morning",
    )
    tue_routes = plan_routes(
        provider,
        origin["lat"],
        origin["lon"],
        dest["lat"],
        dest["lon"],
        sort_by="duration",
        mode="offline",
        hist_day="tue",
        hist_period="noon",
    )

    assert sun_routes["data_status"]["source"] == "c_cache_historical"
    assert sun_routes["routes"][0]["total_duration_min"] > tue_routes["routes"][0]["total_duration_min"]
    assert "ראשון בבוקר" in sun_routes["routes"][0].get("historical_badge_he", "")
    assert "שלישי בצהריים" in tue_routes["routes"][0].get("historical_badge_he", "")


def test_route_history_persistence_dedup_and_cap():
    """Verify RouteHistoryStore deduplicates by (origin, dest), caps at 10, and persists JSON."""
    with tempfile.TemporaryDirectory() as tmp_dir:
        hist_path = Path(tmp_dir) / "route_history.json"
        store = RouteHistoryStore(history_file=hist_path, max_items=MAX_HISTORY_ITEMS)
        assert store.list_history() == []

        for i in range(12):
            store.record_route(
                origin={"lat": 31.77 + i * 0.001, "lon": 35.19, "label": f"Origin {i}"},
                destination={"lat": 31.78, "lon": 35.20, "label": "Dest"},
                sort_by="duration",
                top_route={"lines": ["68"], "transfers": 0, "total_duration_min": 20 + i},
                source="c_cache_historical",
            )

        items = store.list_history()
        assert len(items) == MAX_HISTORY_ITEMS
        assert items[0]["origin"]["label"] == "Origin 11"

        # Recording an existing pair moves it to the top without creating duplicates
        store.record_route(
            origin={"lat": 31.77 + 5 * 0.001, "lon": 35.19, "label": "Origin 5 Updated"},
            destination={"lat": 31.78, "lon": 35.20, "label": "Dest"},
            sort_by="distance",
            top_route={"lines": ["14"], "transfers": 0, "total_duration_min": 19},
            source="c_cache_historical",
        )
        items_after = store.list_history()
        assert len(items_after) == MAX_HISTORY_ITEMS
        assert items_after[0]["origin"]["label"] == "Origin 5 Updated"

        store.clear()
        assert store.list_history() == []


def test_jerusalem_bounding_box_gps_disruption_and_fallback():
    """Verify simple Jerusalem bounding-box check and safe fallback to 31.788481, 35.202605."""
    # Inside Jerusalem -> OK
    ok_givat_ram = check_gps_disruption(31.7744, 35.1978)
    assert ok_givat_ram["disrupted"] is False
    assert ok_givat_ram["reason"] == "ok"

    ok_central = check_gps_disruption(DEFAULT_LAT, DEFAULT_LON)
    assert ok_central["disrupted"] is False

    # Outside Jerusalem (Beirut spoof, Tel Aviv, Cairo) -> Disrupted with exact fallback
    for lat, lon in (
        (SPOOFED_DEMO_GPS["lat"], SPOOFED_DEMO_GPS["lon"]),
        (32.0853, 34.7818),
        (30.0444, 31.2357),
    ):
        alert = check_gps_disruption(lat, lon)
        assert alert["disrupted"] is True
        assert alert["reason"] == "outside_jerusalem_bounds"
        assert alert["fallback"]["lat"] == DEFAULT_LAT
        assert alert["fallback"]["lon"] == DEFAULT_LON
        assert alert["fallback"]["label"] == DEFAULT_LOCATION_LABEL_HE


def test_stage2_flask_endpoints_and_ui():
    """Verify Stage 2 Flask endpoints (/api/historical/meta, /api/gps/check, /api/history, offline mode)."""
    client = app.test_client()

    # HTML includes Stage 2 demo controls & history strip
    html = client.get("/").data.decode("utf-8")
    assert "זמן אמת" in html
    assert "לא מקוון" in html
    assert "שיבוש GPS" in html
    assert "היסטוריית מסלולים" in html
    assert 'id="offline-slot-bar"' in html

    # Historical metadata endpoint
    meta_resp = client.get("/api/historical/meta")
    assert meta_resp.status_code == 200
    meta = meta_resp.get_json()
    assert len(meta["days"]) == 6
    assert len(meta["periods"]) == 3
    assert 50 <= meta["c_cache_entries"] <= BUS_CACHE_CAPACITY

    # GPS check endpoint
    gps_ok = client.get(f"/api/gps/check?lat={DEFAULT_LAT}&lon={DEFAULT_LON}")
    assert gps_ok.status_code == 200
    assert gps_ok.get_json()["disrupted"] is False

    gps_bad = client.get(f"/api/gps/check?lat={SPOOFED_DEMO_GPS['lat']}&lon={SPOOFED_DEMO_GPS['lon']}")
    assert gps_bad.status_code == 200
    bad_json = gps_bad.get_json()
    assert bad_json["disrupted"] is True
    assert bad_json["fallback"]["lat"] == DEFAULT_LAT
    assert bad_json["fallback"]["lon"] == DEFAULT_LON

    # Offline routes + automatic history recording (preserve & restore user's history file)
    prev_history = app_history_store.list_history()
    try:
        r_resp = client.get(
            "/api/routes?origin_stop_id=1678&dest_stop_id=1953&sort=duration&mode=offline&hist_day=sun&hist_period=morning"
        )
        assert r_resp.status_code == 200
        r_data = r_resp.get_json()
        assert r_data["data_status"]["source"] == "c_cache_historical"

        h_resp = client.get("/api/history")
        assert h_resp.status_code == 200
        assert len(h_resp.get_json()["history"]) >= 1
    finally:
        app_history_store.clear()
        for item in reversed(prev_history):
            app_history_store.record_route(
                origin=item["origin"],
                destination=item["destination"],
                sort_by=item["sort_by"],
                top_route=item.get("top_summary"),
                source=item.get("source", "c_cache_historical"),
                origin_stop_id=item["origin"].get("stop_id"),
                dest_stop_id=item["destination"].get("stop_id"),
            )


if __name__ == "__main__":
    import inspect

    test_functions = [
        obj
        for name, obj in list(globals().items())
        if name.startswith("test_") and inspect.isfunction(obj)
    ]

    print(f"Running {len(test_functions)} Stage 2 live/offline/GPS/history tests...")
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
