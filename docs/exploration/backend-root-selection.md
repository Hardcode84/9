<!-- SPDX-License-Identifier: Apache-2.0 -->

# Select backend roots from shared structured IR

**Proposal, 2026-12-31.** Use the [structured IR library](../../lib/ir/README.md)
that the resource and ownership stages use. Prepare each concrete function
once for a given set of checked inputs. Let each output select its roots.
Share the dependency walk across backends. Keep target checks, symbol names,
and code generation in each backend.

The [compilation program](../source-runner.md) selects this operation through
ordinary Crust calls. Keep the seed and the whole-unit compilation path
unchanged. A compilation that omits selection pays no cost for its tables.

## Example and current behavior

Put the [exchange shader](../../examples/shader/program.crs) and its Vulkan
host in one program. Register the proposed `shader.compute` name with the
[annotation stage](../../stages/annotations/README.md). Keep the resource
bindings in the compilation program.

```crs
fn add_two(value: f32) -> f32 {
    return value + 2f32;
}

@shader.compute(local_size = 4)
fn compute() -> unit {
    var index: u32 = shader_global_x();
    var lane: u32 = shader_local_x();
    scratch_store(lane, add_two(values_load(index)));
    shader_all_memory_barrier();
    values_store(index, scratch_load(lane ^ 1u32));
}
```

The host uses `add_two` to calculate the expected values. It passes the
compiled module to [pipeline_create](../../tests/vulkan/resources.crs).
The host and shader each need a definition of `add_two`.

| Output | Roots | Other required declarations |
| --- | --- | --- |
| Host executable | `main` and requested exports | Vulkan dispatch, module data, `add_two`, host imports |
| Compute module | `compute` | `add_two`, shader builtins and resource operations |

Today [sp_check](../../stages/shader/check.crs) checks the entry and then
checks the other declarations in the context. A host `main` with an
`argv: **u8` parameter fails the shader scalar check. The same loop sends
a record declaration to the function checker. Also, `sp_find_entry` changes
`link_name` on all declarations. This can change the next consumer's output.

The opposite problem occurs in host emission. Save this input as
`build/roots.crs` and run `build/crust-c --cflag=-O0 -o build/roots build/roots.crs`.

```crs
extern fn missing() -> i32 = "unused_device_intrinsic";
fn unused() -> i32 { return missing(); }
fn cb() -> i32 { return 42i32; }
const callbacks: [fn() -> i32; _] = {cb};
fn main(argc: i32, argv: **u8) -> i32 {
    return callbacks[0usize]() - 42i32;
}
```

The current C build fails to link. The emitted body of `unused` refers to
`unused_device_intrinsic`. Remove the first two declarations and the program
returns zero. With selection, the full input must return zero at `-O0`.
A walk of direct calls alone would lose `cb`.

## Prepare the program

Use the [existing compiler boundaries](../crust0-spec.md) and
[structured IR rules](structured-ir.md). Keep one owner for each fact.

| Fact | Storage |
| --- | --- |
| Declaration identity and order | `CrustContext.units`, `CrustUnit`, `CrustDecl` |
| Checked names, types, layout and initializers | `CrustSymbol.decl`, `CrustType`, `CrustExpr`, `CrustInit` |
| Statement order and nesting in one body | `IrBody`, `IrBlock`, `IrOp`, `IrRegion` |
| Expression operands and source locations | The statement and expression nodes that the operation references |
| Selected declarations | A temporary set of declaration identities for each output |

Keep the existing operation data and checked expressions. Add no module IR,
instruction set, expression copies, or serialized form. Keep `IrEdge` and
`IrUse` within one body. A reference to another function resolves through
its declaration.

1. Select the [target layout](../crust0-spec.md#2-target-profile), bindings,
   reader hooks, and stages before reading the inputs. Supply device builtin
   declarations with [shader_prepare](../../stages/shader/api.crs).
2. Resolve annotations to declarations. Follow the stage's source-to-output
   mapping through specialization and lowering. Select concrete definitions.
   Reject an ambiguous entry or an entry without a concrete body.
3. Run the selected source checks and lowering in their normal order. Check
   the complete resulting program. Preserve ownership diagnostics in unused
   functions. Keep ownership verification local to each body and its contracts.
4. Freeze the checked declarations for readers. Share preparation only when
   the inputs, bindings, stage decisions and layout agree. For a different
   layout, prepare from the retained sources in a separate context. Resolve
   roots again there. Pointer identity applies only within its owner.

Keep the public calls independent. Preparation accepts checked units and
returns access to their body roots by `CrustDecl`. Selection accepts this
access, roots and target registrations. It returns an ordered list of
borrowed declarations. An emitter can also accept a list supplied by the
compilation program under the same dependency and lifetime rules.

For example, a change to the width of `usize` can change a folded `sizeof`,
a field offset, or a generic instance. A backend must accept the checked
layout before it uses those facts.

### Reuse the body that describes the emitted statements

[rs_flow](../../stages/resources/flow.crs) stores the root in `RsGlobal.flow`.
Each `RsTransfer.source` points to a statement. Ownership and liveness read
this graph. [Resource lowering](../../stages/resources/control.crs) then
uses it to produce statements. A return can now call a destructor that has
no explicit call in the input. Selecting from the proof graph would lose
that dependency.

Use the following rules for a function requested by any output.

- Borrow the producer's root when it covers the exact final checked statements.
  The producer establishes this when it publishes the body. An abstract
  ownership proof always has its own body.
- For raw input or a changed body, use the statement construction code from
  `rs_flow_op` and `rs_flow_nested`. Factor out the part that appends operations,
  blocks and regions. Let the resource stage keep its exit rules and transfer
  data. For final statements, let `IrOp.data` point directly to the checked
  `CrustStmt`. Use the producer's accessor to read the statement in either case.
- Include every statement that the emitter can visit. Preserve both arms,
  loop bodies, labels and jumps. Stop at the end of the statement list.
  A resource rule that stops at the first unconditional exit can omit a
  label reached by a jump. Keep the checked jump target on `CrustStmt.target`.
- Build on first use. Cache the root by final declaration in the preparation
  context. Share it across outputs. Leave expression evaluation, storage
  and control transfer in the checked nodes.

Use the [checked access pattern](../../stages/ownership/live_handles.crs).
Give each body its own `IrGraph` domain. Under read access, start with
`ir_visit` and use `ir_more`, `ir_current` and `ir_advance`. Keep the raw
pointer conversion in the trusted producer adapter. Keep handles inside
the access scope. Retain the graph, source, checked context and imported
providers until the last consumer finishes. After an edit, discard the
affected analysis before another read. On allocation failure, report the
context error and discard the incomplete result.

## Select the declarations for one output

The compilation program supplies the roots and target registrations.
An executable requests its entry and exports. A library requests the
published functions and data, including callbacks that external code can
look up by name. A shader requests an annotated entry. Keep the choice of
whole-unit emission explicit. A null executable entry can mean a library.

Use the same iterative work list for all targets. Each output owns its
visited set. Mark a declaration when it enters the list. Record the first
reference and its location for diagnostics. Use [`CrustMap` and
`crust_try_grow_array`](../../include/crust0.h) for the set and queue.
Discard the queue after selection.

1. Insert the roots. For each declaration, visit its signature or declared
   type. Follow record fields, arrays, pointer bases and function types.
   Mark types before descent to terminate recursive pointer types.
2. Follow every reference in a constant initializer, including nested
   aggregate values. For a function, select the effective body first.
3. For an ordinary body, walk its operations. Visit each statement's own
   expressions and local types. Follow operands, arguments, initializers
   and type operands with the normal traversal depth bound. Resolve global
   names through their checked symbols. Enqueue each referenced declaration.
4. Retain a function used as a value, including a callback passed to foreign
   code. An indirect call uses its checked signature. The expressions that
   supply function values retain their definitions. Require explicit roots
   for entry points known only to an external loader.
5. Keep required foreign symbols and imported declarations as references.
   Respect the provider selected by `crust_bind`. Emit a provider definition
   only in its owning output.
6. Stop when the list is empty. Enumerate members in original unit and
   declaration order for binding and emission. Preserve the requested export
   order where the output format requires it.

This selects whole declarations. Keep references in both arms of a branch,
even for a constant condition. A cycle terminates at the visited set.
The shader checker must still reject recursion. Use the recorded references
to report a path such as `compute → helper → host_alloc` at the offending call.

### Backend replacements

Resolve registrations by declaration identity before following a body.
A complete replacement supplies its references to Crust declarations and
external symbols. Follow those references in place of the source body.
For example, a native syscall implementation can remove the need for the
library fallback's foreign call.

A replacement for one call site applies only to that use. Keep the ordinary
body if another call, export or function value needs it. Track a request for
a definition separately from a replaced call. This makes the result independent
of visit order. An opaque emitter that cannot state its dependencies must
reject selected emission. Its caller can request whole-unit emission.

## Consume a selection

Pass the ordered declarations and borrowed bodies to each adapter. Use
the same selection for declarations, definitions, constants, imports,
exports, aliases and symbol response files. Keep backend-specific lowering
in the existing emitters. They can read checked expressions and statements
directly. A backend that needs a target transform owns its edits.

| Consumer | Required change |
| --- | --- |
| [C](../../stages/c/emit.crs) | Bind the selected declarations in `c_prepare_bindings` and emit only their required types and bodies. |
| [LLVM](../../stages/llvm/program.crs) | Use the selection for `ll_emit` bindings and body resolution. Keep entry wrapper generation separate. |
| [Assembly](../../stages/asm/plan.crs) | Give both passes of `x64_prepare_units` the same declarations. |
| [Shader](../../stages/shader/emit.crs) | Pass the entry by identity. Run device checks on its dependencies. Use the same membership for emission. |

Keep link names, builtin substitutions, output buffers and diagnostics
private to each consumer. Preserve `CrustDecl.next` and `link_name`. Run
consumers in sequence while they share a mutable context allocator or
diagnostic state. Parallel jobs require independent mutable storage.

## Embed the compute module

Use a build dependency for the module bytes. A host call to the shader
entry would have different semantics. Reject host calls and host function
values that refer to a device entry. Reject device references to host-only
imports. Permit ordinary helpers in both selections.

1. Before checking, let the compilation program associate two host
   `extern` declarations with the annotated entry. Use `fn() -> *u32` for the word
   address and `fn() -> usize` for the byte count. Register these declarations
   by identity. Their signatures are independent of module size.
2. If the host selects either declaration, request the compute output once.
   An explicit device output can also request it. Reject a cycle between
   output requests and report the chain.
3. Run the [shader pipeline](../../examples/shader/README.md) with its resource
   and workgroup configuration. Use the same Vulkan 1.2 validation step as
   file publication. Return the validated words to the compilation program
   before it publishes any dependent host output.
4. Generate a host provider with an ordinary `const` array of type
   `[u32; _]` and the requested accessor definitions. Check the provider
   under the host profile and link it to the declared symbols. Keep the
   words alive for the lifetime of the program. Pass the address of the
   first word to `pCode` and `countof(words) * 4usize` to `codeSize`.
   Discard temporary output on failure.

This arrangement permits host checking before the word count is available.
Use a read-only contract for access to the words. The raw pointer type
cannot enforce that contract.

A shared record definition also needs device support for the selected
field and aggregate operations. For a record in a shared buffer, compare
field offsets, alignment, size and array stride with the device interface.
Reject mismatches at the field or binding. The current scalar shader checker
requires an extension before it can accept these operations.

## Acceptance criteria

Use the [Vulkan host](../../tests/vulkan/main.crs) and the exchange shader
for the first experiment. The separate shader and host builds are the
control. A manual experiment embedded the validated words in a host
constant and ran the dispatch through C and LLVM. This verifies the data
format. Automatic selection still needs the following test.

1. Build one mixed source with the C host backend. Select the compute
   entry and share `add_two`. Validate the embedded module and dispatch it
   without a shader input file. For lanes `1, 2, 3, 4`, require `4, 3, 6, 5`
   and zero status in each lane. Compare with the separate build.
2. Check both outputs for missing and unwanted symbols. Run the callback
   example at `-O0`. Exercise a destructor reachable only through generated
   cleanup. Run the program and require exactly one destruction on each
   applicable exit.
3. Reverse consumer order on the same checked input. Require identical
   selections and symbol names. Test a host-only import reached from the
   shader, a recursive shader, an unused ownership error, an allocation
   failure and a validator failure. Require a diagnostic and preserve the
   last published output.
4. Record preparation, selection, emission, external tool time and peak
   arena bytes separately. Compare the same sources and flags with selection
   disabled and with two outputs. Count body constructions. Require zero
   selection allocations on the whole-unit path and at most one final graph
   construction per selected function per preparation.

Stop before extending the other adapters if the mixed dispatch fails, if
a consumer must mutate the shared input, or if preparation duplicates a
body for each output. Resolve that boundary in the experiment first.
