<!-- SPDX-License-Identifier: Apache-2.0 -->

# Compile a Vulkan compute shader

This tutorial compiles a Crust function to SPIR-V. Four invocations read a
buffer, add two, exchange values through workgroup memory, and write the
result. The compiler stage is a Crust library. The root selects its source,
resource interface, LLVM installation, and output file.

To include multiple modules in a checked C, LLVM or assembly host, use the
[embedded compute example](embedded/README.md).

## Build the shader

Use `opt` and `llc` from the same LLVM build. The build must include
the SPIR-V target and the
[resource name metadata intrinsic](https://github.com/llvm/llvm-project/commit/2fcb2d3403190ac9353eddd23a92716e937e0739).
LLVM 23.1.3 rejects this intrinsic. The [CI workflow](../../.github/workflows/ci.yml)
uses LLVM revision `ae6f45ae3f3c7c07b9ac7598a3caddc35ef6d21f` for shaders.
The host compiler can use the separate LLVM release.

To build the shader tools from the [main source snapshot](../../docs/bootstrap.md#fetch-llvm),
install CMake and Ninja. Run the following commands from the repository root.

```sh
make all
make fetch-llvm-main
LLVM_SOURCE=$(python3 tools/fetch_llvm.py main --locked)
CRUST_LLVM="$PWD/build/spirv-llvm"
cmake -G Ninja -S "$LLVM_SOURCE/llvm" -B "$CRUST_LLVM" \
  -DCMAKE_BUILD_TYPE=Release -DLLVM_TARGETS_TO_BUILD=SPIRV \
  -DLLVM_INCLUDE_TESTS=OFF -DLLVM_INCLUDE_EXAMPLES=OFF \
  -DLLVM_INCLUDE_BENCHMARKS=OFF
cmake --build "$CRUST_LLVM" --parallel 4 --target opt llc
```

Install SPIRV-Tools, which provides `spirv-val` and `spirv-dis`. Select its
validator explicitly:

```sh
build/crust examples/shader/main.crs "$CRUST_LLVM" \
  "$(command -v spirv-val)" build/exchange.spv
spirv-dis build/exchange.spv
```

The output has a `GLCompute` entry named `main`, local size `(4, 1, 1)`, and
Vulkan descriptor bindings. The shader stage selects the LLVM emitter's `single_exit` option and runs
`opt -passes=mem2reg,structurizecfg` before SPIR-V emission. This preserves
structured exits from helpers and loops. The stage runs `spirv-val --target-env vulkan1.2`
before it replaces the output file. A failed compile preserves the previous
file. The root can accept another device source as a fourth argument.

## Write the device program

[program.crs](program.crs) contains ordinary functions:

```crs
fn add_two(value: f32) -> f32 {
    return value + 2f32;
}

fn compute() -> unit {
    var index: u32 = shader_global_x();
    var lane: u32 = shader_local_x();
    scratch_store(lane, add_two(values_load(index)));
    shader_all_memory_barrier();
    values_store(index, scratch_load(lane ^ 1u32));
}
```

`shader_global_x()` identifies the invocation in the dispatch.
`shader_local_x()` identifies it in the workgroup. All four invocations reach
the barrier. After the barrier, each invocation can read the value written by
its neighbor. Input `[1, 2, 3, 4]` produces `[4, 3, 6, 5]`.

`shader_sqrt(value: f32) -> f32` returns the square root. The input must be
finite and non-negative. Zero returns zero. The result uses device Float32
precision. This function does not change invocation status.

The stage supplies the resource functions from the root's resource table.

Declare `SHADER_BUFFER_ATOMIC_U32` or `SHADER_WORKGROUP_ATOMIC_U32`
to use atomic storage. These resources supply
`name_atomic_load(index)`, `name_atomic_store(index, value)`,
`name_atomic_add(index, value)`, `name_atomic_min(index, value)`,
`name_atomic_max(index, value)`, `name_atomic_exchange(index, value)`, and
`name_atomic_or(index, value)`.
Each read-modify-write function returns the value before the update.
Atomic loads return the current value. Atomic stores return `unit`. Addition wraps modulo
2 to the power of 32. The portable ordering guarantee is relaxed. SPIR-V uses
acquire-release ordering to satisfy Vulkan storage-class memory semantics; WGSL
uses relaxed ordering. The scope is the device for storage buffers and the
workgroup for workgroup arrays.
Use barriers to make other memory writes visible. Portable code must not use
an atomic counter alone to publish the data that the counter describes. Use atomic accessors for atomic resources. Ordinary resources use `_load` and
`_store`. A later dispatch can bind an ordinary view of the same range after
the host inserts the required memory dependency.

The checked policy rejects an out-of-bounds atomic access at runtime, records
invocation failure, and returns zero without an update. A failed invocation
cannot make a subsequent read-modify-write update. A valid atomic workgroup
store writes zero after failure, as an ordinary workgroup store does. The raw policy requires valid indices.
The operations are available in SPIR-V and WGSL with the same resource layout.
The name `values` creates `values_load(index: u32) -> f32` and
`values_store(index: u32, value: f32) -> unit`. The device source needs no
foreign declarations for these functions.

## Set up the compilation program

[main.crs](main.crs) uses the shared stage loader:

```crs
host_source(run, "../../stages/build/load.crs");
if !stage_setup(run, "../..") { return 1i32; };
var stages: *StageSession = stage_open(run, "../..", "../../build/stage-cache");
if stages == null(*StageSession) || !stage_import(stages, "stages/shader/package.crs") {
    return 1i32;
};
host_source(run, "../../stages/shader/model.crs");
host_source(run, "../../stages/shader/api.crs");
```

The loader compiles and caches the shader stage and its dependencies. The
root then creates a `ShaderConfig`, reads the device source, and calls
`shader_build` with a fresh `CrustContext`. The caller destroys that context
after it reads any diagnostic. All path arguments are explicit.

A resource entry has a name, kind, descriptor set, binding, and extent:

```crs
make ShaderResource {
    name: "values",
    kind: SHADER_BUFFER_F32,
    layout: SHADER_FIXED,
    set: 0u32,
    binding: 0u32,
    length: 4u32,
    height: 0u32
}
```

The example declares these resources:

| Name | Kind | Set/binding | Storage |
|---|---|---|---|
| `values` | `SHADER_BUFFER_F32` | 0/0 | Four `f32` values |
| status | Implicit in `ShaderConfig` | 0/1 | Four `u32` results |
| `pixels` | `SHADER_IMAGE_R32F` | 0/2 | A 4 by 1 R32f storage image |
| `scratch` | `SHADER_WORKGROUP_F32` | None | Four shared `f32` values |

Fixed-size buffers have a four-byte element stride and an initial offset of zero.
`SHADER_BUFFER_U32` supplies the same interface with `u32` values. Images
supply `pixels_load(x: u32, y: u32) -> f32` and
`pixels_store(x: u32, y: u32, value: f32) -> unit`. Bind an image in `GENERAL`
layout with the declared extent and `VK_FORMAT_R32_SFLOAT`. Workgroup arrays
have zero set and binding fields. The stage initializes them to zero before
the user entry starts.

Set a buffer resource's `layout` to `SHADER_COUNTED` and `length` to zero
to select a runtime-sized buffer.
Store the payload element count as a `u32` at byte zero. The first payload
element starts at byte four. Both `SHADER_BUFFER_F32` and `SHADER_BUFFER_U32`
use this layout. The count is an integer even for an `f32` buffer.
Bind a descriptor range that covers the four-byte header and all counted
elements. A count of zero requires only the header. Each access checks its
index against that count. A failed check sets invocation status and skips
the payload access. Initialize the header before dispatch and keep it unchanged
while the shader runs.

The tutorial root accepts `runtime-f32` or `runtime-u32` after the source path
to select this layout for `values`. For example:

```sh
build/crust examples/shader/main.crs "$CRUST_LLVM" \
  "$(command -v spirv-val)" build/exchange.spv examples/shader/program.crs runtime-f32
```

For `runtime-u32`, write a source that uses `u32` arguments and results for
`values_load` and `values_store`. See the
[runtime buffer contract](../../docs/bootstrap.md#runtime-sized-shader-buffers).

For example, this device body copies values through the image:

```crs
fn compute() -> unit {
    var index: u32 = shader_global_x();
    pixels_store(index, 0u32, values_load(index) + 2f32);
    shader_all_memory_barrier();
    values_store(index, pixels_load(index ^ 1u32, 0u32));
}
```

## Handle an invocation failure

Use `shader_require(condition)` for a device check. A false condition sets the
invocation's failure state. Buffer, image, and workgroup accesses check their
indices. Invalid integer division and shifts also set failure state and
produce zero. The arithmetic operands are made valid before LLVM executes
the operation.

After failure, device reads produce zero and buffer/image writes are skipped.
A valid workgroup write stores zero. An invalid workgroup write is skipped.
Control flow follows the source after failure. Barriers still execute.
`shader_failed()` reads the state. The entry wrapper ORs `1` into this
invocation's status element on failure. Success preserves the previous value.
Clear the status buffer before a dispatch sequence. Insert storage-buffer memory
dependencies between dispatches that use the same status range. Earlier writes
remain visible; this mechanism provides no rollback.

All invocations in a workgroup must reach each dynamic barrier in uniform
control flow. The caller is responsible for this condition. Helper functions
need no synchronization annotations. Crust performs no barrier-participation
analysis. The WGSL consumer applies its standard uniformity checks.
Recursive calls and calls to the entry are rejected.

```crs
fn synchronize() -> unit { shader_all_memory_barrier(); }
fn compute() -> unit {
    var round: u32 = 0u32;
    while round < 4u32 {
        // Each invocation can update shared data here.
        synchronize();
        round = round + 1u32;
    }
}
```

The caller must preserve barrier participation and loop termination after a
checked failure. Loops keep their source conditions. For an invocation-local
loop without synchronization, test `shader_failed()` when failure must stop
that loop. Concurrent accesses must obey the GPU memory rules.

`shader_all_memory_barrier()` waits for the workgroup and orders workgroup, buffer, and
image memory. Workgroups synchronize with each other through separate Vulkan
dispatches and host barriers. Bindings must have the declared extents, and the
status buffer must have a separate range. Fixed-size bounds checks use the declared
extents. Runtime buffer checks use the count header. The host remains responsible for descriptor validity and aliasing.

## Numeric and device contracts

The device profile supports `i32`, `u32`, `f32`, `bool`, and `unit`, scalar
locals, direct function calls, `if`, and `while`. Resource indices use `u32`.
Raw pointers, `usize`, aggregates, uninitialized locals, foreign calls,
labels, jumps, and `trap` produce diagnostics. Add another device operation
by extending the stage's interface and lowering rules.

`f32` uses the shared Crust operations and saturating integer conversions.
The module requests round-to-nearest, ties-to-even and preservation of signed
zero, infinity, and NaN. Vulkan arithmetic accuracy follows the Vulkan
floating-point rules. `preserve_denorms: true` also requires the device's
`shaderDenormPreserveFloat32` property. With `false`, the device selects its
subnormal behavior. NaN payloads have no preservation contract.

The host must select Vulkan 1.2 or later and check the required
[float-control properties](https://docs.vulkan.org/refpages/latest/refpages/source/VkPhysicalDeviceFloatControlsProperties.html).
The shader stage passes buffer, image and status names as LLVM metadata.
The SPIR-V module retains these names in `OpName` instructions.
These resources require no `Int8` capability. The Vulkan runner leaves
`shaderInt8` disabled.

`local_size` is 1 through 128. `invocations` must be a multiple of that size,
with at most 65535 workgroups. Dispatch at most
`(invocations / local_size, 1, 1)`. Smaller and zero-X dispatches are permitted.
The caller must enforce this bound. The entry writes status without a dispatch
bounds check. Only dispatched invocations write status. Clear the complete
status range before starting a dispatch sequence. Total workgroup storage is
at most 16 KiB.
Check descriptor and image limits against the selected device.

## Run the tests

The test needs Vulkan headers, the Vulkan loader, an installed compute driver,
and SPIRV-Tools. Set the tool paths explicitly:

```sh
make check-shader LLVM_DIRECTORY="$CRUST_LLVM" \
  SPIRV_TOOLS="$(dirname "$(command -v spirv-val)")"
```

The embedded tests also use Clang from the locked LLVM release. To use
a local release installation, set `CRUST_LLVM_DIRECTORY` to its root.
Keep `LLVM_DIRECTORY` set to the build with SPIR-V support.

Use `VULKAN_INCLUDE` if the Vulkan headers are outside the compiler's include
path. The [Vulkan runner](../../tests/vulkan/package.crs) is written in Crust.
The shared package builder compiles it and links the Vulkan loader. Its
[bindings](../../tests/vulkan/bindings.crs) cover the Linux and Windows x86-64 Vulkan ABI.
The test compares record sizes, alignments, field offsets, field sizes, and
constants with the selected C headers before it executes the runner.

On Windows, use `check-shader` with `PROFILE=windows_x64` and a
MinGW-compatible `VULKAN_LIBRARY`. Select an LLVM build whose `llc.exe --version`
lists the `spirv` target. The [Windows guide](../../docs/windows.md#shader-environment)
gives the command and tool requirements. Windows tests include Unicode paths,
wide file opening, and 64-bit file offsets.

Set `VK_ICD_FILENAMES` to select a software or hardware Vulkan driver.
The test compiles shaders, validates SPIR-V, dispatches them, and checks both
the values and the status buffer. Runtime buffer tests vary the count, bind
exact descriptor ranges, and check that headers and guard bytes stay unchanged.
The test also checks rejected programs,
allocation failure, and preservation of output after a tool failure. A Crust
interposition library tests truncated enumeration, an empty device list,
an enumeration error, and a descriptor-pool allocation error.
The runner releases each created resource on setup failure. If queue completion
fails, it exits the process because submitted commands can still use those
resources.

## How the stage works

The [package](../../stages/shader/package.crs) includes the shared LLVM emitter.
The seed reads and checks the device program. The shader stage then checks
its device types, resource calls, and call graph.
The stage identifies each resource function by its declaration.
The entry name must match the complete identifier in the checked context.
Define scalar constants in a device unit. The checker rejects references
to constants imported with `crust_bind` before it substitutes their values.
The checker rejects recursive calls. It applies the syntax depth limit
separately to each function.

For generic helpers, call `gp_init`. For plain inputs, call `gp_read`.
For annotated inputs, first call [an_generic_init](../../stages/annotations/generics.crs)
and register the names on `tags.source`. Use `an_generic_read` for each input.
Call `gp_lower` before [shader_prepare](../../stages/shader/api.crs).
Prepare the interface once in `program.context`. Keep the returned unit
for emission. Then call `gp_check`. Query the checked annotations through
`tags.output`. The compilation program selects the entry in `ShaderConfig`.
See the [composition test](../../tests/shader_composition.py).

The WGSL emitter gives generated names a separate prefix. It uses
runtime operations for unsigned addition, subtraction, multiplication
and negation so that constant operands can wrap. A left shift with
a valid count discards high bits in both execution modes.

The WGSL emitter uses branches for `&&` and `||`. Each loop iteration
tests its condition again, including after `continue`. Float conversions
return the exact integer limit on overflow. A NaN converts to zero
for integer targets and compares unequal to every value. WGSL uses
[WebGPU floating-point rules](../../docs/bootstrap.md#emit-webgpu-shaders).
A device can change a floating-point result before the conversion.

The LLVM emitter uses `i1` for device booleans. Resource lowering uses explicit
StorageBuffer, Workgroup, and Private address spaces. Image handles carry their
format and dimension. LLVM field and element access uses typed addressing.
The shader stage replaces integer failure paths through the existing expression
callback. Host backends keep their trap behavior.

The output path is:

```mermaid
flowchart LR
    Source[Crust source and resource table] --> Check[Seed checker]
    Check --> Device[Shader stage checks]
    Device --> IR[Shared LLVM lowering]
    IR --> LLC[Selected LLVM llc]
    LLC --> Validate[spirv-val: Vulkan 1.2]
    Validate --> Output[Published SPIR-V]
```

The driver uses `llc -O0` and the LLVM float-controls extension. Changing
optimization policy requires the same validation and dispatch tests. Stage
bootstrap uses the existing package cache. Shader execution state exists only
in programs which select this stage.

Use `SHADER_WORKGROUP_U32` for integer workgroup arrays. These arrays preserve
all 32 bits, including values above 2²⁴. The example root accepts `shared-u32`
to select this type for `scratch`. Its accessors take and return `u32`; all
other resources keep their default types.

## Select execution and layout policy

The tutorial selects `execution: SHADER_CHECKED`. This mode checks resource
indices and integer division/shifts, reports sticky failure to the status buffer,
and initializes workgroup arrays to zero. Failed invocations continue through
the source control flow.

Select `SHADER_RAW` explicitly for caller-validated accesses and arithmetic.
This mode has no status descriptor, failure state, bounds checks, or automatic
workgroup initialization. Initialize shared values before reading them and order
cross-invocation accesses with barriers. Divisors must be valid, signed division
must not overflow, and shift counts must be below 32. Failure builtins require
checked execution.

Resource layouts are explicit. `SHADER_FIXED` uses a positive element count and
no header. `SHADER_COUNTED` uses length zero and a count header. For a headerless
buffer whose extent the caller manages, use `SHADER_UNBOUNDED` with length zero
and raw execution. Images and workgroup arrays use fixed layout. Raw execution
preserves the selected layout but omits its access checks.

For Vulkan vertex and fragment stages, use the
[graphics shader interface](../graphics/README.md). Compute configurations
set `stage` to `SHADER_COMPUTE`, `interfaces` to null, and `interface_count`
to zero.
