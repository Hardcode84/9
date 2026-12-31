<!-- SPDX-License-Identifier: Apache-2.0 -->

# Benchmarks

This directory contains workloads, measurement tools, and instructions.
Keep generated inputs, reports, profiles, dependency lockfiles, and binaries
under ignored `build/` storage. Dependency downloads use `.profile-cache/`.
Do not commit archives or machine-specific timing tables.

Use a new report path for each run. Record source and tool hashes, build flags,
commands, input bytes, and raw samples. Keep a captured run unchanged when the
implementation changes. Historical captures remain in Git history; a capture
removed during cleanup also has an unchanged local copy under
`build/benchmark-cleanup/`.

| Area | Entry point |
| --- | --- |
| C, C++, and Rust frontend profiles | [Method and commands](../docs/exploration/compiler-profiles.md) |
| Seed checking, assembly, and memory use | [Bootstrap guide](../docs/bootstrap.md#validation-and-measurements) |
| Linux baseline for the Windows seed port | [Windows baseline procedure](../docs/windows.md#linux-baseline) |
| Seed AST layout and frontend memory | [AST layout experiment](ast-layout/README.md) |
| Pointer-field syntax and stage token counts | [Pointer-field measurements](pointer-fields/README.md) |
| C emission | [C backend guide](../docs/c-backend.md#compilation-measurements) |
| Complete C and assembly builds | [Build-time comparison](build-time/README.md) |
| Root execution and native handoff | [Source-order measurements](source-order/README.md) |
| Independent module jobs and dependency chains | [Parallel measurements](parallel/README.md) |
| Script JIT compilation and execution | [Integration comparison](script/README.md) |
| Owned tasks, stealing, and completed waits | [Task measurements](tasks/README.md) |
| Backend preparation and artifact reuse | [Cache measurements](backend-cache/README.md) |
| Embedded Vulkan compute | [Phase measurements](shader-embed/README.md) |
| Ownership and cleanup | [Resource measurements](resources/README.md) |
| Local ownership, checked clients, and branch joins | [Ownership measurements](ownership/README.md) |
| Overload selection and field lookup | [Overload measurements](overload/README.md) |
| Highlighting and editor transport | [Highlight measurements](highlight/README.md) |
| Generics frontend candidates | [Before/after comparison](generics/README.md) |
| External union stage and reader token layout | [Tagged reader tokens](tagged-union/README.md) |

Run correctness checks before timing. Compare the same work at each endpoint.
Separate checking, lowering, emission, stage preparation, and target toolchain
costs. Exclude target GCC compilation and linking from frontend measurements.
Use an identified compiled backend for the main application gate. Record
backend construction and automatic cache validation separately. Include
project stage preparation when that is part of the stated request.

Run timed processes serially on an allowed CPU. Preserve paired samples and
report confidence intervals. Collect instrumented profiles separately because
the profiler changes the work. The [specification](../docs/crust0-spec.md#14-conformance-and-performance-gates)
defines the performance gate; these tools do not establish a result without a
run on the selected inputs and builds.

The current compilation matrix covers raw arrays, arithmetic, branches, records,
increasing declaration counts, the SQLite resource client, cleanup exits,
checked intrusive lists, owning trees, one-way observers, native handles, and
stored views. The parallel driver covers wide and deep graphs and body,
signature, and layout edits. Allocation and illegal-borrow tests are correctness
checks; C does not supply an equivalent borrow-rejection contract.

The [SSA experiment](ownership/ssa/README.md) measures mutable traversal
and PHI relocation separately. It checks reuse after an operand loan ends.
The [LLVM replacement experiment](ownership/observers/README.md) tests
callback order, observer removal and cyclic cleanup. The Linux waiter in the
[source study](../docs/exploration/systems-capabilities.md#acceptance-experiments)
requires a separate test with concurrent removal of a stack waiter.
The C frontend extension and LLVM adapter
also require their own consumers and measurements. Do not treat this matrix as
full language conformance.
