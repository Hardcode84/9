/* SPDX-License-Identifier: Apache-2.0 */
#include "internal.h"
#include <stdlib.h>
#include <string.h>

static bool bind_imports(CrustScript *s, const CrustScriptBinding *bindings)
{
    size_t i, j;
    CrustScriptModule *m = s->view.module;
    for (i = 0; i < m->imports; ++i) {
        const char *name = m->functions[i].name;
        for (j = 0; j < m->imports; ++j) {
            if (!bindings[j].name || !bindings[j].call)
                return false;
            if (strcmp(bindings[j].name, name) == 0) {
                if (s->bindings[i].call)
                    return false;
                s->bindings[i] = (CrustScriptBinding){name, bindings[j].call, bindings[j].user};
            }
        }
        if (!s->bindings[i].call)
            return false;
    }
    return true;
}

static bool capacities(CrustScriptModule *m, size_t data_end, size_t frame_count,
                       const CrustScriptBinding *bindings, size_t binding_count)
{
    return !(!m || data_end < m->writable || data_end > m->size || !frame_count ||
             frame_count > SIZE_MAX / sizeof(ScriptFrame) ||
             frame_count > SIZE_MAX / 8 / m->slots || (binding_count && !bindings) ||
             binding_count != m->imports);
}

static void free_storage(CrustScript *s)
{
    free(s->bindings);
    free(s->slots);
    free(s->frames);
    free(s->view.data);
    free(s);
}

CrustScript *crust_script_create(CrustScriptModule *m, size_t data_end, size_t frame_count,
                                 const CrustScriptBinding *bindings, size_t binding_count,
                                 CrustScriptError *error)
{
    CrustScript *s;
    if (!capacities(m, data_end, frame_count, bindings, binding_count)) {
        script_error(error, 0, "invalid script capacities or bindings");
        return NULL;
    }
    s = calloc(1, sizeof(*s));
    if (s) {
        atomic_init(&s->busy, 0);
        atomic_init(&s->interrupt, 0);
        s->capacity = frame_count;
        s->limit = data_end;
        s->view.module = m;
        s->view.data = calloc(m->size, 1);
        s->frames = calloc(frame_count, sizeof(*s->frames));
        s->slots = calloc(frame_count * m->slots, sizeof(*s->slots));
        if (binding_count)
            s->bindings = calloc(binding_count, sizeof(*s->bindings));
        if (s->view.data && s->frames && s->slots && (!binding_count || s->bindings)) {
            if (m->initial)
                memcpy(s->view.data, m->initial, m->writable);
            if (bind_imports(s, bindings)) {
                atomic_fetch_add(&m->refs, 1);
                return s;
            }
            script_error(error, 0, "invalid or missing host operation");
            free_storage(s);
            return NULL;
        }
        free_storage(s);
    }
    script_error(error, 0, "cannot allocate script storage");
    return NULL;
}

bool crust_script_view_read(CrustScriptView *v, size_t off, void *data, size_t n)
{
    if (!v || off < 8 || off > v->module->size || n > v->module->size - off || (n && !data))
        return false;
    if (n)
        memcpy(data, v->data + off, n);
    return true;
}

bool crust_script_view_write(CrustScriptView *v, size_t off, const void *data, size_t n)
{
    if (!v || off < v->module->writable || off > v->module->size || n > v->module->size - off ||
        (n && !data))
        return false;
    if (n)
        memcpy(v->data + off, data, n);
    return true;
}

static bool acquire(CrustScript *s)
{
    return s && !atomic_exchange_explicit(&s->busy, 1, memory_order_acquire);
}

static void release(CrustScript *s) { atomic_store_explicit(&s->busy, 0, memory_order_release); }

bool crust_script_read(CrustScript *s, size_t off, void *data, size_t n)
{
    bool ok;
    if (!acquire(s))
        return false;
    ok = crust_script_view_read(&s->view, off, data, n);
    release(s);
    return ok;
}

bool crust_script_destroy(CrustScript *s)
{
    if (!s)
        return true;
    if (!acquire(s))
        return false;
    if (!crust_script_release(s->view.module)) {
        release(s);
        return false;
    }
    free_storage(s);
    return true;
}

bool crust_script_write(CrustScript *s, size_t off, const void *data, size_t n)
{
    bool ok;
    if (!acquire(s))
        return false;
    ok = s->state != CRUST_SCRIPT_TRAPPED && crust_script_view_write(&s->view, off, data, n);
    release(s);
    return ok;
}

void crust_script_interrupt(CrustScript *s)
{
    atomic_store_explicit(&s->interrupt, 1, memory_order_release);
}

static bool interrupted(CrustScript *s)
{
    return atomic_load_explicit(&s->interrupt, memory_order_relaxed) &&
           atomic_exchange_explicit(&s->interrupt, 0, memory_order_acquire);
}

static bool push(CrustScript *s, ScriptFunction *fn, const uint64_t *args)
{
    size_t top = s->depth ? s->frames[s->depth - 1].base : s->view.module->size;
    size_t i;
    if (s->depth == s->capacity || fn->bytes > top - s->limit)
        return false;
    top -= fn->bytes;
    for (i = 0; i < fn->count; ++i) {
        ScriptParam arg = fn->params[i];
        memcpy(s->view.data + top + arg.offset, args + i, script_width(arg.kind));
    }
    s->frames[s->depth++] = (ScriptFrame){fn->entry, top};
    return true;
}

static uint64_t *temporaries(CrustScript *s)
{
    return s->slots + (s->depth - 1) * s->view.module->slots;
}

static bool pop(CrustScript *s, uint64_t value)
{
    ScriptFrame *caller;
    if (!--s->depth)
        return false;
    caller = &s->frames[s->depth - 1];
    temporaries(s)[caller->block->slot] = value;
    caller->block = caller->block->next;
    return true;
}

static CrustScriptStatus report(CrustScriptResult *out, CrustScriptStatus status, uint64_t value,
                                size_t offset, const char *reason)
{
    if (out)
        *out = (CrustScriptResult){value, offset, reason};
    return status;
}

static CrustScriptStatus trap(CrustScriptResult *out, size_t offset, const char *reason)
{
    return report(out, CRUST_SCRIPT_TRAPPED, 0, offset, reason);
}

static ScriptBlock *branch(ScriptBlock *b, uint64_t condition)
{
    if (b->exit == SCRIPT_JUMP || (b->exit == SCRIPT_TRUE && condition) ||
        (b->exit == SCRIPT_FALSE && !condition))
        return b->target;
    return b->next;
}

static uint64_t normalized(CrustTypeKind kind, uint64_t value)
{
    if (kind == CRUST_T_UNIT)
        return 0;
    if (kind == CRUST_T_BOOL)
        return value != 0;
    return value & (UINT64_MAX >> (64 - 8 * script_width(kind)));
}

static const char *invoke(CrustScript *s, ScriptFrame *f, uint64_t *arg, const fenv_t *host)
{
    CrustScriptModule *m = s->view.module;
    size_t id = arg[0];
    ScriptFunction *fn;
    CrustScriptBinding *binding;
    uint64_t result = 0;
    if (!id || id > m->count)
        return "invalid function index";
    fn = &m->functions[id - 1];
    if (fn->signature != f->block->signature)
        return "function signature mismatch";
    if (id > m->imports)
        return push(s, fn, arg + 1) ? NULL : "script stack exhausted";
    binding = &s->bindings[id - 1];
    if (fesetenv(host))
        return "cannot restore callback numeric environment";
    if (!binding->call(binding->user, &s->view, arg + 1, fn->count, &result))
        return "host operation failed";
    if (fesetenv(FE_DFL_ENV))
        return "cannot set numeric environment";
    *arg = normalized(fn->result, result);
    f->block = f->block->next;
    return NULL;
}

static bool transfer(CrustScriptView *v, const ScriptCopy *copy, uint64_t *slots)
{
    unsigned char *data = (unsigned char *)slots;
    uint64_t *temp = slots + (copy->size + 7) / 8;
    size_t pos = copy->pos;
    if (copy->op == SCRIPT_LOAD)
        return crust_script_view_read(v, *slots & (v->module->size - 1), slots, copy->size);
    if (copy->op == SCRIPT_STORE)
        return crust_script_view_write(v, *slots & (v->module->size - 1), slots + 1, copy->size);
    if (copy->op == SCRIPT_PACK) {
        memcpy(data + pos, temp, copy->width);
        return true;
    }
    if (copy->op == SCRIPT_ELEMENT) {
        if (*temp >= copy->size / copy->width)
            return false;
        pos = *temp * copy->width;
    }
    if (copy->kind == CRUST_T_ARRAY || copy->kind == CRUST_T_RECORD) {
        memmove(data, data + pos, copy->width);
    } else {
        uint64_t value = 0;
        memcpy(&value, data + pos, copy->width);
        *slots = normalized(copy->kind, value);
    }
    return true;
}

static CrustScriptStatus dispatch(CrustScript *s, bool poll, const fenv_t *host,
                                  CrustScriptResult *out)
{
    for (;;) {
        ScriptFrame *f = &s->frames[s->depth - 1];
        ScriptBlock *b = f->block;
        uint64_t *slots = temporaries(s);
        uint64_t *arg = slots + b->slot;
        const char *failure;
        uint32_t fault;
        if (poll && interrupted(s))
            return report(out, CRUST_SCRIPT_YIELDED, 0, 0, NULL);
        poll = false;
        fault = script_run_block(s->view.module, f, s->view.data, slots);
        if (fault)
            return trap(out, fault - 1, "invalid arena access");
        switch (b->exit) {
        case SCRIPT_TRAP:
            return trap(out, b->offset, "explicit trap");
        case SCRIPT_RETURN:
            if (!pop(s, *arg))
                return report(out, CRUST_SCRIPT_DONE, *arg, 0, NULL);
            break;
        case SCRIPT_CALL:
            failure = invoke(s, f, arg, host);
            if (failure)
                return trap(out, b->offset, failure);
            poll = true;
            break;
        case SCRIPT_INTEGER:
            if (!script_integer(b->op, b->from, arg))
                return trap(out, b->offset, "invalid integer operation");
            f->block = b->next;
            break;
        case SCRIPT_COPY:
            if (!transfer(&s->view, b->copy, arg))
                return trap(out, b->offset, "invalid aggregate access");
            f->block = b->next;
            break;
        case SCRIPT_CONVERT:
            *arg = script_convert(b->from, b->to, *arg);
            f->block = b->next;
            break;
        default:
            f->block = branch(b, *arg);
            poll = f->block->code <= b->code;
        }
    }
}

static CrustScriptStatus execute(CrustScript *s, bool entry, CrustScriptResult *out)
{
    fenv_t host;
    CrustScriptStatus result;
    if (fegetenv(&host))
        return trap(out, 0, "cannot save numeric environment");
    if (fesetenv(FE_DFL_ENV))
        result = trap(out, 0, "cannot set numeric environment");
    else
        result = dispatch(s, entry, &host, out);
    if (fesetenv(&host))
        return trap(out, 0, "cannot restore numeric environment");
    return result;
}

static CrustScriptStatus invalid(CrustScriptResult *out)
{
    return report(out, CRUST_SCRIPT_INVALID, 0, 0, "invalid script operation");
}

static CrustScriptStatus complete(CrustScript *s, CrustScriptStatus status)
{
    if (status != CRUST_SCRIPT_INVALID)
        s->state = status;
    release(s);
    return status;
}

CrustScriptStatus crust_script_start(CrustScript *s, const char *name, const uint64_t *args,
                                     size_t count, CrustScriptResult *out)
{
    CrustScriptModule *m;
    size_t i;
    if (!name || (count && !args) || !acquire(s))
        return invalid(out);
    m = s->view.module;
    if (s->state == CRUST_SCRIPT_DONE) {
        for (i = m->imports; i < m->count; ++i) {
            ScriptFunction *fn = &m->functions[i];
            if (strcmp(name, fn->name) || count != fn->count)
                continue;
            if (!push(s, fn, args))
                return complete(s, trap(out, fn->offset, "script stack exhausted"));
            return complete(s, execute(s, true, out));
        }
    }
    return complete(s, invalid(out));
}

CrustScriptStatus crust_script_resume(CrustScript *s, CrustScriptResult *out)
{
    if (!acquire(s))
        return invalid(out);
    if (s->state != CRUST_SCRIPT_YIELDED)
        return complete(s, invalid(out));
    return complete(s, execute(s, false, out));
}
