<!-- SPDX-License-Identifier: Apache-2.0 -->

# Crust reader library

This library reads the Crust0 declaration grammar. All lexer and parser code is
ordinary Crust. It calls the public arena, name, and diagnostic APIs. It does not
call the seed reader.

Load these files after `api/crust0.crs`:

1. `model.crs`
2. `lex.crs`
3. `parse.crs`

Call `rr_read(context, source, begin, end, hooks)`. A null hook pointer selects
the standard grammar. Success returns a unit and appends it to the context.
Failure returns null, retains the first diagnostic, and publishes no unit.
Keep the source descriptor and bytes live until context destruction.

The public `CrustReaderToken` exposes kind, original offset, raw text and length,
interned name, numeric value and type, and decoded string bytes. Single-byte
punctuation uses its ASCII value. The `RR_*` constants describe other tokens.
`rr_init` starts a reader over a source range. `rr_next`, `rr_take`, `rr_expect`,
`rr_name`, and `rr_is_name` provide token access. `rr_expect` takes a complete
error message. `rr_error` retains a diagnostic at an original source offset.

Use `rr_parameter_list` to read a list with a custom argument reader.
Supply a null callback for the ordinary type grammar. The optional
`CrustReader.array_bound` callback handles an array count after the
standard forms fail to match. Return true after consuming the count and
the closing bracket. Return false without consuming input to decline it.
Two consecutive dots end the expression before the first dot. A statement
hook can then read a range.

`CrustReaderHooks` supplies callbacks for a declaration, statement, prefix
expression, type, or function ending. Each set has its own `user` pointer and
`next` pointer. The root owns this finite chain and selects its order. The first
handled result wins. A null callback or an unhandled result tries the next set.
The standard production runs when every set returns unhandled.

With a hook chain, the lexer accepts `@` as `RR_AT`. Select the optional
[annotation stage](../annotations/README.md) to read declaration and local
variable annotations. With null hooks, the reader retains the seed grammar.

For independent extensions, use the optional
[composition stage](../composition/README.md). It checks selection callbacks
before parsing. An ambiguous token requires an explicit resolver. The root
passes one composed hook set to the reader.

A null node or false ending result means unhandled and must leave the token,
cursor, and supplied declaration unchanged. A handled hook consumes its complete
production. A new context diagnostic or `reader.failed` stops dispatch. A handled
node hook returns one unlinked declaration or statement; use a block for several
statements. The reader checks token preservation and progress at each callback.

The `rr_standard_declaration`, `rr_standard_statement`, `rr_standard_prefix`,
and `rr_standard_type` functions bypass the chain for that production. Nested
productions still use their hooks. `rr_record` consumes `RR_RECORD`, the name,
the fields, and the closing brace. `rr_function` consumes a complete ordinary
or extern function. `rr_function_header` consumes `fn` or `extern fn`, the
name, the parameters, and the result type. It returns a declaration without a
body or native symbol and leaves the next token current.

A declaration hook can consume its annotations, then call `rr_function_end`.
That helper tries `function_end(reader, declaration, user)` in chain order.
A handled callback consumes the ending, updates the supplied declaration, and
returns true. `rr_standard_function_end` consumes the standard body or extern
`= "native";` suffix. The overload provider uses the ending hook for bodyless
source interfaces. Other stages can read their annotations before that ending.

A declaration hook can extend a header after its name. `rr_record_body` reads
from the opening brace through the closing brace. `rr_function_signature`
reads the parameter list and result type. Both functions take a declaration
with its kind, name, and location already set. Use `rr_function_end` after a
successful function signature.

`rr_type_parameters` reads a comma-separated type list and consumes its closing
`)`. Call it after consuming `(`. The supplied type syntax node must have null
`params` and zero `param_count`. It sets both fields. An empty list and a trailing
comma are accepted.
Each type uses the type hook. `offsetof` also uses the type hook for its record
name.

`rr_block` consumes both braces. `rr_expression` reads a full expression;
`rr_prefix` reads one complete unary operand. Each helper leaves the next
token current. `rr_postfix_after` reads call, index, and field operations after
an expression that the hook has already read. A prefix hook can pass its result
to this helper to support these operations.

`rr_alloc` returns zeroed context storage. `rr_new_expr`, `rr_new_stmt`,
`rr_new_type`, and `rr_new_decl` take a kind and original offset. These helpers
do not impose extension syntax or semantic policy.

For new type, expression, or statement kinds, call
`crust_allocate_kinds(context, count)` when initializing the stage. Store the
returned base in the stage and add local offsets to form kinds. Check for zero:
it means an empty or exhausted range, or a pending context error. Allocated
ranges in one context cannot overlap. Declaration kinds remain seed kinds.

`CRUST_T_END`, `CRUST_E_END`, and `CRUST_S_END` mark the exclusive ends of the
seed ranges. Lower allocated kinds before seed checking. The checker reports
an unlowered kind at the node's source location. Keep kind IDs within their
owning context; remap them when copying syntax into a different context.
The root composes the reader hooks and selects the lowering order.

The reader has a traversal budget of 256 levels. Recursive productions and
active hooks use that budget. It does not permit 256 arbitrary nested blocks.
The seed checker has a separate 256-level traversal budget. A stage that adds
syntax nodes must also satisfy that check.

For `main(argc:i32,argv:**u8)->i32`, the following limits count blocks inside
the function body. The return fixture contains only `return 0i32;` in its
innermost block. The assignment fixture contains `argc=argc+1i32;` there,
then `return 0i32;` after the nested blocks.

| Driver | Return fixture | Assignment fixture |
|---|---:|---:|
| `crust0`, `crust-c` | 253 | 252 |
| `crust-overload` | 253 | 252 |
| `crust-resource`, `crust-overload-resource` | 252 | 252 |

Resource lowering adds levels to the checked tree. Other expressions and hooks
can use more levels. Each stage rejects exhausted traversal with a diagnostic.
[The boundary test](../../tests/nesting.py) checks each listed limit and the
first rejected depth. `make check-overload` runs this test for all five drivers.

The default token budget is the range size plus one. Every lexical step uses
one token from that budget. Failed readers are sticky.

Run the differential tests with:

```sh
python3 stages/reader/test.py
python3 stages/reader/test.py --backend c --cflag=-O3
```

The tests compare acceptance, AST fields, source offsets, and diagnostics with
the seed reader. They also exercise ordered hooks, first-match selection, hook contract failures,
source ranges, nesting and token limits, and allocation failure. The seed
compiler checks the reader source before each test build.
Generated inputs and outputs go in `BUILD/reader-tests`, where `--build`
selects `BUILD`. Use `--work` to select a different test output directory.
