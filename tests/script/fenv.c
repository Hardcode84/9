/* SPDX-License-Identifier: Apache-2.0 */
#include "script.h"
#include <fenv.h>
#include <stdio.h>
#include <stdlib.h>

#define CHECK(condition) check((condition), #condition, __LINE__)

static void check(bool passed, const char *expression, int line)
{
    if (!passed) {
        fprintf(stderr, "fenv.c:%d: %s failed\n", line, expression);
        exit(EXIT_FAILURE);
    }
}

static bool poll(void *user)
{
    unsigned *polls = user;
    if (++*polls == 1) {
        CHECK(fegetround() == FE_TONEAREST);
        CHECK(fetestexcept(FE_ALL_EXCEPT) == 0);
        CHECK(fesetround(FE_UPWARD) == 0);
        CHECK(feraiseexcept(FE_INVALID) == 0);
    } else {
        CHECK(*polls == 2 && fegetround() == FE_DOWNWARD);
        CHECK(fetestexcept(FE_ALL_EXCEPT) == (FE_INVALID | FE_DIVBYZERO | FE_OVERFLOW));
    }
    return false;
}

static bool change(void *user, void *view, void *args, size_t count, void *result)
{
    (void)user;
    (void)view;
    (void)args;
    (void)result;
    fexcept_t flags;
    CHECK(count == 0 && fegetround() == FE_UPWARD);
    CHECK(fetestexcept(FE_ALL_EXCEPT) == (FE_INVALID | FE_DIVBYZERO));
    CHECK(fegetexceptflag(&flags, FE_ALL_EXCEPT) == 0);
    CHECK(fesetround(FE_DOWNWARD) == 0);
    CHECK(fesetexceptflag(&flags, FE_ALL_EXCEPT) == 0);
    CHECK(feraiseexcept(FE_OVERFLOW) == 0);
    return true;
}

int main(void)
{
    const char source[] = "fn run() -> f64 { var x: f64 = 1f64 / 0f64;"
                          " change(); return 1f64 / 10f64; }";
    const char api[] = "extern fn change() -> unit = \"change\";";
    const CrustScriptBinding binding = {"change", change, NULL};
    CrustScriptModule *m;
    CrustScript *s;
    CrustScriptResult result;
    unsigned polls = 0;
    fenv_t saved;

    CHECK(fesetround(FE_TOWARDZERO) == 0);
    CHECK(feraiseexcept(FE_UNDERFLOW) == 0);
    CHECK(fegetenv(&saved) == 0);
    CHECK(fesetenv(FE_DFL_ENV) == 0);
    m = crust_script_compile(source, sizeof(source) - 1, 4096, api, NULL);
    CHECK(m);
    s = crust_script_create(m, 128, 1, &binding, 1, NULL);
    CHECK(s && crust_script_release(m));
    CHECK(crust_script_set_poll(s, poll, &polls));
    CHECK(crust_script_start(s, "run", NULL, 0, &result) == CRUST_SCRIPT_DONE);
    CHECK(polls == 2 && result.value == UINT64_C(0x3fb9999999999999));
    CHECK(fegetround() == FE_DOWNWARD);
    CHECK(fetestexcept(FE_ALL_EXCEPT) == (FE_INVALID | FE_DIVBYZERO | FE_OVERFLOW | FE_INEXACT));
    CHECK(crust_script_destroy(s));
    CHECK(fesetenv(&saved) == 0);
    CHECK(fegetround() == FE_TOWARDZERO && fetestexcept(FE_UNDERFLOW));
    puts("script: shared floating-point controls, flags and explicit host restoration passed");
    return 0;
}
