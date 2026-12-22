#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Measure CPU time while eight threads wait for a task lock."""

import argparse
import ctypes
import threading
import time
from concurrent.futures import ThreadPoolExecutor


def measure(path):
    lib = ctypes.CDLL(path)
    for fn in (lib.ts_lock, lib.ts_unlock):
        fn.argtypes = [ctypes.POINTER(ctypes.c_size_t)]
        fn.restype = None
    lock = ctypes.c_size_t()
    start = threading.Barrier(9, timeout=30)

    def contend():
        start.wait()
        lib.ts_lock(lock)
        lib.ts_unlock(lock)

    with ThreadPoolExecutor(max_workers=8) as pool:
        lib.ts_lock(lock)
        workers = [pool.submit(contend) for _ in range(8)]
        cpu = time.process_time_ns()
        wall = time.monotonic_ns()
        start.wait()
        time.sleep(0.1)
        wall = time.monotonic_ns() - wall
        cpu = time.process_time_ns() - cpu
        lib.ts_unlock(lock)
        for worker in workers:
            worker.result()
    print(f"{path} wall {wall / 1e6:.3f} ms, CPU {cpu / 1e6:.3f} ms")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("libraries", nargs="+")
    for library in parser.parse_args().libraries:
        measure(library)
