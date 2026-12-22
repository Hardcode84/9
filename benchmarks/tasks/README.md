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

[The steal check](steal.crs) submits 512 children on one worker. The parent
checks the oldest child's event before returning. The batch fits in the local
deque. With one worker, the child must still be pending. With four workers,
require at least one early completion in 32 batches. This observation
requires the operating system to schedule a peer while the parent runs.

[The serial test](series.crs) runs ten tasks in sequence. Each task returns
100,000 times before completion. Each return yields or waits for eight
references to one successful event. The driver selects the four cases by
argument count. Zero and one arguments select one worker. Two and three
select four workers. Odd counts select the wait case.

The driver rotates the test order and reports a median over 11 processes.
Divide elapsed time by one million to obtain time per step. The interval
includes process startup, pool startup, ten scopes, and shutdown. It
excludes compilation. Use the same CPU set and toolchain for comparisons.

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

The [fan-in test](fanin.crs) submits 8,192 tasks to a four-worker pool.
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
