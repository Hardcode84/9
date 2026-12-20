#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Compare the ownership bootstrap for two applications sharing a stage cache."""

import argparse
import hashlib
import json
import os
import shutil
import statistics
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SEED = ROOT / "build/crust"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def measure(source, work):
    work.mkdir()
    for part in ("api", "stages", "lib", "examples"):
        shutil.copytree(source / part, work / part)
    (work / "build").mkdir()
    cache = work / "build/stage-cache"
    report = {"inputs": {str(p.relative_to(work)): digest(p) for p in work.rglob("*.crs")}}
    for app, program in (("ownership-basics", "last-use"), ("ownership-index", "program")):
        folder = work / "examples" / app
        code, symbols = work / (app + ".c"), work / (app + ".rsp")
        command = [
            SEED,
            folder / "main.crs",
            "--emit",
            "-o",
            code,
            "--symbols",
            symbols,
            folder / (program + ".crs"),
        ]
        before = set(cache.glob("*/artifact"))
        times = []
        for i in range(11):
            code.unlink(missing_ok=True)
            symbols.unlink(missing_ok=True)
            start = time.monotonic_ns()
            subprocess.run(command, check=True)
            times.append(time.monotonic_ns() - start)
            hashes = [digest(code), digest(symbols)]
            if i == 0:
                expected = hashes
                artifacts = {
                    p.parent.name: digest(p) for p in cache.glob("*/artifact") if p not in before
                }
            elif hashes != expected:
                raise RuntimeError(f"Output changed on a warm run of {app}")
        report[app] = {
            "command": list(map(str, command)),
            "new_artifacts": artifacts,
            "output": expected,
            "first_ns": times[0],
            "warm_ns": times[1:],
        }
        print(work.name, app, len(artifacts), times[0], statistics.median(times[1:]), flush=True)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True)
    report = {
        "seed": digest(SEED),
        "cpus": sorted(os.sched_getaffinity(0)),
        "tools": {name: digest(Path("/usr/bin") / name) for name in ("gcc", "as", "ld", "objcopy")},
        "before": measure(args.before, output / "before"),
        "after": measure(ROOT, output / "after"),
    }
    (output / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    for app in ("ownership-basics", "ownership-index"):
        if report["before"][app]["output"] != report["after"][app]["output"]:
            raise RuntimeError(f"Generated code or symbols differ for {app}")
    if not report["after"]["ownership-basics"]["new_artifacts"]:
        raise RuntimeError("The first root created no stage artifacts")
    if report["after"]["ownership-index"]["new_artifacts"]:
        raise RuntimeError("The second root created stage artifacts")


if __name__ == "__main__":
    main()
