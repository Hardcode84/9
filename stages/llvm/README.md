<!-- SPDX-License-Identifier: Apache-2.0 -->

# LLVM backend

This Crust stage emits LLVM IR from complete, checked raw Crust bodies.
It targets Linux x86-64 with the System V scalar ABI, Windows x64 with the
Windows scalar ABI, or freestanding wasm32 libraries. The source package
selects the target provider. The C99 seed stays
unchanged. LLVM runs as an external tool.

For [fixed-width SIMD](../../lib/simd/README.md), select [simd/package.crs](simd/package.crs)
or [simd/wasm32-package.crs](simd/wasm32-package.crs). Register checked
declarations before emission. A build with no registrations uses ordinary
scalar calls. Run `make check-simd` for direct comparisons.

The Linux stage emits an internal function for the
[syscall library](../../lib/syscall/README.md).
The call can read and write memory. LLVM must preserve its side effects.

Start with the [LLVM tutorial](../../examples/llvm/README.md). Fetch the
selected release before use:

```sh
make fetch-llvm-release
make all
build/crust examples/llvm/main.crs
make check-llvm
```

The fetch command selects the latest stable release with an archive for
the selected host. Compilation uses the recorded selection. An absent pin
is an error. See the
[fetch contract](../../docs/bootstrap.md#fetch-llvm) for checksums and updates.

## Package interface

Add these calls to an application package:

```crs
stage_compiler(stage,"../../stages/llvm/compiler-package.crs","llvm_stage_compile");
stage_toolchain(stage,"llvm_stage_toolchain");
```

Paths are relative to that package. The shared package builder compiles and
loads the emitter through its C bootstrap. The selected emitter then writes
LLVM IR and a symbol response file. Its object callback runs the pinned Clang
with `-O0` and `-fPIC`. The shared builder applies the symbol map with `objcopy`,
links the shared library, and publishes it in the cache.

The package builder captures emitter sources, tool configuration, and Clang
bytes before cache lookup. It also captures its linker and
symbol tools. Source, optimization, or tool changes select a different artifact.
Put checks and source transformations in a compiler callback before emission.

## Set the module source name

The default LLVM `source_filename` is `crust.crs`. This keeps temporary IR
file names out of ELF file symbols. Use a stable logical name to identify
each module across builds.

For direct emission, set `stage.source_filename = "physics.crs";` after
`ll_init` and before `ll_emit` or `llvm_stage_build`. Keep the nonempty,
zero-terminated string valid through emission. Supply the original name.
The emitter escapes special bytes for LLVM IR.

For `llvm_stage_compile`, attach the name to one source in the package.

```crs
stage_source_with_option(stage, "integrate.crs", "source_filename=physics.crs");
stage_source(stage, "collide.crs");
```

The name applies to the complete module. If several sources specify a
name, the names must agree. An empty name or an unknown option causes an
error. The package cache key includes the option.

## Replace selected functions

Check the program and assign native names first. Get the `*CrustDecl` for
a function in the output. Use the concrete instance for a generic function.
An ordinary body or an external declaration supplies the fallback.
Each stage has its own registrations.

Use [api.crs](api.crs) for IR emission. The compiler and wasm32 packages
also export [extension.crs](extension.crs) for driver output.
For a checked `fn(u64) -> u64` declaration, this code selects a population
count implementation.

```crs
fn build_count(ctx: *CrustContext, count: *CrustDecl, options: *BackendOptions) -> i32 {
    var stage: LlStage = uninit;
    ll_init(&stage, ctx);
    var result: i32 = 1i32;
    if ll_declare(&stage, "llvm.ctpop.i64", "i64", "i64") && ll_register_body(
        &stage, count, "  %n = call i64 @llvm.ctpop.i64(i64 %p0)\n  ret i64 %n", true
    ) {
        result = llvm_stage_build(&stage, null(*CrustDecl), options);
    }
    ll_destroy(&stage);
    return result;
}
```

The backend supplies the signature, braces, and `entry` label. Use
`%p0`, `%p1`, and so on for the ABI parameters. Supply all instructions
and terminators. The last argument requests `alwaysinline`.
`ll_declare` accepts an `llvm.*` name, result type, and parameter list
without parentheses. Equal declarations share one entry. Different
signatures for the same name cause an error.

Use `ll_register_emitter` to generate the body with a callback. The callback
receives a live `*LlFunction`, the registered declaration, and user data.
Use `ll_text` and the instruction helpers to write the body. Use
`ll_global` for a reference to another function. Return false on failure.
Keep all strings, callbacks, and user data live through emission.

Register before `ll_emit` or `llvm_stage_build`. Use the stage once.
Register a local function or the exact provider declaration given to
`crust_bind`. The client can bind it under a different name. The registration
applies even when only a native alias occurs in the code. A call to
`ll_global` alone cannot authorize a registration. A hosted entry reserves
the native name `main` even for references obtained before emission.
An external function gets a local implementation. A definition keeps its
visibility. All aliases, calls, and function pointers use one implementation.
Conflicting bodies stop emission. To combine replacements with SIMD, use
[llvm_simd_attach](simd/extension.crs) before emission. A registered
body takes precedence over SIMD call emission for that function. This rule
also applies to an imported function with the same native symbol.
Parentheses around the function name preserve a direct call.
LLVM checks the native name, reserved symbol rules and ABI even when
a vector instruction replaces the call. A vector instruction needs no
scalar import. A separate use of the function value requires the scalar
binding in either order. The wasm32 identifier rules also apply to
operations that use only vector instructions.
See the [import tests](../../tests/simd_import.crs).

The provider is trusted. It must preserve the checked ABI, effects, and
ownership contract. Text emission passes the supplied IR to the output.
Use `llvm-as` to verify the IR. See the [registration tests](../../tests/intrinsics.crs)
and run `make check-llvm`.

## Frontend output interface

`compiler-package.crs` also exports `llvm_backend_build`. Its signature is:

```crs
fn llvm_backend_build(context:*CrustContext, entry:*CrustDecl,
                      options:*BackendOptions)->i32
```

Include `stages/c/api.crs` for `BackendOptions`. The frontend must supply
complete checked raw bodies and assigned native names. Keep these inputs and
all imported provider declarations live until emission returns. A null entry
selects a library. Other entries have type `fn(i32,**u8)->i32`.

Use `CRUST_OUTPUT_EXECUTABLE` for an executable or `CRUST_OUTPUT_OBJECT` for an object.
`CRUST_OUTPUT_TEXT` writes LLVM IR and an optional symbol response file.
`CRUST_OUTPUT_PREPARE` prepares both texts in memory without file publication.
`cflags` supplies extra Clang compilation arguments.
`ldflags` supplies extra GCC link arguments. The default package uses its
pinned release at `-O0`. The custom compiler configuration defines
`LLVM_DIRECTORY` and `LLVM_OPTIMIZATION` (0 through 3).

The driver reuses the C stage's output-file and process helpers. Clang consumes
LLVM IR directly. GNU `objcopy` assigns native symbols; GCC links executable
outputs. Failed tools retain the previous output and remove temporary files.
The call returns zero, a failed tool's status, or one for another failure.
It records failures in the caller's context.

On Windows, set `CRUST_LLVM_DIRECTORY` to the absolute path of an explicit LLVM
installation with `bin/clang.exe`. The default package captures this selection
as source. The object provider captures the child environment and Clang
executable. It disables default configuration files. It does not probe tool
dependencies, inspect loaded libraries, or hash headers. Keep the installation
fixed while reusing a cache; use a fresh cache after changing untracked inputs. Clang emits COFF for `x86_64-w64-windows-gnu`; the
existing MinGW-w64 provider renames symbols and links DLLs or executables.
The [Windows guide](../../docs/windows.md) gives acquisition and validation commands.

The [tutorial matrix](../../examples/README.md#test-the-backend-matrix) uses this
interface after each frontend's lowering. It also uses `cf_stage_emit` to
compile the frontend libraries through LLVM with their source trust annotations.

## WebAssembly libraries

Import [wasm32-package.crs](wasm32-package.crs) for a
`wasm32-unknown-unknown` library. Call `c_context_init_wasm32` on a separate
application context before you check the sources. Pointers, `usize` and
`isize` have 32 bits. The compiler runs with the host layout.

Pass `--library --emit` to `c_program` with `llvm_backend_build`. Use a null
entry and omit the symbol map. Use ASCII identifiers for imports and
exports. The provider emits their names directly in the IR. It rejects the
Linux syscall provider.

The [build helper](wasm32-build.crs) creates and destroys the application
context. See the [editor build](../../examples/vim/main.crs) and
[link command](../../tools/vim_web.py). The pinned Clang and wasm-ld link
the IR with bulk memory support and no system libraries. Run
`make check-vim-web` to check the library in a WebAssembly runtime.

## Select another LLVM installation

A compiler package can include `compiler-sources.crs` and supply its own
factory instead of including `compiler-package.crs`:

```crs
fn selected_tools(tools:*StageToolchain)->bool {
    return llvm_toolchain(tools,LLVM_DIRECTORY,2u32);
}
```

Define `LLVM_DIRECTORY` as the absolute path of the selected installation.
It must contain `bin/clang`. Export `llvm_stage_compile` and `selected_tools`
from this compiler package. Select the latter with `stage_toolchain` in the
application package. The accepted optimization levels are 0 through 3. Clang
runs the corresponding LLVM optimization and code-generation pipeline.
The factory captures the selected tool and optimization level for the cache.

To use the pinned upstream main sources, build them explicitly:

```sh
make fetch-llvm-main
llvm_source=$(python3 tools/fetch_llvm.py main --locked)
cmake -S "$llvm_source/llvm" -B build/toolchains/llvm/main-build -G Ninja \
  -DCMAKE_BUILD_TYPE=Release -DLLVM_TARGETS_TO_BUILD=X86 \
  -DLLVM_ENABLE_PROJECTS=clang -DLLVM_ENABLE_ASSERTIONS=ON \
  -DLLVM_FORCE_VC_REVISION="${llvm_source##*/main-}" \
  -DLLVM_FORCE_VC_REPOSITORY=https://github.com/llvm/llvm-project \
  -DLLVM_INCLUDE_TESTS=OFF -DLLVM_INCLUDE_BENCHMARKS=OFF \
  -DLLVM_INCLUDE_EXAMPLES=OFF
cmake --build build/toolchains/llvm/main-build --target clang llvm-as opt llc
```

Use the absolute path of `build/toolchains/llvm/main-build` as
`LLVM_DIRECTORY`. Keep the source pin and CMake configuration with the build.
The package cache keys the resulting tool bytes and library dependencies.
Treat that installation as immutable during compilation.

## Emitter interface

`package.crs` exports [api.crs](api.crs). Include the core API,
`stages/c/model.crs`, and [model.crs](model.crs) before those declarations.
The emitter reuses the C stage's arena and text-buffer utilities.

1. Read, resolve, and check the complete raw program.
2. Set each native declaration name. An empty name means a private definition.
3. Initialize a fresh `LlStage` with `ll_init`.
4. Call `ll_emit`. A null entry selects a library. A hosted entry has type
   `fn(i32,**u8)->i32`. You can supply an entry through `crust_bind`.
   Give it a public native name and link the provider object. The
   hosted wrapper counts as a reference to the entry.
5. Consume `stage.memory.header` followed by `stage.memory.body` as LLVM IR.
   Consume `stage.memory.renames` as the `objcopy` response file.
6. Call `ll_destroy` after the last buffer use.

Keep the checked input, its context and all binding providers live
through emission. Target defaults apply to imported declarations on
first use. For example, a call to a bound `syscall6` on Linux x86-64
uses the same implementation as a local extern declaration. Errors
return failure and set the context diagnostic. The output buffers belong to
the stage. `ll_save` in `compiler.crs` writes both output files; call it once
after emission. The shared builder owns temporary-file cleanup.

Set `stage.expression` to replace expression lowering. The callback receives
`LlFunction` and the checked expression. It returns a scalar LLVM operand or,
for an aggregate, the address of a snapshot. It must report an error before
returning null. `stage.user` carries caller-owned data. Use `ll_value` for
children so that nested expressions use the selected callback. Call
`ll_expression` for default lowering. Public helpers expose types, ABI
attributes, instructions, storage, places, and control flow.

To select a different pass pipeline or object tool, install your own
`StageObject` callback in a `StageToolchain` factory. Capture every tool and
configuration input before cache lookup. The package interface imposes no
LLVM-specific pass policy. Each target needs a matching layout and ABI
adapter. The compiler keeps its own host layout.

## Execution rules

- Locals and aggregate snapshots use entry-block storage. LLVM can promote
  this storage during optimization.
- Integer operations wrap. Division, remainder, and invalid shift counts
  have the required explicit trap paths.
- Expression evaluation follows source order. Boolean short circuit uses
  branches. General labels and jumps also carry lowered cleanup paths.
- Boolean storage is one byte. Function calls use `i1 zeroext`. Narrow integer
  parameters and results carry the selected target ABI extension attributes.
- Aggregate assignment takes a snapshot before the destination write. Raw
  pointers keep their alias behavior. The emitter adds no exclusive-access,
  signed-overflow, or object-bound promises.
- Function definitions use `no-builtins`. A raw function name grants no C
  library semantics. This also permits a Crust runtime to define `memset`.
- Native LLVM names pass through the shared symbol map. This preserves
  accepted ASCII native names, including names the integrated assembler
  would otherwise treat as local labels.

Object files can require host memory routines for aggregate copies. Native
linking supplies them through the ordinary runtime libraries.

## Checks and measurement

`make check-llvm` checks raw arithmetic, native callbacks, aggregate overlap,
raw aliases, exact symbols, runtime definitions, a replaced lowering, resource
cleanup, checked intrusive lists, and SQLite. It runs native programs at
`-O0` and `-O2`. It also builds three successive emitter generations and checks
package reuse, invalidation, and diagnostics. Allocation tests fail each
emitter backing allocation and check diagnostics and storage release.

Run the same semantic checks against another LLVM build with:

```sh
python3 tests/llvm.py --llvm build/toolchains/llvm/main-build
python3 tests/llvm_packages.py --llvm build/toolchains/llvm/main-build
```

The [measurement tool](../../benchmarks/llvm/README.md) separates complete
frontend and IR text construction from LLVM tool execution and linking.

Typed field and element access uses LLVM `getelementptr` with the declared
record or element type. Record padding and array stride come from that type.
`ll_element` accepts explicit element, pointer, and index types. An adapter can
use an address-space-qualified pointer and a 32-bit index. `ll_offset` remains
available for explicit byte access. Neither helper adds `inbounds` promises.
The default emitter uses the selected x86-64 host layout and scalar ABI.

The host emitter supports binary32 and binary64 literals, arithmetic,
comparisons, scalar calls, and conversions between precisions and integers.
Floating instructions carry no fast-math flags.
Float-to-integer conversion first selects a valid operand, then clamps the
result and maps NaN to zero. It cannot produce LLVM poison from an invalid
conversion. [The numeric rules](../../docs/crust0-spec.md#floating-point-operations)
apply to both native and device numeric lowering for the types that each
target accepts. The shader profile accepts only binary32 floating-point values.

## Device scalar lowering

`LlStage.single_exit` selects one return block per emitted function. It defaults
to `false`. Set it before emission when the target needs a single exit for
control-flow normalization. Non-unit return values then use a temporary slot;
a later `mem2reg` pass can replace that slot with SSA values. With the default
setting, returns emit directly and require no return slot or extra block.

`LlStage.boolean_type` selects `i8` host storage or `i1` device storage.
`ll_boolean` converts an LLVM predicate to this representation. The expression
callback applies inside expressions and statements. Typed element addressing
accepts an explicit LLVM pointer type and index type.

The [Vulkan stage](../../examples/shader/README.md) supplies its module interface,
resource operations, and failure policy. It reuses scalar, function, and
structured statement lowering. `ll_emit` remains the host module adapter.

## Measure tutorial cache reuse

From the repository root, run this command with the build and LLVM installation
paths. It compiles and runs the ownership tutorial twice at O2. Each run checks
for `BC` followed by a newline. The command reports end-to-end elapsed time,
including target tools. It does not measure frontend time separately. The first
run includes bootstrap when the tutorial cache has no matching entry; the second
run measures reuse. Keep the inputs, flags, and machine load fixed for comparisons.

```sh
PYTHONPATH=tests python3 - build/windows-common build/toolchains/llvm/windows_x64/release-llvmorg-23.1.3 <<'PY'
import sys
from pathlib import Path
from tutorials import Matrix
matrix = Matrix(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
profile, selection = matrix.profiles[2]
for _ in range(2):
    matrix.root("ownership-basics/main.crs", selection)
    matrix.execute(profile, matrix.output / "ownership-basics", stdout=b"BC\n")
PY
```
