/* SPDX-License-Identifier: Apache-2.0 */
#define _GNU_SOURCE
#include "timing.h"
#include <sys/mman.h>
#include <sys/personality.h>

int __real_personality(unsigned long);
int __wrap_personality(unsigned long);
int __real_mprotect(void *, size_t, int);
int __wrap_mprotect(void *, size_t, int);

int __wrap_personality(unsigned long flags)
{
    publication_begin();
    return __real_personality(flags);
}

int __wrap_mprotect(void *base, size_t size, int prot)
{
    int result = __real_mprotect(base, size, prot);
    publication_end();
    return result;
}
