/* SPDX-License-Identifier: Apache-2.0 */
#define _GNU_SOURCE
#include "failure.h"
#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>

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
    if (failure == MAP || (size == MAPPED_BYTES && failure == DATA_MAP))
        return MAP_FAILED;
    p = __real_mmap(address, size, prot, flags, fd, offset);
    if (p != MAP_FAILED) {
        if (size == MAPPED_BYTES) {
            CHECK(!arena && flags == (MAP_PRIVATE | MAP_ANONYMOUS));
            arena = p;
        } else {
            ++maps;
        }
    }
    return p;
}

int __wrap_mprotect(void *address, size_t size, int prot)
{
    CHECK(prot == (PROT_READ | PROT_EXEC));
    return failure == SEAL ? -1 : __real_mprotect(address, size, prot);
}

int __wrap_munmap(void *address, size_t size)
{
    if (address == arena) {
        CHECK(size == MAPPED_BYTES);
        if (failure == DATA_UNMAP)
            return -1;
        CHECK(!__real_munmap(address, size));
        arena = NULL;
        return 0;
    }
    CHECK(maps);
    if (failure == UNMAP)
        return -1;
    --maps;
    return __real_munmap(address, size);
}

int __real_open(const char *, int, ...);
int __wrap_open(const char *, int, ...);
int __real_ioctl(int, unsigned long, ...);
int __wrap_ioctl(int, unsigned long, ...);
int __real_close(int);
int __wrap_close(int);

static int pagemap = -1;
static size_t batch;

int __wrap_open(const char *path, int flags, ...)
{
    CHECK(pagemap == -1 && !strcmp(path, "/proc/self/pagemap") && flags == (O_RDONLY | O_CLOEXEC));
    if (failure == ALL_PAGES) {
        errno = EACCES;
        return -1;
    }
    batch = 0;
    /* Exercise injected ioctl and close failures even with restricted procfs. */
    pagemap = __real_open(failure == NONE ? path : "/dev/null", flags);
    return pagemap;
}

int __wrap_close(int fd)
{
    CHECK(fd == pagemap && !__real_close(fd));
    pagemap = -1;
    if (failure == CLOSE_QUERY) {
        errno = EIO;
        return -1;
    }
    return 0;
}

/* Linux x86-64 ABI. Older CI headers can predate PAGEMAP_SCAN. */
struct Query {
    uint64_t size, flags, start, end, walk_end, vec, capacity, max_pages, inverted, mask, any,
        report;
};

static int partial_walk(void *arg, struct Query *q)
{
    uint64_t region[] = {q->start, q->start + PAGE_BYTES, 8};
    if (batch > 1) {
        CHECK(q->start == (uintptr_t)arena + PAGE_BYTES);
        errno = ENOTTY;
        return -1;
    }
    CHECK(q->start == (uintptr_t)arena);
    q->walk_end = region[1];
    memcpy((void *)(uintptr_t)q->vec, region, sizeof(region));
    memcpy(arg, q, sizeof(*q));
    return 1;
}

int __wrap_ioctl(int fd, unsigned long request, ...)
{
    va_list ap;
    void *arg;
    struct Query q;
    CHECK(fd == pagemap && request == 0xc0606610UL);
    va_start(ap, request);
    arg = va_arg(ap, void *);
    va_end(ap);
    memcpy(&q, arg, sizeof(q));
    CHECK(q.size == sizeof(q) && !q.flags && q.capacity > 0);
    CHECK(q.mask == 32 && q.inverted == 32 && q.any == 24);
    ++queries;
    ++batch;
    if (failure == PARTIAL)
        return partial_walk(arg, &q);
    if (failure == QUERY || (failure == INTERRUPTED && batch == 1)) {
        errno = failure == QUERY ? EIO : EINTR;
        return -1;
    }
    if (failure == BAD_REPLY)
        return (int)q.capacity + 1;
    if (failure == NO_PROGRESS)
        return 0;
    return __real_ioctl(fd, request, arg);
}

void check_platform_pages(CrustScript *s, unsigned char *image, size_t n)
{
    unsigned char *copy = malloc(n);
    CHECK(copy);
    check_query_failure(s, NO_PROGRESS, copy, n);
    check_query_failure(s, CLOSE_QUERY, copy, n);
    failure = PARTIAL;
    CHECK(crust_script_snapshot(s, copy, n, NULL) == n && !memcmp(copy, image, n) && batch == 2);
    failure = INTERRUPTED;
    CHECK(crust_script_snapshot(s, copy, n, NULL) == n && !memcmp(copy, image, n) && batch >= 2);
    failure = NONE;
    CHECK(pagemap == -1);
    free(copy);
}
