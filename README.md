# Bonus exercise: bus-line sorting and real-time routing

## Exercise implementation

All three parts of the exercise are complete.

Part A binds the original C sort to Python with `ctypes`. The `BusLine` structure and the sort-type constants match the header, and the sort itself runs inside `libbus.so`.

Part B is a text memory visualization. The program simulates pointer movement inside `bus_quick_sort` and `partition` without changing the original sort code.

Part C is the bonus: a real-time routing system that combines the C cache with a sort by trip duration.

## Extensions

The bonus simulates a Moovit-style system for lines that stop at Givat Ram. Each run tries to fetch a live timetable. A successful response is stored in the C cache. When the network drops, the program prints a warning and falls back to the last snapshot kept in memory. A rejected update does not erase that snapshot.

The active list, whether it came from the network or from the cache, is passed to `quick_sort` with the sort type `DURATION`. The recommended route is printed by trip duration, shortest first.

## Code structure

`sort_bus_lines.h` defines `BusLine`, the sort type, and the sort function signatures.

`sort_bus_lines.c` implements `bus_quick_sort` and `partition`. This is the original sort.

`bus_cache.h` and `bus_cache.c` manage a fixed-size cache. `init_cache` clears it, `update_cache_from_network` replaces the snapshot only when the input is valid, and `get_cached_buses` returns the saved snapshot.

`visualize_bus_quick_sort_2.c` is a separate learning tool. It prints a memory diagram of `start`, `end`, `pivot`, `i`, and `j`, and it also handles an empty range and a `NULL` pointer.

`bus_binding.py` loads `libbus.so` and exposes `quick_sort` to Python.

`cache_binding.py` loads `libbuscache.so` and exposes the cache operations.

`simulate_routing.py` is the run script: a mock network fetch, a cache fallback, a duration sort, and the printed route.

## How to run

Run these commands from the project directory.

Build the sort library:

```bash
gcc -shared -fPIC sort_bus_lines.c -o libbus.so
```

Build the cache library:

```bash
gcc -shared -fPIC bus_cache.c -o libbuscache.so
```

Run the simulation:

```bash
python simulate_routing.py
```

Build and run the visualization on its own:

```bash
gcc -Wall -Wextra -o visualize_bus_quick_sort_2 visualize_bus_quick_sort_2.c
./visualize_bus_quick_sort_2
```

## Git link

[Git link goes here]

## Video link

[YouTube link goes here]
