#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Measure Linux x64 task costs and compare task atomic providers."""

import argparse
import hashlib
import json
import os
import platform
import resource
import shutil
import statistics
import subprocess
import time
from pathlib import Path

from affinity import run_pinned

ROOT = Path("examples/tasks/main.crs")
CLIENTS = Path("benchmarks/tasks")
COMPILER = Path("build/crust")
COUNTERS = "cycles:u,instructions:u,branches:u,branch-misses:u,context-switches"


def commands(output, name, inline):
    target = output / name
    source = CLIENTS / (name + ".crs")
    args = [COMPILER, ROOT]
    if inline:
        yield [*args, "--backend", "stages/c/package.crs", "c_backend_build", "-o", target, source]
        target = target.with_suffix(".inline")
    yield [*args, "-o", target, source]


def cases():
    for width in (1, 4):
        for wait in (0, 1):
            yield ("wait8" if wait else "yield"), "series", width, 2 * (width == 4) + wait, 1000000
        yield "steal", "steal", width, int(width == 4), 512 * 32
    for width in (1, 4, 8):
        yield "chain", "chain", width, width - 1, 24 * 4096
    for width in (1, 7, 8):
        yield "idle", "idle", width, width - 1, 500000
    yield "remote", "remote", 2, 0, 4000
    yield "remote-delay", "remote", 2, 1, 4000
    yield "fanin", "fanin", 4, 4, 8192 * 5
    for mode, count in enumerate([1, 8, 128]):
        yield f"observe{count}", "worker", 8, mode, 131072 // count
        yield f"compute{count}", "worker", 8, mode + 3, 32768 // count
    yield "pair32-224", "worker", 8, 12, 128
    yield "pair8-248", "worker", 8, 13, 128
    yield "short1024", "worker", 8, 14, 256
    for width in (1, 2, 4, 8):
        yield "join", "join", width, width - 1, 10000
        for mode, count in enumerate([0, 1, 8, 128]):
            yield f"burst{count}", "burst", width, 4 * (width - 1) + mode, 131072 // max(count, 1)


def measure(command, cpus=()):
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    start = time.perf_counter_ns()
    if cpus:
        run_pinned(command, cpus)
    else:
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
    parser.add_argument(
        "--pin-bursts",
        action="store_true",
        help="pin each thread in nonempty bursts to a separate core",
    )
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
    report = {
        "cpus": cpus,
        "pin_bursts": args.pin_bursts,
        "platform": platform.platform(),
        "commands": [],
        "cases": {},
    }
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
        CLIENTS / "affinity.py",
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
            choices = [(suffix, "", 0) for suffix in variants]
            pins = cpus[:width] if args.pin_bursts and name == "worker" else []
            if name == "worker" and count < 6:
                choices.extend((suffix, ".batch", 6) for suffix in variants)
            if name == "burst":
                if label != "burst0":
                    choices.extend((suffix, ".detached", 32) for suffix in variants)
                    choices.extend((suffix, ".batch", 64) for suffix in variants)
                    if args.pin_bursts and width > 1:
                        pins = cpus[:width]
                if args.tbb:
                    choices.append((".tbb", "", 0))
            for suffix, mode, extra in choices if trial % 2 == 0 else reversed(choices):
                key = f"{label}-{width}{suffix}{mode}"
                cmd = [str(output / (name + suffix)), *(["x"] * (count + extra))]
                row = report["cases"].setdefault(key, {"command": cmd, "units": units, "runs": []})
                row["runs"].append(measure(cmd, pins))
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
