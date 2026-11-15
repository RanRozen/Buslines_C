#include "test_bus_lines.h"
#include <string.h>

int is_sorted_by_distance(const BusLine *start, const BusLine *end)
{
    for (const BusLine * ptr = start; ptr < end; ptr++)
    {
        if (ptr->distance > (ptr + 1)->distance) {
            return 0;
        }
    }
    return 1;
}



int is_sorted_by_duration(const BusLine *start, const BusLine *end)
{
    for (const BusLine * ptr = start; ptr < end; ptr++)
    {
     if (ptr->duration > (ptr + 1)->duration)
     {
         return 0;
     }
    }
    return 1;
}


int is_sorted_by_frequency(const BusLine *start, const BusLine *end)
{
    for (const BusLine * ptr = start; ptr < end; ptr++)
    {
        if (ptr->frequency > (ptr + 1)->frequency)
        {
            return 0;
        }
    }
    return 1;
}

int is_sorted_by_name(const BusLine *start, const BusLine *end)
{
    for (const BusLine * ptr = start; ptr < end; ptr++) {
        if (strcmp(ptr->name, (ptr + 1)->name) > 0) {
            return 0;
        }
    }
    return 1;
}

int is_equal(const BusLine *start_sorted,
             const BusLine *end_sorted,
             const BusLine *start_original,
             const BusLine *end_original)
{
    //checks if array sizes matches
    if ((end_sorted - start_sorted) != (end_original - start_original))
    {
        return 0;
    }
    //checks group equality
    for (const BusLine *origin = start_original;
     origin <= end_original; origin++)
    {
        int in_group = 0;

        for (const BusLine *k = start_sorted; k <= end_sorted; k++)
        {
            if (strcmp(origin->name, k->name) == 0)
            {
                in_group = 1;
                break;
            }
        }
        if (in_group == 0) {
            return 0;
        }
    }
    return 1;
}
















