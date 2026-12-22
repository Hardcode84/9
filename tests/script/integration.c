/* SPDX-License-Identifier: Apache-2.0 */
#define _POSIX_C_SOURCE 200809L
#include "integration.h"
#include "crust0.h"
#include <sys/mman.h>
#include <sys/personality.h>
#include <time.h>

void integrate(double *p, double *v, size_t count, double dt);
bool __real_crust_check_unit(CrustContext *, CrustUnit *);
bool __wrap_crust_check_unit(CrustContext *, CrustUnit *);
int __real_personality(unsigned long);
int __wrap_personality(unsigned long);
int __real_mprotect(void *, size_t, int);
int __wrap_mprotect(void *, size_t, int);

static uint64_t emit_ns, publish_ns, emission_start, publication_start;

static uint64_t now(void)
{
    struct timespec t;
    CHECK(clock_gettime(CLOCK_MONOTONIC, &t) == 0);
    return (uint64_t)t.tv_sec * 1000000000 + t.tv_nsec;
}

bool __wrap_crust_check_unit(CrustContext *ctx, CrustUnit *unit)
{
    bool ok = __real_crust_check_unit(ctx, unit);
    emission_start = now();
    return ok;
}

int __wrap_personality(unsigned long flags)
{
    publication_start = now();
    emit_ns += publication_start - emission_start;
    return __real_personality(flags);
}

int __wrap_mprotect(void *base, size_t size, int prot)
{
    int result = __real_mprotect(base, size, prot);
    publish_ns += now() - publication_start;
    return result;
}

static bool count_poll(void *user)
{
    ++*(size_t *)user;
    return false;
}

static void measure(CrustScriptModule *m)
{
    double p[COUNT], v[COUNT], actual[COUNT];
    uint64_t args[] = {P, V, COUNT, UINT64_C(0x3fe0000000000000)};
    size_t i;
    uint64_t start, native, jit;
    CrustScript *s;
    for (i = 0; i < COUNT; i++) {
        p[i] = (double)i;
        v[i] = (double)i - 1024;
    }
    s = instance(m, p, v, COUNT);
    start = now();
    for (i = 0; i < RUNS; ++i)
        integrate(p, v, COUNT, 0.5);
    native = now() - start;
    start = now();
    for (i = 0; i < RUNS; ++i)
        CHECK(crust_script_start(s, "integrate", args, 4, NULL) == CRUST_SCRIPT_DONE);
    jit = now() - start;
    CHECK(crust_script_read(s, P, actual, sizeof(actual)) && !memcmp(actual, p, sizeof(p)));
    printf("ns/update C %.3f JIT %.3f\n", native / (double)(COUNT * RUNS),
           jit / (double)(COUNT * RUNS));
    size_t polls = 0;
    CHECK(crust_script_set_poll(s, count_poll, &polls));
    start = now();
    for (i = 0; i < RUNS; ++i)
        CHECK(crust_script_start(s, "integrate", args, 4, NULL) == CRUST_SCRIPT_DONE);
    jit = now() - start;
    for (i = 0; i < RUNS; ++i)
        integrate(p, v, COUNT, 0.5);
    CHECK(polls == RUNS * (COUNT + 1));
    CHECK(crust_script_read(s, P, actual, sizeof(actual)) && !memcmp(actual, p, sizeof(p)));
    printf("ns/update with host poll %.3f\n", jit / (double)(COUNT * RUNS));
    CHECK(crust_script_set_poll(s, NULL, NULL));
    args[2] = 0;
    start = now();
    for (i = 0; i < 10000; ++i)
        CHECK(crust_script_start(s, "integrate", args, 4, NULL) == CRUST_SCRIPT_DONE);
    jit = now() - start;
    start = now();
    for (i = 0; i < 10000; ++i) {
        crust_script_interrupt(s);
        CHECK(crust_script_start(s, "integrate", args, 4, NULL) == CRUST_SCRIPT_YIELDED);
        CHECK(crust_script_resume(s, NULL) == CRUST_SCRIPT_DONE);
    }
    printf("ns/empty call %.2f with request, yield and resume %.2f\n", jit / 10000.,
           (now() - start) / 10000.);
    CHECK(crust_script_destroy(s));
}

static bool increment(void *user, void *view, void *input, size_t count, void *output)
{
    (void)view;
    CHECK(count == 1);
    ++*(size_t *)user;
    *(uint64_t *)output = *(const uint64_t *)input + 1;
    return true;
}

static void measure_import(void)
{
    const char source[] = "fn run(n: usize) -> usize { var i: usize = 0usize;"
                          " while i < n { i = inc(i); } return i; }";
    const char api[] = "extern fn inc(x: usize) -> usize = \"inc\";";
    const uint64_t count = 250000;
    size_t calls = 0;
    const CrustScriptBinding binding = {"inc", increment, &calls};
    CrustScriptModule *m = crust_script_compile(source, sizeof(source) - 1, 4096, api, NULL);
    CrustScript *s;
    CrustScriptResult result;
    uint64_t start, elapsed;
    CHECK(m);
    s = crust_script_create(m, 128, 1, &binding, 1, NULL);
    CHECK(s && crust_script_release(m));
    start = now();
    CHECK(crust_script_start(s, "run", &count, 1, &result) == CRUST_SCRIPT_DONE);
    elapsed = now() - start;
    CHECK(result.value == count && calls == count);
    printf("ns/import iteration %.3f\n", elapsed / (double)count);
    CHECK(crust_script_destroy(s));
}

int main(void)
{
    char source[4096];
    CrustScriptModule *m;
    CrustScriptError error;
    size_t i, n = read_source(source, sizeof(source));
    uint64_t start;
    start = now();
    for (i = 0; i < 100; i++) {
        m = crust_script_compile(source, n, SIZE, NULL, &error);
        if (!m)
            fprintf(stderr, "%zu: %s\n", error.offset, error.message);
        CHECK(m);
        if (i != 99)
            CHECK(crust_script_release(m));
    }
    printf("ns/module frontend and lifecycle %llu emission %llu publication %llu\n",
           (unsigned long long)(now() - start - emit_ns - publish_ns) / 100,
           (unsigned long long)emit_ns / 100, (unsigned long long)publish_ns / 100);
    measure(m);
    CHECK(crust_script_release(m));
    measure_import();
    return 0;
}
