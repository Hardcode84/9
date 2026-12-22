/* SPDX-License-Identifier: Apache-2.0 */
#include "integration.h"

uint32_t __real___atomic_load_4(const volatile void *, int);
uint32_t __wrap___atomic_load_4(const volatile void *, int);
uint32_t __real___atomic_exchange_4(volatile void *, uint32_t, int);
uint32_t __wrap___atomic_exchange_4(volatile void *, uint32_t, int);

static CrustScript *interrupt_target;
static unsigned polls;
static const volatile void *interrupt_flag;

uint32_t __wrap___atomic_load_4(const volatile void *ptr, int order)
{
    if (interrupt_target && ++polls == 2) {
        interrupt_flag = ptr;
        crust_script_interrupt(interrupt_target);
        interrupt_target = NULL;
    }
    return __real___atomic_load_4(ptr, order);
}

uint32_t __wrap___atomic_exchange_4(volatile void *ptr, uint32_t value, int order)
{
    uint32_t previous = __real___atomic_exchange_4(ptr, value, order);
    if (interrupt_target && ptr == interrupt_flag) {
        CHECK(previous == 1 && value == 0);
        crust_script_interrupt(interrupt_target);
        interrupt_target = NULL;
    }
    return previous;
}

static void interleave(CrustScriptModule *m)
{
    double p[] = {1, 2}, v[] = {4, -2}, q[] = {7, 9}, w[] = {2, 4};
    const uint64_t args[] = {P, V, 2, UINT64_C(0x3fe0000000000000)};
    CrustScript *a = instance(m, p, v, 2), *b = instance(m, q, w, 2);
    interrupt_target = a;
    CHECK(crust_script_start(a, "integrate", args, 4, NULL) == CRUST_SCRIPT_YIELDED);
    CHECK(crust_script_read(a, P, p, 16) && p[0] == 3 && p[1] == 2);
    CHECK(crust_script_start(b, "integrate", args, 4, NULL) == CRUST_SCRIPT_DONE);
    crust_script_interrupt(a);
    interrupt_target = a;
    CHECK(crust_script_resume(a, NULL) == CRUST_SCRIPT_YIELDED);
    CHECK(crust_script_read(a, P, p, 16) && p[0] == 3 && p[1] == 1);
    CHECK(!interrupt_target);
    CHECK(crust_script_resume(a, NULL) == CRUST_SCRIPT_DONE);
    CHECK(crust_script_read(a, P, p, 16) && p[0] == 3 && p[1] == 1);
    CHECK(crust_script_read(b, P, q, 16) && q[0] == 8 && q[1] == 11);
    CHECK(crust_script_start(a, "integrate", args, 4, NULL) == CRUST_SCRIPT_YIELDED);
    CHECK(crust_script_read(a, P, p, 16) && p[0] == 3 && p[1] == 1);
    CHECK(crust_script_resume(a, NULL) == CRUST_SCRIPT_DONE);
    CHECK(crust_script_read(a, P, p, 16) && p[0] == 5 && p[1] == 0);
    CHECK(crust_script_destroy(a));
    CHECK(crust_script_destroy(b));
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
    CHECK(crust_script_release(m));
    return EXIT_SUCCESS;
}
