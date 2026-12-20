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

The [root](main.crs) selects the [owned union package](../../stages/union/ownership/README.md).
The [program](program.crs) declares `Result!(T, E)` with variants `Ok` and
`Err`. The two names have no special meaning to the stage.

1. `open_file` calls `dup` and moves the returned descriptor into a `File`.
   For input `-1`, it returns `Err` with code 1. The empty file needs no close.
2. For input `1`, the function moves the file into `Ok`. The first
   `drop result` closes the file. The program can now reuse `result`.
3. `use_file` consumes the second result. The `Ok(file)` arm owns the file.
   The return from that arm closes it.

Remove `drop result` to check the replacement rule. Compilation stops at the
next assignment with `assignment would overwrite a live owner`.
