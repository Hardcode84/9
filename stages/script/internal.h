/* SPDX-License-Identifier: Apache-2.0 */
#ifndef CRUST_SCRIPT_INTERNAL_H
#define CRUST_SCRIPT_INTERNAL_H

#include "crust0.h"
#include "script.h"
#include <fenv.h>
#include <stdatomic.h>

typedef struct ScriptFunction ScriptFunction;
typedef struct ScriptBlock ScriptBlock;
typedef struct ScriptBuilder ScriptBuilder;

typedef enum {
    SCRIPT_NEXT,
    SCRIPT_JUMP,
    SCRIPT_FALSE,
    SCRIPT_TRUE,
    SCRIPT_CALL,
    SCRIPT_RETURN,
    SCRIPT_TRAP,
    SCRIPT_INTEGER,
    SCRIPT_CONVERT,
    SCRIPT_COPY
} ScriptExit;

typedef enum {
    SCRIPT_LOAD,
    SCRIPT_STORE,
    SCRIPT_PACK,
    SCRIPT_FIELD,
    SCRIPT_ELEMENT
} ScriptCopyKind;

typedef struct {
    size_t size;
    size_t width;
    size_t pos;
    ScriptCopyKind op;
    CrustTypeKind kind;
} ScriptCopy;

struct ScriptBlock {
    ScriptCopy *copy;
    ScriptBlock *next;
    ScriptBlock *target;
    size_t signature;
    size_t code;
    size_t offset;
    size_t slot;
    ScriptExit exit;
    CrustOp op;
    CrustTypeKind from;
    CrustTypeKind to;
};

typedef struct {
    size_t offset;
    CrustTypeKind kind;
} ScriptParam;

struct ScriptFunction {
    ScriptBlock *entry;
    ScriptParam *params;
    const char *name;
    size_t count;
    size_t signature;
    size_t bytes;
    size_t offset;
    CrustTypeKind result;
};

struct CrustScriptModule {
    CrustArena storage;
    ScriptFunction *functions;
    unsigned char *code;
    unsigned char *initial;
    size_t code_size;
    size_t count;
    size_t imports;
    size_t slots;
    size_t size;
    size_t writable;
    atomic_size_t refs;
};

struct ScriptBuilder {
    CrustContext *ctx;
    CrustScriptModule *module;
    ScriptFunction *function;
    ScriptBlock *block;
    CrustType **types;
    size_t signatures;
    unsigned char *initial;
    size_t space;
    CrustMap symbols;
    CrustMap labels;
    unsigned char *bytes;
    size_t used;
    size_t capacity;
};

typedef struct {
    ScriptBlock *block;
    size_t base;
} ScriptFrame;

struct CrustScriptView {
    unsigned char *data;
    CrustScriptModule *module;
};

struct CrustScript {
    CrustScriptView view;
    ScriptFrame *frames;
    uint64_t *slots;
    CrustScriptBinding *bindings;
    size_t depth;
    size_t capacity;
    size_t limit;
    atomic_uint interrupt;
    atomic_uint busy;
    CrustScriptStatus state;
};

bool script_publish(CrustScriptModule *m, const unsigned char *code, size_t size);
bool script_unmap(CrustScriptModule *m);
uint32_t script_run_block(const CrustScriptModule *m, const ScriptFrame *f, unsigned char *data,
                          uint64_t *slots);
void script_error(CrustScriptError *error, size_t offset, const char *reason);
size_t script_width(uint32_t kind);
bool script_integer(uint32_t op, uint32_t kind, uint64_t *args);
uint64_t script_convert(uint32_t from, uint32_t to, uint64_t value);

void script_lower(ScriptBuilder *p, CrustStmt *body);
void script_reject(ScriptBuilder *p, size_t offset, const char *reason);
ScriptBlock *script_label(ScriptBuilder *p, CrustStmt *key);
void script_enter(ScriptBuilder *p, ScriptBlock *label);
void script_exit(ScriptBuilder *p, uint32_t kind, ScriptBlock *label, size_t slot, size_t offset,
                 CrustExpr *expr);
size_t script_string(ScriptBuilder *p, CrustExpr *expr);
void script_copy(ScriptBuilder *p, uint32_t op, uint64_t total, uint64_t pos, CrustType *part);
void script_local(ScriptBuilder *p, CrustSymbol *symbol);
size_t script_offset(ScriptBuilder *p, CrustSymbol *symbol);
void script_append(ScriptBuilder *p, const unsigned char *data, size_t count);
uint32_t script_displacement(ScriptBuilder *p, size_t index);
#endif
