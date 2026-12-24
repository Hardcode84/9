#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Measure cold native handoff and separate its preparation and execution costs."""

import argparse
import importlib.util
import json
import os
import random
import resource
import statistics
import struct
import subprocess
import tempfile
import time
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "source_measure", Path(__file__).parents[1] / "source-order/measure.py"
)
M = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(M)
ROOT = M.ROOT

CLOCK = """
record BenchTime { seconds:i64; nanoseconds:i64; }
extern fn bench_clock(id:i32, time:*BenchTime)->i32="clock_gettime";
"""
HANDOFF = """
fn bench_handoff(root:*CrustRun, session:*NativeSession, library:*u8, start:*BenchTime)->i32 {
    BIND_ASSEMBLER
    var ready:BenchTime=uninit;
    var done:BenchTime=uninit;
    if bench_clock(1i32,&ready)!=0i32 {return 90i32;}
    var status:i32=native_start(root,session);
    if bench_clock(1i32,&done)!=0i32 {return 90i32;}
    var durations:[i64;2]={
        (ready.seconds-start->seconds)*1000000000i64+ready.nanoseconds-start->nanoseconds,
        (done.seconds-ready.seconds)*1000000000i64+done.nanoseconds-ready.nanoseconds
    };
    if crust0_host_write_stream(2u32,&durations as *u8,countof(durations)*sizeof(i64))!=0i32 {return 91i32;}
    return status;
}
"""


def replace_once(source, old, new):
    if source.count(old) != 1:
        raise ValueError(f"Expected one native benchmark insertion point for {old!r}")
    return source.replace(old, new)


def assembly_sources(build, source_root):
    # Resolve the selected package outside the timed process. The seed already has crust0.
    package = M.checked(
        [
            str(build / "crust"),
            str(source_root / "stages/build/main.crs"),
            "sources",
            str(source_root / "stages/asm/package.crs"),
            str(build / "stage-cache"),
        ]
    )
    return [
        Path(path)
        for path in package.decode().splitlines()
        if Path(path) != source_root / "api/crust0.crs"
    ]


def timed_bootstrap(directory, source_root, bind):
    bootstrap = (source_root / "stages/native/bootstrap.crs").read_text()
    bootstrap = replace_once(
        bootstrap,
        "    var context: CrustContext = uninit;",
        """
    var start:BenchTime=uninit;
    if bench_clock(1i32,&start)!=0i32 {return 90i32;}
    var context: CrustContext = uninit;""",
    )
    bootstrap = replace_once(
        bootstrap,
        "status = native_start(root, session);",
        "status = bench_handoff(root, session, library, &start);",
    )
    bootstrap += HANDOFF.replace("BIND_ASSEMBLER", bind)
    timed = directory / "timed-bootstrap.crs"
    timed.write_text(bootstrap)
    return timed


def native_root(workload, directory, build, backend, source_root):
    quote = M.crust_string
    # Compare both compiler builds with the same driver and their own stage sources.
    example = (ROOT / "examples/native/main.crs").read_text()
    source = example[example.index('host_source(run, "../../stages/native/api.crs");') :]
    source = source[: source.index("// The last native action gives these unread bytes")]
    source = replace_once(source, '"../../build"', quote(directory)).replace(
        '"../../', quote(source_root)[:-1] + "/"
    )
    header = [
        f"host_source(run,{quote(source_root / path)});"
        for path in (
            "api/crust0_stage.crs",
            "stages/c/api.crs",
            "stages/native/model.crs",
            "stages/native/files_linux.crs",
            "stages/native/linux.crs",
        )
    ]
    if backend == "source":
        paths = assembly_sources(build, source_root)
        combined = directory / "assembly-stage.crs"
        combined.write_bytes(b"\n".join(path.read_bytes() for path in paths))
        header.append(f"host_source(run,{quote(combined)});")
        header.append(
            'extern fn bench_native_asm(context:*CrustContext,session:*NativeSession,image:*NativeImage)->bool="native_asm_image";'
        )
        sources = source[source.index("var sources:") : source.index("var exports:")]
        additions = [quote(path) for path in paths if quote(path) not in sources]
        source = replace_once(
            source, quote(source_root / "api/crust0_x64.crs"), ", ".join(additions)
        )
        source = replace_once(
            source, '    "native_start",', '    "native_asm_image",\n    "native_start",'
        )
        source = source[: source.index("var libraries:")] + source[source.index("var session:") :]
        source = replace_once(source, "&libraries[0usize]", "null(**u8)")
        source = replace_once(source, "countof(libraries)", "0usize")
        bind = 'if !host_bind(root,library,"bench_native_asm"){return 1i32;} session -> compile=bench_native_asm;'
    elif backend == "prepared":
        bind = ""
        header.append(f'var assembly:*u8={quote(build / "crust-asm-library.so")};')
        header.append(
            f'host_import(run,host_open(run,assembly),{quote(source_root / "api/crust0_x64.crs")});'
        )
        source = replace_once(source, "    stages -> backend\n", "")
    else:
        raise ValueError(f"Unknown native backend {backend!r}")
    timed = timed_bootstrap(directory, source_root, bind)
    source = replace_once(source, quote(source_root / "stages/native/bootstrap.crs"), quote(timed))
    source = "\n".join(header) + CLOCK + source
    source = replace_once(
        source,
        "var status: i32 = c_program(&request, c_backend_build);",
        """
    var start:BenchTime=uninit;
    var done:BenchTime=uninit;
    if bench_clock(1i32,&start)!=0i32 {return 90i32;}
    var status:i32=c_program(&request, c_backend_build);
    if bench_clock(1i32,&done)!=0i32 {return 90i32;}
    var duration:i64=(done.seconds-start.seconds)*1000000000i64+done.nanoseconds-start.nanoseconds;
    if crust0_host_write_stream(2u32,&duration as *u8,sizeof(i64))!=0i32 {return 91i32;}
""",
    )
    source += workload["paths"]["crust"].read_text()
    native = directory / (workload["name"] + "-native.crs")
    native.write_text(source)
    return native


def roots(workload, directory, build, backend="prepared"):
    quote = M.crust_string
    native = native_root(workload, directory, build, backend, ROOT)
    installed = directory / (workload["name"] + "-installed.crs")
    M.staged_source(workload["paths"]["crust"], installed, build / "crust-c-library.so")
    combined = directory / "interpreted-library.crs"
    combined.write_bytes(b"\n".join(path.read_bytes() for path in M.LIBRARY_SOURCES[2:]))
    interpreted = directory / (workload["name"] + "-interpreted.crs")
    interpreted.write_text(
        f"host_source(run,{quote(combined)});\n"
        f'host_source(run,{quote(ROOT / "stages/c/build.crs")});\n'
        f"var target:*CrustSource=host_input(run,{quote(workload['paths']['crust'])},1u64);\n"
        "return c_build(target,0usize,(*run).argc,(*run).argv, c_backend_build);\n"
    )
    return {"native": native, "installed": installed, "interpreted": interpreted}


def sample(command, native=False):
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    start = time.perf_counter_ns()
    result = M.BASE.run_process(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    elapsed = time.perf_counter_ns() - start
    end_usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    if result.returncode or result.stdout:
        raise RuntimeError((command, result))
    phases = {}
    if native:
        if len(result.stderr) != 24:
            raise RuntimeError((command, result))
        target, preparation, continuation = struct.unpack("=qqq", result.stderr)
        phases = {
            "bootstrap_ns": preparation,
            "continuation_ns": continuation,
            "native_target_ns": target,
            "continuation_preparation_ns": continuation - target,
            "startup_cleanup_ns": elapsed - preparation - continuation,
        }
        if any(value < 0 for value in phases.values()):
            raise RuntimeError(phases)
    elif result.stderr:
        raise RuntimeError((command, result))
    return {
        "cold_ns": elapsed,
        "user_cpu_ns": round((end_usage.ru_utime - usage.ru_utime) * 1e9),
        "system_cpu_ns": round((end_usage.ru_stime - usage.ru_stime) * 1e9),
        **phases,
    }


def comparison(rows, baseline):
    ratios = [row["native"]["cold_ns"] / row[baseline]["cold_ns"] for row in rows]
    rng = random.Random(20261002)
    draws = sorted(statistics.median(rng.choices(ratios, k=len(ratios))) for _ in range(10000))
    interval = [M.BASE.percentile(draws, 0.025), M.BASE.percentile(draws, 0.975)]
    median = statistics.median(ratios)
    return {
        "paired_median_ratio": median,
        "ci95": interval,
        "pass": median <= 1 and interval[1] <= 1,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=ROOT / "build")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--rounds", type=int, default=20)
    parser.add_argument("--cpu", type=int, default=0)
    args = parser.parse_args()
    if args.rounds < 20 or args.output.exists():
        parser.error("Use at least 20 rounds and a new output path")
    os.sched_setaffinity(0, {args.cpu})
    build = args.build.resolve()
    directory = Path(tempfile.mkdtemp(prefix="native-measure-", dir=build))
    inputs = M.source_hashes()
    inputs["benchmarks/native/measure.py"] = M.BASE.sha256(__file__)
    inputs["examples/native/main.crs"] = M.BASE.sha256(ROOT / "examples/native/main.crs")
    for name in ("crust", "crust-asm-library.so", "crust-c-library.so", "libcrust0_host.a"):
        inputs[str(build / name)] = M.BASE.sha256(build / name)
    report = {
        "revision": M.BASE.capture(["git", "rev-parse", "HEAD"]),
        "scope": "Cold fresh processes; no stage-result cache; warm OS caches; one CPU; final target GCC excluded",
        "native_inputs": "crust seed, prepared crust-asm-library.so, explicit Crust sources, GNU as, GCC toolchain",
        "phase_contract": "bootstrap ends after loading the ASM-built backend/executor; continuation includes ASM/C compilation and loading of two complete native function actions; native_target is target frontend through complete C and symbol output; startup_cleanup includes remaining root setup and process teardown",
        "cpu": args.cpu,
        "platform": M.platform.platform(),
        "inputs": inputs,
        "tools": {name: M.BASE.tool_info(name) for name in ("gcc", "as", "ld", "objcopy")},
        "seed": M.artifact_info(build / "crust", dynamic=True),
        "installed_backend": M.artifact_info(build / "crust-c-library.so", dynamic=True),
        "workloads": [],
    }
    workloads = [M.BASE.generate(directory, count) for count in (1000, 8000)]
    workloads.insert(
        0,
        {
            "name": "intrusive",
            "library": False,
            "paths": {
                "crust": ROOT / "examples/intrusive/raw.crs",
                "c": ROOT / "benchmarks/bootstrap/intrusive.c",
            },
        },
    )
    rng = random.Random(20261002)
    for workload in workloads:
        paths = roots(workload, directory, build)
        original_c = M.file_info(workload["paths"]["c"])
        output = directory / (workload["name"] + "-emitted.c")
        assert output not in workload["paths"].values()
        symbols = output.with_suffix(".rsp")
        flags = ["--library"] if workload["library"] else []
        commands = {
            route: list(
                map(
                    str,
                    [build / "crust", path, *flags, "--emit", "-o", output, "--symbols", symbols],
                )
            )
            for route, path in paths.items()
        }
        commands["gcc"] = M.syntax_command(workload["paths"]["c"], not workload["library"])
        expected = None
        for route, command in commands.items():
            sample(command, route == "native")
            value = (M.BASE.sha256(output), M.BASE.sha256(symbols))
            if expected is not None and value != expected:
                raise RuntimeError((route, value, expected))
            expected = value
        rows = []
        for _ in range(args.rounds):
            order = list(commands)
            rng.shuffle(order)
            row = {}
            for route in order:
                row[route] = sample(commands[route], route == "native")
                if (M.BASE.sha256(output), M.BASE.sha256(symbols)) != expected:
                    raise RuntimeError(f"Output changed during timing: {route}")
            rows.append(row)
            if list(directory.glob("crust-*")):
                raise RuntimeError("Temporary native images remain after root completion")
        if M.BASE.sha256(workload["paths"]["c"]) != original_c["sha256"]:
            raise RuntimeError("The original C comparison input changed")
        entry = {
            "name": workload["name"],
            "commands": commands,
            "roots": {route: path.read_text() for route, path in paths.items()},
            "target_sha256": M.BASE.sha256(workload["paths"]["crust"]),
            "original_c": original_c,
            "output_sha256": expected,
            "samples": rows,
            "median_ms": {
                route: {
                    field.removesuffix("_ns"): statistics.median(row[route][field] for row in rows)
                    / 1e6
                    for field in rows[0][route]
                }
                for route in commands
            },
            "cold_native_over_interpreted": comparison(rows, "interpreted"),
            "cold_native_over_gcc": comparison(rows, "gcc"),
        }
        if not workload["library"]:
            obj = output.with_suffix(".o")
            renamed = output.with_suffix(".renamed.o")
            executable = output.with_suffix(".exe")
            toolchain = [
                ["gcc", *M.C_FLAGS, "-c", str(output), "-o", str(obj)],
                ["objcopy", "@" + str(symbols), str(obj), str(renamed)],
                [
                    "gcc",
                    "-no-pie",
                    str(renamed),
                    str(build / "libcrust0_host.a"),
                    "-o",
                    str(executable),
                ],
            ]
            start = time.perf_counter_ns()
            for command in toolchain:
                M.checked(command)
            entry["final_target_toolchain"] = {
                "commands": toolchain,
                "elapsed_ns": time.perf_counter_ns() - start,
                "observations": 1,
            }
            entry["executable_output"] = M.checked([str(executable)]).decode()
        report["workloads"].append(entry)
        print(workload["name"], json.dumps(entry["median_ms"]), flush=True)
    for path, digest in inputs.items():
        if M.BASE.sha256(ROOT / path) != digest:
            raise RuntimeError(f"Input changed: {path}")
    report["generated_inputs"] = {
        str(path.relative_to(directory)): M.BASE.sha256(path) for path in directory.glob("*.crs")
    }
    M.BASE.save(args.output, report)


if __name__ == "__main__":
    main()
