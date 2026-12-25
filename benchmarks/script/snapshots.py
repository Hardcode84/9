#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Run the Linux x86-64 script snapshot experiment on one CPU."""

import hashlib
import os
import platform
import shutil
import statistics
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent


def replace(path, old, new):
    source = path.read_text()
    if source.count(old) != 1:
        raise ValueError(f"{path}: expected one occurrence of {old!r}")
    path.write_text(source.replace(old, new))


def instrument(root):
    stage = root / "stages/script"
    shutil.copytree("stages/script", stage)
    (root / "api").symlink_to(Path("api").resolve())
    snapshot = stage / "snapshot.crs"
    # Run the production compare and copy loop over each candidate range.
    body = snapshot.read_text().split("fn sj_save_pages(", 1)[1]
    loop = body[body.index("    while off < end") : body.index("\n}")]
    with snapshot.open("a") as out:
        out.write("\n" + (HERE / "pages.crs").read_text())
        out.write(
            "\nfn bench_range(out: *ScriptOutput, v: *ScriptView, zero: *u8, "
            "off: usize, end: usize) -> bool {\n" + loop + "\n}\n"
        )
    replace(snapshot, "!sj_save_pages(&out,", "!bench_pages(&out,")
    instance = stage / "instance.crs"
    replace(
        instance, "sj_calloc(m -> size + SJ_PADDING, 1usize)", "bench_alloc(m -> size + SJ_PADDING)"
    )
    replace(instance, "sj_free(s -> view.data)", "bench_free(s -> view.data)")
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
        stage / "restore.crs", "next = off + n;", "bench_mark(v -> data, off, n); next = off + n;"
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
    return stage / "package.crs"


def build(root):
    package = instrument(root)
    with (root / "commands").open("w") as log:

        def run(*cmd):
            print(*cmd, file=log, flush=True)
            subprocess.run(cmd, check=True)

        run("build/crust", "stages/build/emit.crs", package, root / "stage.c", root / "symbols")
        run(
            "cc",
            "-O2",
            "-std=c99",
            "-pedantic-errors",
            "-fPIC",
            "-c",
            root / "stage.c",
            "-o",
            root / "input.o",
        )
        run("objcopy", "@" + str(root / "symbols"), root / "input.o", root / "stage.o")
        flags = (
            "-O2 -std=c99 -pedantic-errors -Wall -Wextra -Werror -Wstrict-prototypes "
            "-Wmissing-prototypes -Wshadow -Wvla -Istages/script -Itests/script"
        )
        for name, lib in [("stock", "build/libcrust_script.a"), ("probe", root / "stage.o")]:
            run(
                "cc",
                *flags.split(),
                HERE / "snapshot_linux.c",
                lib,
                "build/libcrust0.a",
                "-latomic",
                "-lm",
                "-o",
                root / name,
            )


def main():
    if len(os.sched_getaffinity(0)) != 1:
        raise SystemExit("Pin the process to one CPU with taskset -c CPU.")
    root = Path(tempfile.mkdtemp(dir="build", prefix="snapshots-")).resolve()
    print(root, flush=True)
    build(root)
    with (root / "inputs").open("w") as log:
        print(platform.platform(), os.sched_getaffinity(0), file=log, flush=True)
        for cmd in [["cc", "--version"], ["git", "rev-parse", "HEAD"]]:
            subprocess.run(cmd, check=True, stdout=log)
        for path in [
            Path(__file__),
            HERE / "snapshot_linux.c",
            HERE / "pages.crs",
            Path("tests/script/integrate.crs"),
            root / "stage.c",
            root / "stock",
            root / "probe",
        ]:
            print(hashlib.sha256(path.read_bytes()).hexdigest(), path, file=log)
    samples = {}
    modes = ["stock", "scan", "uffd", "bitmap", "bytes"]
    for i in range(10):
        for mode in modes if i % 2 == 0 else modes[::-1]:
            exe = root / ("stock" if mode == "stock" else "probe")
            path = root / f"{mode}-{i}"
            with path.open("w") as log:
                subprocess.run([exe, mode], stdout=log, check=True)
            if i:
                for line in path.read_text().splitlines():
                    case, *values = line.split()
                    samples.setdefault((case, mode), []).append(list(map(float, values)))
    print(
        "case            mode         create       fill      first     minflt       size       save       pair      bytes"
    )
    for (case, mode), rows in samples.items():
        print(
            f"{case:15} {mode:7}",
            *(f"{statistics.median(c):10.2f}" for c in zip(*rows, strict=True)),
        )


if __name__ == "__main__":
    main()
