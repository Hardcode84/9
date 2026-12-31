# SPDX-License-Identifier: Apache-2.0
"""Check the mixed ownership and compute build against the standalone dispatch."""

from pathlib import Path
from tempfile import TemporaryDirectory

from prepare import ROOT

EXAMPLE = ROOT / "examples/shader/embedded"


def check_embedding(host, llvm, tools, module, env):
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
        ]
        run = host.run
        run(command)
        baseline = output.read_bytes()
        assert baseline.count(module) == 1
        assert list(work.iterdir()) == [output]
        success = b"Vulkan result and status match\n\n"
        assert run([output], env=env, cwd=work).stdout.replace(b"\r\n", b"\n") == success
        early = run([output, "early"], expected=2, env=env, cwd=work)
        assert early.stdout.replace(b"\r\n", b"\n") == b"\n"
        if host.profile == "linux":
            names = run(["nm", "-g", output]).stdout
            assert b" T vulkan_exchange" in names
            for symbol in (b"shader_", b"scratch_", b"values_load", b"values_store", b"fopen"):
                assert symbol not in names, symbol

        program = (EXAMPLE / "program.crs").read_text()
        provider = (EXAMPLE / "provider.crs").read_text()
        source = work / "mixed.crs"
        raw = work / "provider.crs"
        source.write_text(program)
        raw.write_text(provider)
        previous = set(work.iterdir())

        def reject(text, diagnostic, support=provider, args=command):
            source.write_text(text)
            raw.write_text(support)
            result = run([*args, source, raw], expected=1)
            assert diagnostic in result.stderr, result.stderr
            assert output.read_bytes() == baseline
            assert set(work.iterdir()) == previous

        reject(program.replace("@shader.compute(local_size = 4)", ""), b"missing @shader.compute")
        reject(program.replace("compute()", "compute(x: u32)"), b"shader entry requires")
        reject(program.replace("local_size = 4", "local_size = true"), b"local_size")
        reject(
            program + 'extern fn alias()->i32 foreign(scalar)="vulkan_exchange";',
            b"duplicate native module operation",
        )
        reject(program.replace("local_size = 4", "local_size = 3"), b"invocation")
        reject(program.replace("local_size = 4", "local_size = 0"), b"local_size")
        reject(program + "@shader.compute(local_size=4) fn second()->unit{}", b"one compute entry")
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
            program + 'extern fn words()->*u32 foreign(scalar)="shader_words";',
            b"scalar foreign result",
        )
        reject(
            program,
            b"signature mismatch",
            provider.replace("a: f32", "x: u32").replace("        a,", "        x as f32,"),
        )
        reject(program, b"must use shader_words", provider.replace("shader_byte_count()", "4usize"))
        reject(program, b"provider must define", provider.replace("fn exchange", "fn another"))
        failed = command.copy()
        failed[3] = work / "missing-validator"
        reject(program, b"error", args=failed)
        failed = command.copy()
        failed[4] = "-lmissing_vulkan_provider"
        reject(program, b"missing_vulkan_provider", args=failed)

        # The checked client forbids indirect calls. Exercise callback data in the raw provider.
        raw.write_text(
            provider.replace("var code:", "if callbacks[0usize]()!=42i32 {trap;}var code:")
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

        # No reachable provider call means no external shader tool or module.
        source.write_text(program.split("return exchange(")[0] + "return 0i32;}")
        unused = command.copy()
        unused[3] = work / "missing-validator"
        run([*unused, source])
        assert module not in output.read_bytes()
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
                EXAMPLE / "program.crs",
                EXAMPLE / "interface.crs",
                *(vulkan / f"{stem}.crs" for stem in inputs),
                EXAMPLE / "provider.crs",
            ]
        )
        assert run([output], env=env, cwd=work).stdout.replace(b"\r\n", b"\n") == success
        assert set(work.iterdir()) == previous
    print(
        "Embedded compute: exact module, dispatch, cleanup, callbacks, isolation and failure sweeps passed",
        flush=True,
    )
