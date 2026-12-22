<!-- SPDX-License-Identifier: Apache-2.0 -->

# Conditional fields

Select [this package](package.crs). Call `conditional_program` with a
[layout reader](api.crs) and the backend callback. For ordinary records,
pass `null(fn(*CrustReader) -> *RsRecordLayout)` as the layout reader.
The [file example](../../examples/owned-result/README.md) selects the
[union layout](../union/storage/README.md).

Use `conditional_trusted_program` to supply a root-selected array of trusted
providers and its count. Pass a trusted source for the default `main`
entry or a null pointer. The stage skips this source for `--library` and
for an `--entry` name other than `main`. Keep the sources live through
context destruction.
The stage checks the remaining inputs, including the clients of the
[task library](../../lib/tasks/README.md).

## Independent generic libraries

For a single checked provider, use the [root interface](library_api.crs).
The [example root](../../examples/owned-result/main.crs) builds two
programs from one [Result library](../../lib/result.crs).

1. Load the reader, [IR](../../lib/ir/model.crs), and resources models. Load the
   [receipt](../ownership/library_model.crs), [library model](library_model.crs),
   and [root interface](library_api.crs). Load this package and the selected
   layout package.
2. Call `conditional_publish` with the root context, provider source,
   absolute path of a trusted cache directory, profile name, and layout
   reader. Stop if the return value is null. Keep the returned library,
   root context, directory, profile name, and reader live for all clients.
3. Call `conditional_import_build` for each set of client files. Supply the
   library, command arguments, and backend callback. Each call checks a
   separate client. For a root source range, use `conditional_import_program`
   with a fresh `CrustBuild` context. Use the same target layout as the
   provider and a distinct source identity for the root.

For multiple provider inputs or explicit trust, use the
[generic library interface](../generics/ownership/README.md#independent-libraries)
in both the provider and the client. For each program, allocate a fresh
[`CfStage`](model.crs) and `OgExtension`. Call
[`cf_extension`](extension.crs) with their addresses and the layout reader.
Set `library_profile` on the extension and pass its address to `og_init`.
Use distinct profile names for the null layout reader and `ul_read_layout`.
Keep both structures alive until `og_destroy`.

The provider must declare each named tag value that its fields use.
The client can specialize the imported types and functions with its own
resources. The same `when`, `match`, and `let` rules apply to both storage layouts.
See the [publication and import driver](../../tests/generics_ownership_import_driver.crs).

## Single fields

```crust
record Optional!(T) {
    present: bool;
    value: T when present;
}
```

The field `value` contains an initialized `T` exactly when `present` is true.
The field always occupies space. Each record instance has its own tag.
You can use different tags for different fields in the same record.

Use `when flag`, `when !flag`, or `when kind == 3u32`. Declare the tag as
an unconditional field of the same record. Use a boolean tag for the first
two forms. For equality, use an integer literal or a named integer constant.
Use [closed values](../generics/ownership/README.md) for payloads.

```crust
var empty: Optional!(i32) = make Optional!(i32) { present: false };
var full: Optional!(i32) = make Optional!(i32) { present: true, value: 7i32 };
```

In `make`, supply the tag and all active fields. Omit all inactive fields.
Use `true` or `false` for a boolean tag.

## Integer tags

Use a nonnegative integer literal of the tag type. To name the value,
declare a top-level constant of the same type. Its initializer must be
the literal, with optional parentheses. The declaration can come after
the record or in a different input file. A type parameter with the same
name hides the constant.

```crust
const READY: u32 = 3u32;
record Status {
    kind: u32;
    value: i32 when kind == READY;
}
fn ready(value: i32) -> Status {
    return make Status { kind: READY, value: value };
}
fn get(s: read Status) -> i32 {
    if s.kind != READY {
        return 0i32;
    }
    return s.value;
}
```

Use the constant in an equality or inequality test. The branch that
establishes equality gives access to the field. The checker compares
values, so `READY` and `3u32` select the same case.

## Generic storage

```crust
record Storage!(A, B) {
    value: A;
    error: B;
}
record Result!(T, E) {
    ok: bool;
    data: Storage!(T when ok, E when !ok);
}
```

The record `Storage` has two separate fields. The declaration of `data`
makes exactly one field active. If `ok` is true, only `data.value` is
initialized. Otherwise, only `data.error` is initialized.

The conditions apply only to this use of `Storage`. For example, the
[record test](../../tests/conditional_records.crs) uses the same payload
types twice. Its `selected` field has one active member. Its `both` field
has two active members. Cleanup releases three tokens.

Use a separate type parameter for each member. Use each parameter directly
as its member type. Set the conditions on the type arguments in the enclosing
record. All members of the conditional storage field must use distinct cases
of one tag. These rules also apply when the layout puts the members at
the same address.

```crust
fn ok!(T, E)(x: T) -> Result!(T, E) {
    return make Result!(T, E) {
        ok: true,
        data: make Storage!(T, E) { value: move x }
    };
}
```

Construct the storage inside the record initializer. Supply exactly one
member. Its condition must hold. Pass the entire record across a function
boundary. The storage field cannot escape the record that supplies its tag.

## Access and cleanup

Test the tag on the same instance before you use a conditional field.
A constructor can also establish the tag value. At a join, the checker
keeps only facts that hold on all continuing paths. After a mutable call
on the record, test its tag again.

```crust
fn code(r: read Result!(i32, i32)) -> i32 {
    if r.ok {
        return r.data.value;
    }
    return r.data.error;
}
```

Use whole-record replacement to change the tag. First move or drop any
live owner. End all conflicting loans before replacement or extraction.
A move from a direct conditional field or an active storage member consumes
the enclosing local. The checker must exclude all other live owners in
that local. For a nested value, move the outer payload to a local first.

## Bind the active member

Use `match` or `let … else` when one boolean tag selects between two
storage members. Write each member once, in either order. The statement
evaluates the input once and moves the active payload. For a local
record, write `move` before its name.

Use `match` when each arm needs its own scope.

```crust
match Result!(File, i32)(move result) {
    value(file) { drop file; }
    error(status) { return status; }
}
```

Each binding belongs to its arm. An omitted binding discards the selected
payload at arm exit. Ordinary scope cleanup applies on early returns.
Dropping the whole record tests the explicit tag before each conditional
owner cleanup. Extraction transfers that obligation to the new local.

Use `let` to keep one payload in the enclosing block. Give both members
a binding. Write the record type before the first member name.

```crust
let Result!(File, i32).value(file) = move result else error(status) {
    return status;
}
drop file;
```

Only the `else` block can use `status`. Every path through that block must
prevent control from reaching `drop file`. For example, use `return` or
`trap`. Inside a loop, you can also use `break` or `continue` to exit
the current iteration. The checker applies the same rule to a generic
function before a client calls it.

For a direct call to a named function, you can omit the record type.
The stage uses the declared return type and the type arguments of the
call. For other expressions, supply the record type.

```crust
let value(owner) = cell_new(65i64) else error(code) {
    return code;
}
```

Both statements substitute type arguments in nested payloads. For
example, if the member type is `Box!(T)` and `T` is `File`, the binding
has type `Box!(File)`. A caller parameter with the name `Box` cannot
change the definition of `Box` in the provider.

The reader resolves the conditions after it reads all inputs. The ownership
stage checks definitions and clients. The resource stage emits field access
and cleanup. The compiler erases the proof state. This package needs no
trusted storage provider, hidden flag, heap allocation, or seed extension.

See [stage composition](../union/ownership/README.md) for the root calls.

## Compile a stage package

Use [compiler-package.crs](compiler-package.crs) and select
`cf_stage_compile` to check conditional fields in ordinary records.
The [union package](../union/sources.crs) uses this compiler for its
[layout algorithm](../union/layout_checked.crs). The package compiler
has no dependency on the union storage reader.

The compiler accepts the [ownership source options](../build/README.md#select-a-package-compiler).
It reads all captured inputs before it resolves field conditions.
To select another backend, call `cf_stage_emit(request, emit)` from the
compiler package. See the [LLVM example](../../tests/tutorials/compiler.crs).

## Bootstrap the compiler

The [standard compiler package](compiler-package.crs) uses generation 3.
Select `cf_stage_compile` for conditional fields or `og_stage_compile` for
generic ownership. Generation 2 checks the selected analysis sources in
each [ownership package](../ownership/package.crs).

| Generation | Input compiler | Result |
|---|---|---|
| [0](bootstrap/raw.crs) | Seed and raw stages | Translator for the compiler sources |
| [1](bootstrap/first.crs) | Generation 0 | First compiler that runs ownership checks |
| [2](bootstrap/checked.crs) | Generation 1 | First build with checked compiler sources |
| [3](bootstrap/rebuilt.crs) | Generation 2 | Rebuild for the comparison |

Generation 0 uses the [raw IR library](../../lib/ir/README.md) to lower
moves, drops, and deferred calls. It can build the checked interface
without using that interface itself. It skips ownership proofs.
Use it only for trusted bootstrap inputs. It cannot issue a verified
receipt. An attempt to enter the body checker or its analysis routines in
generation 0 traps.
A check failure in a later generation stops the build.

The [analysis manifest](../ownership/analysis.crs) selects full checking
for the [graph shape and transfer rules](../resources/transfers.crs),
[backward liveness pass](../ownership/live_checked.crs),
[loan expiration](../ownership/live_end.crs),
[forward branch walk](../ownership/branches.crs),
[condition evaluation order](../ownership/conditions.crs),
[loan and binding joins](../ownership/joins.crs),
[value joins](../ownership/flow.crs), and
[object joins](../ownership/object_joins.crs).
It also checks [loop control](../ownership/loop.crs),
[entry facts](../ownership/widen.crs), and [backedges](../ownership/backedges.crs).

The [statement checks](../ownership/control.crs) use the
[expression evaluator](../ownership/expressions.crs) for conditions,
assignments, initializers, and return values. The
[operand checks](../ownership/operands.crs) and
[storage checks](../ownership/storage.crs) require a live origin and
sufficient authority for each access. A move checks the source loan
and the address stability of the value before it clears the binding.

[Calls](../ownership/invoke.crs) and [cleanup](../ownership/cleanup.crs)
share the argument and authority checks. A call takes its arguments in
source order. The checker consumes the argument list once when it completes
the call description. A deferred call keeps the arguments until scope exit.
An explicit return and a path that reaches the end of the body use the
same checks for borrowed parameters, destructors, and local cleanup.

The manifest trusts the [graph handles](../../lib/ir/handles.crs),
[liveness table accessors](../ownership/live_handles.crs),
[loan and slot accessors](../ownership/live_state.crs),
[statement adapters](../ownership/branch_handles.crs),
[condition adapters](../ownership/condition_handles.crs),
[join adapters](../ownership/join_handles.crs),
[object accessors](../ownership/object_handles.crs),
[loop adapters](../ownership/loop_handles.crs),
[expression adapters](../ownership/expression_handles.crs),
[operand adapters](../ownership/operand_handles.crs),
[storage accessors](../ownership/storage_handles.crs),
[call adapters](../ownership/call_handles.crs), and
[cleanup adapters](../ownership/cleanup_handles.crs).
The adapters supply source operands, loan markers, and binding identities.
The join reads two input states and writes facts to the output state.
It uses the same scoped handles for loans, locals, and fields as loan
expiration. A merged value can be published only once.

The loop adapter keeps the entry and exit states available during the
condition and the body. The condition releases its mutable loan of the exit
before the body can execute a `break`. The adapter restores the enclosing
loop on success and on failure.

The [graph builder](../resources/flow.crs) walks the source tree and
links the nodes in raw Crust. The seed can pass only scalar arguments
and results. Generation 0 and the resource stage use the same scalar
rules for region selection, reachability, and loop exits as later
generations. The graph stays private until construction succeeds.

The adapters use raw operations to access arena storage, resolve places,
compare loan regions, apply field and callee contracts, and check native
interfaces. The resource stage emits cleanup. These operations remain
part of the trusted implementation.
Each client package selects its own source options.

Run `make check-ownership-generics`. The [bootstrap test](../../tests/ir_bootstrap.py)
starts with an empty dependency cache for each generation. It compares
the generated C and symbol maps. It also checks last use, cleanup order,
handle lifetimes, and rejection of a second publication of a join or
a call. It inserts an invalid pointer access into the transfer rules
and a loan conflict into each checked ownership source. Each error must
stop the rebuild before it writes output.
It verifies that a repeated source cannot change the selected check policy.

## Checks

Run `make check-ownership-generics` for native cleanup, rejection cases,
and allocation failures. Run `make check-tutorials` for the file example
with C and LLVM.
