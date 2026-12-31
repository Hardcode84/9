<!-- SPDX-License-Identifier: Apache-2.0 -->

# Embed a Vulkan compute shader in a checked host

The [program](program.crs) contains the host entry, the compute entry and
one scalar helper. The host and the device each call `add_two`. The
[compilation program](main.crs) builds one executable with the C backend.
The executable contains the validated SPIR-V words in read-only storage.

## Run the example

Build the [shader tools](../README.md#build-the-shader). Use a Vulkan
loader and a device that supports the [execution profile](../README.md).
On Linux, run these commands from the repository root.

```sh
make all
build/crust examples/shader/embedded/main.crs "$CRUST_LLVM" \
  "$(command -v spirv-val)" "-Wl,-l:libvulkan.so.1" build/exchange
build/exchange
```

On Windows, pass the path to the Vulkan import library as the third
argument. Give the output file an `.exe` suffix.

The host supplies four values, 1, 2, 3 and 4. Each lane adds two and
exchanges its result with the adjacent lane. The host checks for 4, 3, 6
and 5, with a zero status for each lane. It also checks the buffer guards.
The program prints `Vulkan result and status match` on success.

The destructor of `Dispatch` prints one newline. Run `build/exchange early`
to exercise the early return. The program prints only the newline and
returns 2. Neither run needs a shader file.

## Use the stage

Load the [shader model](../../../stages/shader/model.crs) and the
[embedding interface](../../../stages/shader/embed/api.crs) after
`stage_setup`. Import the [package](../../../stages/shader/embed/package.crs).
Supply these inputs to `shader_embed`.

- Give one checked function the annotation
  `@shader.compute(local_size = 4)`. Use a decimal count from 1 to 128.
  The function must have no parameters and must return `unit`. Use a block
  for each function body. The host entry is `main(i32, **u8) -> i32`.
- Supply the resources, bindings, invocation count and execution policy
  in `ShaderConfig`. Use a null entry and a zero local size to take both
  values from the annotation. Explicit values must agree.
- Supply one [interface](interface.crs) with an external
  `foreign(scalar)` operation. The checked host calls this operation.
  The [trusted provider](provider.crs) defines the same function and uses
  the [Vulkan support code](../../../tests/vulkan/execute.crs). Its
  parameters and result must match the interface.
- Give the provider access to the module through the generated functions
  `shader_words() -> *u32` and `shader_byte_count() -> usize`. Treat the
  words as read-only for the life of the program. The provider owns all
  raw pointer access. The checked client has no access to the word pointer.
- Select `CRUST_OUTPUT_EXECUTABLE`. The example passes `-O0` to GCC.
  The compiler selects the host definitions before it calls GCC.

The compiler checks all host bodies, including unused bodies. A reachable
call to the provider requests one module. If the operation is unused, the
compiler skips module generation and provider compilation. The example
still reads the provider files. Validation and both compilations must
succeed before the linker output replaces the destination.

The device uses scalar operations, direct calls and structured control
flow. Use `i32`, `u32`, `f32`, `bool` and `unit`. Host records and
resources can stay in the same source. The device rejects record and
pointer operations, host imports, implicit cleanup and recursion. This
entry point accepts one concrete compute function. The separate shader
stage also supports other outputs. See the [selection design](../../../docs/exploration/backend-root-selection.md)
for the scope of each adapter.
