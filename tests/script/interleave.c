/* SPDX-License-Identifier: Apache-2.0 */
#include "integration.h"
#include "internal.h"

uint32_t __real_script_run_block(const CrustScriptModule *, const ScriptFrame *, unsigned char *,
                                 uint64_t *);
uint32_t __wrap_script_run_block(const CrustScriptModule *, const ScriptFrame *, unsigned char *,
                                 uint64_t *);

static CrustScript *interrupt_target;
static bool after_final_poll;

uint32_t __wrap_script_run_block(const CrustScriptModule *m, const ScriptFrame *f,
                                 unsigned char *data, uint64_t *slots)
{
    uint32_t status = __real_script_run_block(m, f, data, slots);
    if (interrupt_target) {
        double first;
        memcpy(&first, data + P, 8);
        if (after_final_poll ? f->block->exit == SCRIPT_RETURN : first == 3) {
            crust_script_interrupt(interrupt_target);
            interrupt_target = NULL;
        }
    }
    return status;
}

static void interleave(CrustScriptModule *m)
{
    double p[] = {1, 2}, v[] = {4, -2}, q[] = {7, 9}, w[] = {2, 4};
    const uint64_t args[] = {P, V, 2, UINT64_C(0x3fe0000000000000)};
    CrustScript *a = instance(m, p, v, 2), *b = instance(m, q, w, 2);
    interrupt_target = a;
    CHECK(crust_script_start(a, "integrate", args, 4).status == CRUST_SCRIPT_YIELDED);
    CHECK(crust_script_read(a, P, p, 16) && p[0] == 3 && p[1] == 2);
    CHECK(crust_script_start(b, "integrate", args, 4).status == CRUST_SCRIPT_DONE);
    crust_script_interrupt(a);
    CHECK(crust_script_resume(a).status == CRUST_SCRIPT_YIELDED);
    CHECK(crust_script_read(a, P, p, 16) && p[0] == 3 && p[1] == 1);
    interrupt_target = a;
    after_final_poll = true;
    CHECK(crust_script_resume(a).status == CRUST_SCRIPT_DONE);
    CHECK(crust_script_read(a, P, p, 16) && p[0] == 3 && p[1] == 1);
    CHECK(crust_script_read(b, P, q, 16) && q[0] == 8 && q[1] == 11);
    CHECK(crust_script_start(a, "integrate", args, 4).status == CRUST_SCRIPT_YIELDED);
    CHECK(crust_script_read(a, P, p, 16) && p[0] == 3 && p[1] == 1);
    CHECK(crust_script_resume(a).status == CRUST_SCRIPT_DONE);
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
