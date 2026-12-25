/* SPDX-License-Identifier: Apache-2.0 */
#include "failure.h"
#include <windows.h>

const enum Failure publication_failures[] = {MAP, SEAL, FLUSH, REGISTER_TABLE, NONE};
const enum Failure release_failures[] = {DELETE_TABLE, UNMAP, RETIRE, NONE};
static void *mapping;
static PRUNTIME_FUNCTION registered;
static bool flushed;

void *__real_VirtualAlloc(void *, SIZE_T, DWORD, DWORD);
void *__wrap_VirtualAlloc(void *, SIZE_T, DWORD, DWORD);
BOOL __real_VirtualProtect(void *, SIZE_T, DWORD, DWORD *);
BOOL __wrap_VirtualProtect(void *, SIZE_T, DWORD, DWORD *);
BOOL __real_FlushInstructionCache(HANDLE, const void *, SIZE_T);
BOOL __wrap_FlushInstructionCache(HANDLE, const void *, SIZE_T);
BOOLEAN __real_RtlAddFunctionTable(PRUNTIME_FUNCTION, DWORD, DWORD64);
BOOLEAN __wrap_RtlAddFunctionTable(PRUNTIME_FUNCTION, DWORD, DWORD64);
BOOLEAN __real_RtlDeleteFunctionTable(PRUNTIME_FUNCTION);
BOOLEAN __wrap_RtlDeleteFunctionTable(PRUNTIME_FUNCTION);
BOOL __real_VirtualFree(void *, SIZE_T, DWORD);
BOOL __wrap_VirtualFree(void *, SIZE_T, DWORD);

void *__wrap_VirtualAlloc(void *address, SIZE_T size, DWORD type, DWORD prot)
{
    if (type & MEM_WRITE_WATCH) {
        CHECK(!arena && !address && size == MAPPED_BYTES && prot == PAGE_READWRITE);
        CHECK(type == (MEM_RESERVE | MEM_COMMIT | MEM_WRITE_WATCH));
        if (failure == DATA_MAP)
            return NULL;
        arena = __real_VirtualAlloc(address, size, type, prot);
        return arena;
    }
    CHECK(!mapping && !address && type == (MEM_COMMIT | MEM_RESERVE) && prot == PAGE_READWRITE);
    if (failure == MAP)
        return NULL;
    mapping = __real_VirtualAlloc(address, size, type, prot);
    CHECK(mapping);
    ++maps;
    return mapping;
}

BOOL __wrap_VirtualProtect(void *address, SIZE_T size, DWORD prot, DWORD *old)
{
    CHECK(address == mapping && prot == PAGE_EXECUTE_READ);
    if (failure == SEAL)
        return FALSE;
    CHECK(__real_VirtualProtect(address, size, prot, old) && *old == PAGE_READWRITE);
    return TRUE;
}

BOOL __wrap_FlushInstructionCache(HANDLE process, const void *address, SIZE_T size)
{
    MEMORY_BASIC_INFORMATION info;
    CHECK(VirtualQuery(address, &info, sizeof(info)) == sizeof(info));
    CHECK(info.AllocationBase == mapping && info.Protect == PAGE_EXECUTE_READ);
    if (failure == FLUSH)
        return FALSE;
    CHECK(__real_FlushInstructionCache(process, address, size));
    flushed = true;
    return TRUE;
}

BOOLEAN __wrap_RtlAddFunctionTable(PRUNTIME_FUNCTION table, DWORD count, DWORD64 base)
{
    CHECK(flushed && !registered && count == 1 && base == (DWORD64)mapping);
    if (failure == REGISTER_TABLE || failure == RETIRE)
        return FALSE;
    CHECK(__real_RtlAddFunctionTable(table, count, base));
    registered = table;
    return TRUE;
}

BOOLEAN __wrap_RtlDeleteFunctionTable(PRUNTIME_FUNCTION table)
{
    CHECK(registered == table);
    if (failure == DELETE_TABLE)
        return FALSE;
    CHECK(__real_RtlDeleteFunctionTable(table));
    registered = NULL;
    return TRUE;
}

BOOL __wrap_VirtualFree(void *address, SIZE_T size, DWORD type)
{
    if (address == arena) {
        CHECK(!size && type == MEM_RELEASE);
        if (failure == DATA_UNMAP)
            return FALSE;
        CHECK(__real_VirtualFree(address, size, type));
        arena = NULL;
        return TRUE;
    }
    CHECK(address == mapping && !registered && !size && type == MEM_RELEASE);
    if (failure == UNMAP || failure == RETIRE)
        return FALSE;
    CHECK(__real_VirtualFree(address, size, type));
    mapping = NULL;
    flushed = false;
    --maps;
    return TRUE;
}

void check_script_stack(void)
{
    CONTEXT context;
    DWORD64 base, frame;
    void *handler;
    unsigned i;
    CHECK(registered);
    RtlCaptureContext(&context);
    bool guest = false;
    for (i = 0; i < 32; ++i) {
        DWORD64 sp = context.Rsp;
        PRUNTIME_FUNCTION entry = RtlLookupFunctionEntry(context.Rip, &base, NULL);
        CHECK(entry);
        RtlVirtualUnwind(UNW_FLAG_NHANDLER, base, context.Rip, entry, &context, &handler, &frame,
                         NULL);
        CHECK(context.Rsp > sp);
        if (guest) {
            CHECK(base != (DWORD64)mapping && RtlLookupFunctionEntry(context.Rip, &base, NULL));
            return;
        }
        guest = entry == registered;
    }
    CHECK(false);
}

UINT __real_GetWriteWatch(DWORD, void *, SIZE_T, void **, ULONG_PTR *, DWORD *);
UINT __wrap_GetWriteWatch(DWORD, void *, SIZE_T, void **, ULONG_PTR *, DWORD *);

static bool full_window, last_page;

UINT __wrap_GetWriteWatch(DWORD flags, void *base, SIZE_T length, void **pages, ULONG_PTR *count,
                          DWORD *step)
{
    size_t i;
    ++queries;
    CHECK(!flags && *count == length / PAGE_BYTES && length <= 256 * PAGE_BYTES);
    CHECK((uintptr_t)base - (uintptr_t)arena <= MAPPED_BYTES - length);
    if (failure == QUERY)
        return ERROR_INVALID_PARAMETER;
    if (failure == BAD_REPLY) {
        *step = PAGE_BYTES;
        pages[0] = (unsigned char *)base + length;
        *count = 1;
        return 0;
    }
    if (failure == ALL_PAGES) {
        *step = PAGE_BYTES;
        for (i = 0; i < *count; ++i)
            pages[i] = (unsigned char *)base + i * PAGE_BYTES;
        return 0;
    }
    CHECK(!__real_GetWriteWatch(flags, base, length, pages, count, step));
    if (*count == 256)
        full_window = true;
    if (base == arena + LARGE_ARENA && *count == 1)
        last_page = true;
    for (i = 0; i < *count / 2; ++i) {
        void *tmp = pages[i];
        pages[i] = pages[*count - 1 - i];
        pages[*count - 1 - i] = tmp;
    }
    return 0;
}

void check_platform_pages(CrustScript *s, unsigned char *image, size_t n)
{
    (void)s;
    (void)image;
    (void)n;
    CHECK(full_window && last_page);
}
