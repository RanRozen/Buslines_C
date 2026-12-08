/*
 * Educational text trace of the pointer steps in bus_bubble_sort.
 * This file is standalone. It does not include, call, or replace sort_bus_lines.c
 * or sort_bus_lines.h.
 *
 * Cell uses the same field layout as BusLine, so sizeof(Cell) is the stride of a
 * real BusLine pointer. Fake addresses are computed as:
 *   0x1000 + (ptr - g_cells) * sizeof(Cell)
 *
 * Pointer semantics strictly match sort_bus_lines.c:
 * - end is INCLUSIVE (points to the last valid BusLine cell).
 * - Guard `start == NULL || end == NULL || start >= end` matches line 5 of
 *   sort_bus_lines.c verbatim.
 * - Outer loop pointer `last` starts at `end` and decrements while `last > start`.
 * - Inner loop pointer `ptr` starts at `start` and increments while `ptr < last`,
 *   comparing `ptr->name` with `(ptr + 1)->name` via `strcmp`.
 * - All sorting and inspection logic uses pointer arithmetic only (no [] indexing).
 */

#include <stddef.h>
#include <stdio.h>
#include <string.h>

#define CELL_COUNT 3
#define NAME_LEN 21
#define FAKE_BASE 0x1000u

typedef struct Cell {
    char name[NAME_LEN];
    int distance;
    int duration;
    int frequency;
} Cell;

static Cell g_cells[CELL_COUNT];
static int g_step = 1;

static void set_cell(Cell *cell, const char *name,
                     int distance, int duration, int frequency)
{
    memset(cell->name, 0, sizeof(cell->name));
    strncpy(cell->name, name, sizeof(cell->name) - 1);
    cell->distance = distance;
    cell->duration = duration;
    cell->frequency = frequency;
}

static void load_unsorted(void)
{
    set_cell(g_cells + 0, "dan", 300, 25, 15);
    set_cell(g_cells + 1, "alice", 100, 15, 10);
    set_cell(g_cells + 2, "charlie", 200, 20, 12);
}

static void load_already_sorted(void)
{
    set_cell(g_cells + 0, "alice", 100, 15, 10);
    set_cell(g_cells + 1, "charlie", 200, 20, 12);
    set_cell(g_cells + 2, "dan", 300, 25, 15);
}

static int valid_cell_ptr(const Cell *p)
{
    return p != NULL && p >= g_cells && p < g_cells + CELL_COUNT;
}

static const char *pointer_text(const Cell *p, char *buffer, size_t size)
{
    unsigned offset;
    unsigned address;

    if (!valid_cell_ptr(p)) {
        snprintf(buffer, size, "NULL");
        return buffer;
    }
    offset = (unsigned)(p - g_cells);
    address = FAKE_BASE + offset * (unsigned)sizeof(Cell);
    snprintf(buffer, size, "0x%04X", address);
    return buffer;
}

static void print_rule(void)
{
    printf("------------------------------------------------------------\n");
}

static void print_array_summary(const char *label)
{
    const Cell *cur;

    printf("  %s: [", label);
    for (cur = g_cells; cur < g_cells + CELL_COUNT; cur++) {
        if (cur > g_cells) {
            printf(", ");
        }
        printf("%s", cur->name);
    }
    printf("]\n");
}

static void print_cells(const Cell *start, const Cell *end,
                        const Cell *last, const Cell *ptr, const Cell *next_ptr,
                        int show_start, int show_end,
                        int show_last, int show_ptr, int show_next)
{
    int active = valid_cell_ptr(start) && valid_cell_ptr(end) && start <= end;
    const Cell *cur;
    char address[16];

    printf("  range    index  address  name      dist   dur  freq  pointers\n");
    for (cur = g_cells; cur < g_cells + CELL_COUNT; cur++) {
        int inside = active && cur >= start && cur <= end;
        unsigned index = (unsigned)(cur - g_cells);

        pointer_text(cur, address, sizeof(address));
        printf("  %-8s [%u]    %s   %-8s  %-5d  %-3d  %-4d  ",
               inside ? "IN" : "outside",
               index, address, cur->name, cur->distance, cur->duration, cur->frequency);
        if (show_start && cur == start) {
            printf("start ");
        }
        if (show_end && cur == end) {
            printf("end ");
        }
        if (show_last && cur == last) {
            printf("last ");
        }
        if (show_ptr && cur == ptr) {
            printf("ptr ");
        }
        if (show_next && cur == next_ptr) {
            printf("ptr+1 ");
        }
        printf("\n");
    }

    if (start == NULL || end == NULL) {
        printf("  active range: NULL. Original bus_bubble_sort returns before pointer math.\n");
    } else if (start > end) {
        printf("  active range: empty (start > end). Original bus_bubble_sort returns immediately.\n");
    } else if (start == end) {
        printf("  active range: single cell (start == end). Original bus_bubble_sort returns immediately.\n");
    }
}

static void show_step(const char *title,
                      const Cell *start, const Cell *end,
                      const Cell *last, const Cell *ptr, const Cell *next_ptr,
                      int show_start, int show_end,
                      int show_last, int show_ptr, int show_next)
{
    print_rule();
    printf("%d. %s\n", g_step, title);
    g_step++;
    print_cells(start, end, last, ptr, next_ptr,
                show_start, show_end, show_last, show_ptr, show_next);
}

static void swap_cells(Cell *left, Cell *right)
{
    Cell temp;
    char left_address[16];
    char right_address[16];

    pointer_text(left, left_address, sizeof(left_address));
    pointer_text(right, right_address, sizeof(right_address));

    printf("  swap *ptr <-> *(ptr + 1): \"%s\" (%s) <-> \"%s\" (%s)\n",
           left->name, left_address, right->name, right_address);
    temp = *left;
    *left = *right;
    *right = temp;
}

static void bubble_sort_trace(Cell *start, Cell *end)
{
    Cell *last;
    Cell *ptr;
    char start_address[16];
    char end_address[16];
    char last_address[16];
    char ptr_address[16];
    char next_address[16];
    int pass = 1;

    /* Matches sort_bus_lines.c line 5 verbatim:
     * if (start == NULL || end == NULL || start >= end) { return; }
     */
    if (start == NULL || end == NULL) {
        show_step("bus_bubble_sort: NULL pointer guard (matches sort_bus_lines.c line 5)",
                  start, end, NULL, NULL, NULL,
                  start != NULL, end != NULL, 0, 0, 0);
        printf("  start == NULL? %s | end == NULL? %s\n",
               start == NULL ? "true" : "false",
               end == NULL ? "true" : "false");
        printf("  Result: return immediately before dereferencing or computing pointer offsets.\n");
        return;
    }

    pointer_text(start, start_address, sizeof(start_address));
    pointer_text(end, end_address, sizeof(end_address));

    if (start >= end) {
        show_step("bus_bubble_sort: base case start >= end (matches sort_bus_lines.c line 5)",
                  start, end, NULL, NULL, NULL, 1, 1, 0, 0, 0);
        printf("  start >= end? %s >= %s -> true. Nothing to sort; return.\n",
               start_address, end_address);
        return;
    }

    show_step("bus_bubble_sort: enter inclusive range [start, end]",
              start, end, NULL, NULL, NULL, 1, 1, 0, 0, 0);
    printf("  start = %s, end = %s (inclusive last BusLine cell)\n",
           start_address, end_address);
    printf("  start >= end? %s >= %s -> false, begin outer loop (last = end)\n",
           start_address, end_address);

    for (last = end; last > start; last--) {
        pointer_text(last, last_address, sizeof(last_address));
        printf("\n=== Outer pass %d: last = %s (last > start: %s > %s -> true) ===\n",
               pass, last_address, last_address, start_address);

        for (ptr = start; ptr < last; ptr++) {
            Cell *next_ptr = ptr + 1;
            int cmp = strcmp(ptr->name, next_ptr->name);

            show_step("inner loop: compare ptr->name with (ptr + 1)->name",
                      start, end, last, ptr, next_ptr, 1, 1, 1, 1, 1);

            pointer_text(ptr, ptr_address, sizeof(ptr_address));
            pointer_text(next_ptr, next_address, sizeof(next_address));
            pointer_text(last, last_address, sizeof(last_address));

            printf("  ptr < last? %s < %s -> true\n", ptr_address, last_address);
            printf("  ptr + 1 = %s (+1 BusLine, +%u bytes from ptr)\n",
                   next_address, (unsigned)sizeof(Cell));
            printf("  compare: strcmp(\"%s\", \"%s\") = %d -> %s\n",
                   ptr->name, next_ptr->name, cmp,
                   cmp > 0 ? "> 0 (triggers swap)" : "<= 0 (no swap)");

            if (cmp > 0) {
                print_array_summary("Array before swap");
                swap_cells(ptr, next_ptr);
                print_cells(start, end, last, ptr, next_ptr, 1, 1, 1, 1, 1);
                print_array_summary("Array after swap ");
            } else {
                print_array_summary("Array unchanged  ");
            }

            pointer_text(ptr + 1, next_address, sizeof(next_address));
            printf("  ptr++ -> %s (+1 BusLine, +%u bytes)\n",
                   next_address, (unsigned)sizeof(Cell));
        }

        pointer_text(last, last_address, sizeof(last_address));
        printf("\n  Inner loop ended because ptr == last (%s). Cell at %s (\"%s\") is now in final position.\n",
               last_address, last_address, last->name);
        pointer_text(last - 1, next_address, sizeof(next_address));
        printf("  last-- -> %s (-1 BusLine, -%u bytes)\n",
               next_address, (unsigned)sizeof(Cell));
        pass++;
    }

    show_step("bus_bubble_sort: outer loop ended because last == start",
              start, end, start, NULL, NULL, 1, 1, 1, 0, 0);
    printf("  last > start? %s > %s -> false. Sorting complete.\n",
           start_address, start_address);
    print_array_summary("Final sorted array");
}

int main(void)
{
    printf("Educational pointer trace for bus_bubble_sort\n");
    printf("Fake address of cell k: 0x1000 + k * sizeof(Cell)\n");
    printf("sizeof(Cell) = %u bytes, matching the BusLine field layout.\n",
           (unsigned)sizeof(Cell));
    printf("Pointer logic matches sort_bus_lines.c (inclusive end, pointer arithmetic only).\n");
    printf("This program does not modify sort_bus_lines.c or sort_bus_lines.h.\n");

    printf("\nScenario 1: Unsorted names [\"dan\", \"alice\", \"charlie\"]\n");
    g_step = 1;
    load_unsorted();
    bubble_sort_trace(g_cells, g_cells + (CELL_COUNT - 1));

    printf("\nScenario 2: Already sorted names [\"alice\", \"charlie\", \"dan\"]\n");
    g_step = 1;
    load_already_sorted();
    bubble_sort_trace(g_cells, g_cells + (CELL_COUNT - 1));

    printf("\nScenario 3: NULL end pointer (tests original line 5 guard)\n");
    g_step = 1;
    load_unsorted();
    bubble_sort_trace(g_cells, NULL);

    printf("\nScenario 4: Single-cell range (start == end)\n");
    g_step = 1;
    load_unsorted();
    bubble_sort_trace(g_cells, g_cells);

    printf("\nScenario 5: Empty range (start > end)\n");
    g_step = 1;
    load_unsorted();
    bubble_sort_trace(g_cells + 1, g_cells);

    return 0;
}
