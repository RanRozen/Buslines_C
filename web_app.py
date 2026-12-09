"""
Flask Web Server for the Jerusalem / Givat Ram Moovit-Style Transit UI (Stage 2).

Integrates:
- Live Jerusalem transit feeds (`curlbus.app` + HaSadna Open Bus Stride fallback)
  with strict timeouts, parallel multi-stop fetch, and per-host circuit breakers.
- Safe `libbuscache.so` single-buffer C cache hydrated with pre-generated
  historical profiles (`historical_transit_stats.json`) for Offline Mode.
- Automatic Route History (`route_history.json`) and modular Jerusalem
  bounding-box GPS disruption detection.
- 100% of bus line & route sorting executed exclusively in `libbus.so`.
"""

import json
import os
from pathlib import Path

from flask import Flask, jsonify, render_template, request, send_from_directory

from history_store import RouteHistoryStore
from route_engine import (
    DEFAULT_NEARBY_STOPS_COUNT,
    MAX_NEARBY_RADIUS_STOPS,
    MAX_VIEWPORT_STOPS,
    NEARBY_LINES_RADIUS_M,
    get_nearby_stops_grouped_lines,
    get_sorted_stop_lines,
    get_stops_with_proximity,
    plan_routes,
)
from transit_provider import (
    JERUSALEM_DB_FILE,
    JerusalemSqliteProvider,
    LiveTransitProvider,
    SPOOFED_DEMO_GPS,
    check_gps_disruption,
)

app = Flask(__name__)
provider = (
    JerusalemSqliteProvider() if JERUSALEM_DB_FILE.exists() else LiveTransitProvider()
)
history_store = RouteHistoryStore()


def _parse_optional_float(value, field_name):
    if value is None or value == "":
        return None
    try:
        return float(value)
    except ValueError as exc:
        raise ValueError(f"{field_name} must be a valid number") from exc


def _parse_optional_waypoints(raw_value):
    """Parse optional `waypoints` query param (JSON list or empty); defaults to []."""
    if raw_value is None or raw_value.strip() == "":
        return []
    try:
        parsed = json.loads(raw_value)
    except json.JSONDecodeError as exc:
        raise ValueError("waypoints must be a valid JSON list") from exc
    if not isinstance(parsed, list):
        raise ValueError("waypoints must be a JSON list")
    return parsed


STATIC_DIR = Path(__file__).resolve().parent / "static"


def _get_static_version():
    """Return latest mtime across static/app.js and static/style.css for mobile cache-busting."""
    mtimes = []
    for fname in ("app.js", "style.css"):
        fpath = STATIC_DIR / fname
        if fpath.exists():
            mtimes.append(int(fpath.stat().st_mtime))
    return str(max(mtimes)) if mtimes else "1"


@app.after_request
def _add_cache_headers(response):
    if request.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-cache, must-revalidate"
    return response


@app.route("/")
def index():
    return render_template("index.html", static_version=_get_static_version())


@app.route("/health")
def health():
    return jsonify({"status": "ok"}), 200


@app.route("/sw.js")
def service_worker():
    response = send_from_directory(STATIC_DIR, "sw.js", mimetype="application/javascript")
    response.headers["Service-Worker-Allowed"] = "/"
    response.headers["Cache-Control"] = "no-cache, must-revalidate"
    return response


@app.route("/api/historical/meta")
def api_historical_meta():
    meta = provider.get_historical_metadata()
    meta["spoofed_demo_gps"] = SPOOFED_DEMO_GPS
    return jsonify(meta)


@app.route("/api/gps/check")
def api_gps_check():
    try:
        lat = _parse_optional_float(request.args.get("lat"), "lat")
        lon = _parse_optional_float(request.args.get("lon"), "lon")
        if lat is None or lon is None:
            return jsonify({"error": "lat and lon are required"}), 400
        return jsonify(check_gps_disruption(lat, lon))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400


@app.route("/api/history", methods=["GET", "DELETE"])
def api_history():
    if request.method == "DELETE":
        history_store.clear()
        return jsonify({"cleared": True, "history": []})
    return jsonify({"history": history_store.list_history()})


@app.route("/api/history/click", methods=["POST"])
def api_history_click():
    payload = request.get_json(silent=True) or {}
    origin = payload.get("origin")
    destination = payload.get("destination")
    if not isinstance(origin, dict) or not isinstance(destination, dict):
        return jsonify({"error": "origin and destination objects are required"}), 400
    try:
        entry = history_store.record_route(
            origin=origin,
            destination=destination,
            sort_by=payload.get("sort_by", "duration"),
            top_route=payload.get("top_summary") or payload.get("top_route"),
            source=payload.get("source", "live"),
            origin_stop_id=origin.get("stop_id"),
            dest_stop_id=destination.get("stop_id"),
            origin_value=payload.get("origin_value"),
            dest_value=payload.get("dest_value"),
        )
    except (TypeError, ValueError, KeyError) as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify({"entry": entry, "history": history_store.list_history()}), 200


@app.route("/api/stops")
def api_stops():
    try:
        user_lat = _parse_optional_float(request.args.get("lat"), "lat")
        user_lon = _parse_optional_float(request.args.get("lon"), "lon")
        min_lat = _parse_optional_float(request.args.get("min_lat"), "min_lat")
        max_lat = _parse_optional_float(request.args.get("max_lat"), "max_lat")
        min_lon = _parse_optional_float(request.args.get("min_lon"), "min_lon")
        max_lon = _parse_optional_float(request.args.get("max_lon"), "max_lon")
        query = request.args.get("q")
        raw_limit = request.args.get("limit")
        limit = int(raw_limit) if (raw_limit is not None and raw_limit != "") else MAX_VIEWPORT_STOPS
        if limit <= 0 or limit > 1000:
            raise ValueError("limit must be between 1 and 1000")
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    result = get_stops_with_proximity(
        provider,
        user_lat=user_lat,
        user_lon=user_lon,
        min_lat=min_lat,
        max_lat=max_lat,
        min_lon=min_lon,
        max_lon=max_lon,
        query=query,
        limit=limit,
    )
    return jsonify(result)


@app.route("/api/nearby/lines")
def api_nearby_lines():
    sort_by = request.args.get("sort", "duration")
    view = request.args.get("view", "grouped").strip().lower()
    mode = request.args.get("mode", "live")
    hist_day = request.args.get("hist_day")
    hist_period = request.args.get("hist_period")
    raw_count = request.args.get("count")
    raw_radius = request.args.get("radius")
    raw_stop_ids = request.args.get("stop_ids")
    try:
        if view not in ("grouped", "flat"):
            raise ValueError("view must be either 'grouped' or 'flat'")
        user_lat = _parse_optional_float(request.args.get("lat"), "lat")
        user_lon = _parse_optional_float(request.args.get("lon"), "lon")
        radius_m = (
            NEARBY_LINES_RADIUS_M
            if (raw_radius is None or raw_radius == "")
            else int(raw_radius)
        )
        if radius_m <= 0 or radius_m > 5000:
            raise ValueError("radius must be between 1 and 5000")
        if raw_count is None or raw_count == "":
            count = MAX_NEARBY_RADIUS_STOPS
        else:
            count = int(raw_count)
        if raw_stop_ids is None:
            stop_ids = None
        else:
            stop_ids = [part.strip() for part in raw_stop_ids.split(",") if part.strip()]
        result = get_nearby_stops_grouped_lines(
            provider,
            sort_by=sort_by,
            user_lat=user_lat,
            user_lon=user_lon,
            count=count,
            stop_ids=stop_ids,
            mode=mode,
            hist_day=hist_day,
            hist_period=hist_period,
            radius_m=radius_m,
        )
        result["view"] = view
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    return jsonify(result)


@app.route("/api/stop/<stop_id>/lines")
def api_stop_lines(stop_id):
    sort_by = request.args.get("sort", "duration")
    mode = request.args.get("mode", "live")
    hist_day = request.args.get("hist_day")
    hist_period = request.args.get("hist_period")
    try:
        user_lat = _parse_optional_float(request.args.get("lat"), "lat")
        user_lon = _parse_optional_float(request.args.get("lon"), "lon")
        result = get_sorted_stop_lines(
            provider,
            stop_id=stop_id,
            sort_by=sort_by,
            user_lat=user_lat,
            user_lon=user_lon,
            mode=mode,
            hist_day=hist_day,
            hist_period=hist_period,
        )
    except KeyError as exc:
        return jsonify({"error": str(exc)}), 404
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    return jsonify(result)


@app.route("/api/routes")
def api_routes():
    sort_by = request.args.get("sort", "duration")
    mode = request.args.get("mode", "live")
    hist_day = request.args.get("hist_day")
    hist_period = request.args.get("hist_period")
    save_history = request.args.get("save_history", "1") != "0"
    origin_stop_id = request.args.get("origin_stop_id")
    dest_stop_id = request.args.get("dest_stop_id")

    try:
        if origin_stop_id:
            origin_stop = provider.get_stop(origin_stop_id)
            if origin_stop is None:
                return jsonify({"error": f"Unknown origin_stop_id: {origin_stop_id}"}), 404
            origin_lat = origin_stop["lat"]
            origin_lon = origin_stop["lon"]
            origin_label = f"Stop {origin_stop['stop_id']} ({origin_stop['name_en']})"
        else:
            origin_lat = _parse_optional_float(request.args.get("origin_lat"), "origin_lat")
            origin_lon = _parse_optional_float(request.args.get("origin_lon"), "origin_lon")
            origin_label = request.args.get("origin_label") or "Selected Origin"
            if origin_lat is None or origin_lon is None:
                return jsonify({"error": "origin_lat/origin_lon or origin_stop_id required"}), 400

        if dest_stop_id:
            dest_stop = provider.get_stop(dest_stop_id)
            if dest_stop is None:
                return jsonify({"error": f"Unknown dest_stop_id: {dest_stop_id}"}), 404
            dest_lat = dest_stop["lat"]
            dest_lon = dest_stop["lon"]
            dest_label = f"Stop {dest_stop['stop_id']} ({dest_stop['name_en']})"
        else:
            dest_lat = _parse_optional_float(request.args.get("dest_lat"), "dest_lat")
            dest_lon = _parse_optional_float(request.args.get("dest_lon"), "dest_lon")
            dest_label = request.args.get("dest_label") or "Selected Destination"
            if dest_lat is None or dest_lon is None:
                return jsonify({"error": "dest_lat/dest_lon or dest_stop_id required"}), 400

        waypoints = _parse_optional_waypoints(request.args.get("waypoints"))

        result = plan_routes(
            provider,
            origin_lat=origin_lat,
            origin_lon=origin_lon,
            dest_lat=dest_lat,
            dest_lon=dest_lon,
            sort_by=sort_by,
            origin_label=origin_label,
            dest_label=dest_label,
            waypoints=waypoints,
            mode=mode,
            hist_day=hist_day,
            hist_period=hist_period,
        )

        if save_history and result.get("routes"):
            history_store.record_route(
                origin=result["origin"],
                destination=result["destination"],
                sort_by=result["sort_by"],
                top_route=result["routes"][0],
                source=result.get("data_status", {}).get("source", "offline_gtfs"),
                origin_stop_id=origin_stop_id,
                dest_stop_id=dest_stop_id,
            )
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    return jsonify(result)


if __name__ == "__main__":
    env_port = os.environ.get("PORT")
    if env_port:
        app.run(host="0.0.0.0", port=int(env_port), debug=False)
    else:
        app.run(host="127.0.0.1", port=5000, debug=True)
