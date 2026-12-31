<!-- SPDX-License-Identifier: Apache-2.0 -->

# Fixed-width SIMD

Use [simd.crs](simd.crs) with [source generics](../../stages/generics/README.md)
and [loop expansion](../../stages/unroll/README.md). Select the lane count in
the program. The same source and record layout apply to all target register widths.

```crust
fn add_block(dst: *Simd!(u32, 8), a: *Simd!(u32, 8), b: *Simd!(u32, 8)) -> unit {
    simd_add!(u32, 8)(dst, a, b);
}
```

A `Simd!(T, N)` contains one array named `lanes`. Use a fixed-width integer,
`f32`, or `f64` for `T`. A `Mask!(N)` contains an array of `bool`. Use a positive
power of two for `N`, including one. Both records have the size and alignment
of their array. An invalid shape fails during specialization, also for a
declaration used only for storage.

## Operations

Use the prefix `simd_` and the arguments `!(T, N)`. Pass the destination
pointer first. Pass each vector and mask by pointer. Use `!(N)` for the
two reductions.

| Name | Arguments after the destination | Result |
| --- | --- | --- |
| `splat` | One scalar | Copy the value to each lane. |
| `load`, `store` | Source pointer | Copy N elements from or to scalar storage. |
| `load_partial`, `store_partial` | Source pointer and a `usize` count | Copy only the specified prefix. Fill the other load lanes with zero. Trap if the count exceeds N. |
| `add`, `sub`, `mul`, `div` | Two vectors | Apply the scalar operation to each pair of lanes. |
| `rem`, `shl`, `shr`, `and`, `or`, `xor` | Two integer vectors | Apply the scalar integer operation to each pair. |
| `eq`, `ne`, `lt`, `le`, `gt`, `ge` | Two vectors | Write the comparison results to a mask. |
| `select` | A mask and two vectors | Select the first value for true and the second for false. |
| `any`, `all` | One mask, no destination | Return true if any or all lanes are true, respectively. |

Supply valid storage for all accessed elements. Use scalar alignment.
The operations read the necessary inputs before the first output write.
Valid input and output ranges can overlap. A zero count permits a null
scalar pointer for a partial transfer. Integer arithmetic, shifts, division,
and floating-point comparisons have the [scalar semantics](../../docs/crust0-spec.md).

## Compile the example

Run these commands from the repository root. The [compilation program](../../examples/simd/main.crs)
builds an [integration loop](../../examples/simd/program.crs) with eight lanes
and a scalar tail. The executable returns zero on success.

```sh
make all
build/crust examples/simd/main.crs
build/simd
make fetch-llvm-release
build/crust examples/simd/main.crs --llvm
build/simd
build/crust examples/simd/main.crs --emit
make check-simd
```

The default mode is `--c`. Use `--llvm-scalar` to compile the scalar bodies
with LLVM. Use `--emit` or `--emit-scalar` for host LLVM IR in `build/simd.ll`.
Use `--wasm` or `--wasm-scalar` for wasm32 IR with the entry symbol `run`.
After the mode, supply optional source and output paths relative to
`examples/simd`. The [test driver](../../tests/simd.py) includes the wasm32
link and execution commands. It uses Bun on Linux.

## Register operations

1. Load the [annotation stage](../../stages/annotations/README.md) and
   the [generic unroll adapter](../../stages/unroll/README.md).
   After `gu_init`, call `an_create(&program.syntax)`. Supply the result to
   `simd_read_library(&program, library, tags)`. Use this table only for
   the selected library. Call `gu_read` for each client and then `gu_check`.
   Stop on any error.
2. Select the [LLVM package](../../stages/llvm/simd/package.crs) or its
   [wasm32 variant](../../stages/llvm/simd/wasm32-package.crs).
   Call `llvm_simd_init` with the checked context.
3. Call [simd_register](register.crs) with the backend, program, and annotation
   table. The helper selects each instance by its original definition.
   Use `@simd.vector` and `@simd.mask` on the two generic records.
   Use `@simd.operation(add)` on a function for addition. The argument
   must be an operation name from the table above. For a different provider,
   use the [callbacks](../../stages/simd/api.crs) directly. Register the concrete records before the functions.
4. Call `llvm_simd_build`. This freezes the registrations. Keep the program and
   providers live until the call returns. The program context owns the tables.

The root must establish that each function implements the selected operation,
including its memory effects. The backend checks the record layout and the
function signature. It uses declaration identity for direct calls. Indirect
calls and unregistered functions keep their scalar bodies. LLVM can split
a vector into narrower operations. The emitter retains scalar calls for
integer division, remainder, shifts, and partial transfers to preserve traps
and access limits.

The compiler checks ownership for [signature checks](../../stages/llvm/simd/check.crs)
and [instruction selection](../../stages/llvm/simd/emit.crs). The table,
compiler pointers, and IR output routines use raw or trusted interfaces.
The library itself uses raw pointers. The caller must enforce their lifetimes
and access rights.
