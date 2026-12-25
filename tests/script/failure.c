/* SPDX-License-Identifier: Apache-2.0 */
#include "failure.h"
#include <string.h>

static size_t calls, fail_at, live;
size_t maps, queries;
unsigned char *arena;
enum Failure failure;

void *__real_malloc(size_t);
void *__real_calloc(size_t, size_t);
void __real_free(void *);
void *__wrap_malloc(size_t size);
void *__wrap_calloc(size_t count, size_t size);
void __wrap_free(void *ptr);

void *__wrap_malloc(size_t size)
{
    void *p = ++calls == fail_at ? NULL : __real_malloc(size);
    if (p)
        ++live;
    return p;
}

void *__wrap_calloc(size_t count, size_t size)
{
    void *p = ++calls == fail_at ? NULL : __real_calloc(count, size);
    if (p)
        ++live;
    return p;
}

void __wrap_free(void *ptr)
{
    if (ptr) {
        CHECK(live);
        --live;
    }
    __real_free(ptr);
}

static bool read_value(void *user, void *view, void *input, size_t count, void *output)
{
    const uint64_t *args = input;
    uint64_t *result = output;
    (void)user;
    check_script_stack();
    return count == 1 && crust_script_view_read(view, args[0], result, sizeof(*result));
}

static bool poll(void *user)
{
    (void)user;
    check_script_stack();
    return false;
}

static void check_release(CrustScript *s, size_t baseline)
{
    CrustScriptResult result;
    size_t i;
    size_t before = calls;
    CHECK(crust_script_set_poll(s, poll, NULL));
    CHECK(crust_script_initialize(s, &result) == CRUST_SCRIPT_DONE);
    CHECK(crust_script_start(s, "f", NULL, 0, &result) == CRUST_SCRIPT_DONE && result.value == 130);
    CHECK(calls == before);
    for (i = 0; release_failures[i] != NONE; ++i) {
        failure = release_failures[i];
        CHECK(!crust_script_destroy(s) && maps == 1 && live > baseline);
        failure = NONE;
        if (release_failures[i] == RETIRE) {
            CHECK(crust_script_start(s, "f", NULL, 0, &result) == CRUST_SCRIPT_INVALID);
            CHECK(crust_script_resume(s, NULL) == CRUST_SCRIPT_INVALID);
        } else {
            CHECK(crust_script_start(s, "f", NULL, 0, &result) == CRUST_SCRIPT_DONE &&
                  result.value == 130);
        }
    }
}

static CrustScript *round_trip(CrustScriptModule *m, CrustScript *s, const CrustScriptBinding *b,
                               CrustScriptError *error)
{
    unsigned char image[512];
    size_t before = calls;
    size_t n = crust_script_snapshot_size(s);
    CHECK(n && n <= sizeof(image));
    CHECK(crust_script_snapshot(s, image, sizeof(image), error) == n && calls == before);
    CHECK(crust_script_destroy(s));
    return crust_script_restore(m, 512, 16, image, n, b, 1, error);
}

static void trial(size_t index)
{
    static const char interface[] =
        "var base: usize = uninit; extern fn read(p: *usize) -> usize = \"read\";";
    static const CrustScriptBinding binding = {"read", read_value, NULL};
    char code[8192] = "const seed: usize = 2usize; var state: usize = base;"
                      "fn f() -> usize { var a: usize = read(&seed) + state;";
    size_t i;
    size_t baseline = live;
    CrustScriptError error = {0};
    CrustScriptModule *m;
    CrustScript *s = NULL;
    for (i = 0; i < 128; ++i)
        strcat(code, "a = a + 1usize;");
    strcat(code, "return a; }");
    calls = 0;
    fail_at = index;
    m = crust_script_compile(code, strlen(code), 4096, interface, &error);
    if (m) {
        s = crust_script_create(m, 512, 16, &binding, 1, &error);
        if (s)
            s = round_trip(m, s, &binding, &error);
        CHECK(crust_script_release(m));
    }
    if (index || failure != NONE)
        CHECK(!s && error.message[0]);
    else
        CHECK(s);
    if (s)
        check_release(s, baseline);
    CHECK(crust_script_destroy(s));
    fail_at = 0;
    CHECK(live == baseline && !maps);
}

static void module_release(enum Failure mode)
{
    const char source[] = "fn f() -> unit {}";
    CrustScriptError error;
    CrustScriptModule *m = crust_script_compile(source, sizeof(source) - 1, 4096, NULL, &error);
    CHECK(m);
    failure = mode;
    CHECK(!crust_script_release(m) && maps == 1);
    failure = NONE;
    CrustScript *s = crust_script_create(m, 128, 1, NULL, 0, &error);
    if (mode == RETIRE)
        CHECK(!s && strstr(error.message, "pending release"));
    else
        CHECK(s && crust_script_destroy(s));
    CHECK(crust_script_release(m) && !maps);
}

void check_query_failure(CrustScript *s, enum Failure mode, unsigned char *image, size_t n)
{
    CrustScriptError error = {0};
    failure = mode;
    CHECK(!crust_script_snapshot_size(s));
    CHECK(!crust_script_snapshot(s, image, n, &error));
    CHECK(strstr(error.message, "page query failed"));
    failure = NONE;
    CHECK(crust_script_snapshot(s, image, n, &error) == n);
}

static void fill_arena(CrustScript *s)
{
    unsigned char value = 42;
    size_t i;
    /* One full window, then more separate ranges than one Linux batch. */
    for (i = 0; i < 256; ++i)
        CHECK(crust_script_write(s, i * PAGE_BYTES + 64, &value, 1));
    for (i = 258; i < 768; i += 2)
        CHECK(crust_script_write(s, i * PAGE_BYTES, &value, 1));
    CHECK(crust_script_start(s, "store", NULL, 0, NULL) == CRUST_SCRIPT_DONE);
}

static void release_arena(CrustScript *s)
{
    size_t before = live;
    unsigned char value;
    failure = DATA_UNMAP;
    CHECK(!crust_script_destroy(s) && !maps && arena && live < before);
    CHECK(!crust_script_destroy(s) && arena);
    CHECK(crust_script_start(s, "store", NULL, 0, NULL) == CRUST_SCRIPT_INVALID);
    CHECK(!crust_script_read(s, 64, &value, 1));
    CHECK(!crust_script_write(s, 64, &value, 1));
    CHECK(!crust_script_snapshot_size(s));
    failure = NONE;
    CHECK(crust_script_destroy(s) && !arena);
}

static void check_large_snapshot(CrustScript *s, unsigned char *image, unsigned char *copy,
                                 size_t n)
{
    CrustScriptError error = {0};
    size_t before = calls;
    CHECK(!crust_script_snapshot(s, image, n - 1, &error) && strstr(error.message, "too small"));
    CHECK(crust_script_snapshot(s, image, n, &error) == n && calls == before);
    failure = ALL_PAGES;
    CHECK(crust_script_snapshot(s, copy, n, &error) == n && !memcmp(copy, image, n));
    failure = NONE;
    check_query_failure(s, QUERY, copy, n);
    check_query_failure(s, BAD_REPLY, copy, n);
    check_platform_pages(s, image, n);
}

static void mapped_pages(void)
{
    static const char source[] = "fn store()->unit{*(4194303usize as *u64)=0x1234u64;}";
    size_t baseline = live;
    CrustScriptError error = {0};
    CrustScriptModule *m =
        crust_script_compile(source, sizeof(source) - 1, LARGE_ARENA, NULL, &error);
    CrustScript *s;
    size_t n, before;
    unsigned char *image, *copy;
    CHECK(m);
    failure = DATA_MAP;
    CHECK(!crust_script_create(m, 128, 1, NULL, 0, &error) && !arena && error.message[0]);
    failure = NONE;
    s = crust_script_create(m, 128, 1, NULL, 0, &error);
    CHECK(s && arena && crust_script_snapshot_size(s) == 72);
    fill_arena(s);
    before = calls;
    n = crust_script_snapshot_size(s);
    CHECK(n > 512 * PAGE_BYTES && calls == before);
    image = __real_malloc(n);
    copy = __real_malloc(n);
    CHECK(image && copy);
    check_large_snapshot(s, image, copy, n);
    CHECK(crust_script_destroy(s) && !arena);
    failure = DATA_MAP;
    CHECK(!crust_script_restore(m, 128, 1, image, n, NULL, 0, &error) && !arena);
    failure = NONE;
    s = crust_script_restore(m, 128, 1, image, n, NULL, 0, &error);
    CHECK(s && arena && crust_script_release(m));
    CHECK(crust_script_snapshot(s, copy, n, &error) == n && !memcmp(copy, image, n));
    release_arena(s);
    __real_free(copy);
    __real_free(image);
    CHECK(live == baseline && queries);
}

int main(void)
{
    size_t i, n;
    trial(0);
    n = calls;
    CHECK(n > 0);
    for (i = 1; i <= n; ++i)
        trial(i);
    for (i = 0; publication_failures[i] != NONE; ++i) {
        failure = publication_failures[i];
        trial(0);
        failure = NONE;
    }
    for (i = 0; release_failures[i] != NONE; ++i)
        module_release(release_failures[i]);
    mapped_pages();
    printf("script: %zu allocation plus publication and unmap failures passed\n", n);
    return 0;
}
