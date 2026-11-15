#include "sort_bus_lines.h"
#include "test_bus_lines.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define MAX_INPUT_LEN 61
#define MAX_DISTANCE 1000
#define MIN_DURATION 10
#define MAX_DURATION 100
#define MIN_FREQ 1
#define MAX_FREQ 50
#define NUM_TESTS 4
#define EXPECTED_FIELDS 4

int get_num_lines(void)
{
    char input[MAX_INPUT_LEN];
    int num_lines = 0;
    while (num_lines <= 0)
    {
        printf("Enter number of lines. Then enter\n");
        if (fgets(input, sizeof(input), stdin) == NULL)
        {
            return -1;
        }
        if (sscanf(input, "%d", &num_lines) != 1)
        {
            num_lines = 0;
        }
        if (num_lines <= 0)
        {
            printf("Error: number of lines must be positive\n");
        }
    }
    return num_lines;
}

int is_valid_line(const char *name, int dist, int dur, int freq)
{
    for (int j = 0; name[j] != '\0'; j++)
    {
        if (!((name[j] >= 'a' && name[j] <= 'z') ||
              (name[j] >= '0' && name[j] <= '9')))
        {
            printf("Error: bus name should contain only digits and small chars\n");
            return 0;
        }
    }
    if (dist < 0 || dist > MAX_DISTANCE)
    {
        printf("Error: distance must be between 0 and 1000\n");
        return 0;
    }
    if (dur < MIN_DURATION || dur > MAX_DURATION)
    {
        printf("Error: duration must be between 10 and 100\n");
        return 0;
    }
    if (freq < MIN_FREQ || freq > MAX_FREQ)
    {
        printf("Error: frequency must be between 1 and 50\n");
        return 0;
    }
    return 1;
}

int read_lines_data(BusLine *lines, int num_lines)
{
    char input[MAX_INPUT_LEN];
    int i = 0;
    while (i < num_lines)
    {
        printf("Enter line info. Then enter\n");
        if (fgets(input, sizeof(input), stdin) == NULL)
        {
            return 0;
        }

        char name[NAME_LEN];
        int distance, duration, frequency;
        int results = sscanf(input, "%20[^,],%d,%d,%d",
                             name, &distance, &duration, &frequency);

        if (results != EXPECTED_FIELDS)
        {
            printf("Error: invalid line information\n");
            continue;
        }

        if (!is_valid_line(name, distance, duration, frequency))
        {
            continue;
        }

        strcpy(lines[i].name, name);
        lines[i].distance = distance;
        lines[i].duration = duration;
        lines[i].frequency = frequency;
        i++;
    }
    return 1;
}

void run_tests(BusLine *lines, int num_lines)
{
    BusLine *copy = malloc((size_t)num_lines * sizeof(BusLine));
    if (copy == NULL) return;

    BusLine *end = lines + num_lines - 1, *copy_end = copy + num_lines - 1;

    for (int t = 0; t < NUM_TESTS; t++)
    {
        memcpy(copy, lines, (size_t)num_lines * sizeof(BusLine));
        int sorted = 0;
        const char *s_name = "";

        if (t == 0)      { s_name = "distance"; bus_quick_sort(copy, copy_end, DISTANCE); sorted = is_sorted_by_distance(copy, copy_end); }
        else if (t == 1) { s_name = "duration"; bus_quick_sort(copy, copy_end, DURATION); sorted = is_sorted_by_duration(copy, copy_end); }
        else if (t == 2) { s_name = "frequency"; bus_quick_sort(copy, copy_end, FREQUENCY); sorted = is_sorted_by_frequency(copy, copy_end); }
        else             { s_name = "name"; bus_bubble_sort(copy, copy_end); sorted = is_sorted_by_name(copy, copy_end); }

        printf("TEST %d %s: Sorted by %s\n", (2 * t) + 1, sorted ? "PASSED" : "FAILED", s_name);
        printf("TEST %d %s: Bus names preserved after %s sort\n", (2 * t) + 2, is_equal(copy, copy_end, lines, end) ? "PASSED" : "FAILED", s_name);
    }
    free(copy);
}

void run_sort(BusLine *lines, int num_lines, const char *mode)
{
    BusLine *end = lines + num_lines - 1;
    if (strcmp(mode, "name") == 0)
    {
        bus_bubble_sort(lines, end);
    }
    else if (strcmp(mode, "distance") == 0)
    {
        bus_quick_sort(lines, end, DISTANCE);
    }
    else if (strcmp(mode, "duration") == 0)
    {
        bus_quick_sort(lines, end, DURATION);
    }
    else if (strcmp(mode, "frequency") == 0)
    {
        bus_quick_sort(lines, end, FREQUENCY);
    }

    for (int j = 0; j < num_lines; j++)
    {
        printf("%s,%d,%d,%d\n",
               lines[j].name,
               lines[j].distance,
               lines[j].duration,
               lines[j].frequency);
    }
}

int main(int argc, char *argv[])
{
    if (argc != 2)
    {
        printf("Usage: sort_lines <mode>\n");
        return EXIT_FAILURE;
    }

    if (strcmp(argv[1], "distance") != 0 &&
        strcmp(argv[1], "duration") != 0 &&
        strcmp(argv[1], "frequency") != 0 &&
        strcmp(argv[1], "name") != 0 &&
        strcmp(argv[1], "test") != 0)
    {
        printf("Usage: sort_lines <mode>\n");
        return EXIT_FAILURE;
    }

    int num_lines = get_num_lines();
    if (num_lines <= 0)
    {
        return EXIT_FAILURE;
    }

    BusLine *lines = malloc((size_t)num_lines * sizeof(BusLine));
    if (lines == NULL)
    {
        return EXIT_FAILURE;
    }

    if (!read_lines_data(lines, num_lines))
    {
        free(lines);
        return EXIT_FAILURE;
    }

    if (strcmp(argv[1], "test") == 0)
    {
        run_tests(lines, num_lines);
    }
    else
    {
        run_sort(lines, num_lines, argv[1]);
    }

    free(lines);
    return EXIT_SUCCESS;
}