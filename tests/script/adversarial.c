/* SPDX-License-Identifier: Apache-2.0 */

#define _POSIX_C_SOURCE 200809L
#include "crust0.h"
#include "script.h"

#include <fenv.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define CHECK(condition) check((condition), #condition, __LINE__)

enum { ARENA = 4096, DATA_END = 512 };

static void check(bool passed, const char *expression, int line)
{
    if (!passed) {
        fprintf(stderr, "adversarial.c:%d: %s failed\n", line, expression);
        exit(EXIT_FAILURE);
    }
}

static CrustScriptModule *compile(const char *source)
{
    CrustScriptError error;
    CrustScriptModule *module = crust_script_compile(source, strlen(source), ARENA, NULL, &error);
    if (!module) {
        fprintf(stderr, "compile failed at byte %zu: %s\n%s\n", error.offset, error.message,
                source);
        exit(EXIT_FAILURE);
    }
    return module;
}

static CrustScript *instance(CrustScriptModule *module, size_t data_end, size_t frames)
{
    CrustScriptError error;
    CrustScript *script = crust_script_create(module, data_end, frames, NULL, 0, &error);
    if (!script) {
        fprintf(stderr, "create failed: %s\n", error.message);
        exit(EXIT_FAILURE);
    }
    return script;
}

static void rejected(const char *source, size_t size, size_t arena)
{
    CrustScriptError error = {0};
    CHECK(crust_script_compile(source, size, arena, NULL, &error) == NULL);
    CHECK(error.message[0] != '\0');
    CHECK(error.offset <= size);
}

static void inputs(void)
{
    const char ok[] = "fn get() -> i32 { return 1i32; }";
    const char prefix[] = "fn deep() -> u8 { return ";
    const char suffix[] = "1u8; }";
    char deep[sizeof(prefix) - 1 + 300 + sizeof(suffix) - 1];
    const char nul[] = "fn get() -> i32 { return 1i32; }\0fn more() -> unit {}";
    const char *large[] = {"const text: *u8 = \"123456789\"; fn f() -> *u8 { return text; }",
                           "fn f() -> unit { var big: [u8; 17] = uninit; }",
                           "fn f(p: *[u64; 3]) -> unit { *p = *p; }"};
    const char *bad[] = {"return 1i32;",
                         "fn foo() -> unit {",
                         "fn foo() -> unit {} fn foo() -> unit {}",
                         "fn foo(p: *Unknown) -> unit {}",
                         "fn foo() -> unit { var a: [u64; 9223372036854775807] = uninit; }",
                         "fn foo() -> u32 { return -1i32; }",
                         "extern fn denied() -> unit = \"native\"; fn foo() -> unit { denied(); }"};
    CrustScriptModule *module;
    CrustScriptError error;
    size_t i;
    for (i = 0; i < sizeof(bad) / sizeof(*bad); ++i)
        rejected(bad[i], strlen(bad[i]), ARENA);
    for (i = 0; i < sizeof(large) / sizeof(*large); ++i) {
        rejected(large[i], strlen(large[i]), 16);
        CHECK(crust_script_release(compile(large[i])));
    }
    memcpy(deep, prefix, sizeof(prefix) - 1);
    memset(deep + sizeof(prefix) - 1, '~', 300);
    memcpy(deep + sizeof(prefix) - 1 + 300, suffix, sizeof(suffix) - 1);
    rejected(deep, sizeof(deep), ARENA);
    rejected(nul, sizeof(nul) - 1, ARENA);
    rejected(ok, sizeof(ok) - 1, 0);
    rejected(ok, sizeof(ok) - 1, 8);
    rejected(ok, sizeof(ok) - 1, ARENA - 1);
    rejected(ok, sizeof(ok) - 1, UINT64_C(1) << 32);
    module = compile(ok);
    CHECK(crust_script_create(module, DATA_END, 0, NULL, 0, &error) == NULL);
    CHECK(crust_script_create(module, DATA_END, SIZE_MAX, NULL, 0, &error) == NULL);
    CHECK(crust_script_create(module, ARENA + 1, 1, NULL, 0, &error) == NULL);
    CHECK(crust_script_create(module, 0, 1, NULL, 0, &error) == NULL);
    CHECK(crust_script_release(module));
}

static void expect_trap(CrustScript *script, const char *name, const uint64_t *args, size_t count)
{
    CrustScriptResult result;
    CHECK(crust_script_start(script, name, args, count, &result) == CRUST_SCRIPT_TRAPPED);
    CHECK(result.reason && result.reason[0]);
    CHECK(crust_script_resume(script, NULL) == CRUST_SCRIPT_INVALID);
    CHECK(crust_script_start(script, name, args, count, NULL) == CRUST_SCRIPT_INVALID);
}

static void trap_once(CrustScriptModule *module, const char *name, uint64_t argument)
{
    CrustScript *script = instance(module, DATA_END, 1);
    expect_trap(script, name, &argument, 1);
    CHECK(crust_script_destroy(script));
}

static void span_edges(unsigned width)
{
    char program[512];
    const unsigned bits = width * 8;
    const unsigned last = ARENA - width;
    const int size =
        snprintf(program, sizeof(program),
                 "fn roundtrip() -> u%u { *(%uusize as *u%u) = 77u%u; return *(%uusize as *u%u); }"
                 "fn edge() -> u%u { *(0usize as *u8) = 42u8;"
                 " *(~0usize as *u%u) = ~0u%u; return *(%uusize as *u%u); }"
                 "fn zero() -> u8 { return *(%uusize as *u8); }"
                 "fn low() -> u%u { *(7usize as *u%u) = 9u%u; return *(%uusize as *u%u); }"
                 "fn tail() -> u%u { return *(~0usize as *u%u); }",
                 bits, last, bits, bits, last, bits, bits, bits, bits, ARENA - 1, bits, ARENA, bits,
                 bits, bits, ARENA + 7, bits, bits, bits);
    CrustScriptModule *module;
    CrustScript *script;
    CrustScriptResult result;
    uint64_t value = 0;
    CHECK(size > 0 && (size_t)size < sizeof(program));
    module = compile(program);
    memset(program, 0, sizeof(program));
    script = instance(module, DATA_END, 1);
    CHECK(crust_script_start(script, "roundtrip", NULL, 0, &result) == CRUST_SCRIPT_DONE &&
          result.value == 77);
    CHECK(crust_script_read(script, last, &value, width));
    CHECK(value == 77);
    CHECK(!crust_script_read(script, last + 1, &value, width));
    CHECK(!crust_script_write(script, last + 1, &value, width));
    CHECK(!crust_script_write(script, SIZE_MAX - 1, &value, sizeof(value)));
    CHECK(!crust_script_read(script, 8, &value, SIZE_MAX));
    CHECK(crust_script_start(script, "edge", NULL, 0, &result) == CRUST_SCRIPT_DONE &&
          result.value == (UINT64_MAX >> (64 - bits)));
    CHECK(crust_script_start(script, "zero", NULL, 0, &result) == CRUST_SCRIPT_DONE &&
          result.value == 42);
    CHECK(crust_script_start(script, "low", NULL, 0, &result) == CRUST_SCRIPT_DONE &&
          result.value == 9);
    CrustScript *other = instance(module, DATA_END, 1);
    CHECK(crust_script_start(other, "tail", NULL, 0, &result) == CRUST_SCRIPT_DONE &&
          result.value == 0);
    CHECK(crust_script_start(script, "tail", NULL, 0, &result) == CRUST_SCRIPT_DONE &&
          result.value == (UINT64_MAX >> (64 - bits)));
    CHECK(crust_script_destroy(other));
    CHECK(crust_script_destroy(script));
    CHECK(crust_script_release(module));
}

static void trap_location(void)
{
    const char program[] = "fn stop() -> unit { trap; } fn run() -> unit { stop(); }";
    CrustScriptModule *module = compile(program);
    CrustScript *script = instance(module, DATA_END, 2);
    CrustScriptResult result;
    CHECK(crust_script_release(module));
    CHECK(crust_script_start(script, "run", NULL, 0, &result) == CRUST_SCRIPT_TRAPPED);
    CHECK(result.offset == (size_t)(strstr(program, "trap") - program));
    CHECK(crust_script_destroy(script));
}

static void high_bits(void)
{
    const uint64_t args[] = {UINT64_MAX - 7, 4};
    CrustScriptModule *module = compile("fn change(raw: usize, i: usize) -> usize {"
                                        "  var p: *u64 = raw as *u64;"
                                        "  p[i] = 123u64; return p as usize; }");
    CrustScript *a = instance(module, DATA_END, 1);
    CrustScript *b = instance(module, DATA_END, 1);
    CrustScriptResult result;
    uint64_t word = 55;
    CHECK(crust_script_release(module));
    CHECK(crust_script_write(b, 24, &word, sizeof(word)));
    CHECK(crust_script_start(a, "change", args, 2, &result) == CRUST_SCRIPT_DONE &&
          result.value == args[0]);
    CHECK(crust_script_read(a, 24, &word, sizeof(word)) && word == 123);
    CHECK(crust_script_read(b, 24, &word, sizeof(word)) && word == 55);
    CHECK(!crust_script_read(a, ARENA + 24, &word, sizeof(word)));
    CHECK(!crust_script_write(a, 0, &word, sizeof(word)));
    CHECK(crust_script_destroy(a));
    CHECK(crust_script_destroy(b));
}

static void control_integrity(void)
{
    const char program[] = "fn clear() -> usize {"
                           "  *(8usize as *u64) = 0u64; *(16usize as *u64) = 0u64;"
                           "  *(24usize as *u64) = 0u64; *(32usize as *u64) = 0u64;"
                           "  *(40usize as *u64) = 0u64; *(48usize as *u64) = 0u64;"
                           "  *(56usize as *u64) = 0u64; return 2usize;"
                           "}"
                           "fn add(x: usize) -> usize { return x + clear(); }"
                           "fn outer(y: usize) -> usize { return y * add(3usize); }";
    const uint64_t arg = 17;
    CrustScriptError error;
    CrustScriptModule *module =
        crust_script_compile(program, sizeof(program) - 1, 64, NULL, &error);
    CrustScript *script;
    CrustScriptResult result;
    unsigned char arena[56];
    const unsigned char zero[56] = {0};
    CHECK(module != NULL);
    script = instance(module, 16, 3);
    CHECK(crust_script_release(module));
    memset(arena, 0xff, sizeof(arena));
    CHECK(crust_script_write(script, 8, arena, sizeof(arena)));
    CHECK(crust_script_start(script, "outer", &arg, 1, &result) == CRUST_SCRIPT_DONE &&
          result.value == 85);
    CHECK(crust_script_read(script, 8, arena, sizeof(arena)));
    CHECK(memcmp(arena, zero, sizeof(arena)) == 0);
    CHECK(crust_script_destroy(script));
}

static void arithmetic_traps(void)
{
    CrustScriptModule *module =
        compile("fn divide(x: i64) -> i64 { return -9223372036854775808i64 / x; }"
                "fn modulo(x: i8) -> i8 { return -128i8 % x; }"
                "fn left(x: u8) -> u8 { return 1u8 << x; }"
                "fn right(x: i32) -> i32 { return -1i32 >> x; }");
    trap_once(module, "divide", 0);
    trap_once(module, "divide", UINT64_MAX);
    trap_once(module, "modulo", 0);
    trap_once(module, "modulo", 255);
    trap_once(module, "left", 8);
    trap_once(module, "right", UINT32_MAX);
    CHECK(crust_script_release(module));
}

static void *deep_call(void *user)
{
    const uint64_t depth = 100000;
    CrustScript *s = user;
    CrustScriptResult result;
    CHECK(crust_script_start(s, "sum", &depth, 1, &result) == CRUST_SCRIPT_DONE);
    CHECK(result.value == depth * (depth + 1) / 2);
    return NULL;
}

static void native_stack(void)
{
    const char source[] = "fn sum(n: usize) -> usize {"
                          " if n == 0usize { return 0usize; }"
                          " return n + sum(n - 1usize); }";
    CrustScriptModule *m = crust_script_compile(source, sizeof(source) - 1, 1u << 20, NULL, NULL);
    CrustScript *s;
    pthread_attr_t attr;
    pthread_t thread;
    CHECK(m);
    s = instance(m, DATA_END, 100001);
    CHECK(crust_script_release(m));
    CHECK(pthread_attr_init(&attr) == 0);
    CHECK(pthread_attr_setstacksize(&attr, 65536) == 0);
    CHECK(pthread_create(&thread, &attr, deep_call, s) == 0);
    CHECK(pthread_attr_destroy(&attr) == 0);
    CHECK(pthread_join(thread, NULL) == 0);
    CHECK(crust_script_destroy(s));
}

static void stack_limits(void)
{
    const uint64_t depth = 3;
    CrustScriptModule *module = compile("fn recurse(n: usize) -> usize {"
                                        "  if n == 0usize { return 1usize; }"
                                        "  var p: *usize = &n;"
                                        "  return recurse(n - 1usize) + *p;"
                                        "}");
    CrustScript *good = instance(module, DATA_END, 4);
    CrustScript *frames = instance(module, DATA_END, 3);
    CrustScript *arena = instance(module, ARENA - 8, 32);
    CrustScriptResult result;
    CHECK(crust_script_release(module));
    expect_trap(frames, "recurse", &depth, 1);
    expect_trap(arena, "recurse", &depth, 1);
    CHECK(crust_script_start(good, "recurse", &depth, 1, &result) == CRUST_SCRIPT_DONE &&
          result.value == 7);
    CHECK(crust_script_destroy(good));
    CHECK(crust_script_destroy(frames));
    CHECK(crust_script_destroy(arena));
}

// The target CRT determines which exception flags a decimal conversion sets.
static int parse_flags(const char *text, bool valid)
{
    CrustSource source = {"literal", (const unsigned char *)text, strlen(text), 1};
    CrustContext ctx;
    CrustTypeKind type;
    uint64_t bits;
    int flags;
    crust_context_init(&ctx, NULL);
    CHECK(feclearexcept(FE_ALL_EXCEPT) == 0);
    CHECK(crust_try_float_literal(&ctx, &source, 0, source.size, &type, &bits) == valid);
    flags = fetestexcept(FE_ALL_EXCEPT);
    crust_context_destroy(&ctx);
    CHECK(feclearexcept(FE_ALL_EXCEPT) == 0);
    return flags;
}

static void float_environment(void)
{
    const char overflow[] = "fn overflow() -> f64 { return 1e309f64; }";
    CrustScriptModule *module;
    CrustScript *script;
    CrustScriptResult result;
    fenv_t saved;
    CHECK(fegetenv(&saved) == 0);
    CHECK(fesetenv(FE_DFL_ENV) == 0);
    int overflow_flags = parse_flags("1e309f64", false);
    rejected(overflow, sizeof(overflow) - 1, ARENA);
    CHECK(fetestexcept(FE_ALL_EXCEPT) == overflow_flags);
    CHECK(fesetround(FE_DOWNWARD) == 0);
    int literal_flags = parse_flags("1.0000000000000002f64", true);
    CHECK(feraiseexcept(FE_INVALID) == 0);
    module = compile("fn literal() -> f64 { return 1.0000000000000002f64; }"
                     "fn ratio() -> f64 { return 1f64 / 10f64; }"
                     "fn fail() -> unit { var x: f64 = 1f64 / 0f64; trap; }");
    CHECK(fegetround() == FE_DOWNWARD &&
          fetestexcept(FE_ALL_EXCEPT) == (FE_INVALID | literal_flags));
    CHECK(feclearexcept(FE_INEXACT) == 0);
    script = instance(module, DATA_END, 1);
    CHECK(crust_script_release(module));
    CHECK(fesetround(FE_UPWARD) == 0);
    CHECK(crust_script_start(script, "literal", NULL, 0, &result) == CRUST_SCRIPT_DONE &&
          result.value == UINT64_C(0x3ff0000000000000));
    crust_script_interrupt(script);
    CHECK(crust_script_start(script, "ratio", NULL, 0, &result) == CRUST_SCRIPT_YIELDED);
    CHECK(fegetround() == FE_UPWARD && fetestexcept(FE_ALL_EXCEPT) == FE_INVALID);
    CHECK(fesetround(FE_DOWNWARD) == 0);
    CHECK(crust_script_resume(script, &result) == CRUST_SCRIPT_DONE &&
          result.value == UINT64_C(0x3fb9999999999999));
    CHECK(fegetround() == FE_DOWNWARD && fetestexcept(FE_ALL_EXCEPT) == (FE_INVALID | FE_INEXACT));
    expect_trap(script, "fail", NULL, 0);
    CHECK(fegetround() == FE_DOWNWARD &&
          fetestexcept(FE_ALL_EXCEPT) == (FE_INVALID | FE_INEXACT | FE_DIVBYZERO));
    CHECK(crust_script_destroy(script));
    CHECK(fesetenv(&saved) == 0);
}

static void *request_interrupt(void *script)
{
    const struct timespec delay = {0, 5000000};
    CHECK(nanosleep(&delay, NULL) == 0);
    crust_script_interrupt(script);
    return NULL;
}

static void interrupt_loop(CrustScript *script)
{
    pthread_t sender;
    CHECK(pthread_create(&sender, NULL, request_interrupt, script) == 0);
    CrustScriptStatus status = crust_script_resume(script, NULL);
    CHECK(pthread_join(sender, NULL) == 0);
    CHECK(status == CRUST_SCRIPT_YIELDED);
}

static void scheduler(void)
{
    const uint64_t args[] = {32, UINT64_C(0x4000000000000000)};
    const uint64_t stop = 1;
    CrustScriptModule *module =
        compile("fn inner(p: *usize) -> f64 {"
                "  p[0usize] = p[0usize] + 1usize;"
                "  label again;"
                "  if p[1usize] == 0usize { goto again; }"
                "  return 3f64;"
                "}"
                "fn middle(p: *usize, x: f64) -> f64 { return x * inner(p); }"
                "fn top(p: *usize, x: f64) -> f64 { return x + middle(p, x + 1f64); }");
    CrustScript *a = instance(module, DATA_END, 3);
    CrustScript *b = instance(module, DATA_END, 3);
    CrustScriptResult result;
    uint64_t entries = 0;
    CHECK(crust_script_release(module));
    CHECK(crust_script_resume(a, NULL) == CRUST_SCRIPT_INVALID);
    CHECK(crust_script_start(a, "missing", args, 2, NULL) == CRUST_SCRIPT_INVALID);
    CHECK(crust_script_start(a, "top", args, 1, NULL) == CRUST_SCRIPT_INVALID);
    crust_script_interrupt(a);
    crust_script_interrupt(a);
    CHECK(crust_script_start(a, "top", args, 2, &result) == CRUST_SCRIPT_YIELDED);
    CHECK(crust_script_start(a, "top", args, 2, NULL) == CRUST_SCRIPT_INVALID);
    CHECK(crust_script_read(a, 32, &entries, sizeof(entries)) && entries == 0);
    do {
        interrupt_loop(a);
        CHECK(crust_script_read(a, 32, &entries, sizeof(entries)));
    } while (entries == 0);
    CHECK(entries == 1);
    CHECK(crust_script_read(b, 32, &entries, sizeof(entries)) && entries == 0);
    CHECK(crust_script_write(b, 40, &stop, sizeof(stop)));
    CHECK(crust_script_start(b, "top", args, 2, &result) == CRUST_SCRIPT_DONE &&
          result.value == UINT64_C(0x4026000000000000));
    interrupt_loop(a);
    CHECK(crust_script_write(a, 40, &stop, sizeof(stop)));
    CHECK(crust_script_resume(a, &result) == CRUST_SCRIPT_DONE &&
          result.value == UINT64_C(0x4026000000000000));
    CHECK(crust_script_read(a, 32, &entries, sizeof(entries)) && entries == 1);
    CHECK(crust_script_resume(a, NULL) == CRUST_SCRIPT_INVALID);
    crust_script_interrupt(a);
    CHECK(crust_script_start(a, "top", args, 2, NULL) == CRUST_SCRIPT_YIELDED);
    CHECK(crust_script_destroy(a));
    CHECK(crust_script_destroy(b));
}

int main(void)
{
    unsigned width;
    inputs();
    for (width = 1; width <= 8; width *= 2)
        span_edges(width);
    high_bits();
    trap_location();
    control_integrity();
    arithmetic_traps();
    stack_limits();
    native_stack();
    float_environment();
    scheduler();
    puts("script: input, confinement, stacks, FP environment, and interleaving passed");
    return EXIT_SUCCESS;
}
