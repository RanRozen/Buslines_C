# Jerusalem Transit Routing & Bus-Line Sorting System

> [!NOTE]
> Bonus Project for Practical Algorithms in C/C++ (67315), Winter 2026–2027.  
> Implements high-performance C sorting, Python ctypes bindings, text memory visualization, and a fault-tolerant Moovit-style transit router focused on the Edmond J. Safra (Givat Ram) Campus in Jerusalem.

---

## Table of Contents

- [Project Architecture Map](#project-architecture-map)
- [Exercise Implementation](#exercise-implementation)
  - [Part A: Python Bindings (Mandatory)](#part-a-python-bindings-mandatory)
  - [Part B: Memory Pointer Visualization (Elective)](#part-b-memory-pointer-visualization-elective)
  - [Part C: Bonus Extension – Real-Time Transit Routing (Elective)](#part-c-bonus-extension--real-time-transit-routing-elective)
- [Data Metrics & Domain Model](#data-metrics--domain-model)
- [Project Files & Component Roles](#project-files--component-roles)
- [Testing & Test Coverage](#testing--test-coverage)
  - [Python Automated Test Suite (pytest)](#python-automated-test-suite-pytest)
  - [C Standalone Test Suite](#c-standalone-test-suite)
- [How to Run](#how-to-run)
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
|   bus_binding.py (Memory mapping & bounds)    |   cache_binding.py (Cache buffer) |
+-----------------------------------------+-----------------------------------------+
                                          |
                        +-----------------+-----------------+
                        | (ctypes CDLL)                     | (ctypes CDLL)
                        v                                   v
+---------------------------------------+ +-----------------------------------------+
|        C SORT ENGINE (libbus.so)      | |       C CACHE ENGINE (libbuscache.so)   |
|   - bus_quick_sort (Distance/Duration)| |   - init_cache                          |
|   - partition (In-place pointer swap) | |   - update_cache_from_network           |
|   - bus_bubble_sort (Alphabetical)    | |   - get_cached_buses (Snapshot backup)  |
+---------------------------------------+ +-----------------------------------------+
                        ^
                        |
+---------------------------------------+
|    EDUCATIONAL TRACE (Standalone C)   |
|   visualize_bus_quick_sort.c          |
|   - ASCII memory addresses (0x1000+)  |
|   - Real-time pointer tracking        |
+---------------------------------------+
```

---

## Exercise Implementation

### Part A: Python Bindings (Mandatory)
* **Goal**: Call native C sorting routines directly from Python without modifying the underlying C algorithms or rewriting them in Python.
* **Mechanism**: Uses Python's standard `ctypes` library to interface with `libbus.so`.
* **Type Safety & Memory Translation**:
  * Mirrors the C struct `BusLine` using `ctypes.Structure` with exact memory alignment (36 bytes per cell).
  * Enforces parameter signatures using `argtypes` and `restype` to avoid memory corruption or segmentation faults.
  * Translates Python tuples `(name, distance, duration, frequency)` into contiguous C memory arrays and converts sorted pointers back to Python objects.
* **Included in**: `bus_binding.py`, `sort_bus_lines.c`, `sort_bus_lines.h`.

### Part B: Memory Pointer Visualization (Elective)
* **Goal**: Provide an educational, step-by-step memory trace showing how pointer arithmetic drives `bus_quick_sort` and `partition`.
* **Features**:
  * Simulates contiguous memory addresses starting at base address `0x1000` with 36-byte stride (`sizeof(Cell)`).
  * Tracks dynamic pointer boundaries: `start`, `end`, `pivot`, `i`, and `j`.
  * Visualizes the exact moment elements swap positions in memory during partitioning.
  * Handles edge conditions gracefully (single-element partitions, `NULL` pointers, already sorted ranges).
* **Included in**: `visualize_bus_quick_sort.c`.

### Part C: Bonus Extension – Real-Time Transit Routing (Elective)
* **Goal**: Build a Moovit-style routing and fault-tolerant transit engine for lines serving the **Hebrew University Edmond J. Safra (Givat Ram)** campus.
* **Key Components**:
  * **C-Level In-Memory Cache**: Implements an in-memory snapshot buffer in C (`bus_cache.c`) capable of holding up to 64 active bus lines.
  * **Network Drop Fallback**: When live network polling drops (`ConnectionError`), the system logs a warning and instantly falls back to the last valid snapshot stored in C memory. Corrupted network responses are rejected without destroying the cache.
  * **Real Jerusalem Transit Data**: Integrates real GTFS bus stops and lines directly on and around Givat Ram.
  * **Algorithmic Sorting**: Active routes are dispatched to C `bus_quick_sort` using `DURATION` to recommend the fastest lines first.
* **Included in**: `bus_cache.c`, `bus_cache.h`, `cache_binding.py`, `simulate_routing.py`, `jerusalem_givat_ram_transit.json`.

---

## Data Metrics & Domain Model

Each bus line in the system is evaluated against four primary transit metrics:

| Metric | C Data Type | Valid Range | Unit | Semantic Meaning in Transit Domain |
| :--- | :--- | :--- | :--- | :--- |
| **`name`** | `char[21]` | `[a-z0-9]`, len $\le 20$ | String | Official line identifier (e.g. `"68"`, `"14"`, `"9"`, `"7"`, `"69"`). |
| **`distance`** | `int` | $0 \le \text{dist} \le 1000$ | Meters | Walking distance from the user/campus origin to the boarding stop. |
| **`duration`** | `int` | $10 \le \text{dur} \le 100$ | Minutes | Estimated trip duration from origin to campus destination. |
| **`frequency`** | `int` | $1 \le \text{freq} \le 50$ | Minutes | Headway interval between consecutive arrivals. |

> [!IMPORTANT]
> All metrics conform strictly to the input validation rules in `main.c`: line names must contain only lowercase ASCII characters and digits, distances must not exceed 1000 meters, durations are capped between 10 and 100 minutes, and frequencies must stay within 1 to 50 minutes.

---

## Project Files & Component Roles

### 1. Base C Algorithm Layer (Exercise 2 Foundation)
* **`sort_bus_lines.h`**: Header declaring the `BusLine` struct, `SortType` enum (`DISTANCE=0`, `DURATION=1`, `FREQUENCY=2`), and sorting prototypes.
* **`sort_bus_lines.c`**: Implements in-place pointer-based `bus_quick_sort`, `partition`, and `bus_bubble_sort`.
* **`test_bus_lines.h` / `test_bus_lines.c`**: Verification predicates checking array ordering and multiset data preservation.
* **`main.c`**: CLI interface for reading bus inputs and running the native C test suite.

### 2. C Cache Extension (Part C Layer)
* **`bus_cache.h`**: Header defining `BusCacheEntry` and the cache capacity (`BUS_CACHE_CAPACITY = 64`).
* **`bus_cache.c`**: Implements `init_cache`, `update_cache_from_network`, and `get_cached_buses`. Rejects invalid snapshots atomically.

### 3. Python Bindings & High-Level Application Layer
* **`bus_binding.py`**: ctypes bridge exposing C `bus_quick_sort` to Python. Handles validation, struct packing, and memory bounds.
* **`cache_binding.py`**: ctypes bridge exposing the C cache routines.
* **`simulate_routing.py`**: Real-time simulation demonstrating network polling, cache fallback on error, and duration-based C sorting.
* **`transit_loader.py`**: Data utility showing how to query lines by stop and benchmark C sort types on real transit data.
* **`test_bus_binding.py`**: Automated unit test suite with 16 test cases covering functional correctness and edge conditions.

### 4. Real-World Dataset & Educational Tools
* **`jerusalem_givat_ram_transit.json`**: Real GTFS dataset containing 10 bus stops around Givat Ram (Safra Main Entrance, Life Sciences, Zweig, Hi-Tech Village, etc.) and 12 real lines.
* **`visualize_bus_quick_sort.c`**: Standalone C program printing visual pointer traces of the quick sort algorithm.

---

## Testing & Test Coverage

### Python Automated Test Suite (`pytest`)
The test suite in `test_bus_binding.py` comprises **16 test cases** divided into three testing tiers:

#### Tier 1: Functional Sorting Correctness
* `test_sort_by_distance`: Validates ascending order by distance ($120\text{m} \rightarrow 180\text{m} \rightarrow 280\text{m} \rightarrow 350\text{m}$).
* `test_sort_by_duration`: Validates ascending order by duration ($18\text{m} \rightarrow 22\text{m} \rightarrow 24\text{m} \rightarrow 32\text{m}$).
* `test_sort_by_frequency`: Validates ascending order by frequency ($6\text{m} \rightarrow 8\text{m} \rightarrow 10\text{m} \rightarrow 12\text{m}$).
* `test_data_preservation`: Verifies that no elements are dropped or duplicated during C sorting.

#### Tier 2: Structural & Partition Edge Cases
* `test_edge_case_empty_list`: Empty input `[]` returns `[]` safely without invoking C pointers.
* `test_edge_case_single_element`: Single-item list returns immediately.
* `test_edge_case_two_elements_reversed`: Minimal reversal partition `[b, a] -> [a, b]`.
* `test_edge_case_already_sorted`: Input is already ordered; ensures quick sort performs zero unnecessary swaps.
* `test_edge_case_reverse_sorted`: Strictly descending input (worst-case partition scenario).
* `test_edge_case_identical_values_ties`: Multiple lines with identical keys (e.g., three lines with 25-minute durations).

#### Tier 3: Type Safety & Memory Boundary Protection
* `test_edge_case_invalid_sort_type`: Sort code not in `(0, 1, 2)` raises `ValueError`.
* `test_edge_case_invalid_bus_name_type`: Non-string name raises `TypeError`.
* `test_edge_case_bus_name_too_long`: Name $\ge 21$ bytes raises `ValueError` before C struct buffer overflow can occur.
* `test_edge_case_float_rejected`: Float metric raises `TypeError`.
* `test_edge_case_boolean_rejected`: Boolean metric raises `TypeError`.
* `test_edge_case_integer_overflow`: Values exceeding signed 32-bit limits ($> 2^{31}-1$) raise `OverflowError`.

### C Standalone Test Suite
The C test harness in `main.c` executes 8 unit tests:
* Tests 1, 3, 5, 7: Sorting verification by Distance, Duration, Frequency, and Name.
* Tests 2, 4, 6, 8: Data preservation verification across each sort mode via `is_equal()`.

---

## How to Run

### 1. Compile C Shared Libraries
Build the position-independent shared libraries required by the Python bindings:
```bash
gcc -shared -fPIC sort_bus_lines.c -o libbus.so
gcc -shared -fPIC bus_cache.c -o libbuscache.so
```

### 2. Run Automated Python Tests
Run using `pytest` or directly with standard Python:
```bash
pytest test_bus_binding.py
# or
python test_bus_binding.py
```

### 3. Run Real-Time Routing Simulation (Part C)
Execute the Moovit-style network fallback simulation:
```bash
python simulate_routing.py
```

### 4. Query Real Givat Ram Transit Data & Benchmark Sorts
Run the transit loader to inspect lines by stop and sort across all criteria:
```bash
python transit_loader.py
```

### 5. Run Memory Pointer Visualization (Part B)
Compile and run the educational pointer trace:
```bash
gcc -Wall -Wextra visualize_bus_quick_sort.c -o visualize_bus_quick_sort.exe
./visualize_bus_quick_sort.exe
```

### 6. Run Native C Exercise 2 Suite
Compile and run the interactive C program:
```bash
gcc -Wall -Wextra main.c sort_bus_lines.c test_bus_lines.c -o sort_lines.exe
./sort_lines.exe test
```

---

## Project Presentation Video

[YouTube link goes here]
