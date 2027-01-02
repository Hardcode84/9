#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Check direct LLVM emission, native ABI, cleanup and source-built packages."""

import argparse
import json
import signal
import sys
from pathlib import Path

from host import WINDOWS, WRITE_PROVIDER, disable_core_dumps, rename_symbols
from resources import runtime_cases
from run import TYPES, checked_command, integer_cases
from syscall import check_syscall

ROOT = Path(__file__).resolve().parents[1]


def check(command, expected=0, **kwargs):
    return checked_command(command, expected=expected, timeout=180, text_output=True, **kwargs)


class Suite:
    def __init__(self, build, llvm):
        self.build = build
        self.llvm = llvm
        self.work = build / "llvm-tests"
        self.work.mkdir(exist_ok=True)
        self.driver = build / "llvm-test-driver"
        self.count = 0

    def emit(self, name, source=None, paths=(), exports=(), mode="raw", provider=None):
        if source is not None:
            path = self.work / f"{name}.crs"
            path.write_text(source)
            paths = [path]
        ir = self.work / f"{name}.ll"
        options = [item for name in exports for item in ("--export", name)]
        check(
            [
                self.driver,
                mode,
                *([provider] if provider else []),
                "--emit",
                "-o",
                ir,
                "--symbols",
                str(ir) + ".symbols",
                *options,
                *paths,
            ]
        )
        check([self.llvm / "bin/llvm-as", ir, "-o", self.work / "verified.bc"])
        return ir

    def binary(self, ir, level, libraries=()):
        obj = ir.with_suffix(f".O{level}.o")
        renamed = obj.with_suffix(".renamed.o")
        binary = ir.with_suffix(f".O{level}")
        check(
            [
                self.llvm / "bin/clang",
                "--no-default-config",
                *(["--target=x86_64-w64-windows-gnu"] if WINDOWS else []),
                "-x",
                "ir",
                f"-O{level}",
                "-c",
                ir,
                "-o",
                obj,
            ]
        )
        rename_symbols(str(ir) + ".symbols", obj, renamed)
        check(
            [
                "gcc",
                renamed,
                *libraries,
                self.build / "libcrust0_host.a",
                *(["-lbcrypt"] if WINDOWS else []),
                "-o",
                binary,
            ]
        )
        return binary

    def execute(self, ir, expected=0, output=None, libraries=()):
        for level in (0, 2):
            binary = self.binary(ir, level, libraries)
            result = check([binary], expected)
            if output is not None:
                assert result.stdout == output, (ir, result.stdout)
            self.count += 1


def imported_roots(suite):
    provider = suite.work / "start.crs"
    provider.write_text("fn start(argc:i32,argv:**u8)->i32{return 37i32;}")
    obj = provider.with_suffix(".o")
    check(
        [suite.build / "crust-c", "--object", "--library", "--export", "start", "-o", obj, provider]
    )
    for name, result in (("alone", "3i32"), ("referenced", "start(0i32,null(**u8))")):
        ir = suite.emit(
            f"import-{name}",
            f"fn helper()->i32{{return {result};}}",
            mode="import",
            provider=provider,
        )
        assert Path(str(ir) + ".symbols").read_text().count("=start") == 1
        suite.execute(ir, expected=37, libraries=[obj])

    syscall = ROOT / "lib/syscall/api.crs"
    client = suite.work / "import-syscall.crs"
    client.write_text(
        "fn main(argc:i32,argv:**u8)->i32{"
        "return (syscall6(39usize,0usize,0usize,0usize,0usize,0usize,0usize)<=0isize) as i32;}"
    )
    if WINDOWS:
        result = check([suite.driver, "import", syscall, "--emit", client], 1)
        assert b"requires a Linux x86-64 target" in result.stderr, result.stderr
    else:
        ir = suite.emit("import-syscall", paths=[client], mode="import", provider=syscall)
        assert ir.read_text().count('asm sideeffect "syscall"') == 1
        suite.execute(ir)


def imported_bindings(suite):
    provider = suite.work / "provider-alias.crs"
    client = suite.work / "client-alias.crs"
    provider.write_text("fn main(argc:i32,argv:**u8)->i32{return 0i32;}")
    client.write_text("fn helper()->i32{return 3i32;}")
    for mode in ("import", "import-early"):
        result = check([suite.driver, mode, provider, "--emit", client], 1)
        assert b"main conflicts with the hosted entry" in result.stderr, result.stderr

    provider.write_text('extern fn alias(v:i32)->i32="fallback";')
    main = "fn main(argc:i32,argv:**u8)->i32{return %s(3i32);}"
    for name in ("raw", "client_alias"):
        prefix = 'extern fn raw(v:i32)->i32="fallback";' if name == "raw" else ""
        ir = suite.emit(
            f"import-{name}", prefix + main % name, mode="import-body", provider=provider
        )
        assert "fallback" not in Path(str(ir) + ".symbols").read_text()
        suite.execute(ir, expected=23)

    client.write_text('extern fn raw(v:i32)->i32="fallback";' + main % "raw")
    result = check([suite.driver, "import-foreign", provider, "--emit", client], 1)
    assert b"outside this output" in result.stderr, result.stderr
    provider.write_text('extern fn alias(v:i64)->i32="fallback";')
    result = check([suite.driver, "import-body", provider, "--emit", client], 1)
    assert b"conflicting native ABI" in result.stderr, result.stderr


def registered_bodies(suite):
    source = """const constant: usize = 1usize;
fn plus(x: usize) -> usize { return x + 1usize; }
extern fn raw(x: usize) -> usize = "fallback";
extern fn alias(x: usize) -> usize = "fallback";
fn apply(f: fn(usize) -> usize, x: usize) -> usize {return f(x);}
fn main(argc:i32, argv:**u8)->i32 {
 if raw != alias {return 100i32;}
 return (plus(1usize) + apply(plus,2usize) + raw(3usize) + apply(alias,4usize)) as i32;
}
"""
    path = suite.work / "body.crs"
    path.write_text(source)
    provider = suite.work / "body-provider.crs"
    provider.write_text("fn fallback(x:usize)->usize{return x + 2usize;}")
    obj = provider.with_suffix(".o")
    check(
        [
            suite.build / "crust-c",
            "--object",
            "--library",
            "--export",
            "fallback",
            "-o",
            obj,
            provider,
        ]
    )
    original = suite.emit("original", paths=[path], exports=["plus"])
    suite.execute(original, 16, libraries=[obj])
    ir = suite.emit("replacement", paths=[path], exports=["plus"], mode="body-llvm")
    assert ir.read_text().count("declare i64 @llvm.ctpop.i64(i64)") == 1
    assert "alwaysinline" in ir.read_text()
    assert "fallback" not in Path(str(ir) + ".symbols").read_text()
    for level in (0, 2, 3):
        binary = suite.binary(ir, level)
        check([binary], 69)
        symbols = check(["nm", "-g", binary]).stdout.splitlines()
        assert any(line.endswith(b" T plus") for line in symbols)
        assert not any(line.endswith(b" fallback") for line in symbols)
        if level != 3:
            suite.count += 1
    for mode in ["body-c", "body-asm", *([] if WINDOWS else ["body-c-asm"])]:
        for export in ([], ["--export", "plus"]):
            binary = suite.work / (mode + ".exe")
            args = [suite.driver, mode, *export, path]
            if mode == "body-asm":
                asm = binary.with_suffix(".s")
                check([*args, "--emit", "-o", asm])
                check(["gcc", asm, "-o", binary])
            else:
                check([*args, "-o", binary])
            check([binary], 70)
            symbols = check(["nm", "-g", binary]).stdout.splitlines()
            assert any(line.endswith(b" T plus") for line in symbols) == bool(export)
            assert not any(line.endswith(b" fallback") for line in symbols)
    for mode, reason in [
        ("body-conflict", b"conflicting LLVM function bodies"),
        ("body-c-conflict", b"conflicting C function bodies"),
        ("body-asm-conflict", b"conflicting assembly function bodies"),
        ("body-declare", b"conflicting LLVM intrinsic declarations"),
        ("body-builtin", b"conflicting LLVM intrinsic declarations"),
        ("body-invalid", b"invalid or late LLVM function body"),
        ("body-fail", b"LLVM function emitter failed"),
        ("body-late", b"invalid or late LLVM function body"),
    ]:
        output = suite.work / "preserved"
        output.write_bytes(b"original")
        failed = check([suite.driver, mode, "--emit", "-o", output, path], 1)
        assert reason in failed.stderr, failed.stderr
        assert output.read_bytes() == b"original"


def exits(suite):
    source = """
fn constant()->i32{return 42i32;}
fn choose(i:i32)->f32 {
 var j:i32=0i32;
 while j<4i32 {if j==i{return (j+20i32) as f32;}j=j+1i32;}
 return 99f32;
}
fn truth(i:i32)->bool {if i==1i32{return true;}return false;}
fn select(a:*i32,b:*i32,first:bool)->*i32 {if first{return a;}return b;}
fn set(p:*i32,first:bool)->unit {if first{*p=7i32;return;}*p=9i32;}
fn main(argc:i32,argv:**u8)->i32 {
 var a:i32=0i32; var b:i32=0i32;
 set(select(&a,&b,true),true);set(select(&a,&b,false),false);
 if a!=7i32 || b!=9i32 || !truth(1i32) || truth(0i32) {return 1i32;}
 if choose(2i32)!=22f32 || choose(8i32)!=99f32 || constant()!=42i32 {return 2i32;}
 return 0i32;
}
"""
    for mode in ("raw", "single-exit"):
        ir = suite.emit("exits-" + mode, source, mode=mode)
        bodies = [part.split("}\n", 1)[0] for part in ir.read_text().split("define ")[1:]]
        if mode == "single-exit":
            assert all(body.count("  ret ") == 1 for body in bodies)
        else:
            assert any(body.count("  ret ") > 1 for body in bodies)
            constant = next(body for body in bodies if "  ret i32 42\n" in body)
            assert "alloca" not in constant
        suite.execute(ir)


def raw(suite):
    native = suite.work / "native.o"
    check(["gcc", "-std=c99", "-pedantic-errors", "-O2", "-c", "tests/native.c", "-o", native])
    suite.execute(suite.emit("runtime", paths=["tests/runtime.crs"]), libraries=[native])
    suite.execute(suite.emit("float", paths=["tests/float.crs"]), libraries=[native])
    suite.execute(suite.emit("double", paths=["tests/double.crs"]), libraries=[native])
    suite.execute(
        suite.emit("intrusive", paths=["examples/intrusive/raw.crs"]), output=b"intrusive: ok\n"
    )
    memory = suite.emit("memory", paths=["tests/llvm_memory.crs"])
    text = memory.read_bytes()
    assert b'source_filename = "crust.crs"' in text.splitlines()
    assert b"getelementptr i8," not in text
    suite.execute(memory)
    if not WINDOWS:
        for level in (0, 2):
            obj = memory.with_suffix(f".O{level}.o")
            symbols = check(["readelf", "-Ws", obj]).stdout.splitlines()
            files = [line.split()[-1] for line in symbols if b" FILE " in line]
            assert files == [b"crust.crs"], (obj, files)
    native_names(suite)
    runtime_definition(suite)
    for kind, (bits, signed) in TYPES.items():
        comparisons = [
            f"if ({left})!=({right}){{return 1i32;}}"
            for left, right in integer_cases(kind, bits, signed)
        ]
        source = "fn main(argc:i32,argv:**u8)->i32 {" + "\n".join(comparisons) + "return 0i32;}"
        suite.execute(suite.emit("integer-" + kind, source))
        for operation, left, right in (
            ("/", "1", "0"),
            ("%", "1", "0"),
            ("<<", "1", str(bits)),
            (">>", "1", str(bits)),
        ):
            text = f"fn main(argc:i32,argv:**u8)->i32{{var value:{kind}={left}{kind}{operation}{right}{kind};return value as i32;}}"
            suite.execute(
                suite.emit(
                    f"trap-{kind}-{operation.replace('/', 'div').replace('%', 'rem').replace('<', 'l').replace('>', 'r')}",
                    text,
                ),
                -signal.SIGILL,
            )
        if signed:
            for operation, name in (("/", "div"), ("%", "rem")):
                text = f"fn main(argc:i32,argv:**u8)->i32{{var value:{kind}=-{1 << (bits - 1)}{kind}{operation}(-1{kind});return value as i32;}}"
                suite.execute(suite.emit(f"overflow-{kind}-{name}", text), -signal.SIGILL)
    override = suite.emit(
        "override", "fn main(argc:i32,argv:**u8)->i32{return 7i32+7i32;}", mode="override"
    )
    assert (
        rb'source_filename = "pass \22a\22\5Cb\0A\E9\9B\AA.crs"'
        in override.read_bytes().splitlines()
    )
    suite.execute(override)
    rejected = check([suite.driver, "bad-override", "--emit", suite.work / "override.crs"], 1)
    assert b"callback returned no operand" in rejected.stderr


def native_names(suite):
    names = [
        ".Lcrust_0_string_1",
        ".LFE0",
        'quote"back\\name',
        "line\nbreak",
        "1",
        ".",
        "".join(chr(i) for i in range(1, 128)),
    ]
    source = suite.work / "names.c"
    source.write_text("\n".join(f"int native_{i}(void){{return {i};}}" for i in range(len(names))))
    original = source.with_suffix(".o")
    renamed = source.with_suffix(".renamed.o")
    check(["gcc", "-c", source, "-o", original])
    options, declarations, calls = [], [], []
    for i, name in enumerate(names):
        options.extend(["--redefine-sym", f"native_{i}={name}"])
        encoded = "".join(f"\\x{ord(byte):02x}" for byte in name)
        declarations.append(f'extern fn f{i}()->i32="{encoded}";')
        calls.append(f"if f{i}()!={i}i32{{return 1i32;}}")
    check(["objcopy", *options, original, renamed])
    text = (
        "\n".join(declarations)
        + "fn main(argc:i32,argv:**u8)->i32{"
        + "".join(calls)
        + "return 0i32;}"
    )
    suite.execute(suite.emit("names", text), libraries=[renamed])


def runtime_definition(suite):
    source = """
fn memset(to:*u8,value:i32,count:usize)->*u8 {
    var index:usize=0usize;
    while index<count{to[index]=value as u8;index=index+1usize;}
    return to;
}
fn main(argc:i32,argv:**u8)->i32 {
    var data:[u8;8192]=uninit;
    if memset(&data[0usize],42i32,8192usize)!=&data[0usize]{return 1i32;}
    if data[0usize]!=42u8 || data[8191usize]!=42u8{return 2i32;}
    return 0i32;
}
"""
    ir = suite.emit("runtime-memset", source, exports=["memset"])
    suite.execute(ir)
    for level in (0, 2):
        undefined = check(["nm", "-u", ir.with_suffix(f".O{level}.o")]).stdout
        assert b"memset" not in undefined, "runtime memset calls itself"


def native_contracts(suite):
    suite.execute(
        suite.emit(
            "aliases",
            """
extern fn first(value:i64)->i64="same";
extern fn second(value:isize)->isize="same";
fn same(value:i64)->i64{return value+1i64;}
fn main(argc:i32,argv:**u8)->i32{
    if first(6i64)!=7i64 || second(8isize)!=9isize{return 1i32;}
    return 0i32;
}
""",
            exports=["same"],
        )
    )
    source = suite.work / "invalid-abi.crs"
    source.write_text('extern fn first(x:i32)->i32="same";extern fn second(x:i64)->i32="same";')
    result = check([suite.driver, "raw", "--library", "--emit", source], 1)
    assert b"conflicting native ABI" in result.stderr


def cleanup(suite):
    driver = suite.build / "resource-backends"
    for name, text, expected in runtime_cases():
        source = suite.work / f"cleanup-{name}.crs"
        source.write_text(text)
        ir = source.with_suffix(".ll")
        check([driver, "llvm", "resources", "-o", ir, source])
        suite.execute(
            ir, -signal.SIGILL if expected is None else 0, b"" if expected is None else expected
        )
    source = suite.work / "checked-float.crs"
    source.write_text(
        "fn scale(value:f32)->f32{return value*1.5f32;}"
        "fn widen(value:f32)->f64{return (value as f64)+16777216f64;}"
        "fn main(argc:i32,argv:**u8)->i32{"
        "if scale(4f32)!=6f32{return 1i32;}"
        "if widen(1f32)!=16777217f64{return 2i32;}return 0i32;}"
    )
    ir = source.with_suffix(".ll")
    check([driver, "llvm", "ownership", "-o", ir, source])
    suite.execute(ir)
    ir = suite.work / "checked-intrusive.ll"
    check(
        [
            driver,
            "llvm",
            "ownership",
            "trusted",
            "examples/intrusive/links.crs",
            "-o",
            ir,
            "examples/intrusive/program.crs",
        ]
    )
    suite.execute(ir, output=b"OK\n")


def sqlite(suite):
    ir = suite.work / "sqlite.ll"
    check(
        [
            suite.build / "resource-backends",
            "llvm",
            "resources",
            "-o",
            ir,
            WRITE_PROVIDER,
            "examples/resources/sqlite/library.crs",
            "examples/resources/sqlite/program.crs",
        ]
    )
    # Use the system library for this test; the separate performance witness uses
    # the retained baseline object and fixtures.
    import sqlite3

    database = suite.work / "input.db"
    database.unlink(missing_ok=True)
    with sqlite3.connect(database) as connection:
        connection.execute("create table input(seq integer, value)")
        connection.executemany("insert into input values(?,?)", [(1, "hello"), (2, 17), (3, None)])
    for level in (0, 2):
        binary = suite.binary(ir, level, ["-lsqlite3" if WINDOWS else "-l:libsqlite3.so.0"])
        normal = check([binary, database])
        assert normal.stdout == b"T 68656c6c6f\nI 3137\nN\nrows 3\n" and not normal.stderr
        failed = check([binary, suite.work / "absent-parent/input.db"], 1)
        assert failed.stderr == b"error 14 0 0\n"
        suite.count += 2


def task_atomics(suite):
    ir = suite.work / "tasks.ll"
    backend = ["--backend", "lib/tasks/llvm-package.crs", "tasks_llvm_build"]

    def output(path):
        return ["--emit", "--symbols", str(path) + ".symbols", "-o", path]

    wrong = suite.work / "wrong-atomic.crs"
    wrong.write_text("fn ts_load_relaxed(addr:usize)->usize{return addr;}")
    result = check(
        [
            suite.build / "crust",
            "examples/ownership-basics/main.crs",
            *backend,
            *output(ir),
            "--library",
            wrong,
        ],
        expected=1,
    )
    assert b"incompatible task operation ts_load_relaxed" in result.stderr, result.stderr
    root = [suite.build / "crust", "examples/tasks/main.crs"]
    check([*root, *backend, *output(ir), "tests/tasks/suite.crs"])
    check([suite.llvm / "bin/llvm-as", ir, "-o", suite.work / "tasks.bc"])
    code = ir.read_text()
    assert "cmpxchg ptr %p0, i64 %p1, i64 %p2 seq_cst acquire, align 8" in code
    assert "load atomic volatile i64, ptr %p0 acquire, align 8" in code
    assert "atomicrmw sub ptr %p0, i64 %p1 acq_rel, align 8" in code
    # Link without libatomic to catch any operation left as a foreign call.
    libraries = ["-lsynchronization" if WINDOWS else "-pthread"]
    suite.execute(ir, libraries=libraries)

    traced = suite.work / "task-allocator.ll"
    check(
        [
            *root,
            *backend,
            "--task-allocator",
            "tests/tasks/allocator.crs",
            *output(traced),
            "tests/tasks/allocator_client.crs",
        ]
    )
    # Only the pool header and worker array use the scheduler allocator.
    suite.execute(traced, output=b"AAFF", libraries=libraries)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path("build"))
    parser.add_argument("--llvm", type=Path)
    args = parser.parse_args()
    disable_core_dumps()
    build = args.build.resolve()
    llvm = args.llvm
    if llvm is None:
        llvm = Path(
            check(
                [
                    sys.executable,
                    "tools/fetch_llvm.py",
                    "release",
                    "--locked",
                    *(["--profile", "windows_x64"] if WINDOWS else []),
                ]
            )
            .stdout.decode()
            .strip()
        )
    suite = Suite(build, llvm.resolve())
    check([suite.driver, "allocation", "tests/runtime.crs"])

    def syscall_binaries(source):
        ir = suite.emit("syscall", paths=[source])
        for level in (0, 2):
            yield [suite.binary(ir, level)]

    check_syscall(check, [suite.driver, "raw", "--emit"], suite.work, syscall_binaries)
    imported_roots(suite)
    imported_bindings(suite)
    registered_bodies(suite)
    task_atomics(suite)
    raw(suite)
    exits(suite)
    native_contracts(suite)
    cleanup(suite)
    sqlite(suite)
    (suite.work / "result.json").write_text(
        json.dumps({"executions": suite.count, "toolchain": str(suite.llvm)}, indent=2) + "\n"
    )
    print(
        f"LLVM: {suite.count} executions at O0/O2; raw semantics, ABI, cleanup and checked clients passed"
    )


if __name__ == "__main__":
    main()
