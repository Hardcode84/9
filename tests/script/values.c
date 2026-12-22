/* SPDX-License-Identifier: Apache-2.0 */
#include "script.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CHECK(x)                                                                                   \
    do {                                                                                           \
        if (!(x)) {                                                                                \
            fprintf(stderr, "values line %d failed: %s\n", __LINE__, #x);                          \
            exit(1);                                                                               \
        }                                                                                          \
    } while (0)

static const char program[] =
    "record Pair { tag: u16; data: [u32; 2]; }"
    "const frozen: Pair = make Pair { tag: 12u16, data: make [u32; 2] { 4u32, 7u32 } };"
    "fn inc(x: u32) -> u32 { return x + 1u32; }"
    "fn matrix(index: usize) -> u32 {"
    "var p: Pair = frozen;"
    "var q: Pair = make Pair {data: make [u32; 2]{p.data[1usize],inc(p.data[0usize])},tag:p.tag};"
    "p = q;"
    "return (p.tag as u32) + p.data[index]; }"
    "fn rvalue(idx: usize) -> u32 {"
    "return (make Pair {tag:0u16,data:make [u32; 2]{7u32,9u32}}).data[idx]; }"
    "fn copy(dst: *Pair, src: *Pair) -> unit { *dst = *src; }"
    "fn cmp(a: f64, b: f64) -> u64 {"
    "return ((a==b) as u64) | (((a!=b) as u64)<<1u64) | (((a<b) as u64)<<2u64) |"
    "(((a<=b) as u64)<<3u64) | (((a>b) as u64)<<4u64) | (((a>=b) as u64)<<5u64); }"
    "fn cast(x: f64) -> i8 { return x as i8; }"
    "fn single(x: i8) -> f32 { return -(x as f32)*0.5f32; }"
    "fn signed(x: i8) -> i64 { return ((x >> 1i8) as i64) + ((x % 3i8) as i64); }"
    "fn narrow(x: u64) -> u16 { return ((x as i16) * -1i16) as u16; }"
    "fn identity(p: *u64) -> usize { return p as usize; }"
    "fn dead() -> bool { trap; }"
    "fn flow() -> i32 { var k:i32 = 0i32; var x:i32 = 0i32;"
    "while true { k=k+1i32; if k==1i32 {continue;} if k>4i32 {break;}"
    "if (false && dead()) || (true || dead()) {x=x+k;} } return x; }";

static CrustScript *create(CrustScriptModule *m)
{
    CrustScript *s = crust_script_create(m, 512, 8, NULL, 0, NULL);
    CHECK(s);
    return s;
}

static uint64_t call(CrustScript *s, const char *name, uint64_t a)
{
    CrustScriptResult r;
    CHECK(crust_script_start(s, name, &a, 1, &r) == CRUST_SCRIPT_DONE);
    return r.value;
}

static void scalars(CrustScript *s)
{
    const uint64_t one = UINT64_C(0x3ff0000000000000), nan = UINT64_C(0x7ff8000000000001);
    const uint64_t inf = UINT64_C(0x7ff0000000000000);
    uint64_t args[][2] = {{0, 0},     {one, one}, {0, one},  {one, 0},
                          {nan, one}, {one, nan}, {nan, nan}};
    const uint64_t expected[] = {41, 41, 14, 50, 2, 2, 2};
    size_t i;
    for (i = 0; i < sizeof(args) / sizeof(*args); i++) {
        CrustScriptResult r;
        CHECK(crust_script_start(s, "cmp", args[i], 2, &r) == CRUST_SCRIPT_DONE &&
              r.value == expected[i]);
    }
    CHECK(call(s, "cast", nan) == 0);
    CHECK(call(s, "cast", inf) == 127);
    CHECK(call(s, "cast", inf | (UINT64_C(1) << 63)) == 128);
    CHECK(call(s, "narrow", UINT64_MAX) == 1);
    CHECK(call(s, "single", 254) == UINT64_C(0x3f800000));
    CHECK(call(s, "identity", UINT64_MAX) == UINT64_MAX);
    for (i = 0; i < 256; i++) {
        int n = (int)i - 128;
        CHECK(call(s, "signed", (uint64_t)n) == (uint64_t)((n >> 1) + n % 3));
    }
    CrustScriptResult flow;
    CHECK(crust_script_start(s, "flow", NULL, 0, &flow) == CRUST_SCRIPT_DONE && flow.value == 9);
}

static void aggregates(CrustScript *s)
{
    uint32_t values[] = {1, 2, 3, 4};
    const uint32_t expected[] = {1, 1, 2, 3};
    uint64_t args[] = {132, 128};
    CHECK(call(s, "matrix", 0) == 19);
    CHECK(call(s, "matrix", 1) == 17);
    CHECK(call(s, "rvalue", 1) == 9);
    CHECK(crust_script_write(s, 128, values, sizeof(values)));
    CHECK(crust_script_start(s, "copy", args, 2, NULL) == CRUST_SCRIPT_DONE);
    CHECK(crust_script_read(s, 128, values, sizeof(values)) &&
          !memcmp(values, expected, sizeof(values)));
    args[0] = UINT64_MAX;
    CHECK(crust_script_start(s, "rvalue", args, 1, NULL) == CRUST_SCRIPT_TRAPPED);
}

int main(void)
{
    CrustScriptError error;
    CrustScriptModule *m = crust_script_compile(program, sizeof(program) - 1, 4096, NULL, &error);
    CrustScript *s;
    if (!m)
        fprintf(stderr, "at %zu: %s\n", error.offset, error.message);
    CHECK(m);
    s = create(m);
    scalars(s);
    aggregates(s);
    CHECK(crust_script_destroy(s));
    CHECK(crust_script_release(m));
    puts("script: values, numeric behavior, and aggregate snapshots passed");
    return 0;
}
