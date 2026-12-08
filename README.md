# Jerusalem Transit Routing & Bus-Line Sorting System

> [!NOTE]
> Bonus Project for Practical Algorithms in C/C++ (67315), Winter 2026–2027.  
> Implements high-performance C sorting, Python `ctypes` bindings, standalone text memory visualizations for both Quick Sort and Bubble Sort, a C-level fault-tolerant backup cache, and an interactive Hebrew RTL Moovit-style Web Map UI focused on the Edmond J. Safra (Givat Ram) Campus in Jerusalem.

---

## Table of Contents

- [Project Architecture Map](#project-architecture-map)
- [Exercise Implementation](#exercise-implementation)
  - [Part A: Python Bindings (Mandatory)](#part-a-python-bindings-mandatory)
  - [Part B: Memory Pointer Visualizations (Elective)](#part-b-memory-pointer-visualizations-elective)
  - [Part C: Bonus Extension – Moovit-Style Web Map UI & Fault-Tolerant Routing (Elective)](#part-c-bonus-extension--moovit-style-web-map-ui--fault-tolerant-routing-elective)
- [Data Metrics & Domain Model](#data-metrics--domain-model)
- [Project Files & Component Roles](#project-files--component-roles)
- [Testing & Test Coverage](#testing--test-coverage)
  - [Python Binding Tests (26 Tests)](#python-binding-tests-26-tests)
  - [Stage 1 Web & Routing Tests (12 Tests)](#stage-1-web--routing-tests-12-tests)
  - [C Standalone Test Suite (8 Tests)](#c-standalone-test-suite-8-tests)
- [How to Run](#how-to-run)
- [Git Repository](#git-repository)
- [Project Presentation Video](#project-presentation-video)

---

## Project Architecture Map

```
+-----------------------------------------------------------------------------------+
|                         WEB UI & HIGH-LEVEL CLIENT LAYER                          |
|  Hebrew RTL Leaflet/OSM Web UI (templates/index.html, static/style.css, app.js)   |
|  Flask API Server (web_app.py)  |  CLI Tools (simulate_routing.py, transit_loader)|
+-----------------------------------------+-----------------------------------------+
                                          |
                                          v
+-----------------------------------------------------------------------------------+
|                     MODULAR TRANSIT & C-ROUTING ENGINE LAYER                      |
|  transit_provider.py (Local GTFS & Graph) | route_engine.py (Chaining & Dedup)    |
+-----------------------------------------+-----------------------------------------+
                                          |
                                          v
+-----------------------------------------------------------------------------------+
|                             PYTHON CTYPES BINDING LAYER                           |
|   bus_binding.py (quick_sort & bubble_sort)   |   cache_binding.py (Cache buffer) |
+-----------------------------------------+-----------------------------------------+
                                          |
                        +-----------------+-----------------+
                        | (ctypes CDLL)                     | (ctypes CDLL)
                        v                                   v
+---------------------------------------+ +-----------------------------------------+
|        C SORT ENGINE (libbus.so)      | |       C CACHE ENGINE (libbuscache.so)   |
| - bus_quick_sort (Dist / Dur / Freq)  | | - init_cache                            |
| - partition (In-place pointer swap)   | | - update_cache_from_network             |
| - bus_bubble_sort (Name via strcmp)   | | - get_cached_buses (Snapshot backup)    |
+---------------------------------------+ +-----------------------------------------+
                        ^
                        | (Standalone educational traces; original C untouched)
+-----------------------------------------------------------------------------------+
|                        EDUCATIONAL POINTER TRACES (Standalone C)                  |
|   visualize_bus_quick_sort.c (start, end, pivot, i, j)                            |
|   visualize_bus_bubble_sort.c (start, end, last, ptr, ptr + 1; pointer math only) |
+-----------------------------------------------------------------------------------+
```

---

## Exercise Implementation

### Part A: Python Bindings (Mandatory)
* **Goal**: Call the original Exercise 2 C sorting functions directly from Python without modifying the C sorting algorithms or re-implementing sorting in Python or JavaScript.
* **Mechanism**: Uses Python's built-in `ctypes` module to load `libbus.so` and expose both native C sorts:
  * `quick_sort(buses_list, sort_type)` wrapping `bus_quick_sort(BusLine *start, BusLine *end, SortType sort_type)` for sorting by `DISTANCE`, `DURATION`, or `FREQUENCY`.
  * `bubble_sort(buses_list)` wrapping `bus_bubble_sort(BusLine *start, BusLine *end)` for lexicographical sorting by line `name` (`strcmp`).
* **Type Safety & Memory Translation**:
  * Mirrors the C `BusLine` struct using `ctypes.Structure` with exact memory alignment (`sizeof(BusLine) == 36` bytes).
  * Explicitly configures `argtypes` and `restype` for both `bus_quick_sort` and `bus_bubble_sort`.
  * Computes inclusive `[start, end]` pointer boundaries (`&array[0]` and `&array[len - 1]`) matching `sort_bus_lines.c`.
  * Validates every bus name strictly as a non-empty ASCII string containing only lowercase letters and digits (`[a-z0-9]`) shorter than `21` bytes (`NAME_LEN`), and validates numeric fields as strict 32-bit signed C integers (rejecting `bool` and `float`).
* **Included in**: `bus_binding.py`, `sort_bus_lines.c`, `sort_bus_lines.h`, `test_bus_binding.py`.

### Part B: Memory Pointer Visualizations (Elective)
* **Goal**: Provide standalone educational tools that illustrate pointer arithmetic and in-place memory swaps for both Exercise 2 sorting algorithms without modifying the original C source files.
* **Quick Sort Trace (`visualize_bus_quick_sort.c`)**:
  * Uses a matching `Cell` struct (`sizeof(Cell) == 36` bytes) with consecutive fake addresses starting at `0x1000` (`0x1000 + k * 36`).
  * Tracks `start`, `end` (inclusive), `pivot`, `i`, and `j` across partition comparisons, swaps, and recursive sub-ranges, plus `NULL` and empty-range edge cases.
* **Bubble Sort Trace (`visualize_bus_bubble_sort.c`)**:
  * Written using pointer arithmetic only (no `[]` subscripting in the sorting and inspection loops), faithfully mirroring `bus_bubble_sort` in `sort_bus_lines.c`.
  * Tracks `start`, `end` (inclusive), `last`, `ptr`, and `ptr + 1` with `+36` / `-36` byte stride annotations, `strcmp` results, explicit swap events, array state before/after swaps, and the exact line-5 `start == NULL || end == NULL || start >= end` guard.
* **Included in**: `visualize_bus_quick_sort.c`, `visualize_bus_bubble_sort.c`.

### Part C: Bonus Extension – Moovit-Style Web Map UI & Fault-Tolerant Routing (Elective)
* **Goal**: Build an interactive, C-powered Hebrew RTL transit application and fault-tolerant cache architecture serving the **Hebrew University Edmond J. Safra (Givat Ram)** campus in Jerusalem.
* **Interactive Hebrew RTL Web Map UI (Stage 1 — Local GTFS Data, Leaflet.js + OpenStreetMap):**
  * **Compact Location Toolbar**: Slim header with `הפעלת GPS` (`navigator.geolocation`) and `מיקום ידני במפה` (single map click), auto-syncing the user map marker, nearest-stop Haversine distances, and the Route Planner origin, plus a `מנוע C` pill displaying the last executed C sort function on hover and detailed `[C Engine]` diagnostics in DevTools Console.
  * **Tab 1 — `מסלול` (Route Planner)**:
    * Generates direct and clean non-cyclic 1-transfer chained routes (`line_b != line_a`, zero revisited stops, transfer walks `<= 300 m`) using a local stop-to-stop transit graph built over the 10 real Givat Ram stops.
    * Aggregates chained metrics (`DURATION` = exact sum of walk + wait + ride legs; `DISTANCE` = total walking meters; `FREQUENCY` = bottleneck `max()` headway), assigns deterministic C-safe IDs (`r0`, `r1`, ...), and ranks all candidates exclusively in C via `bus_quick_sort()`.
    * Displays at most **5 routes** (`MAX_DISPLAY_ROUTES = 5`), guarantees a **walking-only route** (`הליכה בלבד`) inside the top 5 whenever direct distance is under **1.5 km** (`MAX_WALK_ONLY_METERS = 1500`), draws dashed walking and color-coded bus polylines on Leaflet, and includes a silent backend `waypoints` scaffold for future intermediate stops.
  * **Tab 2 — `קווים` (5 Nearby Color-Coded Stops — Grouped & Flat Views)**:
    * Selects the **5 nearest stops** (`DEFAULT_NEARBY_STOPS_COUNT = 5`) via C `bus_quick_sort(DISTANCE)` and assigns 5 high-contrast colors (`#1D4ED8`, `#DC2626`, `#15803D`, `#CA8A04`, `#111827`) consistently across filter chips, bold white-ringed map pins, group headers, and flat cards.
    * Provides two inline SVG view-toggle icons flanking `קווים`: **Grouped View** (collapsible stop cards) and **Flat / Individual View** (unified C-sorted list with **sort-aware smart deduplication**, showing each bus line once at its best active stop and dynamically re-evaluating when any color filter chip is toggled).
    * Supports all **4 C sorting criteria** (`זמן נסיעה`, `מרחק`, `תדירות`, `שם קו`) via `bus_quick_sort()` and `bus_bubble_sort()`.
  * **Tab 3 — `תחנה` (Single Stop Explorer)**:
    * Synchronizes map-marker clicks, a live Hebrew/English/stop-code search input, and a **viewport-aware dropdown** (`map.getBounds()` updated on `moveend`/`zoomend`, with graceful fallback when panned away from stops), supporting all 4 C sort criteria.
* **C-Level In-Memory Cache & CLI Utilities**:
  * Fixed-size C snapshot buffer (`bus_cache.c`, capacity `64` entries) with atomic validation preserving the last valid snapshot on network drops (`simulate_routing.py`, `cache_binding.py`).
  * Real Jerusalem / Givat Ram GTFS dataset (`jerusalem_givat_ram_transit.json`: `10` real stops, `12` real lines) and `transit_loader.py` CLI benchmark.
* **Included in**: `web_app.py`, `route_engine.py`, `transit_provider.py`, `templates/index.html`, `static/style.css`, `static/app.js`, `requirements.txt`, `test_web_routing.py`, `bus_cache.c`, `bus_cache.h`, `cache_binding.py`, `simulate_routing.py`, `transit_loader.py`, `jerusalem_givat_ram_transit.json`.

---

## Data Metrics & Domain Model

Each bus line or candidate route passed into `libbus.so` maps to the four `BusLine` struct fields:

| Metric | C Data Type | Exercise 2 CLI Range (`main.c`) | Python Binding Validation (`bus_binding.py`) | Unit | Semantic Meaning |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`name`** | `char[21]` | `[a-z0-9]`, len <= 20 | Non-empty ASCII `[a-z0-9]`, len < 21 | String | Official bus line ID (e.g., `"68"`, `"14"`) or C-safe route/stop token (`"r0"`, `"f0"`, `"s0"`). |
| **`distance`** | `int` | `0` to `1000` | Signed 32-bit C `int` (strict `int`) | Meters | Line distance (Mode A / Grouped) or real Haversine walking distance (Route Planner / Flat View). |
| **`duration`** | `int` | `10` to `100` | Signed 32-bit C `int` (strict `int`) | Minutes | Bus trip duration or chained multi-leg total duration (`walk + wait + ride`). |
| **`frequency`** | `int` | `1` to `50` | Signed 32-bit C `int` (strict `int`) | Minutes | Line headway interval or bottleneck `max()` headway (`0` for walking-only routes). |

> [!IMPORTANT]
> **Design Choice — Numeric Bounds in `bus_binding.py`:** While `main.c` enforces Exercise 2's strict CLI ranges (`distance` in `[0, 1000]`, `duration` in `[10, 100]`, `frequency` in `[1, 50]`), `bus_binding.py` intentionally validates numeric fields at full **32-bit signed C `int` bounds** (`-2147483648` to `2147483647`) while rejecting `bool` and `float`. This allows real-world transit metrics (e.g., walking distances `> 1000 m`, ETAs `< 10 min`, or `frequency = 0` for walking-only routes) to sort cleanly through `libbus.so` without altering Exercise 2's C logic.

---

## Project Files & Component Roles

| Category | File | Role |
| :--- | :--- | :--- |
| **Base C Layer (Ex2)** | `sort_bus_lines.h` / `sort_bus_lines.c` | Original `BusLine`, `SortType`, `bus_bubble_sort`, `partition`, and `bus_quick_sort` (unmodified). |
| **Base C Layer (Ex2)** | `test_bus_lines.h` / `test_bus_lines.c` | Native C verification predicates for sort order and element preservation (`is_equal`). |
| **Base C Layer (Ex2)** | `main.c` | Original Exercise 2 CLI runner and 8-test native C harness (unmodified). |
| **Part A Binding & Tests** | `bus_binding.py` | `ctypes` wrapper exposing `quick_sort` and `bubble_sort` from `libbus.so` with strict input validation. |
| **Part A Binding & Tests** | `test_bus_binding.py` | Automated C-binding unit test suite (`26` test cases; runs via `pytest` or standalone Python). |
| **Part B Visualizations** | `visualize_bus_quick_sort.c` | Standalone C99 pointer trace for `bus_quick_sort` and `partition`. |
| **Part B Visualizations** | `visualize_bus_bubble_sort.c` | Standalone C99 pointer-arithmetic-only trace for `bus_bubble_sort`. |
| **Part C Web UI & Engine** | `transit_provider.py` | Modular `TransitProvider` interface + `LocalTransitProvider` (Haversine math, read-only GTFS loader, local route graph). |
| **Part C Web UI & Engine** | `route_engine.py` | C-sorting orchestrator for `מסלול` (Top 5, `< 1500m` walk-only, chained routes), `קווים` (5-stop grouped + smart-deduped flat), and `תחנה`. |
| **Part C Web UI & Engine** | `web_app.py` | Flask server exposing `/`, `/api/stops`, `/api/nearby/lines`, `/api/stop/<stop_id>/lines`, and `/api/routes`. |
| **Part C Web UI & Engine** | `templates/index.html`, `static/style.css`, `static/app.js` | Compact Hebrew RTL 3-tab Moovit-style Leaflet.js + OpenStreetMap web interface. |
| **Part C Web UI & Engine** | `requirements.txt` | Python dependency manifest (`flask>=3.0.0`). |
| **Part C Web UI & Engine** | `test_web_routing.py` | Automated Stage 1 web, routing, deduplication, and API test suite (`12` test cases). |
| **Part C Cache & CLI** | `bus_cache.h` / `bus_cache.c` / `cache_binding.py` | Fixed-size (`64`-entry) C in-memory cache (`libbuscache.so`) and `ctypes` wrapper. |
| **Part C Cache & CLI** | `jerusalem_givat_ram_transit.json` | Real Jerusalem / Givat Ram GTFS dataset (`10` bus stops, `12` bus lines, C-ready arrays). |
| **Part C Cache & CLI** | `simulate_routing.py` / `transit_loader.py` | CLI network-drop fallback simulator and JSON C-sort query utility. |

---

## Testing & Test Coverage

Total automated tests: **46 passing tests** (`38` Python tests + `8` native C tests).

### Python Binding Tests (`test_bus_binding.py` — 26 Tests)
* **Tier 1 — Quick Sort Functional Correctness (4 Tests):** `distance`, `duration`, `frequency`, and full tuple preservation.
* **Tier 2 — Quick Sort Structural Edge Cases (6 Tests):** empty list, single element, two reversed elements, already sorted, reverse sorted, identical keys/ties.
* **Tier 3 — Bubble Sort by Name & Edge Cases (7 Tests):** lexicographical `strcmp` alphanumeric ordering, already/reverse sorted, duplicate names, empty, single element, two reversed elements.
* **Tier 4 — Type Safety, Name Validation & C Boundary Protection (9 Tests):** invalid sort type, non-string name, `>= 21`-byte name buffer protection, `float`/`bool` rejection, 32-bit signed C `int` overflow, empty name, invalid non-`[a-z0-9]` characters.

### Stage 1 Web & Routing Tests (`test_web_routing.py` — 12 Tests)
* **Proximity & Single-Stop Sorting (3 Tests):** Haversine distance & `~80 m/min` walking estimates; all 4 C sorts in `תחנה`; separate user walking distance header without overwriting line distance.
* **Chained Route Aggregation & C Ranking (4 Tests):** exact chained duration math (`10 + 30 + 15 + 5 = 60 min`), multi-walk meter summation & `max()` bottleneck frequency, deterministic C-safe route IDs (`r0..rN`) + `NAME` sort rejection in Route Planner, and non-cyclic 1-transfer filtering (`line_b != line_a`, zero revisited stops, transfer walk `<= 300 m`).
* **Top 5 Limit, Walking-Only Guarantee & Waypoints (2 Tests):** `< 1500 m` guarantees walking-only route inside top 5 across all 3 numeric sort keys (including 5th-slot fallback on `distance` sort); `>= 1500 m` excludes walking-only route; silent `waypoints` scaffold accepted.
* **Nearby 5-Stop Grouped & Smart-Deduped Flat View (2 Tests):** verifies the exact 5 high-contrast colors (`#1D4ED8`, `#DC2626`, `#15803D`, `#CA8A04`, `#111827`), C-sorted grouped view, sort-aware smart deduplication (1 entry per bus line), real walking-distance C sort on `distance`, and dynamic promotion of the next-best stop when toggling off a chip via `stop_ids`.
* **Flask API & Hebrew RTL HTML Checks (1 Test):** validates `/`, `/api/stops`, `/api/nearby/lines` (all 4 sorts + `view=flat` + `stop_ids`), `/api/stop/<id>/lines`, `/api/routes`, and 400/404 error responses.

### C Standalone Test Suite (`main.c` — 8 Tests)
* **Tests 1, 3, 5, 7**: Order verification after sorting by `distance`, `duration`, `frequency`, and `name`.
* **Tests 2, 4, 6, 8**: Multiset preservation verification via `is_equal()` after each sort mode.

---

## How to Run

> [!WARNING]
> All C shared libraries (`libbus.so`, `libbuscache.so`) must be compiled in the project root directory before launching the web app or running Python tests. All C targets compile cleanly with zero warnings under strict C99 flags (`-std=c99 -Wall -Wextra -Wvla`).

### 1. Compile C Shared Libraries (Windows / GCC)
```powershell
gcc -std=c99 -Wall -Wextra -Wvla -shared -fPIC sort_bus_lines.c -o libbus.so
gcc -std=c99 -Wall -Wextra -Wvla -shared -fPIC bus_cache.c -o libbuscache.so
```

### 2. Install Python Web Dependency & Launch the Moovit-Style Web UI
```powershell
pip install -r requirements.txt
python web_app.py
```
Open **http://127.0.0.1:5000** in your browser.

### 3. Run All Automated Python Tests (38 Tests)
```powershell
python test_bus_binding.py
python test_web_routing.py
# or with pytest:
pytest test_bus_binding.py test_web_routing.py
```

### 4. Run CLI Routing Simulation & Transit Loader
```powershell
python simulate_routing.py
python transit_loader.py
```

### 5. Compile & Run Memory Pointer Visualizations (Part B)
```powershell
gcc -std=c99 -Wall -Wextra -Wvla visualize_bus_bubble_sort.c -o visualize_bus_bubble_sort.exe
.\visualize_bus_bubble_sort.exe

gcc -std=c99 -Wall -Wextra -Wvla visualize_bus_quick_sort.c -o visualize_bus_quick_sort.exe
.\visualize_bus_quick_sort.exe
```

### 6. Compile & Run Native Exercise 2 C Test Suite (8 Tests)
```powershell
gcc -std=c99 -Wall -Wextra -Wvla main.c sort_bus_lines.c test_bus_lines.c -o sort_lines.exe
"3`n68,120,24,8`n9,180,18,12`n14,180,22,10" | .\sort_lines.exe test
```

---

## Git Repository

[GitHub repository link goes here]

---

## Project Presentation Video

Public 2-minute presentation video (YouTube):

[YouTube link goes here]
