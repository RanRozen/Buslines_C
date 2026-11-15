#include "bus_cache.h"

#include <string.h>

static BusCacheEntry g_entries[BUS_CACHE_CAPACITY];
static int g_count;
static int g_initialized;

static int copy_entry(BusCacheEntry *destination, const BusCacheEntry *source)
{
    size_t length = 0;

    while (length < BUS_NAME_LEN && source->name[length] != '\0') {
        length++;
    }
    if (length == 0 || length == BUS_NAME_LEN) {
        return 0;
    }

    memset(destination, 0, sizeof(*destination));
    memcpy(destination->name, source->name, length);
    destination->distance = source->distance;
    destination->duration = source->duration;
    destination->frequency = source->frequency;
    return 1;
}

void init_cache(void)
{
    memset(g_entries, 0, sizeof(g_entries));
    g_count = 0;
    g_initialized = 1;
}

int update_cache_from_network(const BusCacheEntry *lines, int count)
{
    BusCacheEntry fresh[BUS_CACHE_CAPACITY];
    int index;

    if (!g_initialized || count < 0 || count > BUS_CACHE_CAPACITY) {
        return -1;
    }
    if (count > 0 && lines == NULL) {
        return -1;
    }

    memset(fresh, 0, sizeof(fresh));
    for (index = 0; index < count; index++) {
        if (!copy_entry(&fresh[index], &lines[index])) {
            return -1;
        }
    }

    memcpy(g_entries, fresh, sizeof(g_entries));
    g_count = count;
    return 0;
}

const BusCacheEntry *get_cached_buses(int *count)
{
    if (count == NULL) {
        return NULL;
    }
    if (!g_initialized) {
        *count = 0;
        return NULL;
    }

    *count = g_count;
    return g_entries;
}
