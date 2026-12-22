/* SPDX-License-Identifier: Apache-2.0 */
#include "script.h"
#include <fenv.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CHECK(condition) check((condition), #condition, __LINE__)

static void check(bool passed, const char *expression, int line)
{
    if (!passed) {
        fprintf(stderr, "fenv.c:%d: %s failed\n", line, expression);
        exit(EXIT_FAILURE);
    }
}

static unsigned switches, fail_at;

int __real_fegetenv(fenv_t *env);
int __real_fesetenv(const fenv_t *env);
int __wrap_fegetenv(fenv_t *env);
int __wrap_fesetenv(const fenv_t *env);

int __wrap_fegetenv(fenv_t *env) { return ++switches == fail_at ? -1 : __real_fegetenv(env); }

int __wrap_fesetenv(const fenv_t *env) { return ++switches == fail_at ? -1 : __real_fesetenv(env); }

typedef struct {
    CrustScript *script;
    unsigned polls;
    unsigned actions;
    unsigned failure;
    int rounding;
} Host;

static void check_host(const Host *host)
{
    CHECK(fegetround() == host->rounding);
    CHECK(fetestexcept(FE_ALL_EXCEPT) == FE_INVALID);
}

static void action(void *user)
{
    Host *host = user;
    check_host(host);
    ++host->actions;
    CHECK(fesetround(FE_TOWARDZERO) == 0);
    CHECK(feraiseexcept(FE_DIVBYZERO) == 0);
}

static bool scoped(void *user)
{
    Host *host = user;
    int flags = host->polls++ ? FE_DIVBYZERO : 0;
    CHECK(fegetround() == FE_TONEAREST && fetestexcept(FE_ALL_EXCEPT) == flags);
    CHECK(!crust_script_with_host_fenv(host->script, NULL, NULL));
    if (host->failure)
        fail_at = switches + host->failure;
    bool ok = crust_script_with_host_fenv(host->script, action, host);
    fail_at = 0;
    CHECK(ok == !host->failure);
    if (!ok)
        return false;
    CHECK(fegetround() == FE_TONEAREST && fetestexcept(FE_ALL_EXCEPT) == flags);
    return host->polls == 1;
}

static bool plain(void *user)
{
    ++*(unsigned *)user;
    CHECK(fegetround() == FE_TONEAREST);
    return false;
}

static void ordinary(CrustScriptModule *module)
{
    CrustScript *s = crust_script_create(module, 128, 1, NULL, 0, NULL);
    CrustScriptResult result;
    unsigned polls = 0;
    CHECK(s);
    switches = 0;
    CHECK(crust_script_start(s, "run", NULL, 0, &result) == CRUST_SCRIPT_DONE);
    unsigned baseline = switches;
    CHECK(baseline > 0 && crust_script_set_poll(s, plain, &polls));
    switches = 0;
    CHECK(crust_script_start(s, "run", NULL, 0, &result) == CRUST_SCRIPT_DONE);
    CHECK(polls == 3 && switches == baseline && result.value == UINT64_C(0x3fb999999999999a));
    CHECK(crust_script_destroy(s));
}

static void trial(CrustScriptModule *module, unsigned failure)
{
    CrustScript *s = crust_script_create(module, 128, 1, NULL, 0, NULL);
    CrustScriptResult result;
    Host host = {s, 0, 0, failure, FE_UPWARD};
    CHECK(s && crust_script_set_poll(s, scoped, &host));
    CHECK(!crust_script_with_host_fenv(s, action, &host));
    CHECK(fesetround(host.rounding) == 0);
    CrustScriptStatus status = crust_script_start(s, "run", NULL, 0, &result);
    check_host(&host);
    if (failure) {
        CHECK(status == CRUST_SCRIPT_TRAPPED && strstr(result.reason, "numeric environment"));
        CHECK(host.polls == 1 && host.actions == (failure == 3));
        CHECK(crust_script_resume(s, NULL) == CRUST_SCRIPT_INVALID);
    } else {
        CHECK(status == CRUST_SCRIPT_YIELDED && host.actions == 1);
        CHECK(!crust_script_with_host_fenv(s, action, &host));
        host.rounding = FE_DOWNWARD;
        CHECK(fesetround(host.rounding) == 0);
        CHECK(crust_script_resume(s, &result) == CRUST_SCRIPT_DONE);
        CHECK(host.polls == 3 && host.actions == 3);
        CHECK(result.value == UINT64_C(0x3fb999999999999a));
        check_host(&host);
    }
    CHECK(crust_script_destroy(s));
}

int main(void)
{
    const char source[] = "fn run() -> f64 { var i: usize = 0usize;"
                          " while i < 2usize { var x: f64 = 1f64 / 0f64; i = i + 1usize; }"
                          " return 1f64 / 10f64; }";
    CrustScriptModule *m = crust_script_compile(source, sizeof(source) - 1, 4096, NULL, NULL);
    CHECK(m && fesetenv(FE_DFL_ENV) == 0);
    CHECK(fesetround(FE_UPWARD) == 0 && feraiseexcept(FE_INVALID) == 0);
    ordinary(m);
    for (unsigned failure = 0; failure <= 3; ++failure)
        trial(m, failure);
    CHECK(crust_script_release(m));
    puts("script: poll environment, scoped host work and switch failures passed");
    return 0;
}
