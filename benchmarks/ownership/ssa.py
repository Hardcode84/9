#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Compare the checked SSA edits with direct C on one Linux CPU."""

import argparse
import json
import os
import random
import resource
import shutil
import statistics
import subprocess
import time
from pathlib import Path

import measure
import ownership_observers
import ownership_ssa

ROOT = measure.ROOT


def ratios(rows, numerator, denominator, rng, metric):
    values = [row[numerator][metric] / row[denominator][metric] for row in rows]
    draws = sorted(statistics.median(rng.choices(values, k=len(rows))) for _ in range(10000))
    return {"median": statistics.median(values), "ci95": [draws[249], draws[9749]]}


def sample(name, command):
    if name in ("lower", "verify"):
        return measure.run(command)
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    start = time.perf_counter_ns()
    result = subprocess.run(command, cwd=ROOT, capture_output=True, timeout=120, check=True)
    elapsed = time.perf_counter_ns() - start
    if result.stdout or result.stderr:
        raise RuntimeError((command, result))
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    return {
        "process_ns": elapsed,
        "user_ns": round((after.ru_utime - before.ru_utime) * 1e9),
        "system_ns": round((after.ru_stime - before.ru_stime) * 1e9),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=("phi", "observers"), default="phi")
    parser.add_argument("--cpu", type=int, required=True)
    parser.add_argument("--rounds", type=int, default=30)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--llvm", type=Path, required=True)
    args = parser.parse_args()
    case = ownership_ssa if args.case == "phi" else ownership_observers
    folder = case.FOLDER
    client, provider = folder / "client.crs", folder / "provider.crs"
    build = ROOT / "build"
    work = args.work.resolve()
    if args.rounds < 20 or work.exists() or not work.is_relative_to(build):
        parser.error("Use a new directory under build/ and at least 20 rounds")
    os.sched_setaffinity(0, {args.cpu})
    work.mkdir(parents=True)
    rng = random.Random(173)
    compiler = shutil.which("gcc")
    if compiler is None:
        parser.error("GCC must be on PATH")
    gcc = Path(compiler).resolve()
    clang = args.llvm.resolve() / "bin/clang"
    commands, root, target, symbols, interfaces = measure.prepare_application(
        build, work, folder.name, client, provider
    )
    measure.checked(commands["handoff"])
    measure.execute(target, symbols, work, folder.name, False, case.TRACE)
    erasure = [build / "crust-ownership-erasure", "trusted", provider, client]
    measure.checked(erasure)
    control = folder / "control.c"
    binary = work / "control"
    flags = ["-std=c99", "-pedantic-errors"]
    native = [gcc, *flags, "-O2", control, "-o", binary]
    measure.checked(native)
    if measure.checked([binary]).stdout != case.TRACE:
        raise RuntimeError("C control differs from the SSA trace")
    ir = work / "control.ll"
    commands.update(
        {
            "gcc": [gcc, *flags, "-fsyntax-only", control],
            "clang": [clang, *flags, "-fsyntax-only", control],
            "clang_ir": [
                clang,
                *flags,
                "-S",
                "-emit-llvm",
                "-Xclang",
                "-disable-llvm-passes",
                control,
                "-o",
                ir,
            ],
            "crust_native": [work / f"{folder.name}-O2", "repeat"],
            "c_native": [binary, "repeat"],
        }
    )
    driver = build / "ownership-cost"
    for policy in ("lower", "verify"):
        commands[policy] = [driver, policy, "trusted", provider, client]
    memory = {}
    for name, cmd in commands.items():
        usage = work / f"{name}.usage"
        sample(name, ["/usr/bin/time", "-o", usage, "-f", "%M", *cmd])
        peak = int(usage.read_text())
        memory[name] = peak or None
        if not peak:
            print(f"{name} peak RSS unavailable (/usr/bin/time returned zero)")
    if "define " not in ir.read_text() or "@main(" not in ir.read_text():
        raise RuntimeError("Missing C control in LLVM output")
    inputs = [
        Path(__file__),
        Path(__file__).with_name("measure.py"),
        Path(case.__file__),
        ROOT / "tests/ownership_support.py",
        client,
        provider,
        control,
        root,
        *interfaces,
        driver,
        gcc,
        clang,
        build / "crust",
        build / "crust-ownership-erasure",
        build / "crust-ownership-library.so",
        build / "crust-c-library.so",
        binary,
        work / f"{folder.name}-O2",
        target,
        symbols,
        ir,
    ]
    hashes = {str(p): measure.digest(p) for p in inputs}
    rows = []
    for _ in range(args.rounds):
        names = list(commands)
        rng.shuffle(names)
        rows.append({name: sample(name, commands[name]) for name in names})
        for output in (target, symbols, ir):
            if measure.digest(output) != hashes[str(output)]:
                raise RuntimeError(f"Unstable handoff output: {output}")
    if any(measure.digest(p) != hashes[str(p)] for p in inputs):
        raise RuntimeError("Benchmark input changed")
    medians = {name: statistics.median(r[name]["process_ns"] for r in rows) for name in commands}
    fastest = min(("gcc", "clang"), key=medians.get)
    comparisons = {
        f"check/{fastest}": ratios(rows, "check", fastest, rng, "process_ns"),
        "handoff/clang_ir": ratios(rows, "handoff", "clang_ir", rng, "process_ns"),
        "crust_native/c_native": ratios(rows, "crust_native", "c_native", rng, "process_ns"),
        "verify/lower": ratios(rows, "verify", "lower", rng, "frontend_ns"),
    }
    report = {
        "case": args.case,
        "scope": "Single CPU. Fresh compiled roots and complete handoff. Separate verification driver and native processes. No target GCC or linking inside frontend times.",
        "build": "make all build/ownership-cost build/crust-ownership-erasure",
        "revision": measure.checked(["git", "rev-parse", "HEAD"]).stdout.decode().strip(),
        "cpu": args.cpu,
        "commands": commands,
        "hashes": hashes,
        "samples": rows,
        "erasure": erasure,
        "control_build": native,
        "output": case.TRACE.decode(),
        "tool_versions": {
            str(cc): measure.checked([cc, "--version"]).stdout.decode() for cc in (gcc, clang)
        },
        "build_flags": measure.checked(
            ["make", "-s", "ownership-benchmark-config"]
        ).stdout.decode(),
        "median_process_ns": medians,
        "peak_rss_kib": memory,
        "total_cpu_ns": {
            name: sum(r[name]["user_ns"] + r[name]["system_ns"] for r in rows) for name in commands
        },
        "ratios": comparisons,
        "verified_phase_ns": {
            key: statistics.median(r["verify"][key] for r in rows)
            for key in ("read_ns", "lower_ns", "check_ns", "emit_ns", "frontend_ns")
        },
    }
    (work / "report.json").write_text(json.dumps(report, indent=2, default=str) + "\n")
    print(medians, comparisons, report["verified_phase_ns"], sep="\n")


if __name__ == "__main__":
    main()
