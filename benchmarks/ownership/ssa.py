#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Compare the checked PHI edit with direct C on one Linux CPU."""

import argparse
import json
import os
import random
import shutil
import statistics
import subprocess
import time
from pathlib import Path

from measure import ROOT, checked, digest, execute, prepare_application, run
from ownership_ssa import CLIENT, PROVIDER, SSA, TRACE


def ratios(rows, numerator, denominator, rng, metric):
    values = [row[numerator][metric] / row[denominator][metric] for row in rows]
    draws = sorted(statistics.median(rng.choices(values, k=len(rows))) for _ in range(10000))
    return {"median": statistics.median(values), "ci95": [draws[249], draws[9749]]}


def sample(name, command):
    if name in ("lower", "verify"):
        return run(command)
    start = time.perf_counter_ns()
    result = subprocess.run(command, cwd=ROOT, capture_output=True, timeout=120, check=True)
    elapsed = time.perf_counter_ns() - start
    if result.stdout or result.stderr:
        raise RuntimeError((command, result))
    return {"process_ns": elapsed}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cpu", type=int, required=True)
    parser.add_argument("--rounds", type=int, default=30)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--llvm", type=Path, required=True)
    args = parser.parse_args()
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
    commands, root, target, symbols, interfaces = prepare_application(
        build, work, "ssa", CLIENT, PROVIDER
    )
    checked(commands["handoff"])
    execute(target, symbols, work, "ssa", False, TRACE)
    erasure = [build / "crust-ownership-erasure", "trusted", PROVIDER, CLIENT]
    checked(erasure)
    control = SSA / "control.c"
    binary = work / "control"
    flags = ["-std=c99", "-pedantic-errors"]
    native = [gcc, *flags, "-O2", control, "-o", binary]
    checked(native)
    if checked([binary]).stdout != TRACE:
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
            "crust_native": [work / "ssa-O2", "repeat"],
            "c_native": [binary, "repeat"],
        }
    )
    driver = build / "ownership-cost"
    for policy in ("lower", "verify"):
        commands[policy] = [driver, policy, "trusted", PROVIDER, CLIENT]
    for name, cmd in commands.items():
        sample(name, cmd)
    if "define " not in ir.read_text() or "@main(" not in ir.read_text():
        raise RuntimeError("Missing C control in LLVM output")
    inputs = [
        Path(__file__),
        Path(__file__).with_name("measure.py"),
        ROOT / "tests/ownership_ssa.py",
        ROOT / "tests/ownership_support.py",
        CLIENT,
        PROVIDER,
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
        work / "ssa-O2",
        target,
        symbols,
        ir,
    ]
    hashes = {str(p): digest(p) for p in inputs}
    rows = []
    for _ in range(args.rounds):
        names = list(commands)
        rng.shuffle(names)
        rows.append({name: sample(name, commands[name]) for name in names})
        for output in (target, symbols, ir):
            if digest(output) != hashes[str(output)]:
                raise RuntimeError(f"Unstable handoff output: {output}")
    if any(digest(p) != hashes[str(p)] for p in inputs):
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
        "scope": "Single CPU. Fresh compiled roots and complete handoff. Separate verification driver and native processes. No target GCC or linking inside frontend times.",
        "build": "make all build/ownership-cost build/crust-ownership-erasure",
        "revision": checked(["git", "rev-parse", "HEAD"]).stdout.decode().strip(),
        "cpu": args.cpu,
        "commands": commands,
        "hashes": hashes,
        "samples": rows,
        "erasure": erasure,
        "control_build": native,
        "output": TRACE.decode(),
        "tool_versions": {
            str(cc): checked([cc, "--version"]).stdout.decode() for cc in (gcc, clang)
        },
        "build_flags": checked(["make", "-s", "ownership-benchmark-config"]).stdout.decode(),
        "median_process_ns": medians,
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
