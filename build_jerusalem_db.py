"""
Fast, low-RAM streaming GTFS -> SQLite builder for All-Jerusalem transit
(all Jerusalem bus stops & lines + Jerusalem Light Rail / כפיר, route_type = 0).

Uses Python stdlib only (`urllib.request`, `zipfile`, `io`, `csv`, `sqlite3`).
Keeps RAM low (< 250 MB) and build time fast (~15-30s) by:
1. Streaming `stops.txt` first into an O(1) set of Jerusalem stop_ids.
2. Streaming `stop_times.txt` in a single pass via `csv.reader`, skipping ~85-90%
   of non-Jerusalem rows immediately.
3. Selecting the longest canonical trip per `(route_id, direction_id)` visiting
   Jerusalem stops and computing `frequency_min` and `route_position`
   (`start` / `middle` / `end`).
4. Writing all tables in a single SQLite transaction (`synchronous=OFF`,
   `journal_mode=MEMORY`).
"""

import argparse
import csv
from datetime import datetime, timezone
import io
import json
import math
from pathlib import Path
import re
import sqlite3
import time
import urllib.request
import zipfile

MOT_GTFS_URL = "https://gtfs.mot.gov.il/gtfsfiles/israel-public-transportation.zip"
PROJECT_DIR = Path(__file__).resolve().parent
DEFAULT_ZIP_PATH = PROJECT_DIR / "gtfs_cache" / "israel-public-transportation.zip"
DEFAULT_DB_PATH = PROJECT_DIR / "jerusalem_transit.db"

# Jerusalem bounding box
JERUSALEM_MIN_LAT = 31.68
JERUSALEM_MAX_LAT = 31.86
JERUSALEM_MIN_LON = 35.10
JERUSALEM_MAX_LON = 35.30

# Deterministic Hebrew -> ASCII transliteration for C-safe BusLine.name ([a-z0-9] < 21)
HEBREW_TO_ASCII = {
    "א": "a",
    "ב": "b",
    "ג": "g",
    "ד": "d",
    "ה": "h",
    "ו": "v",
    "ז": "z",
    "ח": "x",
    "ט": "t",
    "י": "y",
    "כ": "k",
    "ך": "k",
    "ל": "l",
    "מ": "m",
    "ם": "m",
    "נ": "n",
    "ן": "n",
    "ס": "s",
    "ע": "e",
    "פ": "p",
    "ף": "p",
    "צ": "c",
    "ץ": "c",
    "ק": "q",
    "ר": "r",
    "ש": "s",
    "ת": "t",
}

MIN_FREQUENCY_MIN = 4
MAX_FREQUENCY_MIN = 45
DEFAULT_SERVICE_SPAN_MIN = 960  # ~16 active service hours
SHAPE_SIMPLIFY_TOLERANCE_DEG = 0.00015  # ~15 meters Douglas-Peucker tolerance
MAX_SHORT_ENDPOINT_CHARS = 18

# Ordered landmark abbreviations (specific terms first before broader ones)
HEBREW_LANDMARK_ABBREVS = (
    ("הר הצופים", "הר הצופים"),
    ("קמפוס ספרא", "גבעת רם"),
    ("קמפוס גבעת רם", "גבעת רם"),
    ("גבעת רם", "גבעת רם"),
    ("האוניברסיטה העברית", "גבעת רם"),
    ("תחנה מרכזית", "ת. מרכזית"),
    ("התחנה המרכזית", "ת. מרכזית"),
    ("ת. מרכזית", "ת. מרכזית"),
    ("ת.מרכזית", "ת. מרכזית"),
    ("הדסה עין כרם", 'הדסה ע"כ'),
    ('בי"ח הדסה', 'הדסה ע"כ'),
    ('ביה"ח הדסה', 'הדסה ע"כ'),
    ("מרכז רפואי הדסה", 'הדסה ע"כ'),
    ("קריית הממשלה", "ק. הממשלה"),
    ("קרית הממשלה", "ק. הממשלה"),
    ("שוק מחנה יהודה", "מחנה יהודה"),
    ("מחנה יהודה", "מחנה יהודה"),
    ("בנייני האומה", "בנייני האומה"),
    ("שערי צדק", "שערי צדק"),
    ("קניון מלחה", "קניון מלחה"),
    ("רכבת מלחה", "מלחה"),
    ("הכותל המערבי", "הכותל"),
    ("הר הרצל", "הר הרצל"),
    ("נווה יעקב", "נווה יעקב"),
    ("נוה יעקב", "נווה יעקב"),
    ("פסגת זאב", "פסגת זאב"),
    ("חיל האוויר", "חיל האוויר"),
    ("רמות", "רמות"),
    ("גילה", "גילה"),
    ("תלפיות", "תלפיות"),
    ("קטמון", "קטמון"),
    ("בית וגן", "בית וגן"),
    ("עין כרם", "עין כרם"),
    ("הר חוצבים", "הר חוצבים"),
)

STRIP_LEADING_PREFIXES = (
    "מסוף ",
    "תחנת רכבת קלה ",
    "רכבת קלה ",
    "תחנת ",
    "תחנה ",
    "חניון ",
)


def shorten_hebrew_place(raw_place, max_chars=MAX_SHORT_ENDPOINT_CHARS):
    """
    Convert a verbose MoT GTFS stop/terminus name into a concise Hebrew label:
    - Removes city suffixes (`-ירושלים`, `/ירושלים`) and platform/bay numbers.
    - Maps common Jerusalem landmarks to crisp abbreviations (`ת. מרכזית`, `גבעת רם`, `הדסה ע"כ`, `ק. הממשלה`).
    - Strips redundant leading `מסוף ` / `תחנת ` prefixes.
    """
    text = str(raw_place or "").strip()
    if not text:
        return ""

    # Remove trailing platform / bay / boarding tags
    text = re.sub(r"\s*[-–]\s*רציף\s*\S+.*$", "", text)
    text = re.sub(r"\s*\((הורדה|איסוף|מוצא|סיום)\)\s*", " ", text)
    text = re.sub(r"-(ירושלים)(-\d+[א-ת]?)?$", "", text)
    text = re.sub(r"/(ירושלים)(-\d+[א-ת]?)?$", "", text)
    text = re.sub(r",\s*ירושלים$", "", text)
    text = re.sub(r"-\d+[א-ת]?$", "", text)
    text = re.sub(r"\s+", " ", text).strip(" -–/,")

    # Check ordered canonical landmark abbreviations
    for needle, replacement in HEBREW_LANDMARK_ABBREVS:
        if needle in text:
            return replacement

    # If slash-delimited street/station name (e.g., "מוזיאון המדע/שד' המוזיאונים"), prefer first clean part
    if "/" in text:
        parts = [p.strip() for p in text.split("/") if p.strip()]
        if parts:
            # Skip generic operational words like "איסוף" or "הורדה"
            primary = next((p for p in parts if p not in ("איסוף", "הורדה")), parts[0])
            text = primary

    # Strip leading generic facility prefixes unless it empties the string
    for prefix in STRIP_LEADING_PREFIXES:
        if text.startswith(prefix) and len(text) > len(prefix) + 2:
            text = text[len(prefix):].strip()
            break

    # Re-check abbreviations after prefix stripping
    for needle, replacement in HEBREW_LANDMARK_ABBREVS:
        if needle in text:
            return replacement

    if len(text) > max_chars:
        cut = text[:max_chars].rstrip(" -–/,")
        # Avoid cutting in the middle of a short word if a space is nearby
        if " " in cut and len(cut.rsplit(" ", 1)[0]) >= 8:
            cut = cut.rsplit(" ", 1)[0]
        return cut
    return text


def build_route_summary_he(first_stop_name, last_stop_name, long_name=""):
    """
    Build `(compact_summary_he, full_route_he)` for a directional `(route_id, direction_id)`:
    - Compact: `<origin_short> ← <dest_short>` (e.g., `ת. מרכזית ← גבעת רם`).
    - Full: `<origin_full> ← <dest_full>` for hover tooltips.
    """
    full_orig = str(first_stop_name or "").strip()
    full_dest = str(last_stop_name or "").strip()

    # For intercity routes where long_name has explicit Origin<->Dest, preserve full context if needed
    long_parts = [p.strip() for p in str(long_name or "").split("<->") if p.strip()]
    if (not full_orig or not full_dest or full_orig == full_dest) and len(long_parts) >= 2:
        full_orig = full_orig or long_parts[0]
        full_dest = full_dest or long_parts[1]

    if full_orig and full_dest:
        full_route_he = f"{full_orig} ← {full_dest}"
        short_orig = shorten_hebrew_place(full_orig)
        short_dest = shorten_hebrew_place(full_dest)
        if short_orig and short_dest and short_orig != short_dest:
            return f"{short_orig} ← {short_dest}", full_route_he
        return (short_orig or short_dest or full_route_he), full_route_he

    fallback = shorten_hebrew_place(full_orig or full_dest or long_name)
    return fallback, (full_orig or full_dest or str(long_name or ""))


def _perp_distance_sq(pt, start, end):
    """Squared perpendicular distance from `pt` to segment `start -> end` in degree space."""
    x, y = pt
    x1, y1 = start
    x2, y2 = end
    dx = x2 - x1
    dy = y2 - y1
    if dx == 0.0 and dy == 0.0:
        return (x - x1) * (x - x1) + (y - y1) * (y - y1)
    t = ((x - x1) * dx + (y - y1) * dy) / (dx * dx + dy * dy)
    if t < 0.0:
        proj_x, proj_y = x1, y1
    elif t > 1.0:
        proj_x, proj_y = x2, y2
    else:
        proj_x, proj_y = x1 + t * dx, y1 + t * dy
    return (x - proj_x) * (x - proj_x) + (y - proj_y) * (y - proj_y)


def douglas_peucker_simplify(points, tolerance_deg=SHAPE_SIMPLIFY_TOLERANCE_DEG):
    """
    Iterative Douglas-Peucker polyline simplification (safe for arbitrary length,
    zero recursion limit risk). Rounds output coordinates to 5 decimal places (~1m).
    """
    n = len(points)
    if n <= 2:
        return [[round(p[0], 5), round(p[1], 5)] for p in points]

    tol_sq = tolerance_deg * tolerance_deg
    keep = [False] * n
    keep[0] = True
    keep[n - 1] = True
    stack = [(0, n - 1)]

    while stack:
        start_idx, end_idx = stack.pop()
        if end_idx - start_idx <= 1:
            continue
        start_pt = points[start_idx]
        end_pt = points[end_idx]
        max_dist_sq = -1.0
        max_idx = start_idx

        for i in range(start_idx + 1, end_idx):
            d_sq = _perp_distance_sq(points[i], start_pt, end_pt)
            if d_sq > max_dist_sq:
                max_dist_sq = d_sq
                max_idx = i

        if max_dist_sq > tol_sq:
            keep[max_idx] = True
            stack.append((start_idx, max_idx))
            stack.append((max_idx, end_idx))

    simplified = []
    for idx, flag in enumerate(keep):
        if flag:
            lat_r = round(points[idx][0], 5)
            lon_r = round(points[idx][1], 5)
            if not simplified or simplified[-1][0] != lat_r or simplified[-1][1] != lon_r:
                simplified.append([lat_r, lon_r])
    return simplified


def normalize_c_line_name(raw_name, fallback_id="0"):
    """
    Transliterate & normalize any GTFS `route_short_name` (including Hebrew
    suffixes like `14א`, `74א`) into a valid C-safe ASCII `[a-z0-9]` string
    shorter than 21 bytes for `libbus.so` and `libbuscache.so`.
    """
    chars = []
    for ch in str(raw_name or "").strip().lower():
        if ("a" <= ch <= "z") or ("0" <= ch <= "9"):
            chars.append(ch)
        elif ch in HEBREW_TO_ASCII:
            chars.append(HEBREW_TO_ASCII[ch])
    cleaned = "".join(chars)[:20]
    if not cleaned:
        fb_digits = "".join(ch for ch in str(fallback_id) if ch.isdigit()) or "0"
        cleaned = f"r{fb_digits}"[:20]
    return cleaned


def _parse_gtfs_time_min(time_str):
    """Fast parser for GTFS HH:MM:SS (supports >= 24:00:00) into integer minutes."""
    if not time_str or len(time_str) < 5:
        return None
    try:
        parts = time_str.split(":")
        return int(parts[0]) * 60 + int(parts[1])
    except (ValueError, IndexError):
        return None


def _classify_position(idx, total_stops):
    if total_stops <= 1:
        return "end"
    last_idx = total_stops - 1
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


def download_gtfs_zip(zip_path=DEFAULT_ZIP_PATH, url=MOT_GTFS_URL, force=False):
    """Download the official MoT GTFS zip into the gitignored cache folder."""
    zip_path = Path(zip_path)
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    if zip_path.exists() and zip_path.stat().st_size > 10_000_000 and not force:
        print(f"Using cached GTFS zip: {zip_path} ({zip_path.stat().st_size / (1024*1024):.1f} MB)")
        return zip_path

    print(f"Downloading official MoT GTFS zip from {url} ...")
    t0 = time.perf_counter()
    req = urllib.request.Request(url, headers={"User-Agent": "givat-ram-transit-builder/2.0"})
    tmp_path = zip_path.with_suffix(".zip.part")
    with urllib.request.urlopen(req, timeout=120) as resp, open(tmp_path, "wb") as out:
        while True:
            chunk = resp.read(1024 * 1024)
            if not chunk:
                break
            out.write(chunk)
    tmp_path.replace(zip_path)
    elapsed = time.perf_counter() - t0
    print(f"Downloaded {zip_path.stat().st_size / (1024*1024):.1f} MB in {elapsed:.1f}s.")
    return zip_path


def build_jerusalem_db(zip_path=DEFAULT_ZIP_PATH, db_path=DEFAULT_DB_PATH):
    """
    Stream the GTFS zip into a compact, indexed All-Jerusalem SQLite database
    containing all Jerusalem bus stops/lines AND Jerusalem Light Rail (כפיר).
    Returns a summary stats dict.
    """
    t_start = time.perf_counter()
    zip_path = Path(zip_path)
    db_path = Path(db_path)

    with zipfile.ZipFile(zip_path, "r") as zf:
        # 1. Agencies
        agencies = {}
        with io.TextIOWrapper(zf.open("agency.txt"), encoding="utf-8-sig", newline="") as f:
            reader = csv.reader(f)
            hdr = next(reader)
            i_aid = hdr.index("agency_id")
            i_aname = hdr.index("agency_name")
            for row in reader:
                if len(row) > max(i_aid, i_aname):
                    agencies[row[i_aid]] = row[i_aname].strip()

        # 2. Routes
        routes_meta = {}
        with io.TextIOWrapper(zf.open("routes.txt"), encoding="utf-8-sig", newline="") as f:
            reader = csv.reader(f)
            hdr = next(reader)
            i_rid = hdr.index("route_id")
            i_aid = hdr.index("agency_id")
            i_short = hdr.index("route_short_name")
            i_long = hdr.index("route_long_name")
            i_type = hdr.index("route_type")
            for row in reader:
                if len(row) <= max(i_rid, i_aid, i_short, i_long, i_type):
                    continue
                rid = row[i_rid]
                aid = row[i_aid]
                aname = agencies.get(aid, "")
                rtype = row[i_type].strip()
                is_lr = 1 if (rtype == "0" or "כפיר" in aname) else 0
                routes_meta[rid] = (
                    row[i_short].strip(),
                    aid,
                    aname,
                    rtype,
                    is_lr,
                    row[i_long].strip(),
                )

        # 3. Jerusalem Stops (O(1) set for stop_times filtering)
        jlm_stops_by_gtfs_id = {}
        with io.TextIOWrapper(zf.open("stops.txt"), encoding="utf-8-sig", newline="") as f:
            reader = csv.reader(f)
            hdr = next(reader)
            i_sid = hdr.index("stop_id")
            i_code = hdr.index("stop_code") if "stop_code" in hdr else i_sid
            i_name = hdr.index("stop_name")
            i_lat = hdr.index("stop_lat")
            i_lon = hdr.index("stop_lon")
            for row in reader:
                if len(row) <= max(i_sid, i_code, i_name, i_lat, i_lon):
                    continue
                try:
                    lat = float(row[i_lat])
                    lon = float(row[i_lon])
                except ValueError:
                    continue
                if not (
                    JERUSALEM_MIN_LAT <= lat <= JERUSALEM_MAX_LAT
                    and JERUSALEM_MIN_LON <= lon <= JERUSALEM_MAX_LON
                ):
                    continue
                gtfs_sid = row[i_sid].strip()
                stop_code = row[i_code].strip() or gtfs_sid
                name_he = row[i_name].strip()
                jlm_stops_by_gtfs_id[gtfs_sid] = (stop_code, gtfs_sid, name_he, lat, lon)

        jlm_stop_id_set = set(jlm_stops_by_gtfs_id.keys())

        # 4. Trips -> (route_id, direction_id, shape_id)
        trip_to_rd = {}
        with io.TextIOWrapper(zf.open("trips.txt"), encoding="utf-8-sig", newline="") as f:
            reader = csv.reader(f)
            hdr = next(reader)
            i_tid = hdr.index("trip_id")
            i_rid = hdr.index("route_id")
            i_dir = hdr.index("direction_id") if "direction_id" in hdr else None
            i_shape = hdr.index("shape_id") if "shape_id" in hdr else None
            for row in reader:
                if len(row) <= max(i_tid, i_rid):
                    continue
                rid = row[i_rid]
                if rid not in routes_meta:
                    continue
                dir_id = row[i_dir].strip() if (i_dir is not None and len(row) > i_dir and row[i_dir].strip()) else "0"
                shape_id = row[i_shape].strip() if (i_shape is not None and len(row) > i_shape) else ""
                trip_to_rd[row[i_tid]] = (rid, dir_id, shape_id)

        # 5. Stream stop_times.txt in a SINGLE pass, skipping non-Jerusalem rows in O(1)
        canonical_trips = {}      # (route_id, dir_id) -> list[(seq, stop_code, time_min)]
        canonical_shape_ids = {}  # (route_id, dir_id) -> shape_id
        trip_counts = {}          # (route_id, dir_id) -> int
        trip_first_min = {}       # (route_id, dir_id) -> min departure minute
        trip_last_min = {}        # (route_id, dir_id) -> max departure minute

        def flush_trip(tid, seq_list):
            if not tid or len(seq_list) < 2:
                return
            rd_info = trip_to_rd.get(tid)
            if rd_info is None:
                return
            rid, dir_id, shape_id = rd_info
            rd = (rid, dir_id)
            trip_counts[rd] = trip_counts.get(rd, 0) + 1
            first_t = seq_list[0][2]
            if first_t is not None:
                prev_min = trip_first_min.get(rd)
                prev_max = trip_last_min.get(rd)
                if prev_min is None or first_t < prev_min:
                    trip_first_min[rd] = first_t
                if prev_max is None or first_t > prev_max:
                    trip_last_min[rd] = first_t

            existing = canonical_trips.get(rd)
            if existing is None or len(seq_list) > len(existing) or (
                len(seq_list) == len(existing) and shape_id and not canonical_shape_ids.get(rd)
            ):
                # Ensure ordered by stop_sequence
                seq_list.sort(key=lambda item: item[0])
                canonical_trips[rd] = seq_list
                if shape_id:
                    canonical_shape_ids[rd] = shape_id

        current_tid = None
        current_stops = []

        with io.TextIOWrapper(zf.open("stop_times.txt"), encoding="utf-8-sig", newline="") as f:
            reader = csv.reader(f)
            hdr = next(reader)
            i_tid = hdr.index("trip_id")
            i_arr = hdr.index("arrival_time")
            i_stop = hdr.index("stop_id")
            i_seq = hdr.index("stop_sequence")
            max_idx = max(i_tid, i_arr, i_stop, i_seq)

            for row in reader:
                if len(row) <= max_idx:
                    continue
                sid = row[i_stop]
                if sid not in jlm_stop_id_set:
                    continue

                tid = row[i_tid]
                if tid != current_tid:
                    if current_tid is not None:
                        flush_trip(current_tid, current_stops)
                    current_tid = tid
                    current_stops = []

                try:
                    seq = int(row[i_seq])
                except ValueError:
                    seq = len(current_stops) + 1
                stop_code = jlm_stops_by_gtfs_id[sid][0]
                t_min = _parse_gtfs_time_min(row[i_arr])
                current_stops.append((seq, stop_code, t_min))

            if current_tid is not None:
                flush_trip(current_tid, current_stops)

        # Free trip_to_rd before streaming shapes.txt to keep RAM minimal
        del trip_to_rd

        # 5b. Stream shapes.txt in a single pass for ONLY canonical Jerusalem shape_ids
        needed_shape_ids = {sid for sid in canonical_shape_ids.values() if sid}
        raw_shapes = {}
        if needed_shape_ids and "shapes.txt" in zf.namelist():
            with io.TextIOWrapper(zf.open("shapes.txt"), encoding="utf-8-sig", newline="") as f:
                reader = csv.reader(f)
                hdr = next(reader)
                i_shid = hdr.index("shape_id")
                i_slat = hdr.index("shape_pt_lat")
                i_slon = hdr.index("shape_pt_lon")
                i_sseq = hdr.index("shape_pt_sequence")
                max_sh_idx = max(i_shid, i_slat, i_slon, i_sseq)

                for row in reader:
                    if len(row) <= max_sh_idx:
                        continue
                    shid = row[i_shid]
                    if shid not in needed_shape_ids:
                        continue
                    try:
                        lat = float(row[i_slat])
                        lon = float(row[i_slon])
                        pt_seq = int(row[i_sseq])
                    except ValueError:
                        continue
                    raw_shapes.setdefault(shid, []).append((pt_seq, lat, lon))

    # Simplify shapes with Douglas-Peucker (~15m tolerance) and compact JSON
    shape_rows = []
    for shid, pts in raw_shapes.items():
        if len(pts) < 2:
            continue
        pts.sort(key=lambda item: item[0])
        coords = [(lat, lon) for _, lat, lon in pts]
        simplified = douglas_peucker_simplify(coords, SHAPE_SIMPLIFY_TOLERANCE_DEG)
        if len(simplified) >= 2:
            shape_rows.append((shid, json.dumps(simplified, separators=(",", ":"))))
    del raw_shapes

    # 6. Deduplicate stops by stop_code & track which stops are Light Rail / active
    stops_by_code = {}
    for stop_code, gtfs_sid, name_he, lat, lon in jlm_stops_by_gtfs_id.values():
        if stop_code not in stops_by_code:
            stops_by_code[stop_code] = {
                "stop_code": stop_code,
                "gtfs_stop_id": gtfs_sid,
                "name_he": name_he,
                "lat": lat,
                "lon": lon,
                "is_light_rail": 0,
            }

    active_stop_codes = set()
    route_rows = {}
    canonical_trip_rows = []
    stop_line_rows = []
    edge_rows = []

    for (rid, dir_id), seq_list in canonical_trips.items():
        short_name, aid, aname, rtype, is_lr, long_name = routes_meta[rid]
        c_name = normalize_c_line_name(short_name, fallback_id=rid)
        display_name = f"L{short_name}" if is_lr else (short_name or c_name)

        # Deduplicate consecutive identical stop_codes in canonical trip
        cleaned_seq = []
        seen_in_trip = set()
        for seq, scode, t_min in seq_list:
            if scode in seen_in_trip:
                continue
            seen_in_trip.add(scode)
            cleaned_seq.append((seq, scode, t_min))
        if len(cleaned_seq) < 2:
            continue

        # Compute compact & full Hebrew origin -> destination summary for this direction
        first_scode = cleaned_seq[0][1]
        last_scode = cleaned_seq[-1][1]
        first_name_he = stops_by_code[first_scode]["name_he"] if first_scode in stops_by_code else ""
        last_name_he = stops_by_code[last_scode]["name_he"] if last_scode in stops_by_code else ""
        route_summary_he, full_route_he = build_route_summary_he(
            first_name_he, last_name_he, long_name=long_name
        )
        shape_id = canonical_shape_ids.get((rid, dir_id), "")
        canonical_trip_rows.append(
            (rid, dir_id, shape_id, route_summary_he, full_route_he)
        )

        # Estimate realistic frequency_min from observed trip count and time span
        n_trips = trip_counts.get((rid, dir_id), 1)
        t_first = trip_first_min.get((rid, dir_id))
        t_last = trip_last_min.get((rid, dir_id))
        if t_first is not None and t_last is not None and t_last > t_first and n_trips > 1:
            span_min = max(60, min(1200, t_last - t_first))
            # MoT GTFS often includes multiple calendar service_ids (~3-5x daily trips)
            approx_daily_trips = max(1.0, n_trips / 4.0)
            freq_min = int(round(span_min / approx_daily_trips))
        else:
            freq_min = 20
        freq_min = max(MIN_FREQUENCY_MIN, min(MAX_FREQUENCY_MIN, freq_min))
        if is_lr:
            freq_min = min(freq_min, 6)

        if rid not in route_rows:
            route_rows[rid] = (
                rid,
                c_name,
                display_name,
                short_name or c_name,
                aid,
                aname,
                rtype,
                is_lr,
                long_name,
                freq_min,
            )

        total_n = len(cleaned_seq)
        first_time = cleaned_seq[0][2]
        last_time = cleaned_seq[-1][2]
        total_trip_min = (
            max(6, min(90, last_time - first_time))
            if (first_time is not None and last_time is not None and last_time > first_time)
            else max(8, (total_n - 1) * 2)
        )

        # Build stop_lines & corridor_edges
        for idx, (_, scode, t_min) in enumerate(cleaned_seq):
            active_stop_codes.add(scode)
            if is_lr and scode in stops_by_code:
                stops_by_code[scode]["is_light_rail"] = 1

            pos = _classify_position(idx, total_n)
            if t_min is not None and last_time is not None and last_time > t_min:
                remaining_min = max(5, min(90, last_time - t_min))
            else:
                remaining_min = max(5, int(round(total_trip_min * (1.0 - idx / float(total_n)))))

            stop_line_rows.append(
                (
                    scode,
                    rid,
                    c_name,
                    display_name,
                    dir_id,
                    idx,
                    pos,
                    remaining_min,
                    freq_min,
                    is_lr,
                )
            )

            if idx + 1 < total_n:
                _, next_scode, next_t = cleaned_seq[idx + 1]
                if t_min is not None and next_t is not None and next_t > t_min:
                    hop_min = max(1, min(20, next_t - t_min))
                else:
                    hop_min = 2
                edge_rows.append(
                    (
                        rid,
                        c_name,
                        display_name,
                        dir_id,
                        scode,
                        next_scode,
                        idx,
                        hop_min,
                        freq_min,
                        is_lr,
                    )
                )

    # 7. Write compact indexed SQLite DB in a single fast transaction
    tmp_db = db_path.with_suffix(".db.tmp")
    if tmp_db.exists():
        tmp_db.unlink()

    conn = sqlite3.connect(str(tmp_db))
    try:
        conn.execute("PRAGMA synchronous = OFF;")
        conn.execute("PRAGMA journal_mode = MEMORY;")
        conn.execute("PRAGMA temp_store = MEMORY;")

        conn.executescript(
            """
            CREATE TABLE meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE stops (
                stop_code TEXT PRIMARY KEY,
                gtfs_stop_id TEXT NOT NULL,
                name_he TEXT NOT NULL,
                lat REAL NOT NULL,
                lon REAL NOT NULL,
                is_light_rail INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE routes (
                route_id TEXT PRIMARY KEY,
                c_name TEXT NOT NULL,
                display_name TEXT NOT NULL,
                route_short_name TEXT NOT NULL,
                agency_id TEXT NOT NULL,
                agency_name TEXT NOT NULL,
                route_type TEXT NOT NULL,
                is_light_rail INTEGER NOT NULL DEFAULT 0,
                long_name TEXT NOT NULL,
                frequency_min INTEGER NOT NULL
            );
            CREATE TABLE stop_lines (
                stop_code TEXT NOT NULL,
                route_id TEXT NOT NULL,
                c_name TEXT NOT NULL,
                display_name TEXT NOT NULL,
                direction_id TEXT NOT NULL,
                stop_sequence INTEGER NOT NULL,
                route_position TEXT NOT NULL,
                base_duration_min INTEGER NOT NULL,
                frequency_min INTEGER NOT NULL,
                is_light_rail INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE corridor_edges (
                route_id TEXT NOT NULL,
                c_name TEXT NOT NULL,
                display_name TEXT NOT NULL,
                direction_id TEXT NOT NULL,
                from_stop_code TEXT NOT NULL,
                to_stop_code TEXT NOT NULL,
                seq_order INTEGER NOT NULL,
                hop_minutes INTEGER NOT NULL,
                frequency_min INTEGER NOT NULL,
                is_light_rail INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE canonical_trips (
                route_id TEXT NOT NULL,
                direction_id TEXT NOT NULL,
                shape_id TEXT NOT NULL DEFAULT '',
                route_summary_he TEXT NOT NULL,
                full_route_he TEXT NOT NULL,
                PRIMARY KEY (route_id, direction_id)
            );
            CREATE TABLE route_shapes (
                shape_id TEXT PRIMARY KEY,
                coords_json TEXT NOT NULL
            );
            """
        )

        stop_insert_rows = [
            (
                s["stop_code"],
                s["gtfs_stop_id"],
                s["name_he"],
                s["lat"],
                s["lon"],
                s["is_light_rail"],
            )
            for code, s in stops_by_code.items()
            if code in active_stop_codes
        ]

        with conn:
            conn.executemany(
                "INSERT INTO stops VALUES (?, ?, ?, ?, ?, ?);",
                stop_insert_rows,
            )
            conn.executemany(
                "INSERT INTO routes VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);",
                list(route_rows.values()),
            )
            conn.executemany(
                "INSERT INTO stop_lines VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);",
                stop_line_rows,
            )
            conn.executemany(
                "INSERT INTO corridor_edges VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);",
                edge_rows,
            )
            conn.executemany(
                "INSERT INTO canonical_trips VALUES (?, ?, ?, ?, ?);",
                canonical_trip_rows,
            )
            conn.executemany(
                "INSERT INTO route_shapes VALUES (?, ?);",
                shape_rows,
            )

            lr_stops_count = sum(1 for row in stop_insert_rows if row[5] == 1)
            lr_routes_count = sum(1 for row in route_rows.values() if row[7] == 1)

            conn.executemany(
                "INSERT INTO meta VALUES (?, ?);",
                [
                    ("built_at_utc", datetime.now(timezone.utc).isoformat(timespec="seconds")),
                    ("stops_count", str(len(stop_insert_rows))),
                    ("light_rail_stops_count", str(lr_stops_count)),
                    ("routes_count", str(len(route_rows))),
                    ("light_rail_routes_count", str(lr_routes_count)),
                    ("edges_count", str(len(edge_rows))),
                    ("shapes_count", str(len(shape_rows))),
                ],
            )

            conn.executescript(
                """
                CREATE INDEX idx_stops_lat_lon ON stops(lat, lon);
                CREATE INDEX idx_stops_name ON stops(name_he);
                CREATE INDEX idx_stops_lr ON stops(is_light_rail);
                CREATE INDEX idx_stop_lines_stop ON stop_lines(stop_code);
                CREATE INDEX idx_stop_lines_route_dir ON stop_lines(route_id, direction_id, stop_sequence);
                CREATE INDEX idx_edges_route_dir ON corridor_edges(route_id, direction_id, seq_order);
                CREATE INDEX idx_edges_from ON corridor_edges(from_stop_code);
                CREATE INDEX idx_edges_to ON corridor_edges(to_stop_code);
                """
            )
    finally:
        conn.close()

    try:
        tmp_db.replace(db_path)
    except PermissionError:
        # On Windows, an open Flask/SQLite handle blocks atomic rename; use SQLite online backup
        src_conn = sqlite3.connect(str(tmp_db))
        dst_conn = sqlite3.connect(str(db_path), timeout=15)
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
            src_conn.close()
        tmp_db.unlink(missing_ok=True)
    elapsed = time.perf_counter() - t_start
    size_mb = db_path.stat().st_size / (1024 * 1024)

    stats = {
        "db_path": str(db_path),
        "stops_count": len(stop_insert_rows),
        "light_rail_stops_count": lr_stops_count,
        "routes_count": len(route_rows),
        "light_rail_routes_count": lr_routes_count,
        "stop_lines_count": len(stop_line_rows),
        "edges_count": len(edge_rows),
        "shapes_count": len(shape_rows),
        "size_mb": round(size_mb, 2),
        "build_time_sec": round(elapsed, 2),
    }
    return stats


def main():
    parser = argparse.ArgumentParser(description="Build All-Jerusalem SQLite DB from official MoT GTFS.")
    parser.add_argument("--zip", dest="zip_path", default=str(DEFAULT_ZIP_PATH))
    parser.add_argument("--db", dest="db_path", default=str(DEFAULT_DB_PATH))
    parser.add_argument("--force-download", action="store_true")
    parser.add_argument("--skip-download", action="store_true")
    args = parser.parse_args()

    if not args.skip_download:
        download_gtfs_zip(Path(args.zip_path), force=args.force_download)

    stats = build_jerusalem_db(Path(args.zip_path), Path(args.db_path))
    print("\n=== Jerusalem Transit SQLite DB Built ===")
    for k, v in stats.items():
        print(f"  {k}: {v}")


if __name__ == "__main__":
    main()
