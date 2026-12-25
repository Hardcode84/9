/* SPDX-License-Identifier: Apache-2.0 */
#define _GNU_SOURCE
#include "snapshot.h"
#include <errno.h>
#include <fcntl.h>
#include <linux/fs.h>
#include <linux/userfaultfd.h>
#include <malloc.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/resource.h>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>

/* Each worker owns a single instance. Close it before testing a restore. */
static enum { STOCK, SCAN, UFFD, BITMAP, BYTES } mode;
static int uffd = -1;
static size_t length;
static uint8_t *arena;

/* Observe only the data mapping in the optional stock paging checks. */
static size_t observed_length;
void *__real_mmap(void *, size_t, int, int, int, off_t);
void *__wrap_mmap(void *, size_t, int, int, int, off_t);

void *__wrap_mmap(void *addr, size_t n, int prot, int flags, int fd, off_t offset)
{
    void *result = __real_mmap(addr, n, prot, flags, fd, offset);
    if (mode == STOCK && n == observed_length && result != MAP_FAILED)
        arena = result;
    return result;
}

int __real_open(const char *, int, ...);
int __wrap_open(const char *, int, ...);

/* Force the production writer to compare every page for the reference image. */
int __wrap_open(const char *path, int flags, ...)
{
    CHECK(!strcmp(path, "/proc/self/pagemap") && !(flags & O_CREAT));
    if (reference) {
        errno = EACCES;
        return -1;
    }
    return __real_open(path, flags);
}

typedef bool (*Visit)(void *, size_t, size_t);
void *bench_alloc(size_t n);
void bench_free(void *data);
bool bench_bitmap(void);
bool bench_bytes(void);
bool bench_full(void);
void bench_mark(void *base, size_t off, size_t n);
bool bench_ranges(void *data, size_t end, void *context, size_t prefix, Visit visit);

static int checked(int result, const char *op)
{
    if (result < 0) {
        perror(op);
        exit(1);
    }
    return result;
}

static void protect(void)
{
    struct uffdio_api api = {.api = UFFD_API,
                             .features = UFFD_FEATURE_WP_UNPOPULATED | UFFD_FEATURE_WP_ASYNC};
    struct uffdio_register reg = {.range = {(uintptr_t)arena, length},
                                  .mode = UFFDIO_REGISTER_MODE_WP};
    struct uffdio_writeprotect wp = {.range = reg.range, .mode = UFFDIO_WRITEPROTECT_MODE_WP};
    uffd = checked(syscall(SYS_userfaultfd, O_CLOEXEC | UFFD_USER_MODE_ONLY), "userfaultfd");
    checked(ioctl(uffd, UFFDIO_API, &api), "UFFDIO_API");
    checked(ioctl(uffd, UFFDIO_REGISTER, &reg), "UFFDIO_REGISTER");
    checked(ioctl(uffd, UFFDIO_WRITEPROTECT, &wp), "UFFDIO_WRITEPROTECT");
}

void *bench_alloc(size_t n)
{
    CHECK(!arena && n % PAGE == 0 && n <= INT32_MAX);
    length = n;
    if (mode == UFFD) {
        arena = mmap(NULL, n, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
        CHECK(arena != MAP_FAILED);
        protect();
    } else {
        size_t extra = mode == BITMAP ? ((n / PAGE + 63) / 64) * 8 : 0;
        if (mode == BYTES)
            extra = n / PAGE;
        arena = calloc(1, n + extra);
        CHECK(arena);
    }
    return arena;
}

void bench_free(void *data)
{
    CHECK(data == arena);
    if (mode == UFFD) {
        checked(close(uffd), "close userfaultfd");
        checked(munmap(data, length), "munmap");
    } else {
        free(data);
    }
    arena = NULL;
}

bool bench_bitmap(void) { return mode == BITMAP || mode == BYTES; }
bool bench_bytes(void) { return mode == BYTES; }
bool bench_full(void) { return reference; }

void bench_mark(void *base, size_t off, size_t n)
{
    uint8_t *data = base;
    if (mode == BYTES && n) {
        memset(data + length + off / PAGE, 1, (off + n - 1) / PAGE - off / PAGE + 1);
    } else if (mode == BITMAP && n) {
        uint64_t *bits = (uint64_t *)(data + length);
        size_t i;
        for (i = off / PAGE; i <= (off + n - 1) / PAGE; ++i)
            bits[i / 64] |= UINT64_C(1) << (i % 64);
    }
}

struct Cursor {
    Visit visit;
    void *context;
    size_t next;
};

static bool emit(struct Cursor *c, size_t start, size_t end)
{
    if (start < c->next)
        start = c->next;
    if (end > length)
        end = length;
    if (end <= start)
        return true;
    c->next = end;
    return c->visit(c->context, start, end);
}

static bool software(struct Cursor *c)
{
    const uint64_t *bits = (const uint64_t *)(arena + length);
    size_t i;
    for (i = 0; i * 64 * PAGE < length; ++i) {
        uint64_t w = bits[i];
        size_t start = i * 64 * PAGE;
        while (w) {
            if ((w & 1) && !emit(c, start, start + 2 * PAGE))
                return false;
            w >>= 1;
            start += PAGE;
        }
    }
    return true;
}

static bool flags(struct Cursor *c)
{
    uint8_t *map = arena + length;
    size_t i = 0;
    while (i < length / PAGE) {
        uint8_t *hit = memchr(map + i, 1, length / PAGE - i);
        if (!hit)
            break;
        i = (size_t)(hit - map);
        if (!emit(c, i * PAGE, (i + 1) * PAGE))
            return false;
        ++i;
    }
    return true;
}

static bool scan(int fd, struct Cursor *c)
{
    const uintptr_t base = (uintptr_t)arena;
    const size_t mask = PAGE - 1;
    struct page_region ranges[128];
    struct pm_scan_arg a = {.size = sizeof(a),
                            .start = base & ~mask,
                            .end = (base + length + mask) & ~mask,
                            .vec = (uintptr_t)ranges,
                            .vec_len = 128};
    if (mode == UFFD) {
        a.flags = PM_SCAN_CHECK_WPASYNC;
        a.category_mask = a.return_mask = PAGE_IS_WRITTEN;
    } else {
        a.category_mask = a.category_inverted = PAGE_IS_PFNZERO;
        a.category_anyof_mask = a.return_mask = PAGE_IS_PRESENT | PAGE_IS_SWAPPED;
    }
    while (a.start < a.end) {
        int i, count = checked(ioctl(fd, PAGEMAP_SCAN, &a), "PAGEMAP_SCAN");
        CHECK(a.walk_end > a.start && a.walk_end <= a.end);
        for (i = 0; i < count; ++i) {
            size_t lo = ranges[i].start < base ? 0 : (ranges[i].start - base) & ~mask;
            size_t hi = (ranges[i].end - base + mask) & ~mask;
            if (!emit(c, lo, hi))
                return false;
        }
        a.start = a.walk_end;
    }
    return true;
}

bool bench_ranges(void *data, size_t end, void *context, size_t prefix, Visit visit)
{
    struct Cursor c = {visit, context, 0};
    int fd;
    bool ok;
    CHECK(data == arena && end == length);
    if (mode == BITMAP)
        return software(&c);
    if (mode == BYTES)
        return flags(&c);
    /* A zero page can replace a nonzero constant. */
    if (mode == SCAN && !emit(&c, 0, (prefix + PAGE - 1) / PAGE * PAGE))
        return false;
    fd = checked(open("/proc/self/pagemap", O_RDONLY | O_CLOEXEC), "pagemap");
    ok = scan(fd, &c);
    checked(close(fd), "close pagemap");
    return ok;
}

static uint64_t now(void)
{
    struct timespec t;
    CHECK(clock_gettime(CLOCK_MONOTONIC, &t) == 0);
    return (uint64_t)t.tv_sec * 1000000000 + t.tv_nsec;
}

static long faults(void)
{
    struct rusage usage;
    CHECK(!getrusage(RUSAGE_SELF, &usage));
    return usage.ru_minflt;
}

static void huge_test(void)
{
    const char source[] = "fn f()->unit{}";
    const size_t huge = 2 * MIB;
    CrustScriptModule *m = crust_script_compile(source, sizeof(source) - 1, 4 * MIB, NULL, NULL);
    CrustScript *s;
    struct page_region region;
    struct pm_scan_arg q = {.size = sizeof(q),
                            .vec = (uintptr_t)&region,
                            .vec_len = 1,
                            .category_mask = PAGE_IS_HUGE,
                            .return_mask = PAGE_IS_HUGE};
    uint8_t value = 77;
    int fd;
    observed_length = 4 * MIB + PAGE;
    s = crust_script_create(m, 128, 8, NULL, 0, NULL);
    CHECK(m && s && arena);
    q.start = ((uintptr_t)arena + huge - 1) & ~(huge - 1);
    q.end = q.start + huge;
    checked(madvise((void *)(uintptr_t)q.start, huge, MADV_HUGEPAGE), "MADV_HUGEPAGE");
    CHECK(crust_script_write(s, q.end - (uintptr_t)arena - 1, &value, 1));
    fd = checked(open("/proc/self/pagemap", O_RDONLY | O_CLOEXEC), "pagemap");
    CHECK(checked(ioctl(fd, PAGEMAP_SCAN, &q), "huge page query") == 1);
    CHECK(region.start == q.start && region.end == q.end);
    checked(close(fd), "close pagemap");
    CHECK(crust_script_snapshot_size(s) == 72 + 8 + PAGE);
    roundtrip(m, s, 128, 8);
    CHECK(crust_script_release(m));
    puts("2 MiB transparent huge page passed");
}

static void swap_test(void)
{
    const char source[] = "fn f()->unit{}";
    enum { PAGES = 16 };
    uint64_t entries[PAGES];
    uint8_t bytes[PAGES * PAGE];
    size_t i, swapped = 0;
    uintptr_t base;
    int fd;
    CrustScriptModule *m = crust_script_compile(source, sizeof(source) - 1, MIB, NULL, NULL);
    CrustScript *s;
    observed_length = MIB + PAGE;
    s = crust_script_create(m, 128, 8, NULL, 0, NULL);
    CHECK(m && s && arena);
    base = ((uintptr_t)arena + 2 * PAGE - 1) & ~(uintptr_t)(PAGE - 1);
    memset(bytes, 77, sizeof(bytes));
    CHECK(crust_script_write(s, base - (uintptr_t)arena, bytes, sizeof(bytes)));
    checked(madvise((void *)base, sizeof(bytes), MADV_PAGEOUT), "MADV_PAGEOUT");
    fd = checked(open("/proc/self/pagemap", O_RDONLY | O_CLOEXEC), "pagemap");
    CHECK(pread(fd, entries, sizeof(entries), base / PAGE * 8) == sizeof(entries));
    checked(close(fd), "close pagemap");
    for (i = 0; i < PAGES; ++i)
        swapped += (entries[i] >> 62) & 1;
    printf("swapped_pages %zu\n", swapped);
    CHECK(swapped > 0);
    if (mode == STOCK)
        CHECK(crust_script_snapshot_size(s) == 72 + PAGES * (8 + PAGE));
    roundtrip(m, s, 128, 8);
    CHECK(crust_script_release(m));
}

int main(int argc, char **argv)
{
    CHECK((argc == 2 || argc == 3) && sysconf(_SC_PAGESIZE) == PAGE);
    CHECK(mallopt(M_MMAP_THRESHOLD, 128 * 1024));
    if (!strcmp(argv[1], "scan"))
        mode = SCAN;
    else if (!strcmp(argv[1], "uffd"))
        mode = UFFD;
    else if (!strcmp(argv[1], "bitmap"))
        mode = BITMAP;
    else if (!strcmp(argv[1], "bytes"))
        mode = BYTES;
    else
        CHECK(!strcmp(argv[1], "stock"));
    if (argc == 3) {
        if (mode == STOCK && !strcmp(argv[2], "huge")) {
            huge_test();
        } else {
            CHECK(!strcmp(argv[2], "swap") && (mode == STOCK || mode == SCAN || mode == UFFD));
            swap_test();
        }
        return 0;
    }
    return run_workloads();
}
