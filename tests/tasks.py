#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Exercise the task package through its application root."""

import argparse
import os
from pathlib import Path

from host import WINDOWS, disable_core_dumps
from ownership_support import command

FALLBACK = ["--backend", "stages/c/package.crs", "c_backend_build"]
CASES = [
    ("fn bad()->usize{return ts_read(null(*usize));}", "pointer argument"),
    ("fn bad(t:Completion)->unit{complete(move t,1usize);complete(move t,1usize);}", "moved"),
    ("fn bad(t:Task!(usize))->unit{drop t;task_event!(usize)(read t);}", "moved"),
    ("fn bad()->Event{return make Event{state:null(*TsEvent)};}", "opaque values"),
    ("fn bad(s:read Scope)->Context{return scope_context(read s);}", "from parameter"),
    ("fn bad()->unit{ts_enqueue(null(*TsNode),null(*TsWorker));}", "pointer argument"),
    ("fn bad(ctx:read Context)->unit{ts_admit(&ctx,1usize);}", "pointer argument"),
    ("fn bad(ctx:read Context)->TaskBatch{return batch_open(read ctx);}", "from parameter"),
    (
        "fn bad(ctx:read Context)->usize{var b:TaskBatch=batch_open(read ctx);"
        "batch_submit(move b);return batch_submit(move b);}",
        "moved",
    ),
    (
        "fn bad(s:read Scope)->usize{var ctx:Context=scope_context(read s);"
        "var b:TaskBatch=batch_open(read ctx);drop ctx;return batch_submit(move b);}",
        "active payload loan",
    ),
    (
        "fn bad(b:mut TaskBatch)->usize{"
        "return batch_add!(usize)(mut b,0usize,null(fn(mut usize,read Context)->Step));}",
        "pointer argument",
    ),
    (
        "fn bad(e:mut Event,ctx:read Context)->Step{"
        "var h:TaskHost=uninit;event_join(read h,read e);return done();}",
        "uninitialized",
    ),
    ("fn bad()->TaskHost{return make TaskHost{marker:0u8};}", "opaque values"),
    (
        "fn bad(e:mut Event,ctx:read Context)->Step{event_join(read e);return done();}",
        "wrong number of call arguments",
    ),
    (
        "fn bad(e:mut Event,ctx:read Context)->Step{event_join(read ctx,read e);return done();}",
        "incompatible type or borrow mode",
    ),
    (
        "fn bad(ctx:read Context)->unit{pool_open(read ctx,1u32);}",
        "incompatible type or borrow mode",
    ),
    (
        "fn bad(ctx:read Context,p:mut Pool)->unit{pool_shutdown(read ctx,mut p);}",
        "incompatible type or borrow mode",
    ),
    (
        "fn bad(ctx:read Context,p:read Pool)->bool{return pool_pump(read ctx,read p);}",
        "incompatible type or borrow mode",
    ),
    (
        "fn bad(ctx:read Context)->unit{"
        "spawn!(usize)(read ctx,9usize,null(fn(mut usize,read Context)->Step),deps_new());}",
        "pointer argument",
    ),
]
if not WINDOWS:
    CASES.append(
        (
            "fn bad()->isize{return syscall6(39usize,0usize,0usize,0usize,0usize,0usize,0usize);}",
            "foreign calls require an explicit foreign contract",
        )
    )
for field, message in [
    ("*u8", "persistent pointers"),
    ("read usize", "closed ownership"),
    ("read TaskHost", "transfers contract"),
    ("Scope", "transfers contract"),
    ("Pool", "transfers contract"),
    ("TaskHost", "transfers contract"),
    ("Context", "transfers contract"),
    ("TaskBatch", "transfers contract"),
]:
    CASES.append(
        (
            "record Bad{p:" + field + ";}"
            "fn step(state:mut Bad,ctx:read Context)->Step{return done();}"
            "fn bad(b:mut TaskBatch,v:Bad)->usize{return batch_add!(Bad)(mut b,move v,step);}",
            message,
        )
    )
    for submit in ("spawn", "spawn_detached"):
        CASES.append(
            (
                "record Bad{p:" + field + ";}"
                "fn step(state:mut Bad,ctx:read Context)->Step{return done();}"
                "fn bad(ctx:read Context,v:Bad)->unit{"
                + submit
                + "!(Bad)(read ctx,move v,step,deps_new());}",
                message,
            )
        )


def steal_checks(root, work):
    sizes = work / "sizes.crs"
    sizes.write_text("fn worker_size()->usize{return sizeof(TsWorker);}")
    obj = work / "deque.o"
    command(
        [
            *root,
            *FALLBACK,
            "--library",
            "--object",
            "-o",
            obj,
            "--export",
            "worker_size",
            "--export",
            "ts_push",
            "--export",
            "ts_steal",
            sizes,
        ]
    )
    exe = work / "steal"
    command(
        [
            root[0],
            "stages/build/run.crs",
            "stages/c/tool.crs",
            "-o",
            exe,
            "tests/tasks/steal.crs",
            "--export",
            "__wrap___atomic_compare_exchange_8",
            "--ldflag",
            obj,
            "--ldflag",
            "-Wl,--wrap=__atomic_compare_exchange_8",
            "--ldflag",
            "-latomic",
        ]
    )
    command([exe])


def thread_checks(root, work, compiler):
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
            obj,
            "tests/tasks/suite.crs",
        ]
    )
    symbols = command(["nm", "-u", obj]).stdout
    assert b"__atomic_" not in symbols, symbols
    for op in ("load", "store", "exchange", "fetch_add", "fetch_sub", "compare_exchange_strong"):
        assert f"__tsan_atomic64_{op}".encode() in symbols, symbols
    command([compiler, "-no-pie", "-fsanitize=thread", obj, "-pthread", "-o", exe])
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
        command([*root, *options, "-o", exe, source])
        return exe

    command([compile_program("example", "examples/tasks/program.crs")])
    command([compile_program("suite", "tests/tasks/suite.crs")])
    command([compile_program("fallback", "tests/tasks/suite.crs", *FALLBACK)])
    contracts = compile_program("contracts", "tests/tasks/contracts.crs")
    command([contracts], expected=-4)
    command([contracts, "poll-empty"], expected=-4)
    client = work / "client.crs"
    client.write_text("fn observe(e:read Event)->usize{return event_poll(read e);}")
    command([*root, "--library", "--check", client])
    client.write_text("fn alternate(argc:i32,argv:**u8)->i32{return 0i32;}")
    command([compile_program("alternate", client, "--entry", "alternate")])
    client.write_text(
        "fn bad(e:mut Event,ctx:read Context)->Step{main(0i32,null(**u8));return done();}"
    )
    result = command([*root, "--check", "examples/tasks/program.crs", client], expected=1)
    assert b"pointer argument" in result.stderr, result.stderr
    if not WINDOWS:
        steal_checks(root, work)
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
        # A is a drop before execution. B is a drop after execution.
        assert result.stdout == b"ABABAA" + b"AAAAB", result.stdout
    for index, (source, message) in enumerate(CASES):
        path = work / f"reject-{index}.crs"
        path.write_text(source)
        result = command([*root, "--library", "--check", path], expected=1)
        assert message in result.stderr.decode(), result.stderr
    print(
        f"Tasks passed at widths 1, 2, 4, 7 and 8, two contract traps and {len(CASES)+1} rejections"
    )


if __name__ == "__main__":
    main()
