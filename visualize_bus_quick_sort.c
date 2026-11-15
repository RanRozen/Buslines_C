/*
 * Educational text trace of the pointer steps in bus_quick_sort and partition.
 * This file is standalone. It does not include, call, or replace sort_bus_lines.c
 * or sort_bus_lines.h.
 *
 * Cell uses the same field layout as BusLine, so sizeof(Cell) is the stride of a
 * real BusLine pointer. Addresses are fake: 0x1000 + index * sizeof(Cell).
 * A negative index means NULL or an empty range, and no address is computed for it.
 */

#include <stdio.h>
#include <string.h>

#define CELL_COUNT 3
#define NAME_LEN 21
#define FAKE_BASE 0x1000u
#define NULL_PTR (-1)

typedef struct Cell {
    char name[NAME_LEN];
    int distance;
    int duration;
    int frequency;
} Cell;

static Cell g_cells[CELL_COUNT];
static int g_step = 1;

static void set_cell(int index, const char *name, int distance)
{
    memset(g_cells[index].name, 0, sizeof(g_cells[index].name));
    strncpy(g_cells[index].name, name, sizeof(g_cells[index].name) - 1);
    g_cells[index].distance = distance;
    g_cells[index].duration = 0;
    g_cells[index].frequency = 0;
}

static void load_story(void)
{
    set_cell(0, "Dan", 30);
    set_cell(1, "Alice", 10);
    set_cell(2, "Charlie", 20);
}

static void load_all_smaller(void)
{
    set_cell(0, "Dan", 1);
    set_cell(1, "Alice", 2);
    set_cell(2, "Charlie", 9);
}

static int valid_cell(int index)
{
    return index >= 0 && index < CELL_COUNT;
}

static const char *pointer_text(int index, char *buffer, size_t size)
{
    unsigned address;

    if (!valid_cell(index)) {
        snprintf(buffer, size, "NULL");
        return buffer;
    }
    address = FAKE_BASE + (unsigned)index * (unsigned)sizeof(Cell);
    snprintf(buffer, size, "0x%04X", address);
    return buffer;
}

static void print_rule(void)
{
    printf("------------------------------------------------------------\n");
}

static void print_cells(int start, int end, int pivot, int i, int j,
                        int show_start, int show_end, int show_pivot,
                        int show_i, int show_j)
{
    int active = valid_cell(start) && valid_cell(end) && start <= end;
    int index;
    char address[16];

    printf("  range    index  address  name      distance  pointers\n");
    for (index = 0; index < CELL_COUNT; index++) {
        int inside = active && index >= start && index <= end;

        pointer_text(index, address, sizeof(address));
        printf("  %-8s [%d]    %s   %-8s  %-8d ",
               inside ? "IN" : "outside",
               index, address, g_cells[index].name, g_cells[index].distance);
        if (show_start && index == start) {
            printf("start ");
        }
        if (show_end && index == end) {
            printf("end ");
        }
        if (show_pivot && index == pivot) {
            printf("pivot ");
        }
        if (show_i && index == i) {
            printf("i ");
        }
        if (show_j && index == j) {
            printf("j ");
        }
        printf("\n");
    }
    if (start < 0 || end < 0) {
        printf("  active range: NULL. No address was computed for an invalid pointer.\n");
    } else if (end < start) {
        printf("  active range: empty. start is after end, so no cell is inside this call.\n");
    }
}

static void show_step(const char *title, int start, int end, int pivot, int i, int j,
                      int show_start, int show_end, int show_pivot,
                      int show_i, int show_j)
{
    print_rule();
    printf("%d. %s\n", g_step, title);
    g_step++;
    print_cells(start, end, pivot, i, j, show_start, show_end, show_pivot, show_i, show_j);
}

static void swap_cells(int left, int right)
{
    Cell temp;
    char left_address[16];
    char right_address[16];

    pointer_text(left, left_address, sizeof(left_address));
    pointer_text(right, right_address, sizeof(right_address));
    if (left == right) {
        printf("  no swap: both pointers are %s, so the cell stays in place\n",
               left_address);
        return;
    }

    printf("  swap cells: %s (%s) <-> %s (%s)\n",
           valid_cell(left) ? g_cells[left].name : "invalid", left_address,
           valid_cell(right) ? g_cells[right].name : "invalid", right_address);
    temp = g_cells[left];
    g_cells[left] = g_cells[right];
    g_cells[right] = temp;
}

static int partition_trace(int start, int end)
{
    int pivot = end;
    int i = start;
    int j;
    char pivot_address[16];
    char i_address[16];
    char j_address[16];
    char next_address[16];

    show_step("partition: pivot = end, i = start",
              start, end, pivot, i, start, 1, 1, 1, 1, 0);
    pointer_text(pivot, pivot_address, sizeof(pivot_address));
    pointer_text(i, i_address, sizeof(i_address));
    printf("  pivot = end = %s, the last cell in the inclusive range\n", pivot_address);
    printf("  i = start = %s, the next slot for a smaller key\n", i_address);

    for (j = start; j < pivot; j++) {
        int smaller = g_cells[j].distance < g_cells[pivot].distance;

        show_step("partition: examine j",
                  start, end, pivot, i, j, 1, 1, 1, 1, 1);
        pointer_text(j, j_address, sizeof(j_address));
        pointer_text(pivot, pivot_address, sizeof(pivot_address));
        printf("  j < pivot? %s < %s -> true\n", j_address, pivot_address);
        printf("  compare: j->distance %d < pivot->distance %d -> %s\n",
               g_cells[j].distance, g_cells[pivot].distance,
               smaller ? "true" : "false");
        if (smaller) {
            printf("  smaller than pivot, so the next step is swap *i with *j, then i++\n");
            swap_cells(i, j);
            i++;
            pointer_text(i, i_address, sizeof(i_address));
            printf("  i++ -> %s (+1 BusLine, +%u bytes)\n",
                   i_address, (unsigned)sizeof(Cell));
            print_cells(start, end, pivot, i, j, 1, 1, 1, 1, 1);
        } else {
            pointer_text(i, i_address, sizeof(i_address));
            printf("  not smaller, so i stays at %s\n", i_address);
        }
        pointer_text(j + 1, next_address, sizeof(next_address));
        printf("  j++ -> %s (+1 BusLine, +%u bytes)\n",
               next_address, (unsigned)sizeof(Cell));
    }

    show_step("partition: loop ended because j == pivot",
              start, end, pivot, i, pivot, 1, 1, 1, 1, 1);
    pointer_text(pivot, pivot_address, sizeof(pivot_address));
    printf("  j < pivot? %s < %s -> false\n", pivot_address, pivot_address);
    if (i == pivot) {
        pointer_text(i, i_address, sizeof(i_address));
        printf("  i and pivot are the same address %s. No swap is performed.\n", i_address);
        printf("  The pivot value is still stored at that address.\n");
        printf("  return i = %s.\n", i_address);
    } else {
        printf("  final swap: *i <-> *pivot. Until this swap, pivot still addresses the old end.\n");
        swap_cells(i, pivot);
        print_cells(start, end, pivot, i, i, 1, 1, 1, 1, 0);
        pointer_text(i, i_address, sizeof(i_address));
        pointer_text(pivot, pivot_address, sizeof(pivot_address));
        printf("  return i = %s. That returned pointer is the pivot value's final cell.\n",
               i_address);
        printf("  The local pivot variable still holds %s, which no longer stores the pivot value.\n",
               pivot_address);
    }
    return i;
}

static void quick_sort_trace(int start, int end, int depth)
{
    int pivot;
    char start_address[16];
    char end_address[16];
    char pivot_address[16];
    char neighbor[16];
    const char *title;

    if (start < 0 || end < 0) {
        title = "bus_quick_sort: NULL pointer, return before address math";
        show_step(title, start, end, NULL_PTR, NULL_PTR, NULL_PTR, 0, 0, 0, 0, 0);
        printf("  start is %s\n", start < 0 ? "NULL" : "a valid cell");
        printf("  end is %s\n", end < 0 ? "NULL" : "a valid cell");
        printf("  The original function sees a NULL pointer and returns.\n");
        printf("  No negative index is converted to an address.\n");
        return;
    }

    pointer_text(start, start_address, sizeof(start_address));
    pointer_text(end, end_address, sizeof(end_address));
    if (start > end) {
        show_step("bus_quick_sort: empty range, start is after end",
                  start, end, end, start, start, 1, 1, 0, 0, 0);
        printf("  start > end? %s > %s -> true, the inclusive range is empty. Stop.\n",
               start_address, end_address);
        return;
    }
    title = depth == 0 ? "bus_quick_sort: enter the full range" :
                         "bus_quick_sort: enter a recursive range";
    show_step(title, start, end, end, start, start, 1, 1, 0, 0, 0);
    if (start == end) {
        printf("  start >= end? %s >= %s -> true, this call has one cell. Stop.\n",
               start_address, end_address);
        return;
    }
    printf("  start >= end? %s >= %s -> false, partition this range\n",
           start_address, end_address);

    pivot = partition_trace(start, end);

    show_step("bus_quick_sort: partition returned the final pivot cell",
              start, end, pivot, pivot, pivot, 1, 1, 1, 0, 0);
    pointer_text(pivot, pivot_address, sizeof(pivot_address));
    pointer_text(start, start_address, sizeof(start_address));
    printf("  pivot > start? %s > %s -> %s\n",
           pivot_address, start_address, pivot > start ? "true" : "false");
    if (pivot > start) {
        pointer_text(pivot - 1, neighbor, sizeof(neighbor));
        printf("  left range: start stays %s, end becomes pivot - 1 = %s\n",
               start_address, neighbor);
        quick_sort_trace(start, pivot - 1, depth + 1);
        show_step("bus_quick_sort: returned from the left recursive call",
                  start, end, pivot, pivot, pivot, 1, 1, 1, 0, 0);
        pointer_text(pivot, pivot_address, sizeof(pivot_address));
        pointer_text(start, start_address, sizeof(start_address));
        pointer_text(end, end_address, sizeof(end_address));
        printf("  caller range is [%s, %s] again, and pivot is still %s\n",
               start_address, end_address, pivot_address);
    } else {
        printf("  no cell before the pivot, so the left call is skipped\n");
    }

    pointer_text(pivot, pivot_address, sizeof(pivot_address));
    pointer_text(end, end_address, sizeof(end_address));
    printf("  pivot < end? %s < %s -> %s\n",
           pivot_address, end_address, pivot < end ? "true" : "false");
    if (pivot < end) {
        pointer_text(pivot + 1, neighbor, sizeof(neighbor));
        printf("  right range: start becomes pivot + 1 = %s, end stays %s\n",
               neighbor, end_address);
        quick_sort_trace(pivot + 1, end, depth + 1);
        show_step("bus_quick_sort: returned from the right recursive call",
                  start, end, pivot, pivot, pivot, 1, 1, 1, 0, 0);
        pointer_text(start, start_address, sizeof(start_address));
        pointer_text(end, end_address, sizeof(end_address));
        pointer_text(pivot, pivot_address, sizeof(pivot_address));
        printf("  caller range is [%s, %s] again, and pivot is still %s\n",
               start_address, end_address, pivot_address);
    } else {
        printf("  no cell after the pivot, so the right call is skipped\n");
    }
}

static void print_final(void)
{
    print_rule();
    printf("Final order by distance:\n");
    print_cells(0, CELL_COUNT - 1, NULL_PTR, NULL_PTR, NULL_PTR, 0, 0, 0, 0, 0);
}

int main(void)
{
    printf("Educational pointer trace for bus_quick_sort and partition\n");
    printf("Fake address of cell k: 0x1000 + k * sizeof(Cell)\n");
    printf("sizeof(Cell) = %u bytes, matching the BusLine field layout.\n",
           (unsigned)sizeof(Cell));
    printf("This program does not modify sort_bus_lines.c or sort_bus_lines.h.\n");

    printf("\nScenario 1: Dan, Alice, Charlie by distance\n");
    g_step = 1;
    load_story();
    quick_sort_trace(0, CELL_COUNT - 1, 0);
    print_final();

    printf("\nScenario 2: NULL end. A negative index must not become an address.\n");
    g_step = 1;
    load_story();
    quick_sort_trace(0, NULL_PTR, 0);

    printf("\nScenario 3: empty range, start is after end.\n");
    g_step = 1;
    load_story();
    quick_sort_trace(1, 0, 0);

    printf("\nScenario 4: every key before the pivot is smaller, so i meets j and then meets pivot.\n");
    g_step = 1;
    load_all_smaller();
    quick_sort_trace(0, CELL_COUNT - 1, 0);
    print_final();
    return 0;
}
