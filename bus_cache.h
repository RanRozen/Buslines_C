#ifndef BUS_CACHE_H
#define BUS_CACHE_H

#define BUS_NAME_LEN 21
#define BUS_CACHE_CAPACITY 64

/*
 * One cached bus. The name is always NUL-terminated.
 * The layout is fixed so a later ctypes binding can mirror it directly.
 */
typedef struct BusCacheEntry {
    char name[BUS_NAME_LEN];
    int distance;
    int duration;
    int frequency;
} BusCacheEntry;

/* Clear the cache. Call this before any update or read. */
void init_cache(void);

/*
 * Replace the cache with a network snapshot.
 * Returns 0 when the snapshot is stored.
 * Returns -1 when the snapshot is rejected. The previous entries stay in place.
 * A snapshot is rejected when the cache was not initialized, count is out of
 * range, lines is NULL while count is positive, or any name is empty or not
 * NUL-terminated inside BUS_NAME_LEN.
 * count 0 stores an empty snapshot and is success.
 */
int update_cache_from_network(const BusCacheEntry *lines, int count);

/*
 * Point count at the number of cached entries and return them.
 * The pointer stays valid until the next init_cache or successful update.
 * Returns NULL and writes 0 when count itself is NULL, or the cache is not
 * initialized. An initialized empty cache returns the internal array and
 * writes 0, so the caller can tell "empty" from "not initialized".
 */
const BusCacheEntry *get_cached_buses(int *count);

#endif
