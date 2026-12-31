<!-- SPDX-License-Identifier: Apache-2.0 -->

# Select backend roots from shared structured IR

**Proposal, 2026-12-31.** Use the [structured IR library](../../lib/ir/README.md)
that the resource and ownership stages use. Share checked inputs and
the dependency walk. Let each output choose its roots, target checks,
native names and implementation of each operation. Share a function body
only when both consumers require the same lowering.

The [compilation program](../source-runner.md) selects this operation through
ordinary Crust calls. Keep the seed and the whole-unit compilation path
unchanged. A compilation that omits selection pays no cost for its tables.

The [embedded compute example](../../examples/shader/embedded/README.md)
selects concrete compute entries and one native host executable. The
[host adapters](../../stages/selection/native.crs) support C, LLVM and
x86-64 assembly. Each [request](../../stages/shader/embed/model.crs)
pairs one entry with a scalar host operation and a device configuration.
Generic entry requests and selection across imported libraries remain
proposals.

## Example and current behavior

Put the [exchange shader](../../examples/shader/program.crs) and its Vulkan
host in one program. Register the `shader.compute` name with the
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

The current [shader checker](../../stages/shader/check.crs) checks all
device units. A host `main` with an `argv: **u8` parameter fails the scalar
check. A host record also fails. The
[composition test](../../tests/shader_composition.py) uses the same checked
device units for LLVM and WGSL. It checks both orders, single-statement
bodies and preservation of native link names. The [embedding stage](../../stages/shader/embed/package.crs)
prepares a separate device context from the selected source bodies.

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

The whole-unit C build fails to link. The emitted body of `unused` refers to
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
| Structured source body | Existing `IrBody`, `IrBlock`, `IrOp` and `IrRegion` |
| Final control flow, operands and locations | Checked `CrustDecl.body`, `CrustStmt` and `CrustExpr` |
| Output membership | Borrowed local definitions and provider references, ordered separately |

Keep the existing operation data and checked expressions. Add no module IR,
instruction set, expression copies for selection or serialized form. Keep `IrEdge`
and `IrUse` within one body. A reference to another function resolves through
its declaration.

### Read annotations and request concrete entries

Choose the [target layout](../crust0-spec.md#2-target-profile), bindings
and reader stages first. Register `shader.compute` for `AN_FUNCTION`.
Read the source annotations before symbol collection. Use the same
syntax context for the [annotation hooks](../../stages/annotations/README.md)
and the reader. Keep that context and its input bytes live.

| Input | Reader and transfer of identity |
| --- | --- |
| Raw seed | Call `an_read` with the selected reader hooks. Query annotations on the parsed declarations. |
| Raw generics | Call `gp_init`, then [an_generic_init](../../stages/annotations/generics.crs). Register names on `tags.source`. Call `an_generic_read` for each input. Query concrete declarations through `tags.output`. |
| Ownership | Give `an_read` the hooks from [os_reader_hooks](../../stages/ownership/read.crs). Follow each source declaration to its `RsGlobal.lowered`. |
| Generic ownership | Supply the annotation hooks in [OgExtension.hooks](../../stages/generics/ownership/read.crs) and use `og_read`. Keep the clone callbacks that `og_init` installs. |

`gp_read` installs only the generic hooks. It rejects the annotated
example. The raw generic adapter installs its own clone callbacks.
Installing it over `og_init` would replace the ownership callbacks.
For generic ownership, create the annotation stage on
`program.generics.syntax`. Set `OgExtension.prepare` to check the tags
before specialization. Supply a distinct `library_profile` when you
exchange generic libraries. Leave `default_entry` null unless the
compilation program supplies a host entry.

For ordinary functions, record the source and concrete declarations in
the ownership adapter at [og_clone_declaration](../../stages/generics/ownership/clone.crs).
For generic functions, associate the source tag with each requested
instance through `GpInstance.definition.source`. Use the concrete program
for these associations. Keep abstract proof instances separate.
Follow each concrete declaration to its checked output through
[rs_publish](../../stages/resources/types.crs). This step replaces the
units, including the builtin declarations.

Require a concrete application for each generic entry. Call
[gp_request](../../stages/generics/source_api.crs) during reading, even
if no function calls the entry. For example, request `compute!(u32)`
for a parameterized entry. For ownership, submit requests to
`program.generics` and call `og_check` on the enclosing program.
An earlier call to `gp_lower` or `gp_check` prevents ownership checking.
Reject missing arguments and late requests. Read `GpRequest.declaration`
only after the selected check succeeds. Require one checked `fn() -> unit`
definition per request.

### Separate source declarations from dispatch settings

Use the annotation for the entry and its `local_size`. The compilation
program supplies the invocation count, execution policy, resources and
bindings. Validate each configuration separately. Reject conflicts.
Keep each configuration unchanged through emission.

Install the interface once before collection. For a mixed program,
[combine the declarations](../../stages/shader/embed/interfaces.crs) for
source checking. Keep each descriptor table in its own configuration.
Use the following order for each input path.

- **Raw seed.** Call [shader_prepare](../../stages/shader/api.crs).
  It checks the entry name and workgroup size immediately. Keep the
  returned builtin unit. A second call duplicates `shader_global_x`.
- **Raw generics.** After reading and submitting requests, call
  [gp_lower](../../stages/generics/source.crs). Call `shader_prepare`
  on `program.context` and finish with `gp_check`. `gp_lower_registered`
  replaces the output unit list. It removes an earlier interface. The
  [composition test](../../tests/shader_composition.py) checks this order
  with an annotated entry, a specialized helper, WGSL and Vulkan.
- **Ownership.** Use the same interface generator with the ownership
  reader. Give each generated scalar extern an explicit `foreign(scalar)`
  contract. The raw reader creates no `OsFunction` entries. Reject missing
  contracts. Supply the declarations before ownership collection and,
  for generic ownership, before [og_check](../../stages/generics/ownership/check.crs).

The current shader API validates an identifier in `ShaderConfig.entry`.
A generated name such as `$generic_40_1` fails that check. For selection,
separate interface preparation from entry lookup. Pass the checked entry
by identity. Keep its external name separate. Use distinct legal names
for generated identifiers at definitions and references.

For multiple entries, check the complete source against the combined
set of accessor **declarations**. Generate each declaration once per
source context. Require the same operation, signature and contract for
each use of a shared name. Reject incompatible declarations at both
source locations. Only the compilation program can grant builtin
authority. Spelling, location and native aliases cannot grant it.

Keep descriptor sets, binding numbers, layouts and execution policy
with each output. Map each selected accessor by declaration identity
to a resource in that output. Reject a missing resource even if another
entry supplies it. Check the stage, access mode, barrier and invocation
failure rules for each selected use. Generate the device interface for
that output alone. Keep the current one-configuration rule for each
device emission context.

For example, `first` calls `values_store` and `second` calls `other_store`.
Both functions need their declarations during source checking. Each
output can use set 0, binding 0 for its own buffer. Combining the two
descriptor tables would report a false conflict. Checking the full
source with either table alone would leave one call unresolved.

Repeat preparation from retained sources when the target layout, source
bindings or transformations differ. A change to `usize` can change a
folded `sizeof`, a field offset or a generic instance. A change to a
descriptor number alone permits reuse of the checked source. Each
backend must accept its checked layout. Resolve roots within their owning
contexts. Keep the mapping across contexts in the producing stage.

### Authorize builtins in captured generic helpers

A [generic ownership library](../../stages/generics/ownership/README.md#independent-libraries)
must contain a declaration for each name that its definitions use.
For example, a helper that calls `shader_global_x` needs that declaration
at publication. The [artifact](../../stages/generics/ownership/library_bytes.crs)
records provider units in source order. Its proof receipts and extension
profile give no permission to use a device operation.

1. When the compilation program generates a provider interface, record each
   operation and the position of its generated declaration. Count units
   and declarations within a unit from zero, in artifact order. Keep
   this mapping with the trusted publication receipt. Bind the mapping
   to the exact artifact digest. Keep it under compilation program control.
2. Call [og_library_import](../../stages/generics/ownership/library.crs)
   on a fresh program. After successful authentication, resolve each
   authorized position in the restored syntax before reading client inputs.
   Check the external declaration, signature and ownership contract against
   the operation. Reject a different receipt, an invalid position or
   conflicting assignments. Use the restored declaration identity from
   this point through cloning and `rs_publish`.
3. Reuse each authorized declaration in the combined interface. Generate
   only missing declarations. Reject a name collision with an unauthorized
   declaration, even if its signature matches. An ordinary imported helper
   needs no grant. A device path to an unauthorized external function fails.
4. Apply the resource and execution rules for each selected output.
   Include the authorized mapping in any selection cache key. The same
   library can have different permissions in different compilations.

### Keep structured device code and explicit host cleanup

The [ownership driver](../../stages/ownership/program.crs) runs `os_lower`
before `os_verify`. [rs_flow](../../stages/resources/flow.crs) constructs
the structured source graph during lowering. Each `RsTransfer.source`
points to a source statement. Liveness and ownership subsequently read
that graph. The seed checks the lowered units. Publish results only after
the required checks succeed, including checks of unused functions.
Keep ownership verification local to each body and its contracts.

The ownership input must have a block at each function root.
[rs_lower_block](../../stages/resources/control.crs) consumes the child
statements of that block. If a producer supplies one statement, put it
inside a block before `rs_flow`. Preserve its location. For raw seed
input, check and emit the root statement directly, including a single
call, return or trap.

The two outputs need different statements for the exchange example.

- **Host.** Use the final checked statements.
  [Resource lowering](../../stages/resources/control.crs)
  can insert a destructor before a return. Follow this call even when the
  source graph has no corresponding call.
- **Device.** Preserve the structured input before host lowering. The
  [host storage pass](../../stages/resources/state.crs) hoists initialized
  locals such as `index` into uninitialized storage. The
  [control pass](../../stages/resources/lower.crs) can introduce labels and
  jumps. The device checker rejects both forms.

For the first experiment, use the existing concrete source graph to
visit the structured statements of the entry and its helpers. Retain the
source identities from [resource name resolution](../../stages/resources/expr.crs).
For example, record the `RsGlobal` selected for a direct call in the
producer's source map. The source expression can lack a seed symbol.
Require ordinary scalar seed operations with direct calls. Reject resource
ownership, implicit cleanup, pointer effects and host-only extensions on
this path. A helper that needs any of these operations cannot use this
device lowering.

Construct the corresponding ordinary seed declarations in the device
context. Keep each initializer, branch, loop and source location. Use
the prepared device declarations for builtin references. Resolve and
check the resulting device units independently. Verify that each call
resolves to the mapped definition or interface. Run device checks from
the actual function root, including a non-block root. Keep the full
host verification gate even when the device input was prepared first.
An abstract ownership proof cannot supply an executable body.

### Reuse rules and storage lifetime

Expose preparation and selection as separate calls. Preparation supplies
checked units and the producer's access to structured bodies. Selection
takes roots and target registrations. It returns borrowed definitions
and references. An emitter can accept equivalent input from another
producer under the same dependency and lifetime rules.

Use [checked graph access](../../stages/ownership/live_handles.crs) for an
existing body. Give each body its own `IrGraph` domain. Under read access,
start with `ir_visit` and use `ir_more`, `ir_current` and `ir_advance`.
Keep handle conversion in the trusted producer adapter. End all handle
uses before the read scope ends.

For dependency collection, borrow a graph only when the producer guarantees
that it covers the exact checked statements the emitter will read.
`rs_seed_body` creates a fresh block even without cleanup. For these
lowered functions and raw seed functions, traverse the checked statements
directly. A second containment graph for `{return;}` alone would need an
`IrBody`, two operations, one region and one additional block. This costs
304 bytes with the current 64-bit layout before any analysis tables.

Freeze the inputs through emission. An IR edit such as `ir_erase` changes
only graph links. A backend that needs edits must own the changed body,
produce the corresponding checked statements and repeat selection for
that output. Keep source bytes, graph storage, checked contexts and
imported providers live until the last consumer finishes.

## Select the declarations for one output

Use these roots in the compilation program.

| Output | Required roots |
| --- | --- |
| Executable | Hosted entry, selected exports and callbacks found by an external loader |
| Library | Exported functions and data, including [mandatory ABI markers](../source-runner.md) such as `CRUST_ABI_crust0` |
| Shader | One explicit or requested annotated entry, plus its required interface |

Preserve driver exports even for a library with no explicit export list.
Keep whole-unit emission an explicit choice. A null executable entry can
mean a library.

Use one iterative work list per output. Allocate the visited maps, queue
and first-reference locations in an output-owned scratch context. Use
[`CrustMap` and `crust_try_grow_array`](../../include/crust0.h).
Release the context after emission or failure. Dropping the queue pointer
alone retains all previous capacities in the arena. On allocation failure,
report the context diagnostic and discard the incomplete output.

1. Insert the roots. Check target eligibility on each request, including
   roots, callbacks and function values. Reject any host path to a device
   entry, builtin or resource accessor before native symbol resolution.
   Reject device paths to host imports and calls to shader entries.
   Check constant references before folding or copying initializers.
   A constant supplied by `crust_bind` still belongs to its provider.
   To share a value, supply a checked definition in a device unit.
   Report the first path and the offending location, for example
   `main → lane → shader_global_x`. A native provider with the same symbol
   must never change this decision.
2. Identify which output supplies the final code or storage. Use the
   checked definitions and the producer's binding information. Track
   proof status separately. For an external provider, retain the signature,
   type and link facts. Stop at the provider boundary. Preserve each
   required descriptor even when two descriptors share a native binding.
3. Visit signatures, local and declared types, field types, array elements,
   pointer bases and function types. Mark each type before descending.
   Use bounded traversal or a work list. Use checked values for layout
   queries. `countof` alone requires no array storage.
4. For owned constants, follow every initializer, including nested arrays
   of callbacks. For functions, apply the implementation rules below.
   Mark each required definition on insertion. This terminates cycles.
   Check the device call graph for cycles with an explicit stack.
   Reject calls to an active ancestor. Apply the syntax depth limit
   separately to each function. A shared callee can occur on many paths.
5. Walk the complete effective body. Include both branch arms, loop bodies,
   labels and jumps. Visit each statement's expressions and type operands
   with the normal depth bound. Resolve names through checked symbols.
   Keep generated calls and functions passed by value. Continue past
   an unconditional exit because a later label can have incoming jumps.
   For indirect calls, keep the signature and the definitions that supply
   the function values.
6. Return local definitions in original unit and declaration order.
   Return imported references in deterministic first-use order.
   Preserve requested export order where the format requires it.
   The [import test](../../tests/x64_test.c) requires one local definition
   and four references from two providers.

### Determine who supplies a definition

[os_interface_read](../../stages/ownership/interface.crs) marks every
declaration in an ownership interface as imported. This records where the
contract came from. Determine emission from the final checked program.

| Input | Action for the consumer |
| --- | --- |
| Symbol from [crust_bind](../../src/check.c) without a local definition | Retain a reference. The provider owns the code, storage and initializer dependencies. |
| Interface function with an external implementation | Retain the required reference and its ABI. |
| Interface constant with a local initializer | Select the local definition and visit its initializer dependencies. |
| [Captured generic](../../stages/generics/ownership/library.crs) specialized in the consumer | Select the concrete local body and its dependencies. Use the receipt for ownership checks. |

For example, export `const ANSWER: i32 = 42i32;` in an interface and
export only `get` from the provider object. Compile a client that reads
`ANSWER` with the interface and no provider source. The client must
return 42 without an external reference to `ANSWER`.

### Backend replacements

Before pruning declarations, index the backend's native bindings and
registrations. Use declaration identity for private definitions. For each
requested public symbol, resolve the compatible aliases, definition and
registrations together. Check the ABI, duplicate definitions and conflicting
bodies. Keep target eligibility checks ahead of alias resolution.
Filter unused registrations only after resolving the live groups.
Bind a hosted entry before emitting definitions, even if the wrapper
is its only caller. Preserve the declaration and native name for an
imported entry. Resolve target defaults for imported declarations on
first use. Check registrations against local declarations and explicitly
bound providers. A cached operand gives no authority. Check the reserved
name `main` against earlier bindings when installing the hosted adapter.
Close public registration before emission.

For example, let `raw` and `alias` both refer to the symbol `fallback`.
Register a body that adds 20 on `alias`. If only `raw(3)` occurs in the
program, it must still return 23. Dropping the registration can silently
select a linked fallback that returns 5.

- A complete replacement applies to all aliases, exports and function
  values. Follow its declared Crust and external references in place of
  the source body. This permits a native syscall implementation to omit
  the library fallback's foreign call.
- A complete replacement takes precedence over SIMD. A call-site
  substitution applies only to that call. Visit all evaluated arguments
  in source order. Keep a separate request for a definition when another
  call, export or function value requires it. A replaced call cannot
  satisfy that request.
- Use the same implementation decision for selection and emission.
  Ignore parentheses around a direct callee. Check reserved names and
  the ABI of each referenced symbol even when a vector instruction
  replaces the call. Resolution can keep an internal binding. Emit the
  scalar symbol only if a use requires it. The
  [SIMD import test](../../tests/simd_import.crs) covers independent
  replacements, native aliases and both orders of direct and indirect use.
- Require an opaque emitter to specify its dependencies. Reject selected
  emission if it cannot do so. The caller can choose whole-unit emission.

## Consume a selection

Pass the ordered definitions and references to each adapter. Apply the
same selection to types, constants, code, aliases, imports, exports and
symbol response files. Track toolchain runtime requirements separately.

| Consumer | Required change for selection |
| --- | --- |
| [C](../../stages/c/emit.crs) | Bind the selected declarations in `c_prepare_bindings` and emit their required types and bodies. |
| [LLVM](../../stages/llvm/program.crs) | Use the selection for `ll_emit` bindings and body resolution. Keep the hosted wrapper separate. |
| [Assembly](../../stages/asm/plan.crs) | Give both passes of `x64_prepare_units` the same declarations. |
| [Shader](../../stages/shader/emit.crs) | Pass the entry by identity. Check the selected device units and emit their reachable definitions. |

Preserve `CrustDecl.next` and `link_name`. Keep symbol names, substitutions,
buffers and diagnostics private to each output. Run consumers sequentially
while they share an allocator or diagnostic state. Parallel jobs require
independent mutable storage.

## Embed the compute module

Use a build dependency for the module bytes. Keep the runtime call graph
separate. A reference to a host accessor requests a module. It creates
no host call to the shader entry.

1. Before checking, associate the entry with a host provider. Its raw
   `extern` interface supplies `fn() -> *u32` for the word address and
   `fn() -> usize` for the byte count. Register each declaration by identity.
   The signatures permit host checking before the word count is available.
2. In an ownership program, put the pointer access and Vulkan call in an
   explicitly trusted provider. Expose a checked operation that accepts
   the required device handles and returns the creation result. Keep the
   word pointer private. A pointer result fails the
   [scalar foreign contract](../ownership-model.md).
3. When the host selects either accessor or the checked provider operation,
   request the compute output once for that entry and configuration.
   An explicit device output can request the same module. Reject cycles
   and report the chain of output requests.
4. Run the [shader pipeline](../../examples/shader/README.md) through
   Vulkan 1.2 validation. Keep the validated temporary available until all
   consumers have read it. Reject partial words. Generate an ordinary host
   `const` array of type `[u32; _]` and the requested accessor definitions.
   Check the provider under the host profile and link the declared symbols.
5. Keep the words in read-only storage for the program lifetime. Pass
   `&words[0usize]` to `pCode` and `countof(words) * 4usize` to `codeSize`.
   Each raw caller must preserve read-only access. The type `*u32` carries
   no write permission information. The seed can accept
   `*get_words() = 0u32;` even when the pointer refers to a constant.
   This write violates the [raw contract](../crust0-spec.md). Keep the
   address inside the trusted provider for checked clients. Reject a
   checked client that tries to obtain the pointer.

Use a separate publication step. For a combined request, finish
validation, provider generation, host linking and temporary file cleanup
before replacing any file. A failure during these steps preserves all
previous outputs.
Publish each requested file by atomic replacement. Report any replacement
failure and identify the files already published. Atomicity applies per
file. Release all temporary files and buffers on every exit.

A shared record definition requires device support for the selected field
and aggregate operations. For a shared buffer, compare offsets, alignment,
size and array stride against the device interface. Reject mismatches at
the field or binding. Keep the scalar restriction until the device checker
and emitter both support the required operations.

## Acceptance criteria

Use the [Vulkan host](../../tests/vulkan/main.crs) and exchange shader.
The separate builds are the control. The [mixed test](../../tests/shader_embed.py)
compares the exchange module with the separate binary. It runs C, LLVM
and assembly hosts with zero, one, two and thirteen selected entries.
The [benchmark](../../benchmarks/shader-embed/README.md) measures the
host control and the two-entry program for each backend.

1. Build one mixed program with each native host backend. Check ownership on
   the host client and share `add_two` with the shader. Include a resource
   with cleanup on success and early exit. Require exactly one destruction
   on each applicable path. Validate the embedded module and dispatch
   without a shader input file. For lanes `1, 2, 3, 4`, require `4, 3, 6, 5`
   and zero status per lane. Compare the result with the separate builds.
2. Check both outputs for missing and unwanted symbols. Run the callback
   example at `-O0`, the native alias case and both orders of direct and
   indirect SIMD uses. Load a library with only implicit ABI exports.
   Reverse consumer order and compare selections and native names.
   Run the interface constant example, a captured specialization and a
   provider reference installed with `crust_bind`. Check where each
   definition occurs and which dependencies each output retains.
   Import the hosted entry and remove its last ordinary caller. Require
   the same executable result and one reference to the provider.
3. Reject a host path to a builtin even with a matching native provider.
   Reject a device path to a host import, a recursive shader, an illegal
   non-block root, incompatible dispatch settings and an unused ownership
   error. Request an uncalled generic entry. Check its builtin identities
   after `rs_publish`. Reject the same entry without concrete arguments.
   Import a generic helper that calls `shader_global_x`. With the grant,
   require one declaration and the correct lane indices. Remove the grant
   or substitute a different receipt and require rejection. Check a captured
   helper with no builtin dependencies in both configurations.
   Check a single-statement body through both input paths. Verify that
   the checked provider keeps the word pointer private.
   Reject a host-bound scalar constant before substitution. Accept the
   same literal in a device definition. For multiple entries, run the
   two-buffer example with both outputs at binding 0. Reject a missing
   accessor, swapped accessor pairs, incompatible shared signatures and
   a duplicate binding within one output. Check that shared helpers can
   accept the words and byte count from each operation.
   Inject allocation, validation, provider, link and cleanup failures.
   Check diagnostics, previous outputs and temporary storage.
4. Record preparation, selection, emission, external tool time and peak
   arena bytes separately. Compare the same sources and flags for one
   and two outputs. Include a whole-unit control on each separate input.
   Use direct checked-statement collection as the cost control. Count borrowed
   and constructed bodies separately. Require zero selection allocations
   on the whole-unit path, no new containment graph for selection alone
   and one preparation per distinct input and lowering. Verify scratch
   release across repeated outputs.

Stop before extending other adapters if the mixed dispatch fails, a
consumer mutates shared input, or identical outputs duplicate preparation.
Resolve that boundary in the experiment first.
