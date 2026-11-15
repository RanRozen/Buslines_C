#include "sort_bus_lines.h"
#include <string.h>
#include <stddef.h>
void bus_bubble_sort(BusLine *start, BusLine *end) {
    if (start == NULL || end == NULL || start >= end) {
        return;
    }
    for (BusLine *last = end; last > start; last--)
    {
        for (BusLine *ptr = start; ptr < last; ptr++)
        {
            if (strcmp(ptr->name, (ptr + 1)->name) > 0)
            {
                BusLine temp = *ptr;
                *ptr = *(ptr + 1);
                *(ptr + 1) = temp;
            }
        }
    }
}
BusLine *partition(BusLine *start, BusLine *end,
                   SortType sort_type)
{
    BusLine *pivot = end;
    BusLine *i = start;
    for (BusLine *j = start; j < pivot; j++) {
        int small_temp = 0;
        if (sort_type == DISTANCE) {
            small_temp = j->distance < pivot->distance;
        }
        else if (sort_type == DURATION)
        {
         small_temp = j->duration < pivot->duration;
        }
        else if (sort_type == FREQUENCY) {
            small_temp = j->frequency < pivot->frequency;
        }

        //swap when curr val is smaller than the pivot
        if (small_temp) {
            BusLine temp = *i;
            *i = *j;
            *j = temp;
            i++;
        }
    }
    //place pivot to its final position
    BusLine temp = *i;
    *i = *pivot;
    *pivot = temp;
    return i;
}

void bus_quick_sort (BusLine *start, BusLine *end, SortType sort_type) {
    if (start == NULL || end == NULL || start >= end) {
        return;
    }
    BusLine *pivot = partition(start, end, sort_type);
    if (pivot > start) {
        bus_quick_sort(start, pivot - 1, sort_type);
    }
    if (pivot < end) {
        bus_quick_sort(pivot + 1, end, sort_type);
    }
}







