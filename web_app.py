"""
Flask Web Server for the Jerusalem / Givat Ram Moovit-Style Transit UI (Stage 1).

All sorting in both Mode A (Stop View) and Mode B (Route Planner) is executed
by our compiled C shared library (`libbus.so`) via `bus_binding.py`.
"""

import json

from flask import Flask, jsonify, render_template, request

from route_engine import (
    DEFAULT_NEARBY_STOPS_COUNT,
    get_nearby_stops_grouped_lines,
    get_sorted_stop_lines,
    get_stops_with_proximity,
    plan_routes,
)
from transit_provider import LocalTransitProvider

app = Flask(__name__)
provider = LocalTransitProvider()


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


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/stops")
def api_stops():
    try:
        user_lat = _parse_optional_float(request.args.get("lat"), "lat")
        user_lon = _parse_optional_float(request.args.get("lon"), "lon")
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    result = get_stops_with_proximity(provider, user_lat=user_lat, user_lon=user_lon)
    return jsonify(result)


@app.route("/api/nearby/lines")
def api_nearby_lines():
    sort_by = request.args.get("sort", "duration")
    view = request.args.get("view", "grouped").strip().lower()
    raw_count = request.args.get("count")
    raw_stop_ids = request.args.get("stop_ids")
    try:
        if view not in ("grouped", "flat"):
            raise ValueError("view must be either 'grouped' or 'flat'")
        user_lat = _parse_optional_float(request.args.get("lat"), "lat")
        user_lon = _parse_optional_float(request.args.get("lon"), "lon")
        if raw_count is None or raw_count == "":
            count = DEFAULT_NEARBY_STOPS_COUNT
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
        )
        result["view"] = view
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    return jsonify(result)


@app.route("/api/stop/<stop_id>/lines")
def api_stop_lines(stop_id):
    sort_by = request.args.get("sort", "duration")
    try:
        user_lat = _parse_optional_float(request.args.get("lat"), "lat")
        user_lon = _parse_optional_float(request.args.get("lon"), "lon")
        result = get_sorted_stop_lines(
            provider,
            stop_id=stop_id,
            sort_by=sort_by,
            user_lat=user_lat,
            user_lon=user_lon,
        )
    except KeyError as exc:
        return jsonify({"error": str(exc)}), 404
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    return jsonify(result)


@app.route("/api/routes")
def api_routes():
    sort_by = request.args.get("sort", "duration")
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
        )
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    return jsonify(result)


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=True)
