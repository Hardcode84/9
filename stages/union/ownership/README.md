<!-- SPDX-License-Identifier: Apache-2.0 -->

# Conditional ownership with union storage

The [example root](../../../examples/owned-result/main.crs) loads two packages.
The [conditional field stage](../../conditional/README.md) checks which field
is active. The [union layout stage](../storage/README.md) gives the fields
a common address.

1. Load the [library interfaces](../../conditional/README.md#independent-generic-libraries)
   and the [layout reader](../storage/api.crs).
2. Call `application_load` for [conditional fields](../../conditional/package.crs)
   and [union storage](../storage/package.crs).
3. Pass `ul_read_layout` to `conditional_publish`. Pass the returned library
   and the selected backend callback to `conditional_import_build`.

For a single program without imports, pass `ul_read_layout` and the backend
callback to [`conditional_build`](../../conditional/build.crs).

```crust
union Storage!(A, B) {
    value: A;
    error: B;
}
record Result!(T, E) {
    ok: bool;
    data: Storage!(T when ok, E when !ok);
}
```

For separate field addresses, change `union Storage` to `record Storage`.
You can then omit the layout package and pass a null layout reader.
Keep the same conditions, constructors, access tests, and cleanup.
Update any size checks for the new representation.

Use [the combined source list](sources.crs) for tools that embed both
packages. Run `make check-ownership-generics` to test the same
[checked client](../../../tests/conditional_payloads.crs) with both layouts.
Run `make check-tutorials` for the file and heap clients with C and LLVM.
