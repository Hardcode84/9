#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Compare script snapshot providers on Linux or Windows x86-64."""

import hashlib
import os
import platform
import shutil
import statistics
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
WINDOWS = os.name == "nt"
BUILD = Path(os.environ.get("BUILD", "build"))
EXE = ".exe" if WINDOWS else ""
WORKER = HERE / ("snapshot_windows.c" if WINDOWS else "snapshot_linux.c")
VARIANTS = ["full"] if WINDOWS else ["full", "probe"]


def replace(path, old, new):
    source = path.read_text()
    if source.count(old) != 1:
        raise ValueError(f"{path}: expected one occurrence of {old!r}")
    path.write_text(source.replace(old, new))


def instrument(stage):
    shutil.copyfile(HERE / "pages.crs", stage / "pages_all.crs")
    instance = stage / "instance.crs"
    replace(
        instance,
        "sj_move(&v -> data[off], data, n);",
        "sj_move(&v -> data[off], data, n); bench_mark(v -> data, off, n);",
    )
    replace(
        stage / "run.crs",
        "s -> row = &s -> slots[3usize];",
        "bench_mark(s -> view.data, top, callee -> bytes); s -> row = &s -> slots[3usize];",
    )
    replace(
        stage / "restore.crs",
        "r.left = r.left - (sizeof(usize) + n);",
        "bench_mark(v -> data, off, n); r.left = r.left - (sizeof(usize) + n);",
    )
    replace(
        stage / "x64.crs",
        "sj_store8(p, dst);\n    }",
        "sj_store8(p, dst);\n    }\n    bench_store(p);",
    )
    for file, line in [
        ("lower", "fn sj_call(p: *ScriptBuilder, dst: usize, e: *CrustExpr) -> unit {"),
        (
            "aggregate",
            "fn sj_arena_copy(p: *ScriptBuilder, store: bool, slot: u32, width: u32) -> unit {",
        ),
    ]:
        replace(
            stage / f"{file}.crs",
            line,
            line + "\n    if bench_bitmap() { "
            'script_reject(p, 0usize, "bitmap experiment requires scalar leaf functions"); return; }',
        )


def build(root):
    stage = root / "stages/script"
    shutil.copytree("stages/script", stage)
    shutil.copytree("api", root / "api")
    package = stage / "package.crs"
    replace(
        package, 'stage_source(stage, "pages_mapped.crs");', 'stage_source(stage, "pages_all.crs");'
    )
    replace(package, 'stage_source(stage, stage_provider(stage -> root, "pages_", ".crs"));', "")
    with (root / "commands").open("w") as log:

        def run(*cmd):
            print(*cmd, file=log, flush=True)
            subprocess.run(cmd, check=True)

        for name in VARIANTS:
            if name == "probe":
                instrument(stage)
            source = root / f"{name}.c"
            run(BUILD / f"crust{EXE}", "stages/build/emit.crs", package, source, root / "symbols")
            run(
                "cc",
                "-O2",
                "-std=c99",
                "-pedantic-errors",
                "-fPIC",
                "-c",
                source,
                "-o",
                root / "input.o",
            )
            run("objcopy", "@" + str(root / "symbols"), root / "input.o", root / f"{name}.o")
        flags = (
            "-O2 -std=c99 -pedantic-errors -Wall -Wextra -Werror -Wstrict-prototypes "
            "-Wmissing-prototypes -Wshadow -Wvla -Istages/script -Itests/script"
        )
        for name in ["stock", *VARIANTS]:
            libs = [BUILD / "libcrust_script.a"] if name == "stock" else [root / f"{name}.o"]
            if WINDOWS:
                if name != "stock":
                    libs.append(BUILD / "script-abi.o")
                link = ["-Wl,--wrap=GetWriteWatch", "-lpsapi"]
            else:
                link = ["-Wl,--wrap=mmap,--wrap=open", "-latomic", "-lm"]
            run(
                "cc",
                *flags.split(),
                WORKER,
                *libs,
                BUILD / "libcrust0.a",
                *link,
                "-o",
                root / (name + EXE),
            )


def main():
    if not WINDOWS and len(os.sched_getaffinity(0)) != 1:
        raise SystemExit("Pin the process to one CPU with taskset -c CPU.")
    root = Path(tempfile.mkdtemp(dir="build", prefix="snapshots-")).resolve()
    print(root, flush=True)
    build(root)
    with (root / "inputs").open("w") as log:
        print(platform.platform(), file=log, flush=True)
        if not WINDOWS:
            print(os.sched_getaffinity(0), file=log, flush=True)
        for cmd in [["cc", "--version"], ["git", "rev-parse", "HEAD"]]:
            subprocess.run(cmd, check=True, stdout=log)
        for path in [
            Path(__file__),
            WORKER,
            HERE / "snapshot.h",
            HERE / "pages.crs",
            Path("tests/script/integrate.crs"),
            *(root / f"{name}.c" for name in VARIANTS),
            *(root / (name + EXE) for name in ["stock", *VARIANTS]),
        ]:
            print(hashlib.sha256(path.read_bytes()).hexdigest(), path, file=log)
    samples = {}
    modes = ["full", "stock"]
    if not WINDOWS:
        modes.extend(["scan", "uffd", "bitmap", "bytes"])
    for i in range(10):
        for mode in modes if i % 2 == 0 else modes[::-1]:
            exe = root / ((mode if mode in ("stock", "full") else "probe") + EXE)
            path = root / f"{mode}-{i}"
            with path.open("w") as log:
                subprocess.run([exe, "stock" if mode == "full" else mode], stdout=log, check=True)
            if i:
                for line in path.read_text().splitlines():
                    case, *values = line.split()
                    samples.setdefault((case, mode), []).append(list(map(float, values)))
    print(
        "case            mode         create       fill      first     faults       size       save       pair      bytes    destroy    restore"
    )
    for (case, mode), rows in samples.items():
        print(
            f"{case:15} {mode:7}",
            *(f"{statistics.median(c):10.2f}" for c in zip(*rows, strict=True)),
        )


if __name__ == "__main__":
    main()
