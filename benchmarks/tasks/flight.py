#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Compare two Apsides scheduling builds on the same Linux CPUs."""

import argparse
import hashlib
import os
import resource
from pathlib import Path

from affinity import run_pinned


def measure(binary, cpus):
    digest = hashlib.sha256(binary.read_bytes()).hexdigest()
    print(f"{binary} {digest}", flush=True)
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    run_pinned([binary, "--test"], cpus, timeout=120)
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    print(f"User CPU {after.ru_utime - before.ru_utime:.3f} s")
    print(f"System CPU {after.ru_stime - before.ru_stime:.3f} s")
    print(f"Voluntary context switches {after.ru_nvcsw - before.ru_nvcsw}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument(
        "--interleave", action="store_true", help="alternate the two CPU list halves"
    )
    args = parser.parse_args()
    cpus = sorted(os.sched_getaffinity(0))
    if len(cpus) not in (8, 16):
        parser.error("Select eight or sixteen CPUs with taskset")
    if args.interleave:
        half = len(cpus) // 2
        cpus = [cpu for pair in zip(cpus[:half], cpus[half:], strict=True) for cpu in pair]
    print("Participant CPUs", *cpus, flush=True)
    for binary in (args.baseline, args.candidate, args.candidate, args.baseline):
        measure(binary.resolve(strict=True), cpus)


if __name__ == "__main__":
    main()
