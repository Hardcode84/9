<!-- SPDX-License-Identifier: Apache-2.0 -->

# Embed Vulkan compute shaders in a checked host

The [program](program.crs) contains the host entry and two compute entries.
All three functions call `add_two`. The [compilation program](main.crs)
builds one executable. The selected native backend compiles both the
checked host and the trusted Vulkan provider. The executable contains
one validated SPIR-V module per selected entry in read-only storage.

## Run the example

Build the [shader tools](../README.md#build-the-shader). Use a Vulkan
loader and a device that supports the [execution profile](../README.md).
On Linux, run these commands from the repository root. The C backend
is the default. The LLVM host uses Clang from the
[release toolchain](../../../docs/bootstrap.md#fetch-llvm).

```sh
make all
export CRUST_LLVM_DIRECTORY="$(python3 tools/fetch_llvm.py release --locked)"
validator="$(command -v spirv-val)"
loader="-Wl,-l:libvulkan.so.1"
example=examples/shader/embedded/main.crs
build/crust "$example" "$CRUST_LLVM" "$validator" "$loader" build/exchange c
build/crust "$example" "$CRUST_LLVM" "$validator" "$loader" build/exchange-asm asm
build/crust "$example" "$CRUST_LLVM" "$validator" "$loader" build/exchange-llvm llvm "$CRUST_LLVM_DIRECTORY"
build/exchange
build/exchange-asm
build/exchange-llvm
```

On Windows, pass the path to the Vulkan import library as the third
argument. Give each output file an `.exe` suffix.

Each dispatch starts with 1, 2, 3 and 4. The host checks both results,
the buffer guards and the zero status for each lane.

| Compute entry | Host operation | Calculation | Result |
| --- | --- | --- | --- |
| `scale` | `multiply` | Add two and multiply by two | 6, 8, 10, 12 |
| `compute` | `exchange` | Add two and exchange with the adjacent lane | 4, 3, 6, 5 |

A successful run prints `Vulkan result and status match` twice.
The destructor of `Dispatch` prints one newline. Run `build/exchange early`
to exercise the early return. The program prints only the newline and
returns 2. Neither run needs a shader file.

## Use the stage

After `stage_setup`, load the [shader model](../../../stages/shader/model.crs),
[backend model](../../../stages/selection/model.crs),
[request model](../../../stages/shader/embed/model.crs) and
[embedding interface](../../../stages/shader/embed/api.crs).
Import the [package](../../../stages/shader/embed/package.crs).

1. Set `RootBackend.kind` to `ROOT_C`, `ROOT_ASM` or `ROOT_LLVM`. For
   `ROOT_LLVM`, set `llvm_directory` to the host Clang installation.
   Use `CRUST_OUTPUT_EXECUTABLE`. The example passes `-O0`.
2. Give each compute function the annotation
   `@shader.compute(local_size = 4)`. Use a decimal count from 1 to 128.
   The function must have no parameters and must return `unit`. Use a
   block for each function body. The host entry is `main(i32, **u8) -> i32`.
3. Supply one `ShaderRequest` per entry. Set `config.entry` to the
   function name. Set `operation` to the name of its scalar extern in the
   [interface](interface.crs). Give each operation a unique native name.
   Pass the array and its `countof` to `shader_embed`. Request order is
   independent of declaration and call order. For a host with no compute
   entries, pass a zero count and an empty interface.
4. Set the resources, bindings, invocation count, tools and execution
   policy in each `ShaderConfig`. Use zero for `local_size` to take the
   value from the annotation. An explicit value must agree.
   The example uses binding 0 for `values` in one module and `other` in
   the other. Each module must supply all resources that its functions
   use. A shared resource name requires the same resource kind.
5. Define each `foreign(scalar)` operation in the [trusted provider](provider.crs).
   Match the parameters and result to the interface. For entry `scale`,
   use the generated `shader_words_scale() -> *u32` and
   `shader_byte_count_scale() -> usize`. Replace the suffix with the
   entry name for each additional module. Each selected operation must
   reach both accessors for its entry. Only that operation can reach them.
   To share a dispatch function, pass the words and byte count as arguments.
   Treat the words as read-only for the life of the program. Keep the
   pointer inside the provider.
   The example shares the [Vulkan support code](../../../tests/vulkan/execute.crs).

The compiler checks all host bodies, including unused bodies. A reachable
operation requests one module. If the host selects no operations, the
compiler skips module generation and provider compilation. The example
still reads the provider files. The compiler replaces the destination
after validation, native compilation, linking and temporary file cleanup
succeed. If a step fails, the previous output stays in place.

Device diagnostics identify the entry and the source location. If a tool
fails, the diagnostic gives its path and points to the entry declaration.

The device uses scalar operations, direct calls and structured control
flow. Use `i32`, `u32`, `f32`, `bool` and `unit`. Host records and
resources can stay in the same source. The device rejects record and
pointer operations, host imports, implicit cleanup, recursion and calls
to other entries. Put shared calculations in ordinary scalar functions.
See the [selection design](../../../docs/exploration/backend-root-selection.md)
and the [phase measurements](../../../benchmarks/shader-embed/README.md).
