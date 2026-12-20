<!-- SPDX-License-Identifier: Apache-2.0 -->

# Owned tagged unions

Select [this package](package.crs) and call `owned_union_program` with the
backend callback. The [file example](../../../examples/owned-result/README.md)
shows the root and a checked client. The C99 seed needs no union operations.

## Source rules

```text
union Name[!(T, E)] { Variant: Type; ... }
construct Name[!(A, B)].Variant(place [, payload]);
match Name[!(A, B)](expression) { Variant[(binding)] { statements } ... }
```

Declare one or more variants. Give each variant a different name. Use a scalar,
a record name, a type parameter, or `unit` for the variant type. Use a type
parameter for a payload such as `Result!(File, i32)`. Supply that type as an
argument at the use site. The [generic ownership rules](../../generics/ownership/README.md)
require closed, movable values with domain-free cleanup. A union cannot be a
domain member. The prefix `__ou_` is reserved for the storage provider.

- Construct a value in uninitialized storage. Move an owned payload or supply
  a fresh value. Omit the payload for `unit`. Before reuse, move or drop the
  previous value. An assignment to a live owner is an error.
- Match a fresh result or move an owned result into the match. The match
  evaluates the expression once. Write exactly one arm for each variant.
  Arms can occur in any order.
- A binding moves the payload into a local in the selected arm. The local
  follows the usual move and cleanup rules. A `unit` arm has no binding.
  If you omit the binding, the result retains the payload until match exit.
- A drop of the union destroys only the active payload. A return from an
  arm runs the same cleanup as a return from an ordinary block.

## Storage and trust

The root selects a trusted opaque storage provider. Each instance has a
`u32` tag and one inline slot per non-unit variant. Space for the slots adds
up. The [standalone union stage](../README.md) uses overlapping slots and a
different layout. Keep the two layouts separate at binary interfaces.

The provider writes the payload before it sets the variant tag. Only the
matching arm can take that payload. A take clears the tag so the destructor
can skip the empty storage. There is no separate runtime ownership flag or
heap allocation for the union. The provider uses raw pointers to initialize,
move, and destroy the selected slot. These operations are trusted.

The reader accepts all source inputs before it resolves variants. It builds
the provider from parsed identifiers and scalar keywords. User functions,
destructors, payload expressions, and arm bodies stay in checked inputs.
The adapter passes ordinary calls, assignments, and branches to the generic
ownership stage before it checks definitions and specializes them.

Run `make check-ownership-generics` for native cleanup, rejection cases,
and allocation failures. Run `make check-tutorials` for the file example
with C and LLVM.
