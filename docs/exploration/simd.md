<!-- SPDX-License-Identifier: Apache-2.0 -->

# Fixed-width SIMD as a Crust library

2026-12-25 · Design and acceptance criteria.

See the [library guide](../../lib/simd/README.md) for the implemented interface
and [test driver](../../tests/simd.py) for the checks. The stage syntax is
optional. The [seed specification](../crust0-spec.md) defines the scalar rules.

## Decision

Write SIMD operations as ordinary generic Crust functions. Give each function
a complete scalar body. Use a small, independent stage to expand loops.
Let the compilation program register selected concrete types and operations
with a backend. **Removing all registrations must preserve program behavior.**

The programmer selects the number of lanes at compile time. For example,
`Simd!(f32, 16)` always contains 16 values. One operation can use one 512-bit
instruction, two 256-bit instructions, four 128-bit instructions, or 16 scalar
operations. The backend can make a different choice for the next operation.
This follows the width rule in [Mojo](https://mojolang.org/docs/std/simd/SIMD/)
and the per-operation choice in [Zig](https://ziglang.org/documentation/master/#Vectors).

| Component | Responsibility |
| --- | --- |
| `stages/generics` | Bind type and integer arguments, check specialization requirements, and expose concrete instances |
| `stages/unroll` | Expand a bounded range into ordinary blocks |
| `lib/simd` | Define records, width requirements, and scalar operations |
| Compilation program | Compose the stages and associate library definitions with backend operations |
| Selected backend | Accept registrations and replace eligible direct calls |

Keep the seed grammar, type system, and ABI unchanged. A program that omits
these stages needs no additional compiler tables or runtime support.

## Library example

The example uses the [scalar calling convention](../crust0-spec.md#6-types-and-data-layout).
The record requirements are given below. The example omits their declaration syntax.

```crust
record Simd!(T, N: usize) {
    lanes: [T; N];
}

record Mask!(N: usize) {
    lanes: [bool; N];
}

fn simd_add!(T, N: usize)(
    dst: *Simd!(T, N),
    a: *Simd!(T, N),
    b: *Simd!(T, N)
) -> unit {
    var result: Simd!(T, N) = uninit;
    unroll i in 0usize .. N {
        result.lanes[i] = a->lanes[i] + b->lanes[i];
    }
    *dst = result;
}

fn add_block(dst: *Simd!(u32, 8), a: *Simd!(u32, 8), b: *Simd!(u32, 8)) -> unit {
    simd_add!(u32, 8)(dst, a, b);
}
```

The local result captures all input lanes before the first destination write.
The caller can use the same record for `dst` and `a`. The library also preserves
inputs for valid, partially overlapping ranges. A loop that writes each result
directly to `dst` can overwrite an input for the next iteration.

## Integral generic arguments

Extend the [generics stage](../../stages/generics/README.md) with typed integer
parameters. In `!(T, N: usize)`, `T` names a type and `N` names an immutable
integer value. Keep the existing type-only form. Support integer parameters on
records and functions. Use the same argument rules for source applications
and procedural requests.

- Accept integer literals and enclosing integer parameters. Interpret an
  unsuffixed decimal argument in the declared parameter type. Check its range
  before conversion. Require an exact type match for typed values.
- Use the target width for `usize` and `isize`, including a wasm32 target on a
  64-bit host. Reject runtime arguments, wrong argument kinds, and wrong arity.
- Substitute a value in expressions, array counts, and nested applications.
  For example, `Matrix!(T, R: usize, C: usize)` can contain `[[T; C]; R]`.
  Keep the ordinary positive count and layout limits for arrays.
- Key an instance by definition identity and the ordered, normalized arguments.
  Include the argument kind, integer type, and value in hashing and equality.
  `Simd!(u32, 8)` and `Simd!(u32, 8usize)` select the same instance.
  A forwarded `N` with that value selects it too. Check unused arguments.

Let a library specify a compile-time assertion on a generic declaration.
Check it once per instance, including a record used only for storage.
The SIMD library requires a fixed-width integer,
`f32`, or `f64` for `T`. Both records require
`N != 0usize && (N & (N - 1usize)) == 0usize`. One lane is valid.
Apply these checks even when the program omits backend registration.
An ordinary `Matrix!(u8, 3, 5)` remains valid. Use `T: number` for the
numeric type requirement. Put `where` and the predicate after the generic
parameter list.

Evaluate integer expressions for requirements and bounds in compilation code.
Use typed literals, bound parameters, and the applicable
[scalar operations](../crust0-spec.md#integer-and-boolean-operations).
Report a required arithmetic trap at the expression. Exclude runtime reads
and calls. Check layout sizes and expansion costs separately with overflow
checks. The [seed constant grammar](../crust0-spec.md#constants) stays unchanged.

## Independent loop expansion

The unroller accepts a statement of the form `unroll i in lo .. hi { ... }`.
Both bounds must resolve to compile-time `usize` values. A standalone client
can supply literal bounds without loading generics. The stage also works on
ordinary code that has no vector types.

1. Expand the half-open range in increasing order. Equal bounds produce no
   blocks. Report reversed bounds at the range.
2. Bind a read-only index in the body. Replace references to that binding
   with typed literals. Give each copy a fresh block scope. Preserve the
   original locations and the iteration value for diagnostics.
3. Preserve statement order and effects. A `return` exits the enclosing
   function. Reject jumps across the expansion boundary, labels that would
   have multiple definitions, and `break` or `continue` that target the
   unrolled loop. Keep transfers local to an ordinary nested loop.
4. Bound the total generated syntax, including nested expansions. Check the
   cost before allocating the copies. Report exhaustion at the responsible
   loop and stop compilation. Never emit a partial expansion.

The unroller consumes concrete bounds and syntax. It has no access to generic
instance tables or backend decisions. An explicit unroll request applies
even when the selected target has no vector instructions.

## Composition and checking

Use an [explicit source adapter](../design.md#source-stage-composition-contract)
in the compilation program. Loading both libraries only makes their functions
available. The adapter runs these steps in order.

1. Read the selected sources with the generic and unroll hooks. Preserve the
   index binding, bounds, and body across syntax copies. Remap extension kinds
   and node keys into the destination context.
2. Specialize definitions. Substitute integer parameters in the bounds and
   bodies. Expand each concrete loop before the seed checks its body.
   The current [source API](../../stages/generics/source_api.crs) separates
   `gp_lower` from `gp_check`. The adapter must also preserve the new statement
   during generic cloning.
3. Complete the selected language checks on the scalar program. Validate
   layouts, signatures, all supplied arguments, and generated bodies.
   Keep the checked bodies available for ordinary calls.
4. Enumerate the completed instances. Register selected records first, then
   functions. Finish all registrations before emission. Skip this step for
   a scalar build.
5. Emit the program. Release the backend before destroying the declarations
   and contexts it borrows.

The [generic ownership adapter](../../stages/generics/ownership/README.md)
checks definitions with abstract type parameters. Its current rules reject
arithmetic on an unknown `T`. The example above uses standalone generics and
raw pointers. A checked composition must establish numeric operations from
the parameter contract and account for each expanded use of a resource.
For example, two iterations can move the same owner twice. Reject an
unproved use or require an explicitly trusted provider. A concrete seed
check or a backend registration cannot grant an ownership receipt.

## Backend registration

An accelerating backend exposes three operations to the compilation program.
The following signatures describe a common interface. Each backend supplies
its own state and implementation.

```crust
record SimdBackend {
    user: *u8;
    vector: fn(*u8, *CrustDecl, *CrustType, usize) -> bool;
    mask: fn(*u8, *CrustDecl, usize) -> bool;
    operation: fn(*u8, *CrustDecl, u32) -> bool;
}
```

The first argument is the backend state. The remaining arguments identify
a concrete record and its shape, or a concrete function and an operation code.
Share the operation codes and their contracts across backends. A backend
that only emits the scalar program needs no registration interface.

### Connect a library

Expose a read-only enumeration of unique instances after specialization.
The [source model](../../stages/generics/source_model.crs) already relates
each `GpInstance` to its definition, arguments, and concrete declaration.
Expose resolved types and normalized integer values to the client. Keep
the generic cache and its traversal order private.

The root can supply a helper that matches the original library definitions
by identity. For the example above, the helper registers the vector before
the function.

```crust
fn register_add_block(
    backend: *SimdBackend,
    vector_decl: *CrustDecl,
    u32_type: *CrustType,
    add_decl: *CrustDecl
) -> bool {
    return backend->vector(backend->user, vector_decl, u32_type, 8usize)
        && backend->operation(backend->user, add_decl, SIMD_ADD);
}
```

The caller stops on failure. Here `vector_decl` identifies the
concrete record for `Simd!(u32, 8)`. The value `u32_type` is the resolved
target type. The value `add_decl` identifies the concrete function for
`simd_add!(u32, 8)`. Its signature supplies the registered operand shapes.
The opcode distinguishes wrapping addition from other functions with the
same signature, such as saturating addition.

Use the same calls for hand-written records and functions. A backend
receives no generic definitions, source paths, or library names.
[Generated names](../../stages/generics/normalize.crs) can change with
specialization order. A matching name or layout alone grants no permission
to replace a call.

### Validation and trust

Validate a registration once at the backend interface. Require a record
with one array field at offset zero. Check element type, lane count, size,
and alignment against the target array layout. For `SIMD_ADD`, require
`fn(*V, *V, *V) -> unit` for one registered numeric record `V` with the
destination first. Reject conflicting registrations and unknown operation codes.
The root is responsible for semantic equivalence, including side effects,
aliasing, traps, and output values. A signature check cannot establish those
properties. Register only definitions that the compilation program controls
or explicitly trusts.

| Condition | Required result |
| --- | --- |
| Invalid registration or allocation failure | Return false with a diagnostic. Stop the build. |
| Valid registration, target lacks a suitable instruction sequence | Return true. Keep the scalar call. |
| Valid registration, direct call with supported semantics | Return true. The backend can replace the call. |
| Indirect call or unregistered declaration | Use the ordinary checked function. |

Keep registrations in the selected emission context. Freeze the table before
use. Preserve exported entry points and function addresses. Include the
registration policy, library inputs, target features, and backend configuration
in [artifact cache inputs](../source-runner.md#parallel-work-reuse-and-measurements).
Keep process-local pointers out of persistent keys.

## Operation contracts

Use ordinary array storage, lane order, scalar alignment, and pointer
parameters. A mask stores one Crust `bool` per lane. A backend can use a
packed predicate internally. Convert it at the record boundary.

| Operation | Scalar behavior |
| --- | --- |
| Splat | Copy one scalar into every lane. |
| Load and store | Copy exactly `N` consecutive elements. Require only element alignment. |
| Partial load and store | For `0 <= count <= N`, access only the first `count` elements. Zero-fill other load lanes. Trap on a larger count. |
| Arithmetic and bit operations | Apply the corresponding Crust operation to each pair of lanes. |
| Comparison | Produce one Boolean per lane. |
| Select | Choose between two evaluated values for each lane. |
| Any and all | Reduce a mask to one Boolean. |

Evaluate call arguments once from left to right. Read the necessary inputs
before writing any result. For partial accesses, guard the formation of each
indexed place as required by the [raw memory rules](../crust0-spec.md#8-storage-and-raw-memory).
A full load followed by a select can fault at the end of an allocation.

Preserve integer wrapping and required division and shift traps. Preserve
floating-point rounding, NaN comparisons, and signed zero. Keep multiplication
and addition separate. If the library adds floating-point sums, combine
adjacent pairs recursively in lane order. A change in register width must
preserve this tree.

### First native implementation

Start with the [LLVM expression callback](../../stages/llvm/model.crs).
Provide a way to configure the live stage between `ll_init` and `ll_emit` in
[the output driver](../../stages/llvm/output.crs). For the registered direct
call in `add_block`, emit the following instructions after argument evaluation.

```llvm
%lhs = load <8 x i32>, ptr %a, align 1
%rhs = load <8 x i32>, ptr %b, align 1
%sum = add <8 x i32> %lhs, %rhs
store <8 x i32> %sum, ptr %dst, align 1
```

Use the logical vector width. Let [LLVM](https://llvm.org/docs/CodeGenerator.html#selectiondag-legalizetypes-phase)
split or scalarize the operation. Keep ordinary aggregate copies and ABI
lowering elsewhere. Use no stronger alignment, alias, or overflow promises
than the source provides. If a replacement cannot preserve a required trap,
keep the scalar call. An emission failure after selection stops the build.

## Acceptance tests

1. Test integral generics with a rectangular matrix, forwarding, instance
   reuse, invalid kinds, and target-width overflow on wasm32 and x86-64.
   Test the unroller separately with nested scopes, repeated side effects,
   empty ranges, invalid jumps, and expansion limits.
2. Run the same library with registration disabled, with only addition
   registered, and with all supported operations registered. Compare outputs,
   traps, and effects. Include width one, widths larger than a register,
   overlapping ranges, indirect calls, and an unrelated record of equal
   layout. Test invalid registrations and allocation failure.
3. Use [Vim file decoding](../../lib/vim/encoding.crs) for the first application.
   Preserve the empty input check. Start at index one after checking the
   first byte. Compare each byte with LF and the preceding byte with CR.
   Select DOS format only if the input has an LF and every LF follows a CR.
   Check the decoded bytes and file format for empty input, no LF, leading LF,
   split CRLF pairs, mixed endings, and a tail ending at a guard page.
4. Use [the integration kernel](../../tests/script/integrate.crs) for floating
   point. Compare with the original loop on disjoint buffers and exact alias.
   Use the scalar SIMD body as the reference for partial overlap because the
   original loop can read a value written by an earlier iteration.
5. Compare the evaluator, C, ASM, LLVM, and wasm32 where each supports the
   scalar types. Linux ASM currently rejects scalar floating point. The
   [script JIT](../../stages/script/program.crs) needs a frontend adapter to
   accept expanded library source. Test accelerated and scalar variants with
   the same generated programs in the [fuzzer](../fuzzing.md).

Before extending native support, compare the original program, the scalar
library, and the registered library at the same target settings. Check the
generated instructions at `-O0` and `-O2`. Measure specialization, expansion,
emission, target tool time, code size, and application throughput separately.
Require identical application results and a repeatable gain over the scalar
library on a real workload before adding another native implementation.
Keep raw measurements in ignored build storage.
