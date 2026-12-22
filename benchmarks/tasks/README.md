<!-- SPDX-License-Identifier: Apache-2.0 -->

# Task execution costs

Run on a host with at least four available hardware threads.

```sh
make all
python3 benchmarks/tasks/run.py
```

[The driver](run.py) builds two checked clients of the
[task library](../../lib/tasks/README.md). It uses the default target
compiler flags. It records commands, hashes, and elapsed times in a new
directory under `build/`.

[The steal check](steal.crs) submits 512 children on one thread. The parent
checks the oldest child's event before returning. The batch fits in the local
deque. At width one, the child must still be pending. At width four,
require at least one early completion in 32 batches. This observation
requires the operating system to schedule a peer while the parent runs.

[The serial test](series.crs) runs ten tasks in sequence. Each task returns
100,000 times before completion. Each return yields or waits for eight
references to one successful event. The driver selects the four cases by
argument count. Zero and one arguments select width one. Two and three
select width four. Odd counts select the wait case.

The driver rotates the test order and reports a median over 11 processes.
Divide elapsed time by one million to obtain time per step. The interval
includes process startup, pool startup, ten scopes, and shutdown. It
excludes compilation. Use the same CPU set and toolchain for comparisons.

## Host joins on Linux

The [join test](join.crs) submits 10,000 single-step tasks in one scope.
It joins each task and checks the result before the next submission.
The pool width is one plus the number of extra arguments. Width one uses
only the host. Width four adds three worker threads.

```sh
build/crust examples/tasks/main.crs -o build/join benchmarks/tasks/join.crs
build/join
build/join a b c
strace -f -c -e clone,clone3,futex build/join
```

For timing, omit the trace. Use the same four CPUs for both builds.
Alternate the builds over 11 trials per width. Compare median process
elapsed time and voluntary context switches. The interval includes
startup and shutdown.

## Flight replay on Linux

The [flight driver](flight.py) uses the separate Apsides game benchmark
at revision `57d5514`. Use Python 3.10 or later. In the game checkout,
build `build/scheduling-bench` with each scheduler. Keep the same compiler,
controller, game sources and build options. Force a rebuild after you
change the task sources. Save both executables in the game build directory.

Run the driver from the game directory. Set `DRIVER` to the path of
`benchmarks/tasks/flight.py` in this repository. Select eight physical
cores that share an L3 cache.

```sh
taskset -c 8-15 python3 "$DRIVER" build/before build/after
```

The driver assigns the host to the first CPU and each worker to a
different CPU during startup. It runs both builds in order and then
in reverse order. Each replay discards one flight and measures five
flights of 7,500 ticks. Compare the medians for one script, seven
additional counters and seven additional compute tasks. Check the
orbit tests and the update times at maximum warp. The CPU times and
context switches include all cases, startup and shutdown.

Use separate runs for timing and event counts. Performance counters
can change the wake latency. For counts, run only the eight-script
counter case. Count worker notifications, returns to idle without a
task, kernel wake calls for workers and the parking lock, and inbox lock
acquisitions. Divide totals by six to include the warm-up flight.

## Lock contention on Linux

Select two available CPUs. The commands below use CPUs 0 and 1.

```sh
build/crust examples/tasks/main.crs --library --object -o build/lock.o --export ts_lock --export ts_unlock
gcc -shared build/lock.o -latomic -o build/lock.so
taskset -c 0,1 python3 benchmarks/tasks/lock.py build/lock.so
```

The [lock test](lock.py) starts eight threads. The owner releases the
start barrier and holds the lock for 100 ms. The test measures process
CPU time and elapsed time from the barrier to the end of the sleep.
The owner then releases the lock and waits for all eight threads.
To compare builds, pass both library paths in the same command.

## Pending dependency storage on Linux

The [fan-in test](fanin.crs) submits 8,192 tasks to a pool of width four.
Each task waits on eight references to the same external event. The host
completes the event after submission. All 65,536 edges are live together.
Each extra argument repeats the batch in the same pool.

```sh
build/crust examples/tasks/main.crs -o build/fanin benchmarks/tasks/fanin.crs
valgrind --tool=massif --time-unit=B --massif-out-file=build/fanin.massif build/fanin
awk -F= '/^mem_heap_B=/ && $2 > peak { peak = $2 } END { print peak }' build/fanin.massif
valgrind --leak-check=full --error-exitcode=1 build/fanin reuse repeat
```

The peak includes the pool, the slabs, and other heap allocations in the
process. For a timing comparison, select four CPUs and run each build
with four extra arguments. Rotate the build order over 15 trials. Compare
median elapsed time and total process CPU time for five batches. Run
the timing tests without Valgrind.
