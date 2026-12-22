/* SPDX-License-Identifier: Apache-2.0 */
#define _POSIX_C_SOURCE 200809L
#include "integration.h"
#include "internal.h"
#include <time.h>

void integrate(double *p, double *v, size_t count, double dt);
bool __real_script_publish(CrustScriptModule *, const unsigned char *, size_t);
bool __wrap_script_publish(CrustScriptModule *, const unsigned char *, size_t);
bool __real_crust_run_stage(CrustContext *, void (*)(CrustContext *, void *), void *);
bool __wrap_crust_run_stage(CrustContext *, void (*)(CrustContext *, void *), void *);

static uint64_t emit_ns, publish_ns;

static uint64_t now(void)
{
    struct timespec t;
    CHECK(clock_gettime(CLOCK_MONOTONIC, &t) == 0);
    return (uint64_t)t.tv_sec * 1000000000 + t.tv_nsec;
}

bool __wrap_script_publish(CrustScriptModule *m, const unsigned char *code, size_t n)
{
    uint64_t start = now();
    bool ok = __real_script_publish(m, code, n);
    publish_ns += now() - start;
    return ok;
}

bool __wrap_crust_run_stage(CrustContext *ctx, void (*callback)(CrustContext *, void *), void *user)
{
    uint64_t start = now();
    bool ok = __real_crust_run_stage(ctx, callback, user);
    emit_ns += now() - start;
    return ok;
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
        CHECK(crust_script_start(s, "integrate", args, 4).status == CRUST_SCRIPT_DONE);
    jit = now() - start;
    CHECK(crust_script_read(s, P, actual, sizeof(actual)) && !memcmp(actual, p, sizeof(p)));
    printf("ns/update C %.3f JIT %.3f\n", native / (double)(COUNT * RUNS),
           jit / (double)(COUNT * RUNS));
    args[2] = 0;
    start = now();
    for (i = 0; i < 10000; ++i)
        CHECK(crust_script_start(s, "integrate", args, 4).status == CRUST_SCRIPT_DONE);
    jit = now() - start;
    start = now();
    for (i = 0; i < 10000; ++i) {
        crust_script_interrupt(s);
        CHECK(crust_script_start(s, "integrate", args, 4).status == CRUST_SCRIPT_YIELDED);
        CHECK(crust_script_resume(s).status == CRUST_SCRIPT_DONE);
    }
    printf("ns/empty call %.2f with request, yield and resume %.2f\n", jit / 10000.,
           (now() - start) / 10000.);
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
    return 0;
}
