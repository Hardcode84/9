# SPDX-License-Identifier: Apache-2.0
"""Check the mixed ownership and compute build against the standalone dispatch."""

import json
import os
import shlex
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from prepare import ROOT

EXAMPLE = ROOT / "examples/shader/embedded"


MAGIC = bytes.fromhex("03022307")
DISPATCH = b"Vulkan result and status match\n"


def check_embedding(host, llvm, tools, module, env, host_llvm):
    for backend in ("c", "llvm", "asm"):
        check_backend(host, llvm, tools, module, env, host_llvm, backend)


def check_files(work, expected):
    # MSYS2 can use different separators for iterdir() and joined paths.
    actual = set(os.listdir(work))
    assert actual == expected, (work, "unexpected", actual - expected, "missing", expected - actual)


def check_cleanup_failure(host, command, standalone=False):
    with TemporaryDirectory(dir=host.work, prefix="failed cleanup ") as directory:
        work = Path(directory).resolve()
        output = work / ("previous.spv" if standalone else "previous")
        output.write_bytes(b"previous output")
        output.chmod(0o751)
        before = output.stat()
        args = command.copy()
        env = os.environ.copy()
        if standalone:
            tool = command[3]
            wrapper = work / "validate"
            args = [command[0], EXAMPLE.parent / "main.crs", command[2], wrapper, output]
            # After validation, block deletion of one of the temporary IR files.
            select = 'for file in "$work"/.crust-*; do [ "$file" = "$3" ] || break; done'
        else:
            tool = shutil.which("gcc")
            wrapper = work / "gcc"
            env["PATH"] = str(work) + os.pathsep + env["PATH"]
            args[5] = output
            # The first link input after the host object is the provider object.
            select = '[ "$1" = -no-pie ] || exit 0\nfile=$3'
        wrapper.write_text(
            f"""#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
set -eu
{shlex.quote(str(tool))} "$@"
work={shlex.quote(str(work))}
{select}
case "$file" in
    "$work"/.crust-*) mv "$file" "$work/saved" && mkdir "$file" ;;
    *) exit 2 ;;
esac
"""
        )
        wrapper.chmod(0o755)
        result = host.run(args, expected=1, env=env)
        diagnostic = result.stdout if standalone else result.stderr
        assert b"cleanup failed" in diagnostic, diagnostic
        assert output.read_bytes() == b"previous output"
        assert output.stat().st_mode == before.st_mode
        assert output.stat().st_ino == before.st_ino
        remaining = list(work.glob(".crust-*"))
        assert len(remaining) == 1 and remaining[0].is_dir(), remaining


def check_backend(host, llvm, tools, module, env, host_llvm, backend):
    with TemporaryDirectory(dir=host.work, prefix="mixed shader ") as temporary:
        work = Path(temporary).resolve()
        name = "mixed.exe" if host.profile == "windows" else "mixed"
        output = work / name
        command = [
            host.build / "crust",
            EXAMPLE / "main.crs",
            llvm,
            tools / "spirv-val",
            host.library,
            output,
            backend,
            *([host_llvm] if backend == "llvm" else []),
        ]
        run = host.run
        run([*command[:5], output.name, *command[6:]], cwd=work)
        baseline = output.read_bytes()
        assert baseline.count(module) == 1 and baseline.count(MAGIC) == 2
        check_files(work, {output.name})
        success = DISPATCH * 2 + b"\n"
        assert run([output], env=env, cwd=work).stdout.replace(b"\r\n", b"\n") == success
        early = run([output, "early"], expected=2, env=env, cwd=work)
        assert early.stdout.replace(b"\r\n", b"\n") == b"\n"
        if host.profile == "linux":
            check_cleanup_failure(host, command)
            if backend == "c":
                check_cleanup_failure(host, command, standalone=True)
            names = run(["nm", "-g", output]).stdout
            assert b" T vulkan_exchange" in names and b" T vulkan_multiply" in names
            for symbol in (b"shader_", b"scratch_", b"values_load", b"values_store", b"fopen"):
                assert symbol not in names, symbol

        program = (EXAMPLE / "program.crs").read_text()
        provider = (EXAMPLE / "provider.crs").read_text()
        source = work / "mixed.crs"
        raw = work / "provider.crs"
        source.write_text(program)
        raw.write_text(provider)
        previous = {output.name, source.name, raw.name}

        def reject(text, diagnostic, support=provider, args=command):
            source.write_text(text)
            raw.write_text(support)
            result = run([*args, source, raw], expected=1)
            assert diagnostic in result.stderr, result.stderr
            assert output.read_bytes() == baseline
            check_files(work, previous)
            return result.stderr

        reject(program.replace("@shader.compute(local_size = 4)", ""), b"missing @shader.compute")
        reject(program.replace("compute()", "compute(x: u32)"), b"shader entry requires")
        reject(program.replace("local_size = 4", "local_size = true"), b"local_size")
        reject(
            program + 'extern fn alias()->i32 foreign(scalar)="vulkan_exchange";',
            b"duplicate native module operation",
        )
        reject(program.replace("local_size = 4", "local_size = 3"), b"invocation")
        reject(program.replace("local_size = 4", "local_size = 0"), b"local_size")
        reject(program + "@shader.compute(local_size=4) fn second()->unit{}", b"no configuration")
        reject(
            program.replace("other_store(index,", "values_store(index,"),
            b"missing resource in compute module: values_store <- scale",
        )
        reject(
            program.replace("other_store(index,", "compute();other_store(index,"),
            b"device reaches another entry",
        )
        reject(program.replace("return exchange", "compute();return exchange"), b"compute <- main")
        reject(
            program.replace("return exchange", "expose_lane();return exchange")
            + "fn expose_lane()->unit {shader_global_x();}",
            b"shader_global_x <- expose_lane <- main",
        )
        reject(program.replace("var lane:", "emit(65i32);var lane:"), b"emit <- compute")
        reject(
            program.replace("var lane:", "rec();var lane:") + "fn rec()->unit {rec();}",
            b"cannot recurse",
        )
        reject(
            program
            + "fn unused()->unit {var a:Dispatch=make Dispatch{marker:1i32};drop a;drop a;}",
            b"has been moved",
        )
        reject(
            program + 'extern fn words()->*u32 foreign(scalar)="shader_words_compute";',
            b"scalar foreign result",
        )
        reject(
            program,
            b"signature mismatch",
            provider.replace("a: f32", "x: u32", 1).replace("        a,", "        x as f32,", 1),
        )
        reject(
            program,
            b"must use shader_words",
            provider.replace("shader_byte_count_scale()", "4usize"),
        )
        swapped = (
            provider.replace("_compute()", "_tmp()")
            .replace("_scale()", "_compute()")
            .replace("_tmp()", "_scale()")
        )
        reject(program, b"exclusively for operation exchange", swapped)
        # A longer second path must also invalidate an already visited helper.
        wrapped = (
            provider.replace("shader_words_compute()", "exchange_words()")
            + """
fn exchange_words()->*u32{return shader_words_compute();}
"""
        )
        crossed = (
            wrapped.replace(
                "return dispatch_module(shader_words_scale()",
                "extra();return dispatch_module(shader_words_scale()",
            )
            + """
fn extra()->unit{indirect();}
fn indirect()->unit{exchange_words();}
"""
        )
        reject(program, b"exclusively for operation exchange", crossed)
        bad = program.replace(
            "fn scale() -> unit {", "fn scale() -> unit {\n    var tmp: u64 = 2u64;"
        )
        line = bad[: bad.index("var tmp:")].count("\n") + 1
        error = reject(bad, b"[shader scale] shader values require")
        assert f"mixed.crs:{line}:5:".encode() in error, error
        reject(program, b"provider must define", provider.replace("fn exchange", "fn another"))
        failed = command.copy()
        failed[3] = work / "missing-validator"
        error = reject(program, b"[shader compute]", args=failed)
        assert b"missing-validator" in error, error
        failed = command.copy()
        failed[4] = "-lmissing_vulkan_provider"
        reject(program, b"missing_vulkan_provider", args=failed)

        only_exchange = (
            program.split("if multiply(")[0]
            + "return exchange("
            + program.split("return exchange(")[1]
        )
        reject(
            only_exchange,
            b"forbidden output dependency",
            provider.replace("shader_words_compute()", "shader_words_scale()"),
        )

        # The checked client forbids indirect calls. Exercise callback data in the raw provider.
        raw.write_text(
            wrapped.replace("var code:", "if callbacks[0usize]()!=42i32 {trap;}var code:")
            + """
extern fn missing()->i32="unused_device_intrinsic";
fn unused()->i32{return missing();}
fn cb()->i32{return 42i32;}
const callbacks:[fn()->i32;_]={cb};
"""
        )
        source.write_text(
            program.replace(
                "return value + 2f32;",
                """var i:u32=0u32;var result:f32=value;
while i<2u32 {result=result+one;i=i+1u32;}
if i>2u32 {return value;}
return result;""",
            )
            + "const one:f32=1f32;"
        )
        run([*command, source, raw])
        assert run([output], env=env, cwd=work).stdout.replace(b"\r\n", b"\n") == success

        source.write_text(only_exchange)
        run([*command, source])
        assert output.read_bytes().count(module) == 1 and output.read_bytes().count(MAGIC) == 1
        assert run([output], env=env, cwd=work).stdout.replace(b"\r\n", b"\n") == DISPATCH + b"\n"
        source.write_text(program.split("return exchange(")[0] + "return 0i32;}")
        run([*command, source])
        assert module not in output.read_bytes() and output.read_bytes().count(MAGIC) == 1
        assert run([output], env=env, cwd=work).stdout.replace(b"\r\n", b"\n") == DISPATCH + b"\n"

        # No reachable provider call means no external shader tool or module.
        source.write_text(program.split("if multiply(")[0] + "return 0i32;}")
        unused = command.copy()
        unused[3] = work / "missing-validator"
        run([*unused, source])
        assert MAGIC not in output.read_bytes()
        assert run([output], cwd=work).stdout.replace(b"\r\n", b"\n") == b"\n"

        vulkan = ROOT / "tests/vulkan"
        inputs = [
            "bindings",
            f"file_{host.profile}",
            "host",
            "device",
            "resources",
            "dispatch",
            "execute",
        ]
        run(
            [
                host.build / "shader-alloc",
                llvm,
                tools / "spirv-val",
                output,
                host.library,
                backend,
                host_llvm,
                EXAMPLE / "program.crs",
                EXAMPLE / "interface.crs",
                *(vulkan / f"{stem}.crs" for stem in inputs),
                EXAMPLE / "provider.crs",
            ]
        )
        assert run([output], env=env, cwd=work).stdout.replace(b"\r\n", b"\n") == success
        check_files(work, previous)
        check_many(host, work, command, env, program, provider)
    print(
        f"Embedded compute ({backend}): exact module, dispatch, cleanup, callbacks, isolation and failure sweeps passed",
        flush=True,
    )


def check_many(host, work, command, env, program, provider):
    # Use one compilation program for all request counts and configuration errors.
    main = (EXAMPLE / "main.crs").read_text()
    interface = (EXAMPLE / "interface.crs").read_text()
    count = 11
    configs, requests, calls = [], [], []
    many_program, many_interface, many_provider = program, interface, provider
    for i in range(3, 3 + count):
        configs.append(f'var k{i}:ShaderConfig=second;k{i}.entry="kernel{i}";')
        requests.append(f'make ShaderRequest{{config:k{i},operation:"run{i}"}}')
        many_program += f"""
@shader.compute(local_size=4)
fn kernel{i}()->unit {{
    var index:u32=shader_global_x();
    other_store(index,add_two(other_load(index))*{i}f32);
}}
"""
        many_interface += f'extern fn run{i}()->i32 foreign(scalar)="vulkan_run{i}";\n'
        values = ",".join(f"{n * i}f32" for n in range(3, 7))
        many_provider += f"fn run{i}()->i32{{return dispatch_module(shader_words_kernel{i}(),shader_byte_count_kernel{i}(),{values});}}\n"
        calls.append(f"if run{i}()!=0i32{{return 1i32;}}")
    many_program = many_program.replace("return exchange(", "\n".join(calls) + "\nreturn exchange(")
    start = main.index("var requests:")
    end = main.index("};", start)
    main = (
        main[:start]
        + "\n".join(configs)
        + main[start:end]
        + ","
        + ",\n".join(reversed(requests))
        + main[end:]
    )
    main = main.replace("countof(requests),", "limit,").replace(
        "var flags:",
        """
var mode:*u8=run -> argv[first];
first=first+1usize;
var limit:usize=2usize;
if strcmp(mode,"none")==0i32 {limit=0usize;};
if strcmp(mode,"one")==0i32 {limit=1usize;};
if strcmp(mode,"many")==0i32 {limit=countof(requests);};
if strcmp(mode,"duplicate")==0i32 {requests[1usize].config.entry="compute";};
if strcmp(mode,"conflict")==0i32 {other[0usize].name="values";other[0usize].kind=SHADER_BUFFER_U32;};
if strcmp(mode,"size")==0i32 {requests[1usize].config.local_size=2u32;};
if strcmp(mode,"validator")==0i32 {requests[1usize].config.validator="missing-validator";};
var flags:""",
    )
    args = command.copy()
    args[1] = work / "main.crs"
    root = json.dumps(host.path(ROOT), ensure_ascii=False)[:-1]
    args[1].write_text(main.replace('"../../..', root), encoding="utf-8")
    output = command[5]

    def inputs(code, decls, support):
        for name, text in (("program", code), ("interface", decls), ("provider", support)):
            (work / f"{name}.crs").write_text(text, encoding="utf-8")

    def verify(mode, n):
        host.run([*args, mode])
        assert output.read_bytes().count(MAGIC) == n
        assert (
            host.run([output], env=env, cwd=work).stdout.replace(b"\r\n", b"\n")
            == DISPATCH * n + b"\n"
        )

    inputs(
        "fn main(argc:i32,argv:**u8)->i32{emit(10i32);return 0i32;}"
        + 'extern fn emit(i:i32)->i32 foreign(scalar)="putchar";',
        "",
        "",
    )
    verify("none", 0)
    code = (
        program.rsplit("@shader.compute", 1)[0]
        + "fn main("
        + program.split("fn main(")[1].split("if multiply(")[0]
        + "return exchange("
        + program.split("return exchange(")[1]
    )
    support = (
        provider.split("fn multiply(")[0]
        + "fn dispatch_module("
        + provider.split("fn dispatch_module(")[1]
    )
    inputs(code, interface.split("extern fn multiply")[0], support)
    verify("one", 1)
    baseline = output.read_bytes()
    inputs(program, interface, provider)
    previous = set(os.listdir(work))
    for mode, diagnostic in [
        ("duplicate", b"duplicate shader entry"),
        ("conflict", b"incompatible resource declarations"),
        ("size", b"conflicting compute workgroup sizes"),
        ("validator", b"[shader scale]"),
    ]:
        result = host.run([*args, mode], expected=1)
        assert diagnostic in result.stderr, result.stderr
        if mode == "validator":
            assert b"missing-validator" in result.stderr and b"program.crs:" in result.stderr
        assert output.read_bytes() == baseline
        check_files(work, previous)
    inputs(many_program, many_interface, many_provider)
    verify("many", count + 2)
