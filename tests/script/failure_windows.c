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
