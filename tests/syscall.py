# SPDX-License-Identifier: Apache-2.0
"""Check the Linux x64 syscall ABI through each native emitter."""

from pathlib import Path

from host import WINDOWS


def check_syscall(command, compiler, work, binaries):
    source = Path("tests/syscall.crs")
    if WINDOWS:
        result = command([*compiler, source], expected=1)
        assert b"requires a Linux x86-64 target" in result.stderr, result.stderr
        return
    data = work / "two-pages"
    data.write_bytes(bytes(4096) + b"]")
    for binary in binaries(source):
        command([*binary, data])
    bad = work / "syscall-invalid.crs"
    for parameters, result_type in [
        (["usize"] * 6 + ["u64"], "isize"),
        (["usize"] * 6, "isize"),
        (["usize"] * 7, "usize"),
    ]:
        args = ", ".join(f"arg{i}: {kind}" for i, kind in enumerate(parameters))
        bad.write_text(
            f'extern fn raw({args}) -> {result_type} = "crust_linux_x64_syscall6";'
            "fn main(argc:i32,argv:**u8)->i32{return 0i32;}"
        )
        result = command([*compiler, bad], expected=1)
        assert b"requires an extern with seven usize" in result.stderr, result.stderr
    bad.write_text(
        "fn crust_linux_x64_syscall6()->isize{return 1isize;}"
        "fn main(argc:i32,argv:**u8)->i32{return 0i32;}"
    )
    result = command([*compiler, "--export", "crust_linux_x64_syscall6", bad], expected=1)
    assert b"requires an extern with seven usize" in result.stderr, result.stderr
