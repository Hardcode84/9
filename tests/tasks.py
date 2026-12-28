#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Exercise the task package through its application root."""

import argparse
import ctypes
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


def windows_affinity(query):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    process = ctypes.c_void_p(-1)
    mask = ctypes.c_size_t()
    system = ctypes.c_size_t()
    if not kernel.GetProcessAffinityMask(process, ctypes.byref(mask), ctypes.byref(system)):
        raise ctypes.WinError(ctypes.get_last_error())
    original = mask.value
    assert original
    low = original & -original
    high = 1 << (original.bit_length() - 1)

    def select(bits):
        if not kernel.SetProcessAffinityMask(process, ctypes.c_size_t(bits)):
            raise ctypes.WinError(ctypes.get_last_error())

    assert query() == original.bit_count()
    try:
        for bits in (high, low | high):
            select(bits)
            assert query() == bits.bit_count()
    finally:
        select(original)
    assert query() == original.bit_count()


def linux_affinity(query):
    original = os.sched_getaffinity(0)
    assert query() == len(original)
    try:
        for cpus in ({max(original)}, {min(original), max(original)}):
            os.sched_setaffinity(0, cpus)
            assert query() == len(cpus)
    finally:
        os.sched_setaffinity(0, original)
    assert query() == len(original)


def idle_checks(tasks):
    pool = ctypes.create_string_buffer(tasks.pool_size())
    caches = [4] + [2] * 13 + [1, 2, 3]
    workers = [ctypes.create_string_buffer(tasks.worker_size()) for _ in caches]
    head = ctypes.c_void_p.from_buffer(pool, tasks.idle_offset())
    for worker, cache in zip(workers, caches, strict=True):
        ctypes.c_size_t.from_buffer(worker, tasks.cache_offset()).value = cache
        ctypes.c_void_p.from_buffer(worker, tasks.next_offset()).value = head.value
        head.value = ctypes.addressof(worker)
    tasks.ts_take_idle.restype = ctypes.c_void_p
    tasks.ts_take_idle.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
    # The only worker on cache 4 starts outside the search limit. It then moves to slot 16.
    for cache, index in ((4, 16), (4, 0), (1, 14), (0, 15), (3, 13)):
        assert tasks.ts_take_idle(pool, cache) == ctypes.addressof(workers[index])
    for index in range(12, 0, -1):
        assert tasks.ts_take_idle(pool, 2) == ctypes.addressof(workers[index])
    assert tasks.ts_take_idle(pool, 1) is None


def check_batch_policy(tasks, cpus):
    pool = ctypes.create_string_buffer(tasks.pool_size())
    width = ctypes.c_size_t.from_buffer(pool, tasks.width_offset())
    enabled = ctypes.c_bool.from_buffer(pool, tasks.probe_offset())
    for participants in (max(3, cpus), max(3, cpus) + 1):
        width.value = participants
        assert tasks.ts_discover_cpus(pool) == 1  # TASK_OK
        try:
            assert enabled.value == (participants <= cpus)
        finally:
            tasks.ts_clear_caches(pool)


def linux_cache_checks(tasks):
    original = os.sched_getaffinity(0)
    root = Path("/sys/devices/system/cpu")
    groups = {}
    for cpu in original:
        for level in (root / f"cpu{cpu}/cache").glob("index*/level"):
            if level.read_text().strip() == "3":
                group = level.with_name("shared_cpu_list").read_text().strip()
                groups.setdefault(group, []).append(cpu)
                break
    pool = ctypes.create_string_buffer(tasks.pool_size())
    ctypes.c_size_t.from_buffer(pool, tasks.width_offset()).value = 3
    tasks.ts_cache_hint.restype = ctypes.c_size_t
    try:
        os.sched_setaffinity(0, {min(original)})
        assert tasks.ts_discover_cpus(pool) == 1  # TASK_OK
        assert tasks.ts_cache_hint(pool) == 0
        tasks.ts_clear_caches(pool)
        if len(groups) < 2:
            return
        os.sched_setaffinity(0, {cpu for cpus in groups.values() for cpu in cpus})
        assert tasks.ts_discover_cpus(pool) == 1
        seen = set()
        for cpus in groups.values():
            os.sched_setaffinity(0, {cpus[0]})
            key = tasks.ts_cache_hint(pool)
            assert key and key not in seen
            seen.add(key)
            os.sched_setaffinity(0, {cpus[-1]})
            assert tasks.ts_cache_hint(pool) == key
    finally:
        tasks.ts_clear_caches(pool)
        os.sched_setaffinity(0, original)


def affinity_checks(root, work):
    client = work / "affinity.crs"
    client.write_text(
        "fn query_width()->u32{let value(n)=available_parallelism() else error(code){return 0u32;}"
        "return n;}"
        "fn pool_size()->usize{return sizeof(TsPool);}"
        "fn width_offset()->usize{return offsetof(TsPool,width);}"
        "fn probe_offset()->usize{return offsetof(TsPool,probe_batches);}"
        "fn worker_size()->usize{return sizeof(TsWorker);}"
        "fn idle_offset()->usize{return offsetof(TsPool,idle);}"
        "fn cache_offset()->usize{return offsetof(TsWorker,idle_cache);}"
        "fn next_offset()->usize{return offsetof(TsWorker,idle_next);}"
    )
    exports = [
        "query_width",
        "pool_size",
        "width_offset",
        "probe_offset",
        "worker_size",
        "idle_offset",
        "cache_offset",
        "next_offset",
        "ts_alloc_array",
        "ts_take_idle",
        "ts_discover_cpus",
        "ts_cache_hint",
        "ts_clear_caches",
    ]
    obj = work / "affinity.o"
    lib = work / ("affinity.dll" if WINDOWS else "affinity.so")
    command(
        [
            *root,
            "--library",
            "--object",
            *[arg for name in exports for arg in ("--export", name)],
            "--cflag=-fPIC",
            "-o",
            obj,
            client,
        ]
    )
    command(["cc", "-shared", obj, "-lsynchronization" if WINDOWS else "-pthread", "-o", lib])
    tasks = ctypes.CDLL(str(lib.resolve()))
    tasks.ts_alloc_array.argtypes = [ctypes.c_size_t, ctypes.c_size_t]
    tasks.ts_alloc_array.restype = ctypes.c_void_p
    # Unchecked multiplication would wrap to four bytes.
    assert tasks.ts_alloc_array((1 << 62) + 1, 4) is None
    idle_checks(tasks)
    tasks.ts_discover_cpus.restype = ctypes.c_size_t
    tasks.ts_clear_caches.restype = None
    tasks.query_width.restype = ctypes.c_uint32

    def query():
        cpus = tasks.query_width()
        check_batch_policy(tasks, cpus)
        return cpus

    if WINDOWS:
        windows_affinity(query)
    else:
        linux_affinity(query)
        linux_cache_checks(tasks)


def allocator_checks(root, work, compile_program):
    option = "--task-allocator"
    trace = "tests/tasks/allocator.crs"
    suite = compile_program("traced", "tests/tasks/suite.crs", option, trace)
    events = command([suite]).stdout
    assert events.count(b"A") == events.count(b"F") > 0, events

    client = "tests/tasks/allocator_client.crs"
    # The client's own malloc/free pair must stay outside the scheduler trace.
    assert command([compile_program("isolated", client, option, trace)]).stdout == b"AAFF"
    limited = work / "limited.crs"
    limited.write_text(
        'extern fn heap(size:usize)->*u8="malloc";'
        'extern fn limited_free(data:*u8)->unit="free";'
        'extern fn mark(code:i32)->i32="putchar";'
        "fn ts_alloc(size:usize)->*u8 {"
        "if size>4096usize {return null(*u8);}return heap(size);}"
        "fn ts_free(p:*u8)->unit {if p!=null(*u8) && mark(70i32)<0i32 {trap;}limited_free(p);}"
    )
    exe = compile_program("limited", client, option, limited)
    # The worker array exceeds the limit. Release the pool header on failure.
    assert command([exe], expected=4).stdout == b"F"
    result = command([*root, option], expected=1)
    assert b"--task-allocator requires a source path" in result.stderr, result.stderr
    command([*root, option, work / "missing-allocator.crs", "--check", client], expected=1)
    result = command([*root, option, trace, "--check", client, trace], expected=1)
    assert b"duplicate" in result.stderr, result.stderr
    override = work / "override.crs"
    override.write_text("fn ts_free(data:*u8)->unit {}")
    invalid = work / "invalid-allocator.crs"
    invalid.write_text('extern fn ts_alloc(size:usize)->*u8="malloc";')
    result = command([*root, option, invalid, "--check", client, override], expected=1)
    assert b"task allocator requires ts_free" in result.stderr, result.stderr
    invalid.write_text(
        'extern fn ts_alloc(n:usize,size:usize)->*u8="calloc";'
        'extern fn ts_free(p:*u8)->unit="free";'
    )
    result = command([*root, option, invalid, "--check", client], expected=1)
    assert b"task allocator requires ts_alloc" in result.stderr, result.stderr
    invalid.write_text(
        'extern fn ts_alloc(size:usize)->*u8="malloc";' "fn ts_free(p:*u8)->usize{return 0usize;}"
    )
    result = command([*root, option, invalid, "--check", client], expected=1)
    assert b"task allocator requires ts_free" in result.stderr, result.stderr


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
    allocator_checks(root, work, compile_program)
    affinity_checks(root, work)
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
            "--task-allocator",
            "tests/tasks/fault_allocator.crs",
            *flags,
            "--ldflag",
            "tests/tasks/faults.s",
            "--ldflag",
            "-Wl,--wrap=pthread_create",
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
