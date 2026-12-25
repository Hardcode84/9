/* SPDX-License-Identifier: Apache-2.0 */
#define _POSIX_C_SOURCE 200809L
#include "integration.h"
#include "crust0.h"
#include "timing.h"
#include <time.h>

void integrate(double *p, double *v, size_t count, double dt);
bool __real_crust_check_unit(CrustContext *, CrustUnit *);
bool __wrap_crust_check_unit(CrustContext *, CrustUnit *);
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

void publication_begin(void)
{
    publication_start = now();
    emit_ns += publication_start - emission_start;
}

void publication_end(void) { publish_ns += now() - publication_start; }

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

enum { IMPORT_COUNT = 250000 };

static double import_loop(CrustScript *s, const char *name, bool poll, size_t *calls)
{
    const uint64_t count = IMPORT_COUNT;
    size_t polls = 0;
    CrustScriptResult result;
    uint64_t start, elapsed;
    *calls = 0;
    CHECK(crust_script_set_poll(s, poll ? count_poll : NULL, &polls));
    start = now();
    CHECK(crust_script_start(s, name, &count, 1, &result) == CRUST_SCRIPT_DONE);
    elapsed = now() - start;
    CHECK(result.value == count && polls == (poll ? 1 + count + *calls : 0));
    CHECK(crust_script_set_poll(s, NULL, NULL));
    return elapsed / (double)count;
}

static void measure_import(void)
{
    const char source[] = "fn run(n: usize) -> usize { var i: usize = 0usize;"
                          " while i < n { i = inc(i); } return i; }"
                          "fn control(n: usize) -> usize { var i: usize = 0usize;"
                          " while i < n { i = i + 1usize; } return i; }";
    const char api[] = "extern fn inc(x: usize) -> usize = \"inc\";";
    size_t calls = 0;
    const CrustScriptBinding binding = {"inc", increment, &calls};
    CrustScriptModule *m = crust_script_compile(source, sizeof(source) - 1, 4096, api, NULL);
    CrustScript *s;
    int poll;
    CHECK(m);
    s = crust_script_create(m, 128, 1, &binding, 1, NULL);
    CHECK(s && crust_script_release(m));
    for (poll = 0; poll < 2; ++poll) {
        double base = import_loop(s, "control", poll, &calls);
        CHECK(calls == 0);
        double total = import_loop(s, "run", poll, &calls);
        CHECK(calls == IMPORT_COUNT);
        printf("ns/import iteration%s %.3f control %.3f difference %.3f\n",
               poll ? " with host poll" : "", total, base, total - base);
    }
    CHECK(crust_script_destroy(s));
}

static int compare_time(const void *left, const void *right)
{
    uint64_t a = *(const uint64_t *)left, b = *(const uint64_t *)right;
    return (a > b) - (a < b);
}

static void measure_dispatch(size_t helpers, bool trusted)
{
    const char dispatcher[] = "fn dispatch(cb:fn()->unit)->unit {cb();}";
    const char body[] = "var counter:usize=0usize;"
                        "fn step()->unit {if sample==counter {counter=inc(counter);}}"
                        "fn handler()->fn()->unit {return step;}"
                        "fn total()->usize {return counter;}";
    char api[256] = "var sample:usize=uninit; extern fn inc(x:usize)->usize=\"inc\";";
    char source[32768];
    size_t i, n = 0, calls = 0, polls = 0;
    uint64_t times[101], handler, sample = 0, compile_start;
    CrustScriptInput layout;
    CrustScriptResult result;
    CrustScriptBinding binding = {"inc", increment, &calls};
    CrustScriptModule *m;
    CrustScript *s;
    for (i = 0; i < helpers; ++i) {
        int bytes = snprintf(source + n, sizeof(source) - n, "fn helper%zu(x:u64)->unit {}", i);
        CHECK(bytes > 0 && (size_t)bytes < sizeof(source) - n);
        n += (size_t)bytes;
    }
    CHECK(n + sizeof(body) + sizeof(dispatcher) <= sizeof(source));
    memcpy(source + n, body, sizeof(body));
    strcat(trusted ? api : source, dispatcher);
    emit_ns = publish_ns = 0;
    compile_start = now();
    m = crust_script_compile(source, strlen(source), 4096, api, NULL);
    CHECK(m && crust_script_input(m, "sample", &layout) && layout.size == sizeof(sample));
    printf("ns/build, %zu helpers, %s dispatcher, frontend and lifecycle %llu emission %llu "
           "publication %llu\n",
           helpers, trusted ? "interface" : "guest",
           (unsigned long long)(now() - compile_start - emit_ns - publish_ns),
           (unsigned long long)emit_ns, (unsigned long long)publish_ns);
    s = crust_script_create(m, crust_script_data_start(m), 2, &binding, 1, NULL);
    CHECK(s && crust_script_release(m));
    CHECK(crust_script_initialize(s, NULL) == CRUST_SCRIPT_DONE);
    CHECK(crust_script_start(s, "handler", NULL, 0, &result) == CRUST_SCRIPT_DONE);
    handler = result.value;
    CHECK(crust_script_set_poll(s, count_poll, &polls));
    for (i = 0; i <= 101; ++i) {
        uint64_t start = now();
        size_t j;
        for (j = 0; j < 600; ++j) {
            CHECK(crust_script_write(s, layout.offset, &sample, sizeof(sample)));
            CHECK(crust_script_start(s, "dispatch", &handler, 1, NULL) == CRUST_SCRIPT_DONE);
            ++sample;
        }
        if (i)
            times[i - 1] = now() - start;
    }
    CHECK(calls == sample && polls == 3 * sample);
    CHECK(crust_script_start(s, "total", NULL, 0, &result) == CRUST_SCRIPT_DONE);
    CHECK(result.value == sample && crust_script_destroy(s));
    qsort(times, 101, sizeof(*times), compare_time);
    printf("ns/600 calls, %zu helpers, %s dispatcher, median %llu p95 %llu\n", helpers,
           trusted ? "interface" : "guest", (unsigned long long)times[50],
           (unsigned long long)times[95]);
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
        m = crust_script_compile(source, n, INTEGRATION_BYTES, NULL, &error);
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
    measure_dispatch(0, true);
    measure_dispatch(1000, true);
    measure_dispatch(1000, false);
    return 0;
}
