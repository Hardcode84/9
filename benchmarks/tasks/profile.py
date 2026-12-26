#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Measure Linux x64 task costs and test inline atomics on emitted C."""

import argparse
import hashlib
import json
import os
import platform
import re
import resource
import shutil
import statistics
import subprocess
import time
from pathlib import Path

ROOT = Path("examples/tasks/main.crs")
CLIENTS = Path("benchmarks/tasks")
COMPILER = Path("build/crust")
COUNTERS = "cycles:u,instructions:u,branches:u,branch-misses:u,context-switches"


def commands(output, name, inline):
    target = output / name
    source = CLIENTS / (name + ".crs")
    args = [COMPILER, ROOT]
    if not inline:
        yield [*args, "-o", target, source]
        return

    # Compile both versions through the same assembler and symbol map.
    code = target.with_suffix(".c")
    symbols = target.with_suffix(".rsp")
    yield [*args, "--emit", "--symbols", symbols, "-o", code, source]
    adapter = target.with_suffix(".s")
    yield ["gcc", "-E", "-P", "-x", "assembler-with-cpp", code, "-o", adapter]
    for binary in (target, target.with_suffix(".inline")):
        if binary != target:
            code = inline_atomics(code, symbols)
        obj = Path(str(binary) + ".o")
        yield [
            "gcc",
            "-std=c99",
            "-pedantic-errors",
            "-O2",
            "-g0",
            "-fstack-clash-protection",
            "-Wno-overlength-strings",
            "-Xassembler",
            adapter,
            "-c",
            code,
            "-o",
            obj,
        ]
        yield ["objcopy", "@" + str(symbols), obj]
        yield ["gcc", "-no-pie", obj, "-latomic", "-pthread", "-o", binary]


def inline_atomics(code, symbols):
    replacements = {
        "load": "(p,o) __atomic_load_n((uintptr_t *)(p),o)",
        "store": "(p,v,o) __atomic_store_n((uintptr_t *)(p),v,o)",
        "exchange": "(p,v,o) __atomic_exchange_n((uintptr_t *)(p),v,o)",
        "fetch_add": "(p,v,o) __atomic_fetch_add((uintptr_t *)(p),v,o)",
        "fetch_sub": "(p,v,o) __atomic_fetch_sub((uintptr_t *)(p),v,o)",
        "compare_exchange": "(p,e,v,o,m) __atomic_compare_exchange_n((uintptr_t *)(p),(uintptr_t *)(e),v,0,o,m)",
    }
    text = code.read_text()
    for op, body in replacements.items():
        (symbol,) = re.findall(r'"(\w+)=__atomic_' + op + r'_8"', symbols.read_text())
        text, count = re.subn(
            rf"^extern .* {symbol}\(.*\);$", f"#define {symbol}{body}", text, flags=re.M
        )
        if count != 1:
            raise ValueError(f"Expected one declaration for {symbol}, found {count}")
    path = code.with_suffix(".inline.c")
    path.write_text(text)
    return path


def cases():
    for width in (1, 4):
        for wait in (0, 1):
            yield ("wait8" if wait else "yield"), "series", width, 2 * (width == 4) + wait, 1000000
        yield "steal", "steal", width, int(width == 4), 512 * 32
    yield "fanin", "fanin", 4, 4, 8192 * 5
    for width in (1, 2, 4, 8):
        yield "join", "join", width, width - 1, 10000
        for mode, count in enumerate([0, 1, 8, 128]):
            yield f"burst{count}", "burst", width, 4 * (width - 1) + mode, 131072 // max(count, 1)


def measure(command):
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    start = time.perf_counter_ns()
    subprocess.run(command, check=True)
    wall = time.perf_counter_ns() - start
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    return {
        "elapsed_ns": wall,
        "user_ns": round((after.ru_utime - before.ru_utime) * 1e9),
        "system_ns": round((after.ru_stime - before.ru_stime) * 1e9),
        "voluntary": after.ru_nvcsw - before.ru_nvcsw,
        "involuntary": after.ru_nivcsw - before.ru_nivcsw,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inline", action="store_true", help="compare GCC atomic builtins")
    parser.add_argument("--tbb", type=Path, help="directory with oneTBB headers and lib/libtbb.so")
    parser.add_argument("--perf", action="store_true", help="record separate perf stat runs")
    parser.add_argument("--trials", type=int, default=11)
    args = parser.parse_args()
    cpus = sorted(os.sched_getaffinity(0))
    if len(cpus) != 8 or args.trials < 1:
        parser.error("Select eight CPUs with taskset and at least one trial")
    output = Path("build") / f"task-profile-{time.time_ns()}"
    output.mkdir()
    print(output, flush=True)
    jobs = list(cases())
    report = {"cpus": cpus, "platform": platform.platform(), "commands": [], "cases": {}}
    for name in sorted({job[1] for job in jobs}):
        for cmd in commands(output, name, args.inline):
            report["commands"].append(list(map(str, cmd)))
            subprocess.run(cmd, check=True)
    paths = [
        COMPILER,
        ROOT,
        Path(shutil.which("gcc")),
        Path("lib/result.crs"),
        Path(__file__),
        *Path("lib/syscall").glob("*.crs"),
        *Path("lib/tasks").glob("*.crs"),
        *CLIENTS.glob("*.crs"),
        *output.iterdir(),
    ]
    if args.tbb:
        group = CLIENTS / "group.cpp"
        library = args.tbb.resolve(strict=True) / "lib"
        binary = output / "burst.tbb"
        cmd = [
            "g++",
            "-std=c++17",
            "-O2",
            "-I",
            args.tbb / "include",
            group,
            "-L",
            library,
            f"-Wl,-rpath,{library}",
            "-ltbb",
            "-pthread",
            "-o",
            binary,
        ]
        report["commands"].append(list(map(str, cmd)))
        subprocess.run(cmd, check=True)
        paths.extend([group, binary, library / "libtbb.so", Path(shutil.which("g++"))])
    report["sha256"] = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
    variants = ["", ".inline"] if args.inline else [""]
    for trial in range(args.trials):
        for label, name, width, count, units in jobs:
            choices = variants + [".tbb"] if args.tbb and name == "burst" else variants
            for suffix in choices if trial % 2 == 0 else reversed(choices):
                key = f"{label}-{width}{suffix}"
                cmd = [str(output / (name + suffix)), *(["x"] * count)]
                row = report["cases"].setdefault(key, {"command": cmd, "units": units, "runs": []})
                row["runs"].append(measure(cmd))
        jobs = jobs[1:] + jobs[:1]
        (output / "samples.json").write_text(json.dumps(report, indent=2))
    print("case                      wall ns     CPU ns   switches/process")
    for key, row in report["cases"].items():
        runs = row["runs"]
        wall = statistics.median(r["elapsed_ns"] for r in runs) / row["units"]
        cpu = statistics.median(r["user_ns"] + r["system_ns"] for r in runs) / row["units"]
        switches = statistics.median(r["voluntary"] for r in runs)
        print(f"{key:24} {wall:8.1f} {cpu:10.1f} {switches:8g}", flush=True)
        if args.perf:
            subprocess.run(
                [
                    "perf",
                    "stat",
                    "-x,",
                    "-e",
                    COUNTERS,
                    "-o",
                    output / (key + ".csv"),
                    "--",
                    *row["command"],
                ],
                check=True,
                timeout=60,
            )


if __name__ == "__main__":
    main()
