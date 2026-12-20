<!-- SPDX-License-Identifier: Apache-2.0 -->

# Conditional fields and overlapping storage

Select [this package](package.crs) and call `owned_union_program` with the
backend callback. See the [file example](../../../examples/owned-result/README.md)
for the root and a checked client.

## Conditional fields

```crust
record Optional!(T) {
    present: bool;
    value: T when present;
}
```

The field `value` contains an initialized `T` exactly when `present` is true.
The field always occupies space. Each record instance has its own tag.
You can use different tags for different fields in the same record.

Use `when flag`, `when !flag`, or `when kind == 3u32`. Declare the tag as
an unconditional field of the same record. Use a boolean tag for the first
two forms. For equality, use a nonnegative integer literal of the tag type.
Use [closed values](../../generics/ownership/README.md) for payloads.

```crust
var empty: Optional!(i32) = make Optional!(i32) { present: false };
var full: Optional!(i32) = make Optional!(i32) { present: true, value: 7i32 };
```

Give each tag a literal value in `make`. Supply all active fields. Omit
all inactive fields. The checker rejects an initializer with a missing,
duplicate, or inactive field.

## Generic storage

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

Each member starts at offset zero. The union has the largest member alignment.
Its size is the largest member size rounded up to that alignment. The union
contains only payload bytes and padding. The record supplies the tag.

Use a separate type parameter for each member. Use each parameter directly
as its member type. Set the conditions on the type arguments in the enclosing
record. All members of one union must use distinct cases of one tag.

```crust
fn ok!(T, E)(x: T) -> Result!(T, E) {
    return make Result!(T, E) {
        ok: true,
        data: make Storage!(T, E) { value: move x }
    };
}
```

Construct the union inside the record initializer. Supply exactly one
member. Its condition must hold. Pass the entire record across a function
boundary. A separate union value has no proof of its active member.

## Access and cleanup

Test the tag on the same instance before you use a conditional field.
A constructor can also establish the tag value. At a join, the checker
keeps only facts that hold on all continuing paths. After a mutable call
on the record, test its tag again.

```crust
fn code(r: read Result!(i32, i32)) -> i32 {
    if r.ok {
        return r.data.value;
    }
    return r.data.error;
}
```

Use whole-record replacement to change the tag. First move or drop any
live owner. End all conflicting loans before replacement or extraction.
A move from a direct conditional field or an active union member consumes
the enclosing local. The checker must exclude all other live owners in
that local. For a nested value, move the outer payload to a local first.

For a record with one boolean tag and two conditional union members, you
can use a consuming match. The match evaluates the input once. Write each
member exactly once, in either order.

```crust
match Result!(File, i32)(move result) {
    value(file) { drop file; }
    error(status) { return status; }
}
```

Each binding belongs to its arm. An omitted binding discards the selected
payload at arm exit. Ordinary scope cleanup applies on early returns.
Dropping the whole record tests the explicit tag before each conditional
owner cleanup. Extraction transfers that obligation to the new local.

The reader resolves the conditions after it reads all inputs. The ownership
stage checks definitions and clients. The resource stage emits field access
and cleanup. The compiler erases the proof state. This package needs no
trusted storage provider, hidden flag, heap allocation, or seed extension.

The [standalone tagged union package](../README.md) has a different source
contract and layout. Keep the two layouts separate at binary interfaces.

Run `make check-ownership-generics` for native cleanup, rejection cases,
and allocation failures. Run `make check-tutorials` for the file example
with C and LLVM.
