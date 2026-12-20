/* SPDX-License-Identifier: Apache-2.0 */

#include "crust0.h"
#include <stdio.h>
#include <stdlib.h>

/* The single process runs one flow measurement. Keep output outside the timed intervals. */
typedef struct {
    size_t requests;
    size_t bytes;
    size_t lookups;
} Counts;

static Counts totals;
static Counts snapshots[6];
static size_t index_next;

void *__real_crust_try_alloc(CrustContext *context, size_t size, size_t alignment);
void *__real_crust_map_get(const CrustMap *map, uintptr_t key);
uint64_t __real_ownership_clock_ns(void);
void *__wrap_crust_try_alloc(CrustContext *context, size_t size, size_t alignment);
void *__wrap_crust_map_get(const CrustMap *map, uintptr_t key);
uint64_t __wrap_ownership_clock_ns(void);

void *__wrap_crust_try_alloc(CrustContext *context, size_t size, size_t alignment)
{
    ++totals.requests;
    totals.bytes += size;
    return __real_crust_try_alloc(context, size, alignment);
}

void *__wrap_crust_map_get(const CrustMap *map, uintptr_t key)
{
    ++totals.lookups;
    return __real_crust_map_get(map, key);
}

uint64_t __wrap_ownership_clock_ns(void)
{
    size_t i;
    uint64_t now = __real_ownership_clock_ns();
    if (index_next >= sizeof(snapshots) / sizeof(*snapshots))
        abort();
    snapshots[index_next++] = totals;
    if (index_next == sizeof(snapshots) / sizeof(*snapshots)) {
        for (i = 1; i < index_next; ++i) {
            printf("%zu %zu %zu\n", snapshots[i].requests - snapshots[i - 1].requests,
                   snapshots[i].bytes - snapshots[i - 1].bytes,
                   snapshots[i].lookups - snapshots[i - 1].lookups);
        }
    }
    return now;
}
