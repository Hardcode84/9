<!-- SPDX-License-Identifier: Apache-2.0 -->

# Loop expansion

Use `unroll` for a half-open range with compile-time `usize` bounds.

```crust
fn sum(p: *u32) -> u32 {
    var total: u32 = 0u32;
    unroll i in 0usize..4usize {
        total = total + p[i];
    }
    return total;
}
```

The stage emits one block per iteration, in increasing order. It replaces
each use of the index with a typed literal. Each block has a separate local
scope. Equal bounds give an empty block. Reversed bounds cause an error.
Nested bounds can use the enclosing index.

Use a distinct index name inside a loop. A nested variable or loop cannot
hide that index. A return exits the function. Labels and jumps to labels
inside the body cause an error. Use `break` and `continue` only in an ordinary
loop inside the body.

## Use the stage

Load the [model](model.crs) and [API](api.crs) and import [package.crs](package.crs).
Call `un_init` with one fresh context for both context arguments and a
total expansion budget. Call `un_read_source` for each input. Keep these
sources live. Call `un_lower` before collection, resolution, and checking.
See the [standalone test](../../tests/simd_api.crs).

To use integer parameters in bounds, import [generics-package.crs](generics-package.crs).
Use `gp_init` or `gp_init_target`, then `gu_init`, `gu_read` for each input,
and `gu_check`. This adapter specializes generic declarations, expands the
loops, and checks the concrete program. Use `gp_destroy` to release both contexts.
Load the [reader model](../reader/model.crs) before the generic unroll API.
Use `gu_read_with_hook` to supply one outer hook set for an input. Set its
`next` pointer to null. The adapter supplies the generic and loop hooks.
See the [SIMD example](../../examples/simd/main.crs).

The stage charges each copied statement, expression, and initializer to the
budget. The charge includes the body block and all nested syntax. Nested
expansions use the same remaining budget. The stage checks the cost before
each expansion. A traversal depth of 256 or an insufficient budget stops
compilation. Discard the context after an error.

The [parser](parse.crs) and [expansion rules](expand.crs) use ownership checks.
[Reader access](read.crs) and [syntax handles](handles.crs) use trusted,
scoped access to compiler storage. The generic adapter uses the raw clone API.
Run `make check-simd` to test both entry points.
