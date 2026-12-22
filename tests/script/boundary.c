/* SPDX-License-Identifier: Apache-2.0 */

#include "script.h"

#include <fenv.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CHECK(condition) check((condition), #condition, __LINE__)

enum { ARENA = 4096, END = 512, OUT = 256 };

typedef struct {
    CrustScript *active;
    uint64_t value;
    unsigned calls;
    bool yield;
    bool fail;
} Host;

static const char interface[] =
    "extern fn change(tag: *u8, out: *u8, value: i8) -> i8 = \"service.change\";"
    "extern fn marker() -> u32 = \"service.marker\";";

static const char source[] =
    "const message: *u8 = \"A\\0B\";"
    "const cb: fn(*u8, *u8, i8) -> i8 = change;"
    "fn run(p: *u8) -> i64 { return cb(message, p, -1i8) as i64; }"
    "fn ratio(p: *u8) -> f64 { change(message, p, -1i8); return 1f64 / 10f64; }"
    "fn signedDiv(p: *u8) -> i8 { return -128i8 / change(message, p, -1i8); }"
    "fn dispatch(f: fn(*u8, *u8, i8) -> i8, p: *u8) -> i8 { return f(message, p, -1i8); }"
    "fn getHost() -> fn(*u8, *u8, i8) -> i8 { return cb; }"
    "fn other(tag: *u8, out: *u16, value: i8) -> i8 { return value; }"
    "fn getOther() -> fn(*u8, *u16, i8) -> i8 { return other; }"
    "fn local(tag: *u8, out: *u8, value: i8) -> i8 { return value + 3i8; }"
    "fn getLocal() -> fn(*u8, *u8, i8) -> i8 { return local; }"
    "fn stamp() -> u32 { return marker(); }";

static void check(bool passed, const char *expression, int line)
{
    if (!passed) {
        fprintf(stderr, "boundary.c:%d: %s failed\n", line, expression);
        exit(EXIT_FAILURE);
    }
}

static CrustScriptModule *compile(const char *text, const char *api)
{
    CrustScriptError error;
    CrustScriptModule *m = crust_script_compile(text, strlen(text), ARENA, api, &error);
    if (!m) {
        fprintf(stderr, "compile failed at byte %zu: %s\n", error.offset, error.message);
        exit(EXIT_FAILURE);
    }
    return m;
}

static uint64_t call(CrustScript *s, const char *name, const uint64_t *args, size_t count)
{
    CrustScriptResult result;
    CHECK(crust_script_start(s, name, args, count, &result) == CRUST_SCRIPT_DONE);
    return result.value;
}

static void host_environment(void)
{
    CHECK(fegetround() == FE_UPWARD);
    CHECK(fetestexcept(FE_ALL_EXCEPT) == FE_INVALID);
}

static bool change(void *user, void *v, void *input, size_t count, void *output)
{
    const uint64_t *args = input;
    uint64_t *result = output;
    Host *host = user;
    unsigned char bytes[4];
    fenv_t saved;
    host_environment();
    CHECK(count == 3 && args[1] == OUT && args[2] == 255);
    CHECK(crust_script_view_read(v, args[0], bytes, sizeof(bytes)));
    CHECK(memcmp(bytes, "A\0B", sizeof(bytes)) == 0);
    CHECK(!crust_script_view_write(v, args[0], bytes, 1));
    CHECK(!crust_script_view_read(v, ARENA + args[0], bytes, 1));
    CHECK(!crust_script_view_read(v, ARENA - 1, bytes, 2));
    CHECK(!crust_script_view_write(v, ARENA - 1, bytes, 2));
    CHECK(!crust_script_view_write(v, SIZE_MAX, bytes, 2));
    CHECK(!crust_script_view_write(v, args[1], bytes, SIZE_MAX));
    CHECK(!crust_script_read(host->active, OUT, bytes, 1));
    CHECK(!crust_script_write(host->active, OUT, bytes, 1));
    CHECK(!crust_script_destroy(host->active));
    CHECK(crust_script_resume(host->active, NULL) == CRUST_SCRIPT_INVALID);
    CHECK(crust_script_start(host->active, "stamp", NULL, 0, NULL) == CRUST_SCRIPT_INVALID);
    CHECK(crust_script_view_write(v, args[1], bytes, sizeof(bytes)));
    CHECK(fegetenv(&saved) == 0);
    CHECK(fesetround(FE_TOWARDZERO) == 0);
    CHECK(feraiseexcept(FE_OVERFLOW) == 0);
    CHECK(fesetenv(&saved) == 0);
    ++host->calls;
    *result = host->value;
    if (host->yield)
        crust_script_interrupt(host->active);
    return !host->fail;
}

static bool marker(void *user, void *view, void *input, size_t count, void *output)
{
    const uint64_t *args = input;
    uint64_t *result = output;
    (void)user;
    (void)view;
    (void)args;
    CHECK(count == 0);
    *result = UINT64_C(0xdeadbeef00000123);
    return true;
}

static CrustScript *instance(CrustScriptModule *m, Host *host)
{
    const CrustScriptBinding bindings[] = {{"service.marker", marker, NULL},
                                           {"service.change", change, host}};
    CrustScriptError error;
    host->active = crust_script_create(m, END, 2, bindings, 2, &error);
    CHECK(host->active != NULL);
    return host->active;
}

static void invalid_bindings(CrustScriptModule *m)
{
    const char script[] = "fn get() -> unit {}";
    const char aliases[] =
        "extern fn one() -> unit = \"shared\"; extern fn two() -> u8 = \"shared\";";
    CrustScriptBinding bindings[] = {{"marker", marker, NULL}, {"service.change", change, NULL}};
    CrustScriptError error;
    CHECK(!crust_script_compile(script, sizeof(script) - 1, ARENA, aliases, &error));
    CHECK(!crust_script_compile(script, sizeof(script) - 1, ARENA, "fn extra() -> unit {} extra();",
                                &error));
    CHECK(error.in_interface);
    CHECK(!crust_script_compile(source, sizeof(source) - 1, ARENA, NULL, &error));
    CHECK(!crust_script_create(m, END, 2, bindings, 1, &error));
    CHECK(!crust_script_create(m, END, 2, bindings, 2, &error));
    bindings[0] = bindings[1];
    CHECK(!crust_script_create(m, END, 2, bindings, 2, &error));
    bindings[0].name = "service.marker";
    bindings[0].call = NULL;
    CHECK(!crust_script_create(m, END, 2, bindings, 2, &error));
}

static void callbacks(CrustScriptModule *m)
{
    const uint64_t arg = OUT;
    Host a = {NULL, UINT64_C(0xdeadbeef00000080), 0, true, false};
    Host b = {NULL, 23, 0, false, false};
    CrustScript *first = instance(m, &a);
    CrustScript *second = instance(m, &b);
    CrustScriptResult result;
    unsigned char bytes[4];
    CHECK(crust_script_start(first, "marker", NULL, 0, NULL) == CRUST_SCRIPT_INVALID);
    CHECK(crust_script_start(first, "service.marker", NULL, 0, NULL) == CRUST_SCRIPT_INVALID);
    CHECK(call(first, "stamp", NULL, 0) == 0x123);
    CHECK(crust_script_start(first, "run", &arg, 1, NULL) == CRUST_SCRIPT_YIELDED);
    CHECK(a.calls == 1 && b.calls == 0);
    host_environment();
    CHECK(crust_script_read(first, OUT, bytes, 4) && memcmp(bytes, "A\0B", 4) == 0);
    CHECK(crust_script_read(second, OUT, bytes, 4) && memcmp(bytes, "\0\0\0", 4) == 0);
    CHECK(call(second, "run", &arg, 1) == 23);
    CHECK(crust_script_resume(first, &result) == CRUST_SCRIPT_DONE &&
          result.value == UINT64_MAX - 127);
    CHECK(a.calls == 1 && b.calls == 1);
    CHECK(call(second, "ratio", &arg, 1) == UINT64_C(0x3fb999999999999a));
    CHECK(fetestexcept(FE_ALL_EXCEPT) == (FE_INVALID | FE_INEXACT));
    CHECK(feclearexcept(FE_INEXACT) == 0);
    host_environment();
    a.fail = true;
    CHECK(crust_script_start(first, "run", &arg, 1, NULL) == CRUST_SCRIPT_TRAPPED);
    host_environment();
    CHECK(crust_script_resume(first, NULL) == CRUST_SCRIPT_INVALID);
    b.value = UINT64_C(0xdeadbeef000000ff);
    CHECK(crust_script_start(second, "signedDiv", &arg, 1, NULL) == CRUST_SCRIPT_TRAPPED);
    host_environment();
    CHECK(crust_script_destroy(first));
    CHECK(crust_script_destroy(second));
}

static bool truth(void *user, void *view, void *input, size_t count, void *output)
{
    Host *host = user;
    uint64_t *result = output;
    (void)view;
    CHECK(count == 1 && *(const uint64_t *)input == 0x123 && *result == 0);
    ++host->calls;
    *result = host->value;
    crust_script_interrupt(host->active);
    return !host->fail;
}

static void named_imports(void)
{
    const char code[] = "fn answer() -> bool {return (truth)(marker());}";
    const char api[] = "extern fn marker() -> u32 = \"marker\";"
                       "extern fn truth(x:u32) -> bool = \"test\";";
    const size_t site = (size_t)(strstr(code, "(marker") - code);
    CrustScriptModule *m = compile(code, api);
    Host h = {NULL, UINT64_C(1) << 40, 0, true, false};
    const CrustScriptBinding bindings[] = {{"test", truth, &h}, {"marker", marker, NULL}};
    CrustScriptResult r;
    h.active = crust_script_create(m, END, 1, bindings, 2, NULL);
    CHECK(h.active && crust_script_release(m));
    CHECK(crust_script_start(h.active, "answer", NULL, 0, &r) == CRUST_SCRIPT_YIELDED);
    CHECK(!r.in_interface && r.offset == site && h.calls == 1);
    CHECK(crust_script_resume(h.active, &r) == CRUST_SCRIPT_DONE && r.value == 1 && h.calls == 1);
    h.fail = true;
    CHECK(crust_script_start(h.active, "answer", NULL, 0, &r) == CRUST_SCRIPT_TRAPPED);
    CHECK(!r.in_interface && r.offset == site && !strcmp(r.reason, "host operation failed"));
    CHECK(h.calls == 2 && crust_script_resume(h.active, NULL) == CRUST_SCRIPT_INVALID);
    CHECK(crust_script_destroy(h.active));
}

static void indirect(CrustScriptModule *m)
{
    Host host = {NULL, 11, 0, false, false};
    CrustScript *s = instance(m, &host);
    uint64_t args[] = {call(s, "getLocal", NULL, 0), OUT};
    const uint64_t wrong[] = {0, UINT64_MAX, call(s, "getOther", NULL, 0)};
    size_t i;
    CHECK(call(s, "dispatch", args, 2) == 2);
    CHECK(host.calls == 0);
    args[0] = call(s, "getHost", NULL, 0);
    CHECK(call(s, "dispatch", args, 2) == 11);
    CHECK(host.calls == 1);
    CHECK(crust_script_destroy(s));
    for (i = 0; i < sizeof(wrong) / sizeof(*wrong); ++i) {
        s = instance(m, &host);
        args[0] = wrong[i];
        CHECK(crust_script_start(s, "dispatch", args, 2, NULL) == CRUST_SCRIPT_TRAPPED);
        CHECK(host.calls == 1);
        CHECK(crust_script_destroy(s));
    }
}

static void private_data(void)
{
    CrustScriptModule *m = compile("const key: u64 = 123456u64;"
                                   "fn keyAddress() -> *u64 { return &key; }"
                                   "fn text() -> *u8 { return \"hello\"; }"
                                   "fn overwrite(p: *u8) -> unit { *p = 255u8; }",
                                   NULL);
    const char *getters[] = {"keyAddress", "text"};
    const uint64_t key = 123456;
    const size_t start = crust_script_data_start(m);
    size_t i;
    for (i = 0; i < 2; ++i) {
        CrustScript *s = crust_script_create(m, END, 1, NULL, 0, NULL);
        uint64_t off;
        uint64_t bytes = 0;
        CHECK(s != NULL);
        off = call(s, getters[i], NULL, 0);
        CHECK(off >= 8 && off < start);
        CHECK(crust_script_write(s, start, &key, sizeof(key)));
        CHECK(!crust_script_write(s, start - 1, &key, sizeof(key)));
        CHECK(!crust_script_write(s, off, &bytes, 1));
        CHECK(crust_script_read(s, off, &bytes, sizeof(bytes)));
        if (i == 0)
            CHECK(bytes == key);
        else
            CHECK(memcmp(&bytes, "hello", 6) == 0);
        off += ARENA;
        CHECK(call(s, "overwrite", &off, 1) == 0);
        CHECK(crust_script_read(s, off - ARENA, &bytes, 1) && (bytes & 255) == 255);
        CHECK(crust_script_destroy(s));
    }
    CHECK(crust_script_release(m));
}

static void large_copy(unsigned width)
{
    enum { CAPACITY = 8192, SOURCE = 16 };
    char text[512];
    const unsigned start = CAPACITY + 4096 - width;
    int len = snprintf(text, sizeof(text),
                       "fn save() -> unit { *(~0usize as *[u8; %u]) = *(16usize as *[u8; %u]); }"
                       "fn load() -> unit { *(16usize as *[u8; %u]) = *(~0usize as *[u8; %u]); }",
                       width, width, width, width);
    unsigned char data[4098], result[4098], edge[2] = {23, 0};
    CrustScriptModule *m;
    CrustScript *s;
    CHECK(len > 0 && (size_t)len < sizeof(text));
    m = crust_script_compile(text, (size_t)len, CAPACITY, NULL, NULL);
    CHECK(m != NULL);
    s = crust_script_create(m, CAPACITY, 1, NULL, 0, NULL);
    CHECK(s != NULL);
    memset(data, 0xa5, width);
    data[width - 1] = 87;
    CHECK(crust_script_write(s, SOURCE, data, width));
    CHECK(crust_script_write(s, start - 1, edge, sizeof(edge)));
    CHECK(call(s, "save", NULL, 0) == 0);
    CHECK(crust_script_read(s, start - 1, edge, sizeof(edge)));
    CHECK(edge[0] == 23 && edge[1] == data[0]);
    CHECK(!crust_script_read(s, start, result, width));
    memset(result, 0, width);
    CHECK(crust_script_write(s, SOURCE, result, width));
    CHECK(call(s, "load", NULL, 0) == 0);
    CHECK(crust_script_read(s, SOURCE, result, width) && memcmp(result, data, width) == 0);
    CHECK(crust_script_destroy(s));
    CHECK(crust_script_release(m));
}

static void aggregates(void)
{
    CrustScriptModule *m =
        compile("record Pair { x: u64; y: u64; }"
                "record Flags { first: bool; second: bool; }"
                "fn field() -> bool { return (make Flags {first:false, second:true}).first; }"
                "const values: Pair = make Pair { y: 22u64, x: 11u64 };"
                "fn copy(p: *Pair, q: *Pair) -> unit { *p = *q; }"
                "fn address() -> *Pair { return &values; }"
                "fn cutStore() -> unit { *(4088usize as *Pair) = values; }"
                "fn cutLoad() -> unit { *(256usize as *Pair) = *(4088usize as *Pair); }"
                "fn select(i: usize) -> bool { return make [bool; 2] { false, true }[i]; }",
                NULL);
    CrustScript *s = crust_script_create(m, END, 1, NULL, 0, NULL);
    const uint64_t index[] = {0, 1};
    uint64_t pair[3] = {0};
    uint64_t args[2];
    CHECK(s != NULL);
    args[0] = OUT;
    args[1] = call(s, "address", NULL, 0);
    CHECK(call(s, "copy", args, 2) == 0);
    args[0] = OUT + 8;
    args[1] = OUT;
    CHECK(call(s, "copy", args, 2) == 0);
    CHECK(crust_script_read(s, OUT, pair, sizeof(pair)));
    CHECK(pair[0] == 11 && pair[1] == 11 && pair[2] == 22);
    args[0] = call(s, "address", NULL, 0);
    CHECK(call(s, "copy", args, 2) == 0);
    CHECK(crust_script_read(s, args[0], pair, 16));
    CHECK(pair[0] == 11 && pair[1] == 11);
    CHECK(call(s, "cutStore", NULL, 0) == 0);
    memset(pair, 0, sizeof(pair));
    CHECK(crust_script_write(s, OUT, pair, 16));
    CHECK(call(s, "cutLoad", NULL, 0) == 0);
    CHECK(crust_script_read(s, OUT, pair, 16));
    CHECK(pair[0] == 11 && pair[1] == 11);
    CHECK(call(s, "select", &index[1], 1) == 1);
    CHECK(call(s, "select", &index[0], 1) == 0);
    CHECK(call(s, "field", NULL, 0) == 0);
    CHECK(crust_script_destroy(s));
    CHECK(crust_script_release(m));
}

int main(void)
{
    CrustScriptModule *m = compile(source, interface);
    fenv_t saved;
    invalid_bindings(m);
    CHECK(fegetenv(&saved) == 0);
    CHECK(fesetenv(FE_DFL_ENV) == 0);
    CHECK(fesetround(FE_UPWARD) == 0);
    CHECK(feraiseexcept(FE_INVALID) == 0);
    callbacks(m);
    indirect(m);
    named_imports();
    CHECK(fesetenv(&saved) == 0);
    CHECK(crust_script_release(m));
    private_data();
    aggregates();
    large_copy(4097);
    large_copy(4098);
    puts("script: binding, callback, suspension, function type, and private arena checks passed");
    return EXIT_SUCCESS;
}
