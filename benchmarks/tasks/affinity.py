# SPDX-License-Identifier: Apache-2.0
"""Run a Linux task benchmark with one CPU per participant."""

import os
import subprocess
import time
from pathlib import Path


def run_pinned(command, cpus, timeout=None):
    with subprocess.Popen(command) as process:
        try:
            tasks = Path(f"/proc/{process.pid}/task")
            deadline = time.monotonic() + 10
            while process.poll() is None and time.monotonic() < deadline:
                workers = sorted(
                    int(entry.name) for entry in tasks.iterdir() if int(entry.name) != process.pid
                )
                threads = [process.pid, *workers]
                if len(threads) == len(cpus):
                    for tid, cpu in zip(threads, cpus, strict=True):
                        os.sched_setaffinity(tid, {cpu})
                    break
                time.sleep(0.0001)
            else:
                raise RuntimeError(f"Could not pin all {len(cpus)} participants in {command[0]}")
            # A timed wait polls with a delay that can exceed the burst duration.
            if process.wait(timeout=timeout):
                raise subprocess.CalledProcessError(process.returncode, command)
        finally:
            if process.poll() is None:
                process.kill()
