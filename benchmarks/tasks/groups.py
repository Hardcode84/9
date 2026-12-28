#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Compare Crust batches and oneTBB task groups as callback work increases."""

import argparse
import hashlib
import json
import os
import resource
import statistics
import subprocess
import time
from pathlib import Path

CLIENTS = Path(__file__).parent
ITEMS = 524288
SIZES = (8, 16, 32, 64, 128)
MAX_WIDTH = 8
COMPILER = Path("build/crust")


def edit(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f"Expected one occurrence of {old!r} in the benchmark client")
    return text.replace(old, new)


def clients(output, iterations):
    # Specialize the two profile clients in the output directory. Keep the
    # empty callbacks intact so they have no counter or work-selection branch.
    burst = (CLIENTS / "burst.crs").read_text()
    group = (CLIENTS / "group.cpp").read_text()
    burst = edit(
        burst,
        "0usize,\n        1usize,\n        8usize,\n        128usize",
        ",\n        ".join(f"{size}usize" for size in SIZES),
    )
    group = edit(group, "{0, 1, 8, 128}", "{" + ", ".join(map(str, SIZES)) + "}")
    burst = edit(burst, "131072usize", f"{ITEMS}usize")
    group = edit(group, "131072 /", f"{ITEMS} /")
    if iterations:
        burst = edit(burst, "mut batch, i, empty_step", "mut batch, i + 1usize, empty_step")
        burst = edit(
            burst,
            "return done();",
            f"""var j: usize = 0usize;
    while j < {iterations}usize {{
        state = (state ^ (state >> 13usize)) * 1099511628211usize;
        j = j + 1usize;
    }}
    if state == 0usize {{ trap; }}
    return done();""",
        )
        group = edit(group, "#include <cstddef>", "#include <cstddef>\n#include <cstdlib>")
        group = edit(
            group,
            "(void)i;",
            f"""
                std::size_t x = i + 1;
                for (std::size_t j = 0; j < {iterations}; ++j)
                    x = (x ^ (x >> 13)) * 1099511628211ULL;
                if (!x) std::abort();
            """,
        )
    source = output / f"burst-{iterations}.crs"
    cpp = output / f"group-{iterations}.cpp"
    source.write_text(burst)
    cpp.write_text(group)
    return source, cpp


def build(output, iterations, include, library, report):
    source, cpp = clients(output, iterations)
    crust = output / f"crust-{iterations}"
    tbb = output / f"tbb-{iterations}"
    for command in [
        [
            COMPILER,
            "examples/tasks/main.crs",
            "--backend",
            "lib/tasks/llvm-package.crs",
            "tasks_llvm_build",
            "--cflag=-O3",
            "-o",
            crust,
            source,
        ],
        [
            "g++",
            "-std=c++17",
            "-O3",
            "-I",
            include,
            cpp,
            "-L",
            library,
            "-ltbb",
            "-pthread",
            "-o",
            tbb,
        ],
    ]:
        report["commands"].append(list(map(str, command)))
        subprocess.run(command, check=True)
    return crust, tbb


def measure(binary, library, width, count):
    env = os.environ.copy()
    if library:
        env["LD_LIBRARY_PATH"] = str(library)
    extra = len(SIZES) * (width - 1) + SIZES.index(count)
    if library is None:
        extra += 2 * MAX_WIDTH * len(SIZES)
    command = [binary] + ["x"] * extra
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    start = time.perf_counter_ns()
    subprocess.run(command, check=True, env=env)
    wall = time.perf_counter_ns() - start
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    cpu = after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime
    return dict(
        elapsed_ns=wall, cpu_ns=round(cpu * 1e9), voluntary=after.ru_nvcsw - before.ru_nvcsw
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--include", type=Path, required=True, help="directory with oneapi/tbb")
    parser.add_argument("--library", type=Path, required=True, help="directory with libtbb.so")
    parser.add_argument(
        "--alternate", type=Path, help="directory with a second build of the same version"
    )
    parser.add_argument("--trials", type=int, default=8)
    args = parser.parse_args()
    cpus = sorted(os.sched_getaffinity(0))
    if not 1 <= len(cpus) <= MAX_WIDTH or args.trials < 1:
        parser.error("Select one to eight CPUs with taskset and at least one trial")
    libraries = {"tbb": args.library.resolve(strict=True)}
    if args.alternate:
        libraries["alternate"] = args.alternate.resolve(strict=True)
    output = Path("build") / f"task-groups-{time.time_ns()}"
    output.mkdir()
    print(output, flush=True)
    report = dict(
        cpus=cpus,
        items=ITEMS,
        commands=[],
        libraries={k: str(v) for k, v in libraries.items()},
        cases={},
    )
    files = [COMPILER, Path(__file__), *Path("lib/tasks").glob("*.crs")]
    for lib in libraries.values():
        files.append(lib / "libtbb.so.12")
    for iterations in (0, 32, 128, 512, 2048):
        crust, tbb = build(output, iterations, args.include, libraries["tbb"], report)
        for label, library in libraries.items():
            env = dict(os.environ, LD_LIBRARY_PATH=str(library))
            linked = subprocess.check_output(["ldd", tbb], env=env, text=True)
            if f"libtbb.so.12 => {library}/libtbb.so.12 " not in linked:
                raise RuntimeError(f"Unexpected {label} library\n{linked}")
        modes = [("crust", crust, None), *((k, tbb, v) for k, v in libraries.items())]
        for count in SIZES:
            runs = {label: [] for label, _, _ in modes}
            for trial in range(args.trials):
                for label, binary, library in modes[:: 1 if trial % 2 == 0 else -1]:
                    runs[label].append(measure(binary, library, len(cpus), count))
            report["cases"][f"{count}-{iterations}"] = runs
            for label, samples in runs.items():
                ns = statistics.median(s["elapsed_ns"] for s in samples) / (ITEMS // count)
                print(
                    f"{count:3} tasks {iterations:4} iterations {label:10} {ns:10.1f} ns/group",
                    flush=True,
                )
    report["sha256"] = {
        str(f): hashlib.sha256(f.read_bytes()).hexdigest() for f in [*files, *output.iterdir()]
    }
    (output / "samples.json").write_text(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
