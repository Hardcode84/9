#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Measure warm Linux C stage preparation on the intrusive-list program."""

import argparse
import hashlib
import itertools
import json
import os
import random
import shutil
import statistics
import struct
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CLOCK = """
record WarmClock { seconds:i64; nanos:i64; }
extern fn warm_clock(id:i32, stamp:*WarmClock)->i32="clock_gettime";
fn warm_mark(tag:i64)->unit {
    var stamp:WarmClock=uninit;
    if warm_clock(1i32,&stamp)!=0i32 {trap;}
    var pair:[i64;2]=make [i64;2]{tag,stamp.seconds*1000000000i64+stamp.nanos};
    if crust0_host_write_stream(2u32,&pair as *u8,sizeof([i64;2]))!=0i32 {trap;}
}
"""

CONTROL = """
warm_mark(3i64);
var empty:CacheInputs=make CacheInputs {items:null(**CrustSource), count:0usize, capacity:0usize};
var paths:[*u8;4]=make [*u8;4]{"/dev/null","/dev/null","/dev/null","/dev/null"};
if !cache_tools(run->context,&empty,&paths[0usize],4usize,stages->directory) {return 1i32;};
if !cache_tools(run->context,&empty,&paths[0usize],1usize,stages->directory) {return 1i32;};
if !cache_tools(run->context,&empty,&paths[0usize],1usize,stages->directory) {return 1i32;};
warm_mark(11i64);
"""


def edit(path, anchor, replacement):
    text = path.read_text()
    if text.count(anchor) != 1:
        raise RuntimeError(f"Check the timing boundary in {path} at {anchor!r}")
    path.write_text(text.replace(anchor, replacement))


def instrument(work):
    stages = work / "stages"
    root = work / "examples/intrusive/raw-main.crs"
    edit(root, "if !application_setup", CLOCK + "warm_mark(1i64);\nif !application_setup")
    edit(root, "var stages:", "warm_mark(2i64);\nvar stages:")
    edit(root, "var backend:", CONTROL + "var backend:")
    edit(
        stages / "c/build.crs",
        "    return status_value;",
        "    warm_mark(4i64); return status_value;",
    )
    cache = stages / "cache/artifact_linux.crs"
    edit(cache, "    if !cache_manifest(", "    warm_mark(5i64); if !cache_manifest(")
    edit(cache, "    var key:", "    warm_mark(6i64); var key:")
    library = stages / "build/library.crs"
    edit(
        library,
        "    stage_init(&package, root, base);",
        "    warm_mark(12i64); stage_init(&package, root, base);",
    )
    edit(
        library,
        "    if !stage_artifact(session, &package, true, &artifact)",
        "    warm_mark(13i64); if !stage_artifact(session, &package, true, &artifact)",
    )
    edit(
        library,
        "    var library: *u8 = crust_run_open(root, artifact.path);",
        "    warm_mark(7i64); if !artifact.hit {warm_mark(8i64);}\n"
        "    var library: *u8 = crust_run_open(root, artifact.path);",
    )
    linux = stages / "cache/linux.crs"
    edit(
        linux,
        "    if !cache_tool(context, &arguments[0usize], scratch)",
        "    warm_mark(9i64); if !cache_tool(context, &arguments[0usize], scratch)",
    )
    edit(
        linux,
        "    var source: CrustSource = uninit;",
        "    warm_mark(10i64); var source: CrustSource = uninit;",
    )


def phases(data, cold):
    events = list(struct.iter_unpack("<qq", data))
    expected = [1, 2, 9, 10, 12, 13, 5, 6] + [9, 10] * 2 + [7]
    if cold:
        expected.append(8)
    expected += [3] + [9, 10] * 3 + [11, 4]
    if [tag for tag, _ in events] != expected:
        raise RuntimeError(f"Unexpected cache state or timing events (cold={cold}): {events}")
    times = dict(events)
    tools = [end - start for (tag, start), (_, end) in itertools.pairwise(events) if tag == 9]
    return {
        "setup": times[2] - times[1],
        "capture_and_tools": times[12] - times[2],
        "package": times[13] - times[12],
        "prepare_manifest": times[5] - times[13],
        "manifest_write": times[6] - times[5],
        "load_bind": times[3] - times[7],
        "lookup_verify_cleanup": times[7] - times[6],
        "target": times[4] - times[11],
        "digest_processes": sum(tools[:3]),
        "empty_processes": sum(tools[3:]),
        **dict(zip(("bootstrap_tools", "manifest", "artifact"), tools[:3], strict=True)),
    }


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def snapshot(work):
    files = {}
    for cache in work.glob("*/build/stage-cache"):
        entries = list(cache.iterdir())
        if not entries:
            raise RuntimeError(f"No stage artifacts in {cache}")
        for entry in entries:
            artifact = entry / "artifact"
            checksum = digest(artifact)
            if checksum != (entry / "checksum").read_text():
                raise RuntimeError(f"Incorrect checksum in {entry}")
            info = artifact.stat()
            files[str(artifact)] = (info.st_ino, info.st_mtime_ns, checksum)
    return files


def prepare(work, build, candidate):
    commands = {"driver": [build / "crust-c", ROOT / "examples/intrusive/raw.crs"]}
    sources = {"root": (ROOT, build), "diag": (ROOT, build)}
    if candidate:
        sources["test"] = (candidate, candidate / "build")
    for name, (source, tools) in sources.items():
        folder = work / name
        for part in ("stages", "api", "lib"):
            shutil.copytree(source / part, folder / part)
        example = folder / "examples/intrusive"
        shutil.copytree(ROOT / "examples/intrusive", example)
        (folder / "build").mkdir()
        commands[name] = [tools / "crust", example / "raw-main.crs"]
        if name != "diag":
            commands[name + "_checked"] = [
                tools / "crust",
                example / "main.crs",
                example / "program.crs",
            ]
    instrument(work / "diag")
    for name, cmd in commands.items():
        cmd.extend(["--emit", "-o", work / (name + ".c"), "--symbols", work / (name + ".rsp")])
    return commands


def sample(name, cmd, cold):
    outputs = [cmd[-3], cmd[-1]]
    for path in outputs:
        path.unlink(missing_ok=True)
    # A subprocess timeout can add a polling sleep to these short measurements.
    start = time.monotonic_ns()
    result = subprocess.run(cmd, capture_output=True)
    elapsed = time.monotonic_ns() - start
    if result.returncode or result.stdout or (name != "diag" and result.stderr):
        raise RuntimeError((cmd, result))
    measured = phases(result.stderr, cold) if name == "diag" else {name: elapsed}
    return measured, [digest(p) for p in outputs]


def difference(rows, left, right):
    rng = random.Random(277)
    deltas = [r[left] - r[right] for r in rows]
    draws = sorted(statistics.median(rng.choices(deltas, k=len(rows))) for _ in range(10000))
    return dict(median_ns=statistics.median(deltas), ci95_ns=[draws[249], draws[9749]])


def run(work, build, rounds, candidate):
    commands = prepare(work, build, candidate)
    inputs = {cmd[0] for cmd in commands.values()}
    inputs.add(Path(__file__))
    inputs.add(ROOT / "examples/intrusive/raw.crs")
    inputs.update(work.rglob("*.crs"))
    inputs.update(Path("/usr/bin") / p for p in ("gcc", "as", "objcopy", "ld", "sha256sum"))
    hashes = {str(p): digest(p) for p in sorted(inputs)}
    expected = {}
    for name, cmd in commands.items():
        _, actual = sample(name, cmd, True)
        case = "checked" if name.endswith("_checked") else "raw"
        if expected.setdefault(case, actual) != actual:
            raise RuntimeError(f"Output mismatch in {name}")
    cache = snapshot(work)
    rng = random.Random(277)
    rows = []
    for _ in range(rounds):
        row = {}
        for name in rng.sample(list(commands), len(commands)):
            measured, actual = sample(name, commands[name], False)
            case = "checked" if name.endswith("_checked") else "raw"
            if expected[case] != actual:
                raise RuntimeError(f"Output changed in {name}")
            row.update(measured)
        if snapshot(work) != cache:
            raise RuntimeError("Stage cache changed during timing")
        rows.append(row)
    if hashes != {str(p): digest(p) for p in inputs}:
        raise RuntimeError("Benchmark input changed")
    paired = {
        "root_minus_driver": difference(rows, "root", "driver"),
        "digest_minus_empty": difference(rows, "digest_processes", "empty_processes"),
    }
    if candidate:
        for suffix in ("", "_checked"):
            paired["saving" + suffix] = difference(rows, "root" + suffix, "test" + suffix)
    return dict(
        commands=commands,
        hashes=hashes,
        output=expected,
        cache=cache,
        samples_ns=rows,
        median_ns={k: statistics.median(r[k] for r in rows) for k in rows[0]},
        paired=paired,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=ROOT / "build")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--candidate", type=Path, help="Compare with a second checkout built with make all"
    )
    parser.add_argument("--rounds", type=int, default=30)
    parser.add_argument("--cpu", type=int, required=True)
    args = parser.parse_args()
    work = args.output.resolve()
    if args.rounds < 20 or not work.is_relative_to(ROOT / "build") or work.exists():
        parser.error("Use a new directory under build/ and at least 20 rounds")
    os.sched_setaffinity(0, {args.cpu})
    work.mkdir(parents=True)
    report = run(
        work,
        args.build.resolve(),
        args.rounds,
        args.candidate.resolve() if args.candidate else None,
    )
    report["cpu"] = args.cpu
    report["revision"] = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
    ).strip()
    (work / "report.json").write_text(json.dumps(report, indent=2, default=str) + "\n")
    print(report["median_ns"])
    print(report["paired"])


if __name__ == "__main__":
    main()
