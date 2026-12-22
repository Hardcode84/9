/* SPDX-License-Identifier: Apache-2.0 */
#include "internal.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

void script_error(CrustScriptError *error, size_t offset, const char *reason)
{
    if (error) {
        error->offset = offset;
        snprintf(error->message, sizeof(error->message), "%s", reason);
    }
}

void script_reject(ScriptBuilder *p, size_t offset, const char *reason)
{
    crust_fail(p->ctx, (CrustLoc){NULL, offset}, "%s", reason);
}

static void *persist(ScriptBuilder *p, size_t count, size_t size)
{
    void *data;
    if (!count)
        return NULL;
    if (count > SIZE_MAX / size)
        script_reject(p, 0, "module data too large");
    data = crust_arena_alloc(&p->module->storage, count * size, 8);
    if (!data)
        script_reject(p, 0, "module allocation failed");
    memset(data, 0, count * size);
    return data;
}

void script_append(ScriptBuilder *p, const unsigned char *data, size_t count)
{
    if (count > UINT32_MAX - p->used)
        script_reject(p, 0, "native code too large");
    if (p->used + count > p->capacity) {
        p->capacity = p->capacity ? p->capacity * 2 : 4096;
        if (p->capacity < p->used + count)
            p->capacity = p->used + count;
        p->bytes = crust_grow_array(p->ctx, p->bytes, p->used, p->capacity, 1, 1);
    }
    memcpy(p->bytes + p->used, data, count);
    p->used += count;
}

uint32_t script_displacement(ScriptBuilder *p, size_t index)
{
    if (index > INT32_MAX / 8)
        script_reject(p, 0, "temporary storage too large");
    if (index >= p->module->slots)
        p->module->slots = index + 1;
    return (uint32_t)(index * 8);
}

ScriptBlock *script_label(ScriptBuilder *p, CrustStmt *key)
{
    ScriptBlock *b = key ? crust_map_get(&p->labels, (uintptr_t)key) : NULL;
    if (!b) {
        b = persist(p, 1, sizeof(*b));
        if (key)
            crust_map_set(p->ctx, &p->labels, (uintptr_t)key, b);
    }
    return b;
}

void script_enter(ScriptBuilder *p, ScriptBlock *label)
{
    ScriptBlock *block = label ? label : script_label(p, NULL);
    if (p->block)
        p->block->next = block;
    else
        p->function->entry = block;
    p->block = block;
    block->code = p->used;
}

static size_t signature(ScriptBuilder *p, CrustType *type)
{
    size_t i;
    for (i = 0; i < p->signatures; ++i)
        if (crust_type_equal(p->ctx, p->types[i], type))
            return i + 1;
    return 0;
}

void script_exit(ScriptBuilder *p, uint32_t kind, ScriptBlock *label, size_t slot, size_t offset,
                 CrustExpr *expr)
{
    ScriptBlock *b = p->block;
    b->exit = (ScriptExit)kind;
    b->target = label;
    b->slot = slot;
    b->offset = offset;
    script_displacement(p, slot);
    if (b->exit == SCRIPT_CALL) {
        b->signature = signature(p, expr->left->type);
        script_displacement(p, slot + expr->arg_count);
    } else if (expr) {
        b->from = expr->left->type->kind;
        b->to = expr->type->kind;
        b->op = expr->op;
    }
}

void script_copy(ScriptBuilder *p, uint32_t op, uint64_t total, uint64_t pos, CrustType *part)
{
    ScriptBlock *b = p->block;
    ScriptCopy *copy = persist(p, 1, sizeof(*copy));
    size_t end;
    if (total > p->module->size)
        script_reject(p, b->offset, "aggregate exceeds arena");
    end = b->slot + (total + 7) / 8;
    if (op == SCRIPT_PACK)
        end += (part->size + 7) / 8;
    if (op == SCRIPT_STORE || op == SCRIPT_ELEMENT)
        ++end;
    script_displacement(p, end - 1);
    *copy = (ScriptCopy){total, part->size, pos, (ScriptCopyKind)op, part->kind};
    b->copy = copy;
}

void script_local(ScriptBuilder *p, CrustSymbol *symbol)
{
    size_t *off = crust_alloc(p->ctx, sizeof(*off), 8);
    size_t n = symbol->type->size;
    size_t align = symbol->type->align;
    *off = (p->function->bytes + align - 1) & ~(align - 1);
    if (*off > p->module->size || n > p->module->size - *off)
        script_reject(p, symbol->loc.offset, "local storage exceeds arena size");
    p->function->bytes = *off + n;
    crust_map_set(p->ctx, &p->symbols, (uintptr_t)symbol, off);
}

size_t script_offset(ScriptBuilder *p, CrustSymbol *symbol)
{
    return *(size_t *)crust_map_get(&p->symbols, (uintptr_t)symbol);
}

static void associate(ScriptBuilder *p, CrustSymbol *s, size_t value)
{
    size_t *v = crust_alloc(p->ctx, sizeof(*v), 8);
    *v = value;
    crust_map_set(p->ctx, &p->symbols, (uintptr_t)s, v);
}

static size_t reserve_static(ScriptBuilder *p, size_t size, size_t offset)
{
    size_t start = p->module->writable;
    size_t end;
    if (size > p->module->size - start)
        script_reject(p, offset, "static data exceeds arena");
    end = (start + size + 7) & ~(size_t)7;
    if (end > p->space) {
        p->space = p->space ? p->space * 2 : 128;
        if (p->space < end)
            p->space = end;
        p->initial = crust_grow_array(p->ctx, p->initial, p->initial ? start : 0, p->space, 1, 1);
    }
    p->module->writable = end;
    return start;
}

size_t script_string(ScriptBuilder *p, CrustExpr *expr)
{
    size_t off = reserve_static(p, expr->byte_count, expr->loc.offset);
    memcpy(p->initial + off, expr->bytes, expr->byte_count);
    return off;
}

static void initialize(ScriptBuilder *p, CrustExpr *e, size_t off)
{
    CrustInit *field;
    size_t i;
    uint64_t value = e->integer;
    switch (e->kind) {
    case CRUST_E_ARRAY:
        for (i = 0; i < e->arg_count; i++)
            initialize(p, e->args[i], off + i * e->type->base->size);
        return;
    case CRUST_E_RECORD:
        for (field = e->inits; field; field = field->next)
            initialize(p, field->value, off + field->field->offset);
        return;
    case CRUST_E_GROUP:
        initialize(p, e->left, off);
        return;
    case CRUST_E_STRING:
        value = script_string(p, e);
        break;
    case CRUST_E_NAME:
        value = script_offset(p, e->symbol);
        break;
    case CRUST_E_UNARY:
        value = crust_type_float(e->type)
                    ? e->left->integer ^ (UINT64_C(1) << (8 * e->type->size - 1))
                    : 0 - e->left->integer;
        break;
    default:
        break;
    }
    memcpy(p->initial + off, &value, e->type->size);
}

static void declare_function(ScriptBuilder *p, CrustDecl *d, size_t id)
{
    CrustParam *arg;
    size_t i = 0;
    ScriptFunction *fn = &p->module->functions[id - 1];
    const char *name = d->kind == CRUST_D_EXTERN ? d->link_name : d->name->text;
    size_t length = strlen(name) + 1;
    char *saved = persist(p, length, 1);
    memcpy(saved, name, length);
    if (d->kind == CRUST_D_EXTERN) {
        size_t j;
        for (j = 0; j + 1 < id; ++j)
            if (strcmp(p->module->functions[j].name, name) == 0)
                script_reject(p, d->loc.offset, "duplicate host operation");
    }
    fn->name = saved;
    fn->offset = d->loc.offset;
    fn->count = d->type->param_count;
    fn->params = persist(p, fn->count, sizeof(*fn->params));
    fn->result = d->type->base->kind;
    fn->signature = signature(p, d->type);
    if (!fn->signature) {
        p->types[p->signatures++] = d->type;
        fn->signature = p->signatures;
    }
    p->function = fn;
    for (arg = d->params; arg; arg = arg->next) {
        size_t off = 0;
        if (d->kind == CRUST_D_FUNCTION) {
            script_local(p, arg->symbol);
            off = script_offset(p, arg->symbol);
        }
        fn->params[i++] = (ScriptParam){off, arg->type->kind};
    }
    associate(p, d->symbol, id);
}

static void declarations(ScriptBuilder *p, CrustUnit *api, CrustUnit *unit)
{
    CrustScriptModule *m = p->module;
    CrustDecl *d;
    size_t i = 0;
    for (d = api ? api->declarations : NULL; d; d = d->next) {
        if (d->kind != CRUST_D_EXTERN)
            script_reject(p, d->loc.offset, "expected an extern interface");
        ++m->imports;
    }
    m->count = m->imports;
    for (d = unit->declarations; d; d = d->next) {
        if (d->kind == CRUST_D_FUNCTION)
            ++m->count;
        if (d->kind == CRUST_D_EXTERN)
            script_reject(p, d->loc.offset, "script cannot declare native imports");
    }
    if (m->count == m->imports)
        script_reject(p, 0, "script has no functions");
    m->functions = persist(p, m->count, sizeof(*m->functions));
    p->types = crust_grow_array(p->ctx, NULL, 0, m->count, sizeof(*p->types), 8);
    for (d = api ? api->declarations : NULL; d; d = d->next)
        declare_function(p, d, ++i);
    for (d = unit->declarations; d; d = d->next)
        if (d->kind == CRUST_D_FUNCTION)
            declare_function(p, d, ++i);
}

static void lower(CrustContext *ctx, void *user)
{
    ScriptBuilder *p = user;
    CrustScriptModule *m = p->module;
    CrustDecl *d;
    CrustUnit *unit = ctx->last_unit;
    declarations(p, ctx->units != unit ? ctx->units : NULL, unit);
    for (d = unit->declarations; d; d = d->next) {
        if (d->kind == CRUST_D_CONST) {
            size_t off = reserve_static(p, d->type->size, d->loc.offset);
            associate(p, d->symbol, off);
            initialize(p, d->init, off);
        }
    }
    for (d = unit->declarations; d; d = d->next) {
        if (d->kind != CRUST_D_FUNCTION)
            continue;
        p->function = &m->functions[script_offset(p, d->symbol) - 1];
        p->block = NULL;
        script_lower(p, d->body);
        p->function->bytes = (p->function->bytes + 7) & ~(size_t)7;
    }
    if (p->initial) {
        m->initial = persist(p, m->writable, 1);
        memcpy(m->initial, p->initial, m->writable);
    }
}

static bool check(CrustContext *ctx, CrustSource *source)
{
    CrustUnit *unit;
    return crust_read(ctx, source, &unit) && crust_collect_unit(ctx, unit) &&
           crust_resolve_unit(ctx, unit) && crust_check_unit(ctx, unit);
}

static bool compile(CrustScriptModule *m, CrustSource *source, const char *interface_source,
                    CrustScriptError *error)
{
    CrustContext ctx;
    CrustSource api = {"interface", (const unsigned char *)interface_source,
                       interface_source ? strlen(interface_source) : 0, 2};
    ScriptBuilder p = {0};
    bool ok;
    crust_context_init(&ctx, NULL);
    p.ctx = &ctx;
    p.module = m;
    ok = (!interface_source || check(&ctx, &api)) && check(&ctx, source) &&
         crust_run_stage(&ctx, lower, &p);
    if (!ok)
        script_error(error, ctx.error_loc.offset, ctx.error);
    else if (!script_publish(m, p.bytes, p.used)) {
        script_error(error, 0, "cannot publish executable script memory");
        ok = false;
    }
    crust_context_destroy(&ctx);
    return ok;
}

static void free_module(CrustScriptModule *m)
{
    crust_arena_destroy(&m->storage);
    free(m);
}

CrustScriptModule *crust_script_compile(const void *source, size_t length, size_t arena_size,
                                        const char *interface_source, CrustScriptError *error)
{
    CrustSource input = {"script", source, length, 1};
    CrustScriptModule *m;
    fenv_t saved;
    bool ok;
    if (!source || length >= UINT32_MAX || arena_size < 16 || arena_size > (UINT64_C(1) << 31) ||
        (arena_size & (arena_size - 1))) {
        script_error(error, 0, "invalid source, interface or arena size");
        return NULL;
    }
    m = calloc(1, sizeof(*m));
    if (!m) {
        script_error(error, 0, "module allocation failed");
        return NULL;
    }
    atomic_init(&m->refs, 1);
    m->size = arena_size;
    m->writable = 8;
    crust_arena_init(&m->storage, NULL);
    ok = fegetenv(&saved) == 0;
    if (ok) {
        ok = fesetenv(FE_DFL_ENV) == 0;
        if (ok)
            ok = compile(m, &input, interface_source, error);
        else
            script_error(error, 0, "cannot set numeric environment");
        if (fesetenv(&saved)) {
            script_error(error, 0, "cannot restore numeric environment");
            ok = false;
        }
    } else
        script_error(error, 0, "cannot save numeric environment");
    if (!ok) {
        if (!script_unmap(m))
            script_error(error, 0, "cannot release incomplete script mapping");
        free_module(m);
        return NULL;
    }
    return m;
}

bool crust_script_release(CrustScriptModule *m)
{
    if (!m || atomic_fetch_sub(&m->refs, 1) != 1)
        return true;
    if (!script_unmap(m)) {
        atomic_store(&m->refs, 1);
        return false;
    }
    free_module(m);
    return true;
}

size_t crust_script_data_start(const CrustScriptModule *module) { return module->writable; }
