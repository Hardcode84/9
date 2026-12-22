/* SPDX-License-Identifier: Apache-2.0 */
#define _GNU_SOURCE
#include "internal.h"
#include <string.h>
#include <sys/mman.h>
#include <sys/personality.h>

#if !defined(__linux__) || !defined(__x86_64__) || defined(__ILP32__)
#error The script ABI requires Linux x86-64 LP64
#endif

bool script_publish(CrustScriptModule *m, const unsigned char *code, size_t size)
{
    int flags = personality(0xffffffffUL);
    void *mapping;
    if (flags == -1 || (flags & READ_IMPLIES_EXEC) != 0)
        return false;
    mapping = mmap(NULL, size, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (mapping == MAP_FAILED)
        return false;
    m->code = mapping;
    m->code_size = size;
    memcpy(mapping, code, size);
    return mprotect(mapping, size, PROT_READ | PROT_EXEC) == 0;
}

bool script_unmap(CrustScriptModule *m)
{
    return !m->code_size || munmap(m->code, m->code_size) == 0;
}

uint32_t script_run_block(const CrustScriptModule *m, const ScriptFrame *f, unsigned char *data,
                          uint64_t *slots)
{
    uint32_t (*run)(uint64_t *, unsigned char *, size_t, size_t, size_t);
    unsigned char *entry = m->code + f->block->code;
    memcpy(&run, &entry, sizeof(run));
    return run(slots, data, f->base, m->size - 1, m->writable);
}
