/* SPDX-License-Identifier: Apache-2.0 */
#ifndef CRUST_BENCHMARK_SNAPSHOT_H
#define CRUST_BENCHMARK_SNAPSHOT_H

#include "integration.h"

enum { PAGE = 4096, MIB = 1024 * 1024 };
static bool reference;
static uint64_t now(void);
static long faults(void);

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

static void updates(const char *label, CrustScript *s, double *p, double *v, uint64_t *args)
{
    size_t i, iterations = RUNS * 4;
    uint64_t start, elapsed;
    double result[COUNT];
    start = now();
    for (i = 0; i < iterations; ++i)
        CHECK(crust_script_start(s, "integrate", args, 4, NULL) == CRUST_SCRIPT_DONE);
    elapsed = now() - start;
    CHECK(crust_script_read(s, P, result, sizeof(result)));
    for (i = 0; i < COUNT; ++i)
        CHECK(result[i] == p[i] + iterations * 0.5 * v[i]);
    printf("%s %.4f\n", label, elapsed / (double)(COUNT * iterations));
}

static void integrate(void)
{
    char source[4096];
    double p[COUNT], v[COUNT];
    uint64_t args[] = {P, V, COUNT, UINT64_C(0x3fe0000000000000)};
    size_t i;
    CrustScriptModule *m = crust_script_compile(source, read_source(source, sizeof(source)),
                                                INTEGRATION_BYTES, NULL, NULL);
    CrustScript *s;
    CHECK(m);
    for (i = 0; i < COUNT; i++) {
        p[i] = (double)i;
        v[i] = (double)i - 1024;
    }
    s = instance(m, p, v, COUNT);
    updates("ns/update", s, p, v, args);
    roundtrip(m, s, END, 2);
    CHECK(crust_script_release(m));
    m = crust_script_compile(source, read_source(source, sizeof(source)), 64 * MIB, NULL, NULL);
    CHECK(m);
    s = instance(m, p, v, COUNT);
    updates("ns/update64M", s, p, v, args);
    checkpoints(s, args, 1);
    /* The reference scan populated page tables. Start the next interval cold. */
    CHECK(crust_script_destroy(s));
    s = instance(m, p, v, COUNT);
    checkpoints(s, args, 64);
    roundtrip(m, s, END, 2);
    CHECK(crust_script_release(m));
}

static CrustScript *measure(CrustScriptModule *m, CrustScript *s, size_t reps)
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
    printf(" %.2f %ld %.2f %.2f %.2f %zu", cold / 1e3, delta, query / 1e3 / reps, copy / 1e3 / reps,
           (query + copy) / 1e3 / reps, n);
    verify(s, image, n);
    CHECK(crust_script_destroy(s));
    /* Time a fresh restore and release before any reference scan can fault in pages. */
    start = now();
    s = crust_script_restore(m, 128, 8, image, n, NULL, 0, NULL);
    uint64_t restored = now();
    CHECK(s && crust_script_destroy(s));
    printf(" %.2f %.2f\n", (now() - restored) / 1e3, (restored - start) / 1e3);
    s = crust_script_restore(m, 128, 8, image, n, NULL, 0, NULL);
    CHECK(s);
    verify(s, image, n);
    free(image);
    return s;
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
    s = measure(m, s, reps);
    args[0] = (size > 64 * PAGE ? 64 : 16) * PAGE - 1;
    CHECK(crust_script_start(s, "store", args, 2, NULL) == CRUST_SCRIPT_DONE);
    args[0] = 8;
    args[1] = 0;
    CHECK(crust_script_start(s, "store", args, 2, NULL) == CRUST_SCRIPT_DONE);
    roundtrip(m, s, 128, 8);
    CHECK(crust_script_release(m));
}

static int run_workloads(void)
{
    integrate();
    workload("sparse128K", INTEGRATION_BYTES, SPARSE, 300);
    workload("sparse512K", MIB / 2, SPARSE, 300);
    workload("sparse1M", MIB, SPARSE, 200);
    workload("sparse64M", 64 * MIB, SPARSE, 30);
    workload("read64M", 64 * MIB, READ, 15);
    workload("revert64M", 64 * MIB, REVERT, 8);
    workload("stride8M", 8 * MIB, STRIDE, 4);
    workload("dense8M", 8 * MIB, DENSE, 3);
    return 0;
}
#endif
