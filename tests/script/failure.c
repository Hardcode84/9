/* SPDX-License-Identifier: Apache-2.0 */
#define _GNU_SOURCE
#include "script.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>

#define CHECK(x)                                                                                   \
    do {                                                                                           \
        if (!(x)) {                                                                                \
            fprintf(stderr, "failure line %d failed: %s\n", __LINE__, #x);                         \
            exit(1);                                                                               \
        }                                                                                          \
    } while (0)
static size_t calls, fail_at, live, maps;
static bool fail_map, fail_seal, fail_unmap;

void *__real_malloc(size_t);
void *__real_calloc(size_t, size_t);
void __real_free(void *);
void *__real_mmap(void *, size_t, int, int, int, off_t);
int __real_mprotect(void *, size_t, int);
int __real_munmap(void *, size_t);

void *__wrap_malloc(size_t size);
void *__wrap_calloc(size_t count, size_t size);
void __wrap_free(void *ptr);
void *__wrap_mmap(void *address, size_t size, int prot, int flags, int fd, off_t offset);
int __wrap_mprotect(void *address, size_t size, int prot);
int __wrap_munmap(void *address, size_t size);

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

void *__wrap_mmap(void *address, size_t size, int prot, int flags, int fd, off_t offset)
{
    void *p;
    CHECK(prot == (PROT_READ | PROT_WRITE));
    if (fail_map)
        return MAP_FAILED;
    p = __real_mmap(address, size, prot, flags, fd, offset);
    if (p != MAP_FAILED)
        ++maps;
    return p;
}

int __wrap_mprotect(void *address, size_t size, int prot)
{
    CHECK(prot == (PROT_READ | PROT_EXEC));
    return fail_seal ? -1 : __real_mprotect(address, size, prot);
}

int __wrap_munmap(void *address, size_t size)
{
    CHECK(maps);
    if (fail_unmap)
        return -1;
    --maps;
    return __real_munmap(address, size);
}

static bool read_value(void *user, void *view, void *input, size_t count, void *output)
{
    const uint64_t *args = input;
    uint64_t *result = output;
    (void)user;
    return count == 1 && crust_script_view_read(view, args[0], result, sizeof(*result));
}

static void trial(size_t index)
{
    static const char interface[] = "extern fn read(p: *usize) -> usize = \"read\";";
    static const CrustScriptBinding binding = {"read", read_value, NULL};
    char code[8192] = "const seed: usize = 2usize; fn f() -> usize { var a: usize = read(&seed);";
    size_t i;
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
        CHECK(crust_script_release(m));
    }
    if (index || fail_map || fail_seal)
        CHECK(!s && error.message[0]);
    else
        CHECK(s);
    if (s) {
        CrustScriptResult result;
        CHECK(crust_script_start(s, "f", NULL, 0, &result) == CRUST_SCRIPT_DONE &&
              result.value == 130);
        fail_unmap = true;
        CHECK(!crust_script_destroy(s) && maps == 1 && live);
        fail_unmap = false;
    }
    CHECK(crust_script_destroy(s));
    CHECK(!live && !maps);
}

int main(void)
{
    size_t i, n;
    trial(0);
    n = calls;
    for (i = 1; i <= n; ++i)
        trial(i);
    fail_map = true;
    trial(0);
    fail_map = false;
    fail_seal = true;
    trial(0);
    printf("script: %zu allocation plus publication and unmap failures passed\n", n);
    return 0;
}
