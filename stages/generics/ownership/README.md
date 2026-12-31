<!-- SPDX-License-Identifier: Apache-2.0 -->

# Generic ownership stage

This optional stage composes the source-generic reader and instantiator with
the ownership checker. The [tutorial](../../../examples/generics/ownership/README.md)
shows setup, definitions, and calls. The ordinary ownership stage and standalone
generic stage remain separate entry points.

This is a dedicated adapter under the
[source-stage composition contract](../../../docs/design.md#source-stage-composition-contract).
It combines reading, syntax substitution, ownership facts, and definition
receipts. Select this entry point for the combined rules. Loading the two
standalone packages does not perform this composition.

This adapter accepts unannotated type parameters. The abstract checker
rejects integer and `number` parameters. Its type contracts cannot prove
numeric operations or track resource use across expanded iterations.
Use [standalone generics](../README.md) for those specializations.

## Parameter contract

The declaration boundary determines each type parameter's contract:

- A parameter used by value requires an integer, `bool`, or a sized movable
  record with closed ownership. Its complete cleanup requires no domain access.
  Generic record parameters and unused parameters have this contract too.
- A function parameter used only through pointers, `read`, or `mut` requires
  a sized type. This permits opaque, stable, scoped, and domain-bound records.
  Access to a domain-bound specialization requires the function's declared
  domain permission.

Uses inside a generic type application require the value contract. Callback
parameter and result types contribute their uses too. The checker reads these
contracts from signatures before it checks bodies. Distinct parameters have
separate symbolic identities, even when a caller supplies the same type for both.

For a closed record, argument validation follows inline fields and
`owns(field: storage)` targets. A native owned scalar or pointer-shaped handle
ends that path. Stored loans, raw pointer fields in transparent records, stable or
scoped values, and domain-bound records fail the closed-value contract.

An indirect parameter keeps its weaker contract in calls to other generics.
Passing it to a generic that requires closed ownership fails. Borrowing an
opaque value preserves its private representation and source lifetime. Raw
pointer use still requires the ordinary pointer contracts or root trust.

With a closed-value parameter, a generic body can transfer, borrow, return,
and drop its value. It can
store it in another declared record. Construction of an unknown parameter type,
field selection on it, arithmetic, casts, and `offsetof` on it fail. `sizeof`
and `alignof` produce a symbolic layout query whose value is supplied during
specialization. Owning arrays require aggregate ownership state; this profile
accepts record storage and rejects owning array interfaces.

A `transfers` clause on a direct type parameter supplies a send requirement
for that parameter. A transferred `read T` supplies a share requirement.
The checker follows loans and arrays when it derives these requirements;
the ordinary array storage rules still apply. Each concrete argument and each
generic caller must satisfy the declared requirement. For a generic container
such as `Box!(T)`, the checker uses the established capabilities of `T` and
rejects an unproven container transfer.
Trusted opaque `send` and `share` assertions retain their meaning through
specialization and library import.

## Compilation flow

```mermaid
flowchart TD
    A[Read source and annotations] --> B[Check each generic definition with symbolic parameters]
    B --> C[Instantiate concrete syntax and annotations]
    C --> D[Lower concrete resource cleanup and check seed types]
    D --> E[Validate argument contracts and check ordinary bodies]
    E --> F[Emit target code]
```

The abstract check operates on source types and ownership facts. Parameter
atoms have no seed declaration, field list, concrete type, size, or layout.
Each function body is checked once with fresh atoms for its parameters.
Callees contribute their substituted interfaces. Their bodies receive their
own independent checks.

For inputs with generic definitions, `og_check` registers all declarations
once. The proof and concrete lowering share the source declarations and
type parameter bindings. The proof checks local names against this complete
set of declarations. Each pass has its own instance cache and ownership
facts. For example, an ordinary signature can contain `Box!(i32)`. Each
pass must resolve that type in its own context.

The reader and clone callbacks preserve resource destructors, owned fields,
effects, return origins, native resource contracts, access blocks, and trust.
Domain membership can name a generic record family. All instances of that
family inherit the declared domain.

After argument validation, a concrete function instance receives the checked
definition's receipt. The checker validates each concrete borrow signature's
domain permissions. The concrete seed checker still checks its types, layout,
and lowered cleanup. Explicit trust and imported concrete interfaces use
separate maps. A failed body check cannot grant trust.

## Interfaces

`ownership_generics_program` uses the ordinary `CrustBuild` request and a list
of root-selected trusted sources, plus the selected output callback. It supports a target suffix in the root
source and extra input paths. The compilation program selects input files;
generic declarations register themselves during reading.

The [lower-level interface](extension.crs) uses `OgProgram`. Load the reader,
resource, ownership, and generic model declarations, then this stage's
[model](model.crs) and interface:

1. Call `og_init` with an allocator, a fresh declaration namespace, and
   `null(*OgExtension)` or a pointer to a reader and checker extension.
   Keep the extension and its state alive until `og_destroy`. Use a fresh
   state for each program. Keep the callbacks and configuration fixed.
2. Call `og_read` or `og_read_range` for each source. The stage captures the
   source bytes. Select trust with that read operation.
   Use `gp_request` on `program.generics` for an explicit specialization.
3. Call `og_check`. An earlier call to `gp_lower` or `gp_check` on the embedded
   program prevents ownership checking. Repeated calls to `og_check` after
   success preserve the result. Read the checked raw program, including
   cleanup calls and jumps, from `generics.context`.
4. Pass these bodies to the selected backend. Call `og_destroy` after all
   consumers have finished.

If no definition has type parameters, `og_check` checks the interfaces on the
concrete declarations. It uses the same interfaces to check ordinary bodies.
This operation needs no separate proof arena. A generic definition requires
an interface check with abstract parameters even if its body is trusted or
the program has no instance of the definition.

For a program without an extension, `og_prove` checks generic definitions
and records their receipts. It permits
additional source inputs before concrete lowering. After a new input,
`og_check` checks local names against the expanded set of declarations.
Keep the parsed declarations, annotations, source snapshots, and recorded
receipts unchanged.
Domain membership becomes fixed with the receipt, including a record's
domain-free status. Additional sources must preserve that membership.
To transform a definition, supply new source and check it as a new definition.
Keep providers alive while the program uses their data.

With an extension, supply all inputs before you call `og_check` or
`og_library_publish`. The extension uses the full set of declarations to
resolve names and prepare bindings. An earlier call to `og_prove` fails.

## Independent libraries

Use the [library interface](library_api.crs). `og_library_publish` checks a
closed provider and writes an authenticated source artifact.
`og_library_import` restores it into a fresh program. Then read client
sources and call `og_check`. The client can supply new payload types.
The original provider paths are retained for diagnostics and are never opened
during import.

The artifact contains captured definition bytes, source identities, parameter
declarations, annotations, and per-declaration checked or trusted status. Its
receipt binds those bytes, the loaded checker image, and the extension
profile. Republish generic libraries that use a format earlier than v3.
Publication requires
every external source name to have a provider binding. Duplicate declarations
are rejected on import, so a client cannot replace a bound helper.

For an extension, the trusted root must set `OgExtension.library_profile`
to a nonempty string before `og_init`. Give each combination of grammar,
checker rules, layout reader, and configuration a distinct stable name.
Use the same name and callbacks in both processes. The artifact records
the name. The importer compares it before it reads any definition.
The empty name is reserved for programs without an extension.

An import restores definition receipts and specializes new types without
repeating the generic body proof. The root retains the receipt and supplies a
trusted absolute cache directory, as for ordinary ownership libraries. Source
artifacts contain the definitions needed to generate new instances; they can
be used without a previously emitted specialization object.

## Validation

Run `make check-ownership-generics`. It covers generic body checks, concrete
argument validation, cleanup, loan origins, source-independent imports,
allocation failure, and native trusted-container behavior. Run the ordinary
`check-ownership` and `check-generics` targets for their separate interfaces.

Compiler preparation, frontend checks, emission, and target compilation have
separate measurement boundaries. Keep raw reports and captured inputs under
ignored `build/`.

```sh
python3 tests/ownership_generics_cost.py --work build/ownership-generics-cost
```

The harness compares the container with its handwritten specializations. It
records parsing, abstract proof, specialization, concrete lowering and checks,
argument validation, ordinary ownership checks, emission, and teardown. It also
records proof-body counts, instance reuse, retained arena storage, and separate
proof workspace storage. Preparation and input I/O have separate records.
Target GCC compilation and linking run outside the frontend measurements.

The comparison checks record layouts and emitted operations. Before-and-after
verification output must have identical C and symbol buffers. Captured inputs,
hashes, commands, and raw measurements remain in the selected build directory.

`og_stage_emit(request, extension, emit)` checks the captured sources
and writes backend text and native symbols. Pass `null(*OgExtension)` for
the standard grammar. An extension supplies reader hooks and a preparation
callback. The callback runs after the last input and before ownership checks.
`og_stage_compile` selects the standard grammar and `c_backend_build`.
The [conditional field compiler](../../conditional/compiler.crs) supplies
an extension and accepts a backend callback.
