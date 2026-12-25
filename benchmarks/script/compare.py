#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Compare two Linux script builds with the same integration workload."""

import argparse
import hashlib
import os
import platform
import statistics
import subprocess
import tempfile
from pathlib import Path


def sample(executable, log):
    text = subprocess.check_output([executable], text=True)
    log.write_text(text)
    module, update, poll = (line.split() for line in text.splitlines()[:3])
    if module[0] != "ns/module" or update[3] != "JIT" or poll[3] != "poll":
        raise ValueError(f"unexpected benchmark output in {log}")
    return tuple(map(float, (module[4], module[6], module[8], update[-1], poll[-1])))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    report = Path(tempfile.mkdtemp(dir="build", prefix="script-"))
    print(report, flush=True)
    source = Path("tests/script/integrate.crs")
    builds = [args.baseline, args.candidate]
    executables = [root / "script-test-integration" for root in builds]
    with (report / "inputs.txt").open("w") as log:
        print(platform.platform(), sorted(os.sched_getaffinity(0)), file=log)
        for path in [source, Path(__file__), *executables]:
            print(hashlib.sha256(path.read_bytes()).hexdigest(), path, file=log)
        for root in builds:
            trace = root / "script-test-trace"
            print(hashlib.sha256(trace.read_bytes()).hexdigest(), trace, file=log)
            data = subprocess.check_output([trace, source])
            print(root, int(data.split(maxsplit=1)[0]), "code bytes", file=log)
    samples = [[], []]
    for i in range(14):
        for j in (i % 2, 1 - i % 2):
            values = sample(executables[j], report / f"{i}-{j}.txt")
            if i:
                samples[j].append(values)
    names = ("frontend and lifecycle", "emission", "publication", "update", "update with poll")
    print("nanoseconds                     baseline  candidate")
    for name, old, new in zip(
        names, zip(*samples[0], strict=True), zip(*samples[1], strict=True), strict=True
    ):
        print(f"{name:30} {statistics.median(old):9.3f} {statistics.median(new):10.3f}")


if __name__ == "__main__":
    main()
