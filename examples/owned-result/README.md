<!-- SPDX-License-Identifier: Apache-2.0 -->

# Return an owned file or an error

Run these commands from the repository root on Linux.

```sh
make all
build/crust examples/owned-result/main.crs
build/owned-result
```

The program prints `FF` and exits with status zero. Each `F` follows a
successful call to `close`.

The [root](main.crs) loads [conditional fields](../../stages/conditional/README.md)
and [union storage](../../stages/union/storage/README.md) separately.
The [program](program.crs) declares `Result!(T, E)` as a record. Its `ok`
field selects one member of `Storage!(T, E)`. Both members start at the
same address. The program checks that `Storage!(File, i32)` occupies four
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

To try separate storage, change `union Storage` to `record Storage`.
Change the size checks to eight bytes for the storage and twelve bytes
for the result. The same tag still selects exactly one active member.
The program still prints `FF`.
