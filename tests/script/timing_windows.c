/* SPDX-License-Identifier: Apache-2.0 */
#include "timing.h"
#include <windows.h>

void *__real_VirtualAlloc(void *, SIZE_T, DWORD, DWORD);
void *__wrap_VirtualAlloc(void *, SIZE_T, DWORD, DWORD);
BOOLEAN __real_RtlAddFunctionTable(PRUNTIME_FUNCTION, DWORD, DWORD64);
BOOLEAN __wrap_RtlAddFunctionTable(PRUNTIME_FUNCTION, DWORD, DWORD64);

void *__wrap_VirtualAlloc(void *address, SIZE_T size, DWORD type, DWORD prot)
{
    publication_begin();
    return __real_VirtualAlloc(address, size, type, prot);
}

BOOLEAN __wrap_RtlAddFunctionTable(PRUNTIME_FUNCTION table, DWORD count, DWORD64 base)
{
    BOOLEAN ok = __real_RtlAddFunctionTable(table, count, base);
    publication_end();
    return ok;
}
