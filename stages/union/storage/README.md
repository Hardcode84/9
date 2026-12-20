<!-- SPDX-License-Identifier: Apache-2.0 -->

# Union storage layout

Load [this package](package.crs) and pass [`ul_read_layout`](api.crs) to
the [conditional field stage](../../conditional/README.md). See the
[file example](../../../examples/owned-result/main.crs) for the root calls.

```crust
union Storage!(A, B) {
    value: A;
    error: B;
}
```

All members start at offset zero. The union has the largest member alignment.
Its size is the largest member size rounded up to that alignment. The union
contains only payload bytes and padding.

The layout reader recognizes `union` and reports that its fields overlap.
It supplies two callbacks. One defines the storage after specialization.
The other forms a member access at the common address. The ownership
checker requires proof of the active member before it permits access.

The [standalone tagged union package](../README.md) has a different source
contract and layout. Keep the two layouts separate at binary interfaces.
