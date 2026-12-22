/* SPDX-License-Identifier: Apache-2.0 */
#define _GNU_SOURCE
#include "failure.h"
#include <sys/mman.h>

const enum Failure publication_failures[] = {MAP, SEAL, NONE};
const enum Failure release_failures[] = {UNMAP, NONE};

void check_script_stack(void) { CHECK(maps == 1); }

void *__real_mmap(void *, size_t, int, int, int, off_t);
int __real_mprotect(void *, size_t, int);
int __real_munmap(void *, size_t);

void *__wrap_mmap(void *address, size_t size, int prot, int flags, int fd, off_t offset);
int __wrap_mprotect(void *address, size_t size, int prot);
int __wrap_munmap(void *address, size_t size);

void *__wrap_mmap(void *address, size_t size, int prot, int flags, int fd, off_t offset)
{
    void *p;
    CHECK(prot == (PROT_READ | PROT_WRITE));
    if (failure == MAP)
        return MAP_FAILED;
    p = __real_mmap(address, size, prot, flags, fd, offset);
    if (p != MAP_FAILED)
        ++maps;
    return p;
}

int __wrap_mprotect(void *address, size_t size, int prot)
{
    CHECK(prot == (PROT_READ | PROT_EXEC));
    return failure == SEAL ? -1 : __real_mprotect(address, size, prot);
}

int __wrap_munmap(void *address, size_t size)
{
    CHECK(maps);
    if (failure == UNMAP)
        return -1;
    --maps;
    return __real_munmap(address, size);
}
