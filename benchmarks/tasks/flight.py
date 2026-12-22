#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Compare two Apsides scheduling builds on the same eight Linux CPUs."""

import argparse
import hashlib
import os
import resource
import subprocess
import time
from pathlib import Path


def measure(binary, cpus):
    digest = hashlib.sha256(binary.read_bytes()).hexdigest()
    print(f"{binary} {digest}", flush=True)
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    with subprocess.Popen([binary, "--test"]) as child:
        try:
            # The replay starts one pool and keeps its threads until shutdown.
            tasks = Path(f"/proc/{child.pid}/task")
            deadline = time.monotonic() + 10
            while child.poll() is None and time.monotonic() < deadline:
                threads = sorted(int(entry.name) for entry in tasks.iterdir())
                if len(threads) == len(cpus):
                    workers = [tid for tid in threads if tid != child.pid]
                    for tid, cpu in zip([child.pid, *workers], cpus, strict=True):
                        os.sched_setaffinity(tid, {cpu})
                    break
                time.sleep(0.001)
            else:
                raise RuntimeError("The replay did not start seven worker threads")
            if child.wait(timeout=120):
                raise subprocess.CalledProcessError(child.returncode, child.args)
        finally:
            if child.poll() is None:
                child.kill()
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    print(f"User CPU {after.ru_utime - before.ru_utime:.3f} s")
    print(f"System CPU {after.ru_stime - before.ru_stime:.3f} s")
    print(f"Voluntary context switches {after.ru_nvcsw - before.ru_nvcsw}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    args = parser.parse_args()
    cpus = sorted(os.sched_getaffinity(0))
    if len(cpus) != 8:
        parser.error("Select eight CPUs with taskset")
    for binary in (args.baseline, args.candidate, args.candidate, args.baseline):
        measure(binary.resolve(strict=True), cpus)


if __name__ == "__main__":
    main()
