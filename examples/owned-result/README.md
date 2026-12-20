<!-- SPDX-License-Identifier: Apache-2.0 -->

# Use one Result library in two programs

Run these commands from the repository root on Linux.

```sh
make all
build/crust examples/owned-result/main.crs
build/owned-result
build/owned-heap
```

The file program prints `FF`. Each `F` follows a successful call to
`close`. The heap program prints `AB` and a newline. Both programs exit
with status zero.

The [root](main.crs) loads [conditional fields](../../stages/conditional/README.md)
and [union storage](../../stages/union/storage/README.md) separately.
It checks and publishes [the library](../../lib/result.crs) once per
invocation. The root keeps the receipt and passes it to each client.
Each client has a separate compiler context and selects its own payload
types. The root sends both programs to the selected backend.

To check one client, pass its path to the root.

```sh
build/crust examples/owned-result/main.crs --check examples/owned-result/heap.crs
```

## File ownership

The library declares `Result!(T, E)` as a record. Its `ok`
field selects one member of `Storage!(T, E)`. Both members start at the
same address. The [file client](program.crs) checks that `Storage!(File, i32)` occupies four
bytes and that the full result occupies eight bytes.

The declaration `owns(handle)` requires a valid descriptor in each `File`.
The effect `acquire File.handle invalid -1i32` specifies how `dup` reports
failure. The `when` conditions select the initialized member of `Storage`.

1. `open_file` calls `dup` and tests the returned descriptor. For input
   `-1`, it returns error code 1. This path creates no file.
2. For input `1`, the function moves the valid descriptor into a `File`.
   It moves the file into `data.value` and sets `ok` to `true`.
   The first `drop result` closes the file.
3. The program reuses `result`. The next call to `use_file` tests `r.ok`
   and moves the active file into a local. It passes the descriptor to
   `isatty` directly. The return closes the file.

Remove the failure branch in `open_file`. The checker rejects the field
initializer with `owned field requires a successful acquisition check`.

Remove `drop result` to check the replacement rule. Compilation stops at the
next assignment with `assignment would overwrite a live owner`.

## Heap ownership

The [heap client](heap.crs) uses the return type of `cell_new`,
`Result!(CellOwner, i32)`, for each [binding](../../stages/conditional/README.md#bind-the-active-member).

```crust
let value(owner) = cell_new(65i64) else error(code) {
    return code;
}
```

If allocation fails, the caller returns the error code. This return
releases any owners that are still live. On success, the caller can use
`owner` after the block. A view of the first cell stays valid when the program
drops a different cell. The program ends the view before it drops the
first owner. It then allocates a replacement.

Compare this client with the [nullable owner](../ownership-basics/heap.crs).
Run `make check-ownership-generics` to test failure at each allocation and
reuse of the same address.

## Separate storage

To try separate storage, change `union Storage` to `record Storage`
in [the library](../../lib/result.crs).
Change the size checks to eight bytes for the storage and twelve bytes
for the result. The same tag still selects exactly one active member.
The two programs give the same output as before.
