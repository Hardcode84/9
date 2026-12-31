<!-- SPDX-License-Identifier: Apache-2.0 -->

# Language and compiler exploration

These notes preserve the research and experiments that informed Crust.
Each document states its date and status. Proposed syntax and interfaces
are not additional features of the current language. Commands in historical
experiments can require the revision named in that document.

Start with the [current design guide](../design.md) for the implemented
architecture. Use the [language specification](../crust0-spec.md) and
[runner contract](../source-runner.md) for current rules.

| Study | Contents |
| --- | --- |
| [Language exploration](language-exploration.md) | C, C++, D, Rust, Zig, Jai, academic work, syntax, ownership, and acceptance criteria |
| [Compiler profiles](compiler-profiles.md) | C, C++, and Rust profile methods, interpretation, and reproduction commands |
| [Systems capabilities](systems-capabilities.md) | Linux, GCC, LLVM, and Coho source requirements, including direct intrusive lists |
| [Metacompilation](metacompilation.md) | Jai, Lisp, Scheme, Racket, Forth, small cores, stage dependencies, and caching |
| [Generics through compilation programs](generics.md) | D, Rust, Zig, and Jai; ordinary factories, abstract ownership contracts, specialization, and a bounded container witness |
| [Fixed-width SIMD](simd.md) | Integral generic arguments, independent loop expansion, a scalar library, and optional backend registrations |
| [Compiler extension experiment](compiler-extension-experiment.md) | Replaceable syntax and stages, backend adapters, and a proposed C compiler benchmark |
| [Source metastages](source-metastages.md) | Zig and Jai comparison and the choice to select stages in source |
| [Native host-stage experiment](source-stages.md) | The removed native host-block launcher and its measured preparation cost |
| [Source-order compilation study](source-order-compilation.md) | Action boundaries, execution choices, and the experiment that led to the current runner |
| [Resource stage design](resource-metastage.md) | Ownership and cleanup design, implementation evidence, and the separate intrusive observer requirement |
| [Structured IR and ownership bootstrap](structured-ir.md) | Proposed library for nested regions, stage-defined control flow, checked graph edits, and compiler self-compilation |
| [Backend root selection](backend-root-selection.md) | Proposed use of shared structured IR to select host and shader declarations and embed validated SPIR-V |
| [Owned task library](task-scheduler.md) | Fixed workers, work stealing, owned results, dependencies, and external completion |
| [Syntax highlighting](syntax-highlighting.md) | Reader token probe, stage-owned classifications, HTML output, and VS Code interfaces |

The [benchmark guide](../../benchmarks/README.md) lists the maintained tools.
Generated reports and captured inputs stay in ignored storage. Historical
reports remain in Git history and retain their original source hashes.
