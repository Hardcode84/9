<!-- SPDX-License-Identifier: Apache-2.0 -->

# Crust

Crust is a systems programming language built around three priorities:
**small, fast, and extensible**.

Keep the core small enough to understand and implement. Make compilation
fast enough to keep development interactive. Let programs define the
language they need through ordinary libraries, and pay only for what they use.

## Design principles

- **Fast by default.** Target C-level speed through backend handoff. Select
  stronger language checks when their capabilities justify more compiler work.
- **A small, extensible core.** Add language features through libraries.
  Keep the compiler interfaces open to replacement readers, checkers, and
  backends. Combine interacting features through
  [explicit stage adapters](docs/design.md#source-stage-composition-contract).
- **Compilation is a program.** `crust main.crs` executes the source from
  the beginning. That program selects inputs, stages, and outputs. It can
  change how the following source is read.
- **Explicit costs.** No implicit heap allocation or garbage collection.
  Programs use only the language stages they select.
- **Independent work.** Keep stage dependencies explicit so independent
  work can run in parallel. Root actions retain their source order.

## Quick start

Crust supports Linux x86-64 and [Windows x64](docs/windows.md).
The bootstrap compiler uses pedantic C99. On Linux, install GCC, GNU Make,
GNU binutils, Python 3, and the libffi development headers and library.

From the repository root:

```sh
make all
build/crust examples/hello/main.crs
build/hello
```

The program prints `Hello, world!`. The [example source](examples/hello/main.crs)
contains both the compilation program and the target program. The first
command builds the seed compiler. The example's compilation program prepares
the C backend and builds the target. The third command runs the target.

This example uses the C backend. Its total build time includes GCC compilation
and linking; GCC work can dominate that time. The compilation-speed gate
covers Crust frontend work and emission. The assembly backend emits x86-64
assembly directly, then uses the native assembler and linker. See the
[complete-build measurement method](benchmarks/build-time/README.md) for both
paths and their costs.

## Documentation

- [Getting started: language, execution, and stages](docs/tutorial.md)
- [Core design and compilation flow](docs/design.md)
- [In-process script JIT and isolation proofs](docs/script-jit-design.md)
- [Language fuzzing and failure reduction](docs/fuzzing.md)
- [Language specification](docs/crust0-spec.md)
- [Ownership checker design](docs/ownership-design.md)
- [Current ownership stage contract](docs/ownership-model.md)
- [Ownership tutorial](docs/ownership.md)
- [Ownership compared with Rust](docs/ownership-rust.md)
- [Tutorials and examples](examples/README.md)
- [Compilation programs and stage APIs](docs/source-runner.md)
- [Build, tests, and contributor setup](docs/bootstrap.md)

## Credits

[Joseph Huber (@jhuber6)](https://github.com/jhuber6) is Our spiritual
leader and the author of the language name.

## License

Crust uses the [Apache License 2.0](LICENSE).
