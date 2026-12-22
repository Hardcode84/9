#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Exercise the task package through its application root."""

import argparse
import os
from pathlib import Path

from host import WINDOWS, disable_core_dumps
from ownership_support import command

CASES = [
    ("fn bad(t:Completion)->unit{complete(move t,1usize);complete(move t,1usize);}", "moved"),
    ("fn bad(t:Task!(usize))->unit{drop t;task_event!(usize)(read t);}", "moved"),
    ("fn bad()->Event{return make Event{state:null(*TsEvent)};}", "opaque values"),
    ("fn bad(s:read Scope)->Context{return scope_context(read s);}", "from parameter"),
    ("fn bad()->unit{ts_worker_set(null(*TsWorker));}", "pointer argument"),
    (
        "fn bad(ctx:read Context)->unit{"
        "spawn!(usize)(read ctx,9usize,null(fn(mut usize,read Context)->Step),deps_new());}",
        "pointer argument",
    ),
]
for field, message in [
    ("*u8", "persistent pointers"),
    ("read usize", "closed ownership"),
    ("Scope", "transfers contract"),
    ("Pool", "transfers contract"),
    ("Context", "transfers contract"),
]:
    CASES.append(
        (
            "record Bad{p:" + field + ";}"
            "fn step(state:mut Bad,ctx:read Context)->Step{return done();}"
            "fn bad(ctx:read Context,v:Bad)->unit{spawn!(Bad)(read ctx,move v,step,deps_new());}",
            message,
        )
    )


def thread_checks(root, work, compiler):
    raw = work / "instrumented.o"
    obj = work / "thread.o"
    exe = work / "thread"
    command(
        [
            *root,
            "--object",
            "--cflag",
            "-fsanitize=thread",
            "--cflag",
            "-g",
            "--cflag",
            "-O1",
            "-o",
            raw,
            "tests/tasks/suite.crs",
        ]
    )
    # The backend emits foreign calls. Route them to the sanitizer's atomic
    # operations so the race detector sees the same synchronization.
    rename = []
    for op in ("load", "store", "exchange", "fetch_add", "fetch_sub", "compare_exchange"):
        name = "compare_exchange_strong" if op == "compare_exchange" else op
        rename.extend(["--redefine-sym", f"__atomic_{op}_8=__tsan_atomic64_{name}"])
    command(["objcopy", *rename, raw, obj])
    command(
        [compiler, "-no-pie", "-fsanitize=thread", obj, "lib/tasks/linux.s", "-pthread", "-o", exe]
    )
    os.environ["TSAN_OPTIONS"] = "halt_on_error=1"
    command([exe])
    print("ThreadSanitizer task checks passed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path("build"))
    parser.add_argument(
        "--thread-sanitizer",
        metavar="CC",
        help="Run the Linux race checks with this sanitizer linker",
    )
    args = parser.parse_args()
    disable_core_dumps()
    root = [args.build / "crust", "examples/tasks/main.crs"]
    work = args.build / "tasks-tests"
    work.mkdir(exist_ok=True)

    if args.thread_sanitizer:
        if WINDOWS:
            parser.error("The thread checks require Linux x64")
        thread_checks(root, work, args.thread_sanitizer)
        return

    def compile_program(name, source, *options):
        exe = work / (name + (".exe" if WINDOWS else ""))
        command([*root, "-o", exe, source, *options])
        return exe

    command([compile_program("example", "examples/tasks/program.crs")])
    command([compile_program("suite", "tests/tasks/suite.crs")])
    contracts = compile_program("contracts", "tests/tasks/contracts.crs")
    command([contracts], expected=-4)
    command([contracts, "worker-join"], expected=-4)
    if not WINDOWS:
        flags = [
            "--cflag",
            "-fno-sanitize-recover=all",
            "--cflag",
            "-fsanitize=address,undefined",
            "--ldflag",
            "-fsanitize=address,undefined",
        ]
        command([compile_program("sanitized", "tests/tasks/suite.crs", *flags)])
        faults = compile_program(
            "faults",
            "tests/tasks/faults.crs",
            *flags,
            "--ldflag",
            "tests/tasks/faults.s",
            "--ldflag",
            "-Wl,--wrap=calloc,--wrap=pthread_create",
        )
        result = command([faults])
        assert result.stdout == b"AB", result.stdout
    for index, (source, message) in enumerate(CASES):
        path = work / f"reject-{index}.crs"
        path.write_text(source)
        result = command([*root, "--library", "--check", path], expected=1)
        assert message in result.stderr.decode(), result.stderr
    print(f"Tasks passed with one and four workers, two contract traps and {len(CASES)} rejections")


if __name__ == "__main__":
    main()
