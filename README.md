# Jerusalem Transit Routing & Bus-Line Sorting System

> [!NOTE]
> Bonus Project for Practical Algorithms in C/C++ (67315), Winter 2026–2027.  
> Implements high-performance C sorting, Python `ctypes` bindings, standalone text memory visualizations for both Quick Sort and Bubble Sort, and a fault-tolerant Moovit-style transit router focused on the Edmond J. Safra (Givat Ram) Campus in Jerusalem.

---

## Table of Contents

- [Project Architecture Map](#project-architecture-map)
- [Exercise Implementation](#exercise-implementation)
  - [Part A: Python Bindings (Mandatory)](#part-a-python-bindings-mandatory)
  - [Part B: Memory Pointer Visualizations (Elective)](#part-b-memory-pointer-visualizations-elective)
  - [Part C: Bonus Extension – Real-Time Transit Routing (Elective)](#part-c-bonus-extension--real-time-transit-routing-elective)
- [Data Metrics & Domain Model](#data-metrics--domain-model)
- [Project Files & Component Roles](#project-files--component-roles)
- [Testing & Test Coverage](#testing--test-coverage)
  - [Python Automated Test Suite (26 Tests)](#python-automated-test-suite-26-tests)
  - [C Standalone Test Suite (8 Tests)](#c-standalone-test-suite-8-tests)
- [How to Run](#how-to-run)
- [Git Repository](#git-repository)
- [Project Presentation Video](#project-presentation-video)

---

## Project Architecture Map

```
+-----------------------------------------------------------------------------------+
|                              HIGH-LEVEL CLIENT LAYER                              |
|   simulate_routing.py (Moovit-style router)   |   transit_loader.py (Query CLI)   |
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
* **Goal**: Call the original Exercise 2 C sorting functions directly from Python without modifying the C sorting algorithms or re-implementing them in Python.
* **Mechanism**: Uses Python's built-in `ctypes` module to load `libbus.so` and expose both native C sorts:
  * `quick_sort(buses_list, sort_type)` wrapping `bus_quick_sort(BusLine *start, BusLine *end, SortType sort_type)` for sorting by `DISTANCE`, `DURATION`, or `FREQUENCY`.
  * `bubble_sort(buses_list)` wrapping `bus_bubble_sort(BusLine *start, BusLine *end)` for lexicographical sorting by line `name` (`strcmp`).
* **Type Safety & Memory Translation**:
  * Mirrors the C `BusLine` struct using `ctypes.Structure` with exact memory alignment (`sizeof(BusLine) == 36` bytes).
  * Explicitly configures `argtypes` and `restype` for both `bus_quick_sort` and `bus_bubble_sort` to prevent undefined behavior or memory corruption.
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
  * Tracks `start`, `end` (inclusive), `last` (outer pass boundary), `ptr`, and `ptr + 1` with `+36` / `-36` byte stride annotations.
  * Displays every `strcmp(ptr->name, (ptr + 1)->name)` result, explicit swap events with cell addresses, array state before/after each swap, already-sorted pass behavior, and the exact line-5 `start == NULL || end == NULL || start >= end` guard.
* **Included in**: `visualize_bus_quick_sort.c`, `visualize_bus_bubble_sort.c`.

### Part C: Bonus Extension – Real-Time Transit Routing (Elective)
* **Goal**: Build a fault-tolerant, Moovit-style routing prototype for public transit lines serving the **Hebrew University Edmond J. Safra (Givat Ram)** campus in Jerusalem.
* **Key Components**:
  * **C-Level In-Memory Cache**: Implements a fixed-size C snapshot buffer (`bus_cache.c`, capacity `64` entries) with atomic validation — invalid or corrupted network snapshots are rejected while preserving the last valid snapshot in memory.
  * **Network Drop Fallback**: `simulate_routing.py` polls live transit data, writes valid updates to the C cache via `cache_binding.py`, and seamlessly falls back to the cached C snapshot whenever a simulated network drop (`ConnectionError`) occurs.
  * **Real Jerusalem / Givat Ram GTFS Dataset**: `jerusalem_givat_ram_transit.json` stores `10` real stops (official GTFS stop IDs and GPS coordinates around Safra Campus) and `12` real bus lines, pre-structured with C-compatible arrays for direct ingestion into `bus_binding.quick_sort`.
  * **Query & Benchmark Utility**: `transit_loader.py` demonstrates stop-level lookup (e.g., Stop `4190` Entrance Terminal, Stop `1302` Zweig Dorms) and C sorting across `DURATION`, `DISTANCE`, and `FREQUENCY`.
* **Included in**: `bus_cache.c`, `bus_cache.h`, `cache_binding.py`, `simulate_routing.py`, `transit_loader.py`, `jerusalem_givat_ram_transit.json`.

---

## Data Metrics & Domain Model

Each bus line in the system is represented by four core transit fields:

| Metric | C Data Type | Exercise 2 CLI Range (`main.c`) | Python Binding Validation (`bus_binding.py`) | Unit | Semantic Meaning |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`name`** | `char[21]` | `[a-z0-9]`, len <= 20 | Non-empty ASCII `[a-z0-9]`, len < 21 | String | Official line identifier (e.g., `"68"`, `"14"`, `"9"`, `"7"`, `"69"`). |
| **`distance`** | `int` | `0` to `1000` | Signed 32-bit C `int` (strict `int`) | Meters | Walking distance from user/campus origin to the boarding stop. |
| **`duration`** | `int` | `10` to `100` | Signed 32-bit C `int` (strict `int`) | Minutes | Estimated trip duration to the destination. |
| **`frequency`** | `int` | `1` to `50` | Signed 32-bit C `int` (strict `int`) | Minutes | Headway interval between consecutive departures. |

> [!IMPORTANT]
> **Design Choice — Numeric Bounds in `bus_binding.py`:** While `main.c` enforces Exercise 2's strict CLI ranges (`distance` in `[0, 1000]`, `duration` in `[10, 100]`, `frequency` in `[1, 50]`), `bus_binding.py` intentionally validates numeric fields at full **32-bit signed C `int` bounds** (`-2147483648` to `2147483647`) while rejecting `bool` and `float`. This allows real-time transit extensions (such as live ETAs under 10 minutes or walking distances over 1000 meters) to sort cleanly through `libbus.so` without altering Exercise 2's C logic.

---

## Project Files & Component Roles

| Category | File | Role |
| :--- | :--- | :--- |
| **Base C Layer (Ex2)** | `sort_bus_lines.h` | Declares `BusLine`, `SortType`, `bus_bubble_sort`, `bus_quick_sort`, and `partition`. |
| **Base C Layer (Ex2)** | `sort_bus_lines.c` | Original pointer-based implementations of `bus_bubble_sort`, `partition`, and `bus_quick_sort` (unmodified). |
| **Base C Layer (Ex2)** | `test_bus_lines.h` / `test_bus_lines.c` | Native C verification predicates for sort order and element preservation (`is_equal`). |
| **Base C Layer (Ex2)** | `main.c` | Original Exercise 2 CLI runner and 8-test native C harness (unmodified). |
| **Part A Binding & Tests** | `bus_binding.py` | `ctypes` wrapper exposing `quick_sort` and `bubble_sort` from `libbus.so` with strict input validation. |
| **Part A Binding & Tests** | `test_bus_binding.py` | Automated Python test suite (`26` test cases; runs via `pytest` or standalone Python). |
| **Part B Visualizations** | `visualize_bus_quick_sort.c` | Standalone C99 pointer trace for `bus_quick_sort` and `partition`. |
| **Part B Visualizations** | `visualize_bus_bubble_sort.c` | Standalone C99 pointer-arithmetic-only trace for `bus_bubble_sort`. |
| **Part C Extension** | `bus_cache.h` / `bus_cache.c` | Fixed-size (`64`-entry) C in-memory cache library (`libbuscache.so`) with atomic snapshot rejection. |
| **Part C Extension** | `cache_binding.py` | `ctypes` wrapper exposing `init_cache`, `update_cache_from_network`, and `get_cached_buses`. |
| **Part C Extension** | `jerusalem_givat_ram_transit.json` | Real Jerusalem / Givat Ram GTFS dataset (`10` bus stops, `12` bus lines, C-ready arrays). |
| **Part C Extension** | `simulate_routing.py` | Moovit-style real-time simulation with live polling, network-drop cache fallback, and C duration sorting. |
| **Part C Extension** | `transit_loader.py` | CLI utility querying stops from the JSON dataset and demonstrating C sorting across all criteria. |

---

## Testing & Test Coverage

### Python Automated Test Suite (26 Tests)
`test_bus_binding.py` validates both `quick_sort` and `bubble_sort` across four testing tiers:

#### Tier 1: Quick Sort Functional Correctness (4 Tests)
* `test_sort_by_distance`: Verifies ascending sort by distance (`120 -> 180 -> 280 -> 350`).
* `test_sort_by_duration`: Verifies ascending sort by duration (`18 -> 22 -> 24 -> 32`).
* `test_sort_by_frequency`: Verifies ascending sort by frequency (`6 -> 8 -> 10 -> 12`).
* `test_data_preservation`: Confirms all elements and tuple fields remain intact after C sorting.

#### Tier 2: Quick Sort Structural & Partition Edge Cases (6 Tests)
* `test_edge_case_empty_list`: Empty input `[]` returns `[]` safely without invoking C.
* `test_edge_case_single_element`: Single-element list returns unchanged.
* `test_edge_case_two_elements_reversed`: Minimal 2-element reversal `[b, a] -> [a, b]`.
* `test_edge_case_already_sorted`: Already-ordered input leaves the array in identical sorted order.
* `test_edge_case_reverse_sorted`: Strictly descending input (worst-case Lomuto partition).
* `test_edge_case_identical_values_ties`: Multiple lines with identical sort keys preserve all tuples.

#### Tier 3: Bubble Sort by Name & Edge Cases (7 Tests)
* `test_bubble_sort_by_name`: Verifies lexicographical `strcmp` ordering on alphanumeric line names (`["14", "14a", "68", "7", "9a"]`) and full tuple preservation.
* `test_bubble_sort_already_sorted`: Already-sorted names remain unchanged.
* `test_bubble_sort_reverse_sorted`: Reverse-sorted names sort into ascending ASCII order.
* `test_bubble_sort_identical_names_ties`: Duplicate line names retain all tuples and metrics.
* `test_bubble_sort_empty_list`: Empty input `[]` returns `[]` safely.
* `test_bubble_sort_single_element`: Single-element list returns unchanged.
* `test_bubble_sort_two_elements_reversed`: Minimal 2-element swap by name.

#### Tier 4: Type Safety, Name Validation & C Boundary Protection (9 Tests)
* `test_edge_case_invalid_sort_type`: Sort code outside `(0, 1, 2)` raises `ValueError`.
* `test_edge_case_invalid_bus_name_type`: Non-string name raises `TypeError` in `quick_sort`.
* `test_edge_case_bus_name_too_long`: Name `>= 21` bytes raises `ValueError` before C buffer overflow.
* `test_edge_case_float_rejected`: `float` metric raises `TypeError`.
* `test_edge_case_boolean_rejected`: `bool` metric raises `TypeError`.
* `test_edge_case_integer_overflow`: Values exceeding signed 32-bit C `int` limits (`2^31`) raise `OverflowError`.
* `test_edge_case_empty_bus_name`: Empty string `""` raises `ValueError` in both `bubble_sort` and `quick_sort`.
* `test_edge_case_invalid_bus_name_chars`: Uppercase, spaces, symbols, and non-ASCII characters raise `ValueError` in both sorts.
* `test_bubble_sort_invalid_name_type_and_length`: Non-string (`TypeError`) and `>= 21`-byte (`ValueError`) names rejected in `bubble_sort`.

### C Standalone Test Suite (8 Tests)
The Exercise 2 test harness in `main.c` (`sort_lines.exe test`) executes 8 native C checks:
* **Tests 1, 3, 5, 7**: Order verification after sorting by `distance`, `duration`, `frequency`, and `name`.
* **Tests 2, 4, 6, 8**: Multiset preservation verification via `is_equal()` after each sort mode.

---

## How to Run

> [!WARNING]
> All C shared libraries (`libbus.so`, `libbuscache.so`) must be compiled in the project root directory before running the Python scripts or automated tests. All C targets compile cleanly with zero warnings under strict C99 flags (`-std=c99 -Wall -Wextra -Wvla`).

### 1. Compile C Shared Libraries (Windows / GCC)
```powershell
gcc -std=c99 -Wall -Wextra -Wvla -shared -fPIC sort_bus_lines.c -o libbus.so
gcc -std=c99 -Wall -Wextra -Wvla -shared -fPIC bus_cache.c -o libbuscache.so
```

### 2. Run Automated Python Tests (26 Tests)
Run with `pytest` or directly with standard Python:
```powershell
pytest test_bus_binding.py
# or (no external dependencies required)
python test_bus_binding.py
```

### 3. Run Real-Time Routing Simulation & Transit Loader (Part C)
```powershell
# Moovit-style live feed + C cache fallback + C duration sort
python simulate_routing.py

# Query real Givat Ram stops and sort by duration, distance, and frequency
python transit_loader.py
```

### 4. Compile & Run Memory Pointer Visualizations (Part B)
```powershell
# Bubble Sort pointer-arithmetic trace
gcc -std=c99 -Wall -Wextra -Wvla visualize_bus_bubble_sort.c -o visualize_bus_bubble_sort.exe
.\visualize_bus_bubble_sort.exe

# Quick Sort & partition pointer trace
gcc -std=c99 -Wall -Wextra -Wvla visualize_bus_quick_sort.c -o visualize_bus_quick_sort.exe
.\visualize_bus_quick_sort.exe
```

### 5. Compile & Run Native Exercise 2 C Test Suite (8 Tests)
```powershell
gcc -std=c99 -Wall -Wextra -Wvla main.c sort_bus_lines.c test_bus_lines.c -o sort_lines.exe
.\sort_lines.exe test
```
Example PowerShell piped input:
```powershell
"3`n68,120,24,8`n9,180,18,12`n14,180,22,10" | .\sort_lines.exe test
```

---

## Git Repository

[GitHub repository link goes here]

---

## Project Presentation Video

Public 2-minute presentation video (YouTube):

[YouTube link goes here]
