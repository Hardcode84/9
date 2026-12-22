/* SPDX-License-Identifier: Apache-2.0 */

#include "internal.h"

#include <stdio.h>
#include <stdlib.h>

static const char program[] =
    "record Sample { id: u64; value: f64; }\n"
    "fn integrate(p: *Sample, v: *f64, n: usize, dt: f64) -> unit {\n"
    "    var i: usize = 0usize;\n"
    "    while i < n {\n"
    "        p[i].value = p[i].value + v[i] * dt;\n"
    "        i = i + 1usize;\n"
    "    }\n"
    "}\n"
    "fn adjust(x: f32, y: f32) -> f32 {\n"
    "    if x == y || x != x { trap; }\n"
    "    if x < y { return -(x + y) / (x - y); }\n"
    "    return x * y;\n"
    "}\n"
    "fn scale(x: f64, y: f64) -> f64 {\n"
    "    if x <= y { return -(x + y) / (x - y); }\n"
    "    if x >= y { return adjust(x as f32, y as f32) as f64; }\n"
    "    return x * y;\n"
    "}\n"
    "fn extend(a: i8, b: i16, c: i32, d: i64) -> i64 {\n"
    "    if a < 0i8 || b > 1i16 || c <= 2i32 || d >= 3i64 { return -d; }\n"
    "    return (a as i64) + (b as i64) - (c as i64) * d;\n"
    "}\n"
    "fn narrow(a: *u8, b: *u16, c: *u32, d: u64) -> bool {\n"
    "    *a = d as u8; *b = d as u16; *c = d as u32;\n"
    "    if *a < 2u8 || *b > 7u16 || *c <= 19u32 || d >= 90u64 { return false; }\n"
    "    return !((~d ^ 1u64 | (d & 2u64)) as bool);\n"
    "}\n"
    "fn arithmetic(p: *u64, x: u64, y: u64) -> unit {\n"
    "    *(p + 1isize) = (x << 1u64) / (y >> 1u64) + x % y;\n"
    "}\n";

static bool emit(const CrustScriptModule *m, size_t start, size_t end)
{
    size_t i;
    if (start >= end || end > m->code_size || printf("%zu", m->slots) < 0)
        return false;
    for (i = start; i < end; i++)
        if (printf(" %u", (unsigned)m->code[i]) < 0)
            return false;
    return putchar('\n') != EOF;
}

static bool capture(const CrustScriptModule *m)
{
    size_t i;
    for (i = 0; i < m->count; i++) {
        const ScriptBlock *block = m->functions[i].entry;
        size_t end = i + 1 < m->count ? m->functions[i + 1].entry->code : m->code_size;
        for (; block; block = block->next)
            if (!emit(m, block->code, block->next ? block->next->code : end))
                return false;
    }
    return fflush(stdout) == 0;
}

int main(void)
{
    CrustScriptError error;
    CrustScriptModule *m = crust_script_compile(program, sizeof(program) - 1, 4096, NULL, &error);
    bool ok;
    if (!m) {
        fprintf(stderr, "script trace at byte %zu: %s\n", error.offset, error.message);
        return EXIT_FAILURE;
    }
    ok = capture(m);
    if (!crust_script_release(m)) {
        fprintf(stderr, "cannot release script storage\n");
        return EXIT_FAILURE;
    }
    if (!ok) {
        fprintf(stderr, "script trace capture failed\n");
        return EXIT_FAILURE;
    }
    return EXIT_SUCCESS;
}
