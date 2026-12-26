#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Time the yields and completed waits of one serial task."""

import hashlib
import json
import os
import shutil
import statistics
import subprocess
import time
from pathlib import Path


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    directory = Path("build") / f"task-bench-{time.time_ns()}"
    directory.mkdir()
    ext = ".exe" if os.name == "nt" else ""
    compiler = Path("build") / ("crust" + ext)
    inputs = [
        compiler,
        Path(shutil.which("gcc")),
        *Path("lib/syscall").glob("*.crs"),
        *Path("lib/tasks").glob("*.*"),
        Path("lib/result.crs"),
        Path("examples/tasks/main.crs"),
    ]
    commands = []
    for case in ["steal", "series"]:
        source = Path("benchmarks/tasks") / f"{case}.crs"
        target = directory / (case + ext)
        args = [str(compiler), "examples/tasks/main.crs", "-o", str(target), str(source)]
        commands.append(args)
        subprocess.run(args, check=True)
        inputs.extend([source, target])
    steal = str(directory / ("steal" + ext))
    for args in [[steal], [steal, "four"]]:
        commands.append(args)
        subprocess.run(args, check=True)
    labels = ["yield-1", "wait-1", "yield-4", "wait-4"]
    samples = {label: [] for label in labels}
    for trial in range(11):
        for i in range(4):
            mode = (i + trial) % 4
            args = [str(target)] + ["x"] * mode
            commands.append(args)
            start = time.perf_counter_ns()
            subprocess.run(args, check=True)
            samples[labels[mode]].append(time.perf_counter_ns() - start)
    report = directory / "samples.json"
    report.write_text(
        json.dumps(
            {
                "sha256": {str(p): digest(p) for p in inputs if p.is_file()},
                "commands": commands,
                "process_ns": samples,
            },
            indent=2,
        )
    )
    print(report)
    for name, times in samples.items():
        print(f"{name} {statistics.median(times)/1_000_000:.1f} ns per step")


if __name__ == "__main__":
    main()
