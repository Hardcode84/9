/* SPDX-License-Identifier: Apache-2.0 */

#include "core_internal.h"

#include <limits.h>
#include <string.h>

enum {
    TOK_EOF = 256,
    TOK_NAME,
    TOK_INTEGER,
    TOK_COUNT,
    TOK_STRING,
    TOK_TYPE,
    TOK_RECORD,
    TOK_FN,
    TOK_EXTERN,
    TOK_CONST,
    TOK_VAR,
    TOK_UNINIT,
    TOK_IF,
    TOK_ELSE,
    TOK_WHILE,
    TOK_BREAK,
    TOK_CONTINUE,
    TOK_RETURN,
    TOK_TRAP,
    TOK_AS,
    TOK_MAKE,
    TOK_NULL,
    TOK_SIZEOF,
    TOK_ALIGNOF,
    TOK_OFFSETOF,
    TOK_COUNTOF,
    TOK_TRUE,
    TOK_FALSE,
    TOK_ARROW,
    TOK_EQ,
    TOK_NE,
    TOK_LE,
    TOK_GE,
    TOK_SHL,
    TOK_SHR,
    TOK_AND,
    TOK_OR,
    TOK_LABEL,
    TOK_GOTO,
    TOK_FLOAT
};

typedef struct {
    CrustLoc loc;
    CrustName *name;
    uint64_t integer;
    const unsigned char *bytes;
    size_t byte_count;
    int kind;
    CrustTypeKind integer_type;
} Token;

typedef struct {
    Token token;
    CrustContext *ctx;
    CrustSource *source;
    size_t offset;
    size_t end;
    unsigned depth;
} Reader;

typedef struct {
    const char *text;
    size_t size;
    int token;
    CrustTypeKind type;
} Keyword;

#define KEYWORD(text, token) {text, sizeof(text) - 1, token, CRUST_T_UNIT}
#define TYPEWORD(text, type) {text, sizeof(text) - 1, TOK_TYPE, type}
#define NEW(reader, type) crust_alloc((reader)->ctx, sizeof(type), CRUST_ALIGNOF(type))
#define READ_DEPTH_LIMIT 256u

static const Keyword keywords[] = {KEYWORD("label", TOK_LABEL),
                                   KEYWORD("goto", TOK_GOTO),
                                   KEYWORD("record", TOK_RECORD),
                                   KEYWORD("fn", TOK_FN),
                                   KEYWORD("extern", TOK_EXTERN),
                                   KEYWORD("const", TOK_CONST),
                                   KEYWORD("var", TOK_VAR),
                                   KEYWORD("uninit", TOK_UNINIT),
                                   KEYWORD("if", TOK_IF),
                                   KEYWORD("else", TOK_ELSE),
                                   KEYWORD("while", TOK_WHILE),
                                   KEYWORD("break", TOK_BREAK),
                                   KEYWORD("continue", TOK_CONTINUE),
                                   KEYWORD("return", TOK_RETURN),
                                   KEYWORD("trap", TOK_TRAP),
                                   KEYWORD("as", TOK_AS),
                                   KEYWORD("make", TOK_MAKE),
                                   KEYWORD("null", TOK_NULL),
                                   KEYWORD("sizeof", TOK_SIZEOF),
                                   KEYWORD("alignof", TOK_ALIGNOF),
                                   KEYWORD("offsetof", TOK_OFFSETOF),
                                   KEYWORD("countof", TOK_COUNTOF),
                                   KEYWORD("true", TOK_TRUE),
                                   KEYWORD("false", TOK_FALSE),
                                   TYPEWORD("i8", CRUST_T_I8),
                                   TYPEWORD("u8", CRUST_T_U8),
                                   TYPEWORD("i16", CRUST_T_I16),
                                   TYPEWORD("u16", CRUST_T_U16),
                                   TYPEWORD("i32", CRUST_T_I32),
                                   TYPEWORD("u32", CRUST_T_U32),
                                   TYPEWORD("i64", CRUST_T_I64),
                                   TYPEWORD("u64", CRUST_T_U64),
                                   TYPEWORD("isize", CRUST_T_ISIZE),
                                   TYPEWORD("usize", CRUST_T_USIZE),
                                   TYPEWORD("f32", CRUST_T_F32),
                                   TYPEWORD("f64", CRUST_T_F64),
                                   TYPEWORD("bool", CRUST_T_BOOL),
                                   TYPEWORD("unit", CRUST_T_UNIT)};

static bool name_start(unsigned char c)
{
    return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || c == '_';
}

static bool name_continue(unsigned char c) { return name_start(c) || (c >= '0' && c <= '9'); }

static int hex_digit(unsigned char c)
{
    if (c >= '0' && c <= '9')
        return c - '0';
    if (c >= 'a' && c <= 'f')
        return c - 'a' + 10;
    if (c >= 'A' && c <= 'F')
        return c - 'A' + 10;
    return -1;
}

static const Keyword *keyword(const unsigned char *text, size_t size)
{
    size_t i;
    for (i = 0; i < sizeof(keywords) / sizeof(keywords[0]); ++i) {
        if (keywords[i].size == size && memcmp(keywords[i].text, text, size) == 0)
            return &keywords[i];
    }
    return NULL;
}

static unsigned char escape_byte(unsigned char c)
{
    switch (c) {
    case 'n':
        return '\n';
    case 'r':
        return '\r';
    case 't':
        return '\t';
    case '0':
        return 0;
    default:
        return c;
    }
}

static size_t scan_string_escape(Reader *reader, size_t end)
{
    const unsigned char *source = reader->source->bytes;
    size_t size = reader->end;
    if (end == size)
        crust_fail(reader->ctx, reader->token.loc, "unterminated string escape");
    unsigned char c = source[end++];
    if (c == 'x') {
        if (size - end < 2 || hex_digit(source[end]) < 0 || hex_digit(source[end + 1]) < 0)
            crust_fail(reader->ctx, reader->token.loc, "expected two hexadecimal escape digits");
        end += 2;
    } else if (c != '\\' && c != '"' && c != 'n' && c != 'r' && c != 't' && c != '0') {
        crust_fail(reader->ctx, reader->token.loc, "unknown string escape");
    }
    return end;
}

static void read_string(Reader *reader)
{
    const unsigned char *source = reader->source->bytes;
    size_t size = reader->end;
    size_t start = reader->offset + 1;
    size_t end = start;
    size_t decoded = 0;
    size_t i;
    unsigned char *bytes;
    while (end < size && source[end] != '"') {
        unsigned char c = source[end++];
        if (c == 0 || c == '\n' || c == '\r')
            crust_fail(reader->ctx, reader->token.loc, "invalid byte in string literal");
        if (c == '\\') {
            end = scan_string_escape(reader, end);
        }
        ++decoded;
    }
    if (end == size)
        crust_fail(reader->ctx, reader->token.loc, "unterminated string literal");
    if (decoded == SIZE_MAX)
        crust_fail(reader->ctx, reader->token.loc, "string literal is too large");
    bytes = crust_alloc(reader->ctx, decoded + 1, CRUST_ALIGNOF(unsigned char));
    i = 0;
    while (start < end) {
        unsigned char c = source[start++];
        if (c == '\\') {
            c = source[start++];
            if (c == 'x') {
                c = (unsigned char)(hex_digit(source[start]) * 16 + hex_digit(source[start + 1]));
                start += 2;
            } else {
                c = escape_byte(c);
            }
        }
        bytes[i++] = c;
    }
    bytes[decoded] = 0;
    reader->token.kind = TOK_STRING;
    reader->token.bytes = bytes;
    reader->token.byte_count = decoded + 1;
    reader->offset = end + 1;
}

static void read_integer_suffix(Reader *reader, size_t start, size_t end)
{
    const unsigned char *source = reader->source->bytes;
    const Keyword *suffix;
    suffix = keyword(source + start, end - start);
    if (suffix == NULL || suffix->token != TOK_TYPE || suffix->type > CRUST_T_USIZE)
        crust_fail(reader->ctx, reader->token.loc, "invalid integer type suffix");
    reader->token.kind = TOK_INTEGER;
    reader->token.integer_type = suffix->type;
}

static size_t float_digits(const unsigned char *text, size_t at, size_t end)
{
    while (at < end && text[at] >= '0' && text[at] <= '9')
        ++at;
    return at;
}

static bool float_syntax(const unsigned char *text, size_t size)
{
    size_t at = float_digits(text, 0, size);
    size_t start;
    if (at == 0)
        return false;
    if (at < size && text[at] == '.') {
        start = ++at;
        at = float_digits(text, at, size);
        if (at == start)
            return false;
    }
    if (at < size && (text[at] == 'e' || text[at] == 'E')) {
        ++at;
        if (at < size && (text[at] == '+' || text[at] == '-'))
            ++at;
        start = at;
        at = float_digits(text, at, size);
        if (at == start)
            return false;
    }
    return at == size;
}

static CrustTypeKind float_suffix(const unsigned char *suffix)
{
    if (memcmp(suffix, "f32", 3) == 0)
        return CRUST_T_F32;
    if (memcmp(suffix, "f64", 3) == 0)
        return CRUST_T_F64;
    return CRUST_T_END;
}

bool crust_try_float_literal(CrustContext *ctx, CrustSource *source, size_t begin, size_t end,
                             CrustTypeKind *type, uint64_t *bits)
{
    size_t size;
    char *text;
    uint64_t value;
    CrustTypeKind kind;
    if (begin > end || end > source->size || end - begin < 4 ||
        (kind = float_suffix(source->bytes + end - 3)) == CRUST_T_END) {
        crust_set_error(ctx, source, begin, "expected a decimal literal with f32 or f64 suffix");
        return false;
    }
    size = end - begin - 3;
    if (!float_syntax(source->bytes + begin, size)) {
        crust_set_error(ctx, source, begin, "invalid decimal floating literal");
        return false;
    }
    text = crust_try_alloc(ctx, size + 1, 1);
    if (text == NULL)
        return false;
    memcpy(text, source->bytes + begin, size);
    text[size] = '\0';
    if (!crust_profile_float(text, kind, &value)) {
        crust_set_error(ctx, source, begin, "cannot create floating conversion locale");
        return false;
    }
    if (kind == CRUST_T_F32 && value >= UINT32_C(0x7f800000)) {
        crust_set_error(ctx, source, begin, "floating literal exceeds the finite f32 range");
        return false;
    }
    if (kind == CRUST_T_F64 && value >= UINT64_C(0x7ff0000000000000)) {
        crust_set_error(ctx, source, begin, "floating literal exceeds the finite f64 range");
        return false;
    }
    *type = kind;
    *bits = value;
    return true;
}

static size_t decimal_exponent(const unsigned char *text, size_t at, size_t end)
{
    if (at == end || (text[at] != 'e' && text[at] != 'E'))
        return at;
    ++at;
    if (at < end && (text[at] == '+' || text[at] == '-'))
        ++at;
    return float_digits(text, at, end);
}

static size_t number_end(Reader *reader)
{
    const unsigned char *text = reader->source->bytes;
    size_t at = reader->offset;
    size_t end = reader->end;
    bool hex = end - at >= 2 && text[at] == '0' && text[at + 1] == 'x';
    if (!hex) {
        at = float_digits(text, at, end);
        if (at + 1 < end && text[at] == '.' && text[at + 1] >= '0' && text[at + 1] <= '9')
            at = float_digits(text, at + 1, end);
        at = decimal_exponent(text, at, end);
    }
    while (at < end && name_continue(text[at]))
        ++at;
    return at;
}

static bool read_float(Reader *reader, size_t start, size_t end)
{
    const unsigned char *source = reader->source->bytes;
    if (end - start >= 4 && float_suffix(source + end - 3) != CRUST_T_END &&
        !(source[start] == '0' && source[start + 1] == 'x')) {
        if (!crust_try_float_literal(reader->ctx, reader->source, start, end,
                                     &reader->token.integer_type, &reader->token.integer))
            longjmp(reader->ctx->failure->jump, 1);
        reader->token.kind = TOK_FLOAT;
        reader->offset = end;
        return true;
    }
    return false;
}

static void read_number(Reader *reader)
{
    const unsigned char *source = reader->source->bytes;
    size_t start = reader->offset;
    size_t end = start;
    size_t digits;
    unsigned base = 10;
    uint64_t value = 0;
    end = number_end(reader);
    if (read_float(reader, start, end))
        return;
    if (end - start >= 2 && source[start] == '0' && source[start + 1] == 'x') {
        base = 16;
        start += 2;
    }
    digits = start;
    while (start < end) {
        int digit = hex_digit(source[start]);
        if (digit < 0 || (unsigned)digit >= base)
            break;
        if (value > (UINT64_MAX - (unsigned)digit) / base)
            crust_fail(reader->ctx, reader->token.loc, "integer token exceeds 64 bits");
        value = value * base + (unsigned)digit;
        ++start;
    }
    if (start == digits)
        crust_fail(reader->ctx, reader->token.loc, "integer token has no digits");
    if (start == end && base == 10) {
        reader->token.kind = TOK_COUNT;
    } else {
        read_integer_suffix(reader, start, end);
    }
    reader->token.integer = value;
    reader->offset = end;
}

static inline void skip_trivia(Reader *reader)
{
    const unsigned char *source = reader->source->bytes;
    size_t size = reader->end;
    unsigned char c;
    for (;;) {
        while (reader->offset < size) {
            c = source[reader->offset];
            if (c != ' ' && c != '\t' && c != '\r' && c != '\n')
                break;
            ++reader->offset;
        }
        if (size - reader->offset < 2 || source[reader->offset] != '/' ||
            source[reader->offset + 1] != '/')
            break;
        reader->offset += 2;
        while (reader->offset < size && source[reader->offset] != '\n') {
            if (source[reader->offset] == 0) {
                CrustLoc loc;
                loc.source = reader->source;
                loc.offset = reader->offset;
                crust_fail(reader->ctx, loc, "zero byte in source");
            }
            ++reader->offset;
        }
    }
}

static int compound_token(unsigned char first, unsigned char second)
{
    if (second == '=') {
        switch (first) {
        case '=':
            return TOK_EQ;
        case '!':
            return TOK_NE;
        case '<':
            return TOK_LE;
        case '>':
            return TOK_GE;
        default:
            break;
        }
    } else if (first == second) {
        switch (first) {
        case '<':
            return TOK_SHL;
        case '>':
            return TOK_SHR;
        case '&':
            return TOK_AND;
        case '|':
            return TOK_OR;
        default:
            break;
        }
    } else if (first == '-' && second == '>') {
        return TOK_ARROW;
    }
    return first;
}

static void next_token(Reader *reader)
{
    const unsigned char *source = reader->source->bytes;
    size_t size = reader->end;
    size_t start;
    unsigned char c;
    const Keyword *word;
    memset(&reader->token, 0, sizeof(reader->token));
    skip_trivia(reader);
    reader->token.loc.source = reader->source;
    reader->token.loc.offset = reader->offset;
    if (reader->offset == size) {
        reader->token.kind = TOK_EOF;
        return;
    }
    start = reader->offset;
    c = source[start];
    if (name_start(c)) {
        ++reader->offset;
        while (reader->offset < size && name_continue(source[reader->offset]))
            ++reader->offset;
        word = keyword(source + start, reader->offset - start);
        if (word != NULL) {
            reader->token.kind = word->token;
            reader->token.integer_type = word->type;
        } else {
            reader->token.kind = TOK_NAME;
            reader->token.name = crust_intern(reader->ctx, source + start, reader->offset - start);
        }
        return;
    }
    if (c >= '0' && c <= '9') {
        read_number(reader);
        return;
    }
    if (c == '"') {
        read_string(reader);
        return;
    }
    reader->token.kind = c;
    ++reader->offset;
    if (c == ';' || c == '}')
        return;
    if (reader->offset < size) {
        reader->token.kind = compound_token(c, source[reader->offset]);
        if (reader->token.kind != c) {
            ++reader->offset;
            return;
        }
    }
    if (c == 0 || strchr("{}()[]:;,.=+-*/%&|^!~<>", c) == NULL)
        crust_fail(reader->ctx, reader->token.loc, "invalid source byte 0x%02x", (unsigned)c);
}

static bool take(Reader *reader, int kind)
{
    if (reader->token.kind != kind)
        return false;
    next_token(reader);
    return true;
}

static void expect(Reader *reader, int kind, const char *description)
{
    if (!take(reader, kind))
        crust_fail(reader->ctx, reader->token.loc, "expected %s", description);
}

static void expect_current(Reader *reader, int kind, const char *description)
{
    if (reader->token.kind != kind)
        crust_fail(reader->ctx, reader->token.loc, "expected %s", description);
}

static CrustName *read_name(Reader *reader)
{
    CrustName *name = reader->token.name;
    expect(reader, TOK_NAME, "an identifier");
    return name;
}

static void enter(Reader *reader)
{
    if (reader->depth == READ_DEPTH_LIMIT)
        crust_fail(reader->ctx, reader->token.loc, "parser nesting limit of %u exceeded",
                   READ_DEPTH_LIMIT);
    ++reader->depth;
}

static size_t grow_capacity(Reader *reader, size_t capacity)
{
    if (capacity > SIZE_MAX / 2)
        crust_fail(reader->ctx, reader->token.loc, "too many list entries");
    return capacity == 0 ? 4 : capacity * 2;
}

static CrustTypeSyntax *read_type(Reader *reader);
static CrustExpr *read_expr(Reader *reader);
static CrustStmt *read_block(Reader *reader);
static CrustStmt *read_block_contents(Reader *reader);

static void read_array_type(Reader *reader, CrustTypeSyntax *type, bool *infer)
{
    type->kind = CRUST_T_ARRAY;
    type->base = read_type(reader);
    expect(reader, ';', "';' in array type");
    if (infer && reader->token.kind == TOK_NAME && strcmp(reader->token.name->text, "_") == 0)
        *infer = true;
    else if (reader->token.kind == TOK_COUNT)
        type->count = reader->token.integer;
    else
        crust_fail(reader->ctx, reader->token.loc, "expected an unsuffixed decimal array count");
    next_token(reader);
    expect(reader, ']', "']'");
}

static CrustTypeSyntax *read_type_with_count(Reader *reader, bool *infer)
{
    CrustTypeSyntax *type;
    enter(reader);
    type = NEW(reader, CrustTypeSyntax);
    type->loc = reader->token.loc;
    if (reader->token.kind == TOK_TYPE) {
        type->kind = reader->token.integer_type;
        next_token(reader);
    } else if (reader->token.kind == TOK_NAME) {
        type->kind = CRUST_T_NAME;
        type->name = read_name(reader);
    } else if (take(reader, '*')) {
        type->kind = CRUST_T_POINTER;
        type->base = read_type(reader);
    } else if (take(reader, '[')) {
        read_array_type(reader, type, infer);
    } else if (take(reader, TOK_FN)) {
        size_t capacity = 0;
        type->kind = CRUST_T_FUNCTION;
        expect(reader, '(', "'('");
        if (reader->token.kind != ')') {
            for (;;) {
                if (type->param_count == capacity) {
                    capacity = grow_capacity(reader, capacity);
                    type->params =
                        crust_grow_array(reader->ctx, type->params, type->param_count, capacity,
                                         sizeof(*type->params), CRUST_ALIGNOF(CrustTypeSyntax *));
                }
                type->params[type->param_count++] = read_type(reader);
                if (!take(reader, ',') || reader->token.kind == ')')
                    break;
            }
        }
        expect(reader, ')', "')'");
        expect(reader, TOK_ARROW, "'->'");
        type->base = read_type(reader);
    } else {
        crust_fail(reader->ctx, reader->token.loc, "expected a type");
    }
    --reader->depth;
    return type;
}

static CrustTypeSyntax *read_type(Reader *reader) { return read_type_with_count(reader, NULL); }

static CrustExpr *new_expr(Reader *reader, CrustExprKind kind, CrustLoc loc)
{
    CrustExpr *expr = NEW(reader, CrustExpr);
    expr->kind = kind;
    expr->loc = loc;
    return expr;
}

static void read_arguments(Reader *reader, CrustExpr *expr, int end)
{
    size_t capacity = 0;
    if (reader->token.kind != end) {
        for (;;) {
            if (expr->arg_count == capacity) {
                capacity = grow_capacity(reader, capacity);
                expr->args = crust_grow_array(reader->ctx, expr->args, expr->arg_count, capacity,
                                              sizeof(*expr->args), CRUST_ALIGNOF(CrustExpr *));
            }
            expr->args[expr->arg_count++] = read_expr(reader);
            if (!take(reader, ',') || reader->token.kind == end)
                break;
        }
    }
    expect(reader, end, end == ')' ? "')'" : "'}'");
}

static CrustExpr *read_initializer(Reader *reader, CrustTypeSyntax **syntax, bool *uninitialized)
{
    bool infer = false;
    CrustTypeSyntax *type = read_type_with_count(reader, &infer);
    CrustExpr *expr;
    *syntax = type;
    expect(reader, '=', "'='");
    if (infer || (type->kind == CRUST_T_ARRAY && reader->token.kind == '{')) {
        expr = new_expr(reader, CRUST_E_ARRAY, reader->token.loc);
        expr->syntax_type = type;
        expect(reader, '{', "'{'");
        read_arguments(reader, expr, '}');
        if (infer) {
            if (expr->arg_count == 0)
                crust_fail(reader->ctx, expr->loc, "cannot infer an empty array count");
            type->count = expr->arg_count;
        }
        return expr;
    }
    if (uninitialized && take(reader, TOK_UNINIT)) {
        *uninitialized = true;
        return NULL;
    }
    return read_expr(reader);
}

static CrustExpr *read_constructor(Reader *reader, CrustLoc loc)
{
    CrustExpr *expr;
    if (reader->token.kind == '[') {
        expr = new_expr(reader, CRUST_E_ARRAY, loc);
        expr->syntax_type = read_type(reader);
        expect(reader, '{', "'{'");
        read_arguments(reader, expr, '}');
    } else if (reader->token.kind == TOK_NAME) {
        CrustInit **tail;
        expr = new_expr(reader, CRUST_E_RECORD, loc);
        expr->syntax_type = read_type(reader);
        tail = &expr->inits;
        expect(reader, '{', "'{'");
        if (reader->token.kind != '}') {
            for (;;) {
                CrustInit *init = NEW(reader, CrustInit);
                init->loc = reader->token.loc;
                init->name = read_name(reader);
                expect(reader, ':', "':'");
                init->value = read_expr(reader);
                *tail = init;
                tail = &init->next;
                if (!take(reader, ',') || reader->token.kind == '}')
                    break;
            }
        }
        expect(reader, '}', "'}'");
    } else {
        crust_fail(reader->ctx, reader->token.loc,
                   "expected a record name or an array type after 'make'");
        return NULL;
    }
    return expr;
}

static CrustExpr *read_numeric_expr(Reader *reader, Token token)
{
    CrustExpr *expr =
        new_expr(reader, token.kind == TOK_FLOAT ? CRUST_E_FLOAT : CRUST_E_INTEGER, token.loc);
    expr->integer = token.integer;
    expr->literal_type = token.integer_type;
    next_token(reader);
    return expr;
}

static CrustExpr *read_query(Reader *reader, Token token);

static CrustExpr *read_primary(Reader *reader)
{
    Token token = reader->token;
    CrustExpr *expr;
    switch (token.kind) {
    case TOK_NAME:
        expr = new_expr(reader, CRUST_E_NAME, token.loc);
        expr->name = token.name;
        next_token(reader);
        return expr;
    case TOK_INTEGER:
    case TOK_FLOAT:
        return read_numeric_expr(reader, token);
    case TOK_TRUE:
    case TOK_FALSE:
        expr = new_expr(reader, CRUST_E_BOOL, token.loc);
        expr->integer = token.kind == TOK_TRUE;
        next_token(reader);
        return expr;
    case TOK_STRING:
        expr = new_expr(reader, CRUST_E_STRING, token.loc);
        expr->bytes = token.bytes;
        expr->byte_count = token.byte_count;
        next_token(reader);
        return expr;
    case '(':
        next_token(reader);
        expr = new_expr(reader, CRUST_E_GROUP, token.loc);
        expr->left = read_expr(reader);
        expect(reader, ')', "')'");
        return expr;
    case TOK_MAKE:
        next_token(reader);
        return read_constructor(reader, token.loc);
    default:
        return read_query(reader, token);
    }
}

static CrustExpr *read_query(Reader *reader, Token token)
{
    CrustExpr *expr;
    switch (token.kind) {
    case TOK_COUNTOF:
        next_token(reader);
        expr = new_expr(reader, CRUST_E_COUNTOF, token.loc);
        expect(reader, '(', "'('");
        expr->name = read_name(reader);
        expect(reader, ')', "')'");
        return expr;
    case TOK_NULL:
    case TOK_SIZEOF:
    case TOK_ALIGNOF:
        next_token(reader);
        expr = new_expr(reader,
                        token.kind == TOK_NULL     ? CRUST_E_NULL
                        : token.kind == TOK_SIZEOF ? CRUST_E_SIZEOF
                                                   : CRUST_E_ALIGNOF,
                        token.loc);
        expect(reader, '(', "'('");
        expr->syntax_type = read_type(reader);
        expect(reader, ')', "')'");
        return expr;
    case TOK_OFFSETOF:
        next_token(reader);
        expr = new_expr(reader, CRUST_E_OFFSETOF, token.loc);
        expect(reader, '(', "'('");
        expr->syntax_type = NEW(reader, CrustTypeSyntax);
        expr->syntax_type->kind = CRUST_T_NAME;
        expr->syntax_type->loc = reader->token.loc;
        expr->syntax_type->name = read_name(reader);
        expect(reader, ',', "','");
        expr->field_name = read_name(reader);
        expect(reader, ')', "')'");
        return expr;
    default:
        crust_fail(reader->ctx, token.loc, "expected an expression");
        return NULL;
    }
}

static CrustExpr *read_field(Reader *reader, CrustExpr *base)
{
    CrustLoc loc = reader->token.loc;
    CrustExpr *field;
    if (reader->token.kind == TOK_ARROW) {
        CrustExpr *deref = new_expr(reader, CRUST_E_UNARY, loc);
        deref->op = CRUST_OP_DEREF;
        deref->left = base;
        base = deref;
    }
    next_token(reader);
    field = new_expr(reader, CRUST_E_FIELD, loc);
    field->left = base;
    field->field_name = read_name(reader);
    return field;
}

static CrustExpr *read_postfix(Reader *reader)
{
    CrustExpr *expr = read_primary(reader);
    for (;;) {
        CrustLoc loc = reader->token.loc;
        CrustExpr *next;
        if (take(reader, '(')) {
            next = new_expr(reader, CRUST_E_CALL, loc);
            next->left = expr;
            read_arguments(reader, next, ')');
        } else if (take(reader, '[')) {
            next = new_expr(reader, CRUST_E_INDEX, loc);
            next->left = expr;
            next->right = read_expr(reader);
            expect(reader, ']', "']'");
        } else if (reader->token.kind == '.' || reader->token.kind == TOK_ARROW) {
            next = read_field(reader, expr);
        } else {
            return expr;
        }
        expr = next;
    }
}

static CrustExpr *read_unary(Reader *reader)
{
    CrustOp op;
    CrustExpr *expr;
    CrustLoc loc = reader->token.loc;
    enter(reader);
    switch (reader->token.kind) {
    case '-':
        op = CRUST_OP_NEG;
        break;
    case '!':
        op = CRUST_OP_NOT;
        break;
    case '~':
        op = CRUST_OP_BIT_NOT;
        break;
    case '*':
        op = CRUST_OP_DEREF;
        break;
    case '&':
        op = CRUST_OP_ADDRESS;
        break;
    default:
        expr = read_postfix(reader);
        --reader->depth;
        return expr;
    }
    next_token(reader);
    expr = new_expr(reader, CRUST_E_UNARY, loc);
    expr->op = op;
    expr->left = read_unary(reader);
    --reader->depth;
    return expr;
}

static CrustExpr *read_cast(Reader *reader)
{
    CrustExpr *expr = read_unary(reader);
    while (reader->token.kind == TOK_AS) {
        CrustExpr *cast = new_expr(reader, CRUST_E_CAST, reader->token.loc);
        next_token(reader);
        cast->left = expr;
        cast->syntax_type = read_type(reader);
        expr = cast;
    }
    return expr;
}

static unsigned arithmetic_operator(int token, CrustOp *op)
{
    switch (token) {
    case TOK_SHL:
        *op = CRUST_OP_SHL;
        return 8;
    case TOK_SHR:
        *op = CRUST_OP_SHR;
        return 8;
    case '+':
        *op = CRUST_OP_ADD;
        return 9;
    case '-':
        *op = CRUST_OP_SUB;
        return 9;
    case '*':
        *op = CRUST_OP_MUL;
        return 10;
    case '/':
        *op = CRUST_OP_DIV;
        return 10;
    case '%':
        *op = CRUST_OP_REM;
        return 10;
    default:
        return 0;
    }
}

static unsigned binary_operator(int token, CrustOp *op)
{
    switch (token) {
    case TOK_OR:
        *op = CRUST_OP_OR;
        return 1;
    case TOK_AND:
        *op = CRUST_OP_AND;
        return 2;
    case '|':
        *op = CRUST_OP_BIT_OR;
        return 3;
    case '^':
        *op = CRUST_OP_BIT_XOR;
        return 4;
    case '&':
        *op = CRUST_OP_BIT_AND;
        return 5;
    case TOK_EQ:
        *op = CRUST_OP_EQ;
        return 6;
    case TOK_NE:
        *op = CRUST_OP_NE;
        return 6;
    case '<':
        *op = CRUST_OP_LT;
        return 7;
    case TOK_LE:
        *op = CRUST_OP_LE;
        return 7;
    case '>':
        *op = CRUST_OP_GT;
        return 7;
    case TOK_GE:
        *op = CRUST_OP_GE;
        return 7;
    default:
        return arithmetic_operator(token, op);
    }
}

static CrustExpr *read_binary(Reader *reader, unsigned minimum)
{
    CrustExpr *left = read_cast(reader);
    bool compared = false;
    bool equated = false;
    for (;;) {
        CrustOp op = CRUST_OP_ADD;
        unsigned precedence = binary_operator(reader->token.kind, &op);
        CrustExpr *expr;
        if (precedence < minimum)
            return left;
        if ((precedence == 7 && compared) || (precedence == 6 && equated))
            crust_fail(reader->ctx, reader->token.loc,
                       "comparisons cannot chain at the same precedence");
        if (precedence == 7)
            compared = true;
        if (precedence == 6)
            equated = true;
        expr = new_expr(reader, CRUST_E_BINARY, reader->token.loc);
        expr->op = op;
        expr->left = left;
        next_token(reader);
        expr->right = read_binary(reader, precedence + 1);
        left = expr;
    }
}

static CrustExpr *read_expr(Reader *reader)
{
    CrustExpr *expr;
    enter(reader);
    expr = read_binary(reader, 1);
    --reader->depth;
    return expr;
}

static CrustStmt *new_stmt(Reader *reader, CrustStmtKind kind, CrustLoc loc)
{
    CrustStmt *stmt = NEW(reader, CrustStmt);
    stmt->kind = kind;
    stmt->loc = loc;
    return stmt;
}

static CrustStmt *read_simple_statement(Reader *reader)
{
    CrustStmt *stmt;
    CrustLoc loc = reader->token.loc;
    if (take(reader, TOK_VAR)) {
        stmt = new_stmt(reader, CRUST_S_VAR, loc);
        stmt->name = read_name(reader);
        expect(reader, ':', "':'");
        stmt->value = read_initializer(reader, &stmt->syntax_type, &stmt->uninitialized);
    } else if (reader->token.kind == TOK_LABEL || reader->token.kind == TOK_GOTO) {
        stmt =
            new_stmt(reader, reader->token.kind == TOK_LABEL ? CRUST_S_LABEL : CRUST_S_GOTO, loc);
        next_token(reader);
        stmt->name = read_name(reader);
    } else if (take(reader, TOK_BREAK)) {
        stmt = new_stmt(reader, CRUST_S_BREAK, loc);
    } else if (take(reader, TOK_CONTINUE)) {
        stmt = new_stmt(reader, CRUST_S_CONTINUE, loc);
    } else if (take(reader, TOK_TRAP)) {
        stmt = new_stmt(reader, CRUST_S_TRAP, loc);
    } else if (take(reader, TOK_RETURN)) {
        stmt = new_stmt(reader, CRUST_S_RETURN, loc);
        if (reader->token.kind != ';')
            stmt->expr = read_expr(reader);
    } else {
        stmt = new_stmt(reader, CRUST_S_EXPR, loc);
        stmt->expr = read_expr(reader);
        if (take(reader, '=')) {
            stmt->kind = CRUST_S_ASSIGN;
            stmt->value = read_expr(reader);
        }
    }
    expect_current(reader, ';', "';'");
    return stmt;
}

static CrustStmt *read_statement(Reader *reader)
{
    CrustStmt *stmt;
    CrustLoc loc = reader->token.loc;
    if (reader->token.kind == '{')
        return read_block(reader);
    if (take(reader, TOK_IF)) {
        stmt = new_stmt(reader, CRUST_S_IF, loc);
        stmt->expr = read_expr(reader);
        stmt->body = read_block(reader);
        if (take(reader, TOK_ELSE)) {
            if (reader->token.kind == TOK_IF) {
                enter(reader);
                stmt->otherwise = read_statement(reader);
                --reader->depth;
            } else {
                stmt->otherwise = read_block(reader);
            }
        }
        return stmt;
    }
    if (take(reader, TOK_WHILE)) {
        stmt = new_stmt(reader, CRUST_S_WHILE, loc);
        stmt->expr = read_expr(reader);
        stmt->body = read_block(reader);
        return stmt;
    }
    stmt = read_simple_statement(reader);
    next_token(reader);
    return stmt;
}

static CrustStmt *read_block_contents(Reader *reader)
{
    CrustStmt *block;
    CrustStmt **tail;
    enter(reader);
    block = new_stmt(reader, CRUST_S_BLOCK, reader->token.loc);
    expect(reader, '{', "'{'");
    tail = &block->body;
    while (reader->token.kind != '}') {
        if (reader->token.kind == TOK_EOF)
            crust_fail(reader->ctx, reader->token.loc, "expected '}' before end of input");
        *tail = read_statement(reader);
        tail = &(*tail)->next;
    }
    --reader->depth;
    return block;
}

static CrustStmt *read_block(Reader *reader)
{
    CrustStmt *block = read_block_contents(reader);
    next_token(reader);
    return block;
}

static void read_function_declaration(Reader *reader, CrustDecl *decl, int kind)
{
    CrustParam **tail = &decl->params;
    decl->kind = kind == TOK_FN ? CRUST_D_FUNCTION : CRUST_D_EXTERN;
    next_token(reader);
    if (decl->kind == CRUST_D_EXTERN)
        expect(reader, TOK_FN, "'fn'");
    decl->name = read_name(reader);
    expect(reader, '(', "'('");
    if (reader->token.kind != ')') {
        for (;;) {
            CrustParam *param = NEW(reader, CrustParam);
            param->loc = reader->token.loc;
            param->name = read_name(reader);
            expect(reader, ':', "':'");
            param->syntax_type = read_type(reader);
            *tail = param;
            tail = &param->next;
            ++decl->param_count;
            if (!take(reader, ',') || reader->token.kind == ')')
                break;
        }
    }
    expect(reader, ')', "')'");
    expect(reader, TOK_ARROW, "'->'");
    decl->syntax_type = read_type(reader);
    if (decl->kind == CRUST_D_FUNCTION) {
        decl->body = read_block_contents(reader);
    } else {
        size_t i;
        expect(reader, '=', "'='");
        if (reader->token.kind != TOK_STRING)
            crust_fail(reader->ctx, reader->token.loc, "expected a native symbol string");
        if (reader->token.byte_count == 1)
            crust_fail(reader->ctx, reader->token.loc, "native symbol name must not be empty");
        for (i = 0; i + 1 < reader->token.byte_count; ++i) {
            if (reader->token.bytes[i] == 0 || reader->token.bytes[i] >= 128)
                crust_fail(reader->ctx, reader->token.loc,
                           "native symbol name must be ASCII without zero bytes");
        }
        decl->link_name = (const char *)reader->token.bytes;
        next_token(reader);
        expect_current(reader, ';', "';'");
    }
}

static CrustDecl *read_declaration(Reader *reader)
{
    Token token = reader->token;
    CrustDecl *decl = NEW(reader, CrustDecl);
    decl->loc = token.loc;
    if (take(reader, TOK_RECORD)) {
        CrustField **tail = &decl->fields;
        decl->kind = CRUST_D_RECORD;
        decl->name = read_name(reader);
        expect(reader, '{', "'{'");
        do {
            CrustField *field = NEW(reader, CrustField);
            field->loc = reader->token.loc;
            field->name = read_name(reader);
            expect(reader, ':', "':'");
            field->syntax_type = read_type(reader);
            expect(reader, ';', "';'");
            field->index = decl->field_count++;
            *tail = field;
            tail = &field->next;
        } while (reader->token.kind != '}');
    } else if (token.kind == TOK_FN || token.kind == TOK_EXTERN) {
        read_function_declaration(reader, decl, token.kind);
    } else if (take(reader, TOK_CONST)) {
        decl->kind = CRUST_D_CONST;
        decl->name = read_name(reader);
        expect(reader, ':', "':'");
        decl->init = read_initializer(reader, &decl->syntax_type, NULL);
        expect_current(reader, ';', "';'");
    } else {
        crust_fail(reader->ctx, token.loc, "expected a declaration");
    }
    return decl;
}

static CrustUnit *read_unit(CrustContext *ctx, CrustSource *source, size_t begin, size_t end)
{
    Reader reader;
    CrustUnit *unit;
    CrustDecl **tail;
    uint64_t ordinal = 0;
    memset(&reader, 0, sizeof(reader));
    reader.ctx = ctx;
    reader.source = source;
    reader.offset = begin;
    reader.end = end;
    unit = NEW(&reader, CrustUnit);
    unit->source = source;
    tail = &unit->declarations;
    next_token(&reader);
    while (reader.token.kind != TOK_EOF) {
        CrustDecl *decl = read_declaration(&reader);
        if (ordinal == UINT64_MAX)
            crust_fail(ctx, decl->loc, "too many declarations");
        decl->unit_identity = source->identity;
        decl->identity = ++ordinal;
        *tail = decl;
        tail = &decl->next;
        next_token(&reader);
    }
    return unit;
}

bool crust_read_range(CrustContext *ctx, CrustSource *source, size_t begin, size_t end,
                      CrustUnit **result)
{
    CrustFailureFrame failure;
    CrustUnit *unit;
    *result = NULL;
    if (begin > end || end > source->size) {
        crust_set_error(ctx, source, begin <= source->size ? begin : source->size,
                        "source range must satisfy begin <= end <= source size");
        return false;
    }
    failure.previous = ctx->failure;
    ctx->failure = &failure;
    if (setjmp(failure.jump) != 0) {
        ctx->failure = failure.previous;
        return false;
    }
    unit = read_unit(ctx, source, begin, end);
    if (ctx->last_unit == NULL)
        ctx->units = unit;
    else
        ctx->last_unit->next = unit;
    ctx->last_unit = unit;
    *result = unit;
    ctx->failure = failure.previous;
    return true;
}

bool crust_read_one(CrustContext *ctx, CrustSource *source, size_t begin, size_t end,
                    CrustAction *result)
{
    CrustFailureFrame failure;
    Reader reader;
    memset(result, 0, sizeof(*result));
    if (begin > end || end > source->size) {
        crust_set_error(ctx, source, begin <= source->size ? begin : source->size,
                        "source range must satisfy begin <= end <= source size");
        return false;
    }
    failure.previous = ctx->failure;
    ctx->failure = &failure;
    if (setjmp(failure.jump) != 0) {
        memset(result, 0, sizeof(*result));
        ctx->failure = failure.previous;
        return false;
    }
    memset(&reader, 0, sizeof(reader));
    reader.ctx = ctx;
    reader.source = source;
    reader.offset = begin;
    reader.end = end;
    next_token(&reader);
    if (reader.token.kind == TOK_RECORD || reader.token.kind == TOK_FN ||
        reader.token.kind == TOK_EXTERN || reader.token.kind == TOK_CONST) {
        CrustDecl *decl = read_declaration(&reader);
        if (decl->loc.offset >= UINT64_MAX)
            crust_fail(ctx, decl->loc, "declaration offset exceeds the identity limit");
        decl->unit_identity = source->identity;
        decl->identity = (uint64_t)decl->loc.offset + 1;
        result->declaration = decl;
    } else if (reader.token.kind != TOK_EOF) {
        if (reader.token.kind == '{' || reader.token.kind == TOK_IF ||
            reader.token.kind == TOK_WHILE) {
            result->statement = read_statement(&reader);
            expect_current(&reader, ';', "';' after a root block, if, or while");
        } else {
            result->statement = read_simple_statement(&reader);
        }
    }
    result->end = reader.offset;
    ctx->failure = failure.previous;
    return true;
}

bool crust_read(CrustContext *ctx, CrustSource *source, CrustUnit **result)
{
    return crust_read_range(ctx, source, 0, source->size, result);
}
