/* SPDX-License-Identifier: Apache-2.0 */
#define _GNU_SOURCE
#include "integration.h"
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
enum { PAGE = 4096, MIB = 1024 * 1024 };
static enum { STOCK, SCAN, UFFD, BITMAP, BYTES } mode;
static int uffd = -1;
static bool reference;
static size_t length;
static uint8_t *arena;

typedef bool (*Visit)(void *, void *, void *, size_t, size_t);
void *bench_alloc(size_t n);
void bench_free(void *data);
bool bench_bitmap(void);
bool bench_bytes(void);
bool bench_full(void);
void bench_mark(void *base, size_t off, size_t n);
bool bench_ranges(void *data, size_t end, void *out, void *view, void *zero, size_t prefix,
                  Visit visit);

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
    void *out, *view;
    uint8_t *zero;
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
    return c->visit(c->out, c->view, c->zero, start, end);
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

bool bench_ranges(void *data, size_t end, void *out, void *view, void *zero, size_t prefix,
                  Visit visit)
{
    struct Cursor c = {visit, out, view, zero, 0};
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

static void verify(CrustScript *s, uint8_t *image, size_t n)
{
    uint8_t *copy = malloc(n);
    CHECK(copy);
    reference = true;
    CHECK(crust_script_snapshot_size(s) == n);
    CHECK(crust_script_snapshot(s, copy, n, NULL) == n && !memcmp(copy, image, n));
    reference = false;
    free(copy);
}

static void roundtrip(CrustScriptModule *m, CrustScript *s, size_t limit, size_t depth)
{
    size_t n = crust_script_snapshot_size(s);
    uint8_t *image = malloc(n);
    CHECK(n && image);
    CHECK(!crust_script_snapshot(s, image, n - 1, NULL));
    CHECK(crust_script_snapshot(s, image, n, NULL) == n);
    verify(s, image, n);
    CHECK(crust_script_destroy(s));
    s = crust_script_restore(m, limit, depth, image, n, NULL, 0, NULL);
    CHECK(s && crust_script_snapshot_size(s) == n);
    verify(s, image, n);
    CHECK(crust_script_snapshot(s, image, n, NULL) == n);
    verify(s, image, n);
    CHECK(crust_script_destroy(s));
    free(image);
}

static void checkpoints(CrustScript *s, uint64_t *args, size_t runs)
{
    size_t i, j, n;
    uint64_t start;
    uint8_t *image;
    CHECK(crust_script_start(s, "integrate", args, 4, NULL) == CRUST_SCRIPT_DONE);
    n = crust_script_snapshot_size(s);
    image = malloc(n);
    CHECK(n && image && crust_script_snapshot(s, image, n, NULL) == n);
    start = now();
    for (i = 0; i < 12; ++i) {
        for (j = 0; j < runs; ++j)
            CHECK(crust_script_start(s, "integrate", args, 4, NULL) == CRUST_SCRIPT_DONE);
        CHECK(crust_script_snapshot_size(s) == n);
        CHECK(crust_script_snapshot(s, image, n, NULL) == n);
    }
    printf("us/%zu+save %.2f\n", runs, (now() - start) / 12e3);
    verify(s, image, n);
    free(image);
}

static void integrate(void)
{
    char source[4096];
    double p[COUNT], v[COUNT];
    uint64_t args[] = {P, V, COUNT, UINT64_C(0x3fe0000000000000)};
    size_t i, iterations = RUNS * 4;
    uint64_t start, elapsed;
    CrustScriptModule *m =
        crust_script_compile(source, read_source(source, sizeof(source)), SIZE, NULL, NULL);
    CrustScript *s;
    CHECK(m);
    for (i = 0; i < COUNT; i++) {
        p[i] = (double)i;
        v[i] = (double)i - 1024;
    }
    s = instance(m, p, v, COUNT);
    start = now();
    for (i = 0; i < iterations; ++i)
        CHECK(crust_script_start(s, "integrate", args, 4, NULL) == CRUST_SCRIPT_DONE);
    elapsed = now() - start;
    CHECK(crust_script_read(s, P, p, sizeof(p)));
    for (i = 0; i < COUNT; ++i)
        CHECK(p[i] == (double)i + iterations * 0.5 * v[i]);
    printf("ns/update %.4f\n", elapsed / (double)(COUNT * iterations));
    roundtrip(m, s, END, 2);
    CHECK(crust_script_release(m));
    m = crust_script_compile(source, read_source(source, sizeof(source)), 64 * MIB, NULL, NULL);
    CHECK(m);
    s = instance(m, p, v, COUNT);
    checkpoints(s, args, 1);
    /* The reference scan populated page tables. Start the next interval cold. */
    CHECK(crust_script_destroy(s));
    s = instance(m, p, v, COUNT);
    checkpoints(s, args, 64);
    roundtrip(m, s, END, 2);
    CHECK(crust_script_release(m));
}

static void measure(CrustScript *s, size_t reps)
{
    long before = faults();
    uint64_t start = now();
    size_t i, n = crust_script_snapshot_size(s);
    uint64_t cold = now() - start;
    long delta = faults() - before;
    uint8_t *image = malloc(n);
    uint64_t query, copy;
    CHECK(n && image && crust_script_snapshot(s, image, n, NULL) == n);
    start = now();
    for (i = 0; i < reps; ++i)
        CHECK(crust_script_snapshot_size(s) == n);
    query = now() - start;
    start = now();
    for (i = 0; i < reps; ++i)
        CHECK(crust_script_snapshot(s, image, n, NULL) == n);
    copy = now() - start;
    printf(" %.2f %ld %.2f %.2f %.2f %zu\n", cold / 1e3, delta, query / 1e3 / reps,
           copy / 1e3 / reps, (query + copy) / 1e3 / reps, n);
    verify(s, image, n);
    free(image);
}

enum Pattern { SPARSE, READ, REVERT, STRIDE, DENSE };

static void populate(CrustScript *s, size_t size, enum Pattern pattern)
{
    size_t off;
    uint8_t value = 99, zero = 0;
    for (off = PAGE; off < size; off += pattern == STRIDE ? PAGE * 4 : PAGE) {
        if (pattern == READ) {
            uint8_t byte;
            CHECK(crust_script_read(s, off, &byte, 1) && byte == 0);
        } else {
            CHECK(crust_script_write(s, off, &value, 1));
            if (pattern == REVERT)
                CHECK(crust_script_write(s, off, &zero, 1));
        }
        if (pattern == SPARSE)
            break;
    }
}

static void workload(const char *name, size_t size, enum Pattern pattern, size_t reps)
{
    const char source[] = "const seed:u64=19u64; fn store(p:*u64,x:u64)->unit{*p=x;}";
    uint64_t args[] = {size - 1, UINT64_C(0xdeadbeefcafebabe)};
    CrustScriptModule *m = crust_script_compile(source, sizeof(source) - 1, size, NULL, NULL);
    uint64_t start = now();
    CrustScript *s = crust_script_create(m, 128, 8, NULL, 0, NULL);
    uint64_t setup = now() - start, fill;
    CHECK(m && s);
    start = now();
    populate(s, size, pattern);
    fill = now() - start;
    CHECK(crust_script_start(s, "store", args, 2, NULL) == CRUST_SCRIPT_DONE);
    printf("%s %.2f %.2f", name, setup / 1e3, fill / 1e3);
    measure(s, reps);
    args[0] = (size > 64 * PAGE ? 64 : 16) * PAGE - 1;
    CHECK(crust_script_start(s, "store", args, 2, NULL) == CRUST_SCRIPT_DONE);
    args[0] = 8;
    args[1] = 0;
    CHECK(crust_script_start(s, "store", args, 2, NULL) == CRUST_SCRIPT_DONE);
    roundtrip(m, s, 128, 8);
    CHECK(crust_script_release(m));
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
    CrustScript *s = crust_script_create(m, 128, 8, NULL, 0, NULL);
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
        CHECK(!strcmp(argv[2], "swap") && (mode == SCAN || mode == UFFD));
        swap_test();
        return 0;
    }
    integrate();
    workload("sparse128K", SIZE, SPARSE, 300);
    workload("sparse512K", MIB / 2, SPARSE, 300);
    workload("sparse1M", MIB, SPARSE, 200);
    workload("sparse64M", 64 * MIB, SPARSE, 30);
    workload("read64M", 64 * MIB, READ, 15);
    workload("revert64M", 64 * MIB, REVERT, 8);
    workload("stride8M", 8 * MIB, STRIDE, 4);
    workload("dense8M", 8 * MIB, DENSE, 3);
    return 0;
}
