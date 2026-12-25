/* SPDX-License-Identifier: Apache-2.0 */
#include "snapshot.h"
#include <windows.h>
/* psapi.h requires the Windows declarations above. */
#include <psapi.h>

static LARGE_INTEGER frequency;

static uint64_t now(void)
{
    LARGE_INTEGER t;
    CHECK(QueryPerformanceCounter(&t));
    return (uint64_t)(t.QuadPart / frequency.QuadPart) * 1000000000 +
           (uint64_t)(t.QuadPart % frequency.QuadPart) * 1000000000 / frequency.QuadPart;
}

static long faults(void)
{
    PROCESS_MEMORY_COUNTERS counters;
    CHECK(GetProcessMemoryInfo(GetCurrentProcess(), &counters, sizeof(counters)));
    return (long)counters.PageFaultCount;
}

UINT __real_GetWriteWatch(DWORD, void *, SIZE_T, void **, ULONG_PTR *, DWORD *);
UINT __wrap_GetWriteWatch(DWORD, void *, SIZE_T, void **, ULONG_PTR *, DWORD *);

UINT __wrap_GetWriteWatch(DWORD flags, void *base, SIZE_T length, void **pages, ULONG_PTR *count,
                          DWORD *step)
{
    size_t i;
    if (!reference)
        return __real_GetWriteWatch(flags, base, length, pages, count, step);
    CHECK(*count == length / PAGE);
    *step = PAGE;
    for (i = 0; i < *count; ++i)
        pages[i] = (uint8_t *)base + i * PAGE;
    return 0;
}

int main(void)
{
    SYSTEM_INFO info;
    GetSystemInfo(&info);
    CHECK(info.dwPageSize == PAGE && QueryPerformanceFrequency(&frequency));
    return run_workloads();
}
