/* SPDX-License-Identifier: Apache-2.0 */
#include "integration.h"

#include <fenv.h>

typedef struct {
    CrustScript *active;
    unsigned polls;
} Scheduler;

static bool schedule(void *user)
{
    Scheduler *host = user;
    CHECK(fegetround() == FE_UPWARD);
    CHECK(fesetround(FE_DOWNWARD) == 0);
    CHECK(!crust_script_set_poll(host->active, NULL, NULL));
    CHECK(crust_script_resume(host->active, NULL) == CRUST_SCRIPT_INVALID);
    ++host->polls;
    if (host->polls == 2) {
        crust_script_interrupt(host->active);
        return true;
    }
    return false;
}

static void interleave(CrustScriptModule *m)
{
    double p[] = {1, 2}, v[] = {4, -2}, q[] = {7, 9}, w[] = {2, 4};
    const uint64_t args[] = {P, V, 2, UINT64_C(0x3fe0000000000000)};
    CrustScript *a = instance(m, p, v, 2), *b = instance(m, q, w, 2);
    Scheduler host = {a, 0};
    CHECK(fesetround(FE_UPWARD) == 0);
    CHECK(crust_script_set_poll(a, schedule, &host));
    CHECK(crust_script_start(a, "integrate", args, 4, NULL) == CRUST_SCRIPT_YIELDED);
    CHECK(crust_script_read(a, P, p, 16) && p[0] == 3 && p[1] == 2);
    CHECK(crust_script_start(b, "integrate", args, 4, NULL) == CRUST_SCRIPT_DONE);
    CHECK(host.polls == 2 && fegetround() == FE_UPWARD);
    CHECK(crust_script_resume(a, NULL) == CRUST_SCRIPT_YIELDED);
    CHECK(crust_script_read(a, P, p, 16) && p[0] == 3 && p[1] == 1);
    CHECK(host.polls == 2);
    CHECK(crust_script_set_poll(a, NULL, NULL));
    crust_script_interrupt(a);
    CHECK(crust_script_resume(a, NULL) == CRUST_SCRIPT_DONE);
    CHECK(crust_script_read(a, P, p, 16) && p[0] == 3 && p[1] == 1);
    CHECK(crust_script_read(b, P, q, 16) && q[0] == 8 && q[1] == 11);
    CHECK(crust_script_start(a, "integrate", args, 4, NULL) == CRUST_SCRIPT_YIELDED);
    CHECK(crust_script_read(a, P, p, 16) && p[0] == 3 && p[1] == 1);
    CHECK(crust_script_resume(a, NULL) == CRUST_SCRIPT_DONE);
    CHECK(crust_script_read(a, P, p, 16) && p[0] == 5 && p[1] == 0);
    CHECK(crust_script_destroy(a));
    CHECK(crust_script_destroy(b));
    CHECK(fesetround(FE_TONEAREST) == 0);
}

static bool always_yield(void *user)
{
    ++*(unsigned *)user;
    return true;
}

static void nested(void)
{
    const char source[] = "fn sum(n: usize) -> usize {"
                          " if n == 0usize { return 0usize; }"
                          " return n + sum(n - 1usize); }"
                          "fn run() -> usize { var k: usize = 0usize;"
                          " while k < 2usize { k = k + 1usize; continue; }"
                          " return k + sum(4usize); }";
    CrustScriptModule *m = crust_script_compile(source, sizeof(source) - 1, 4096, NULL, NULL);
    CrustScript *s;
    unsigned i, polls = 0;
    CrustScriptResult result;
    CHECK(m);
    s = crust_script_create(m, 128, 6, NULL, 0, NULL);
    CHECK(s && crust_script_release(m));
    CHECK(crust_script_set_poll(s, always_yield, &polls));
    CHECK(crust_script_start(s, "run", NULL, 0, &result) == CRUST_SCRIPT_YIELDED);
    for (i = 1; i < 8; ++i) {
        CHECK(polls == i);
        CHECK(crust_script_resume(s, &result) == CRUST_SCRIPT_YIELDED);
    }
    CHECK(crust_script_resume(s, &result) == CRUST_SCRIPT_DONE);
    CHECK(polls == 8 && result.value == 12);
    CHECK(crust_script_destroy(s));
}

int main(void)
{
    char source[4096];
    CrustScriptError error;
    size_t n = read_source(source, sizeof(source));
    CrustScriptModule *m = crust_script_compile(source, n, SIZE, NULL, &error);
    if (!m)
        fprintf(stderr, "%zu: %s\n", error.offset, error.message);
    CHECK(m);
    interleave(m);
    nested();
    CHECK(crust_script_release(m));
    return EXIT_SUCCESS;
}
