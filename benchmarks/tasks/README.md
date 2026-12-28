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

## Scheduler profile on Linux x64

Select eight physical cores that share one L3 cache. The CPU numbers below
are examples. Use an even trial count for paired comparisons.

```sh
make all
taskset -c 16-23 python3 benchmarks/tasks/profile.py --trials 10 --perf --inline
```

[The profile driver](profile.py) records the CPU set, build commands,
input and executable hashes, and each process sample in `samples.json`.
It rotates the cases and reverses the order of the variants on each trial.
It reports median elapsed time and total CPU time per unit. It also reports
the median number of voluntary context switches per process. Each sample
includes process startup and shutdown. The CPU set limits all threads.
The operating system assigns a CPU to each thread.

| Case | Unit | Work per process |
| --- | --- | --- |
| yield, wait8 | One callback return | 1,000,000 returns, plus ten final calls |
| join | One task with a result and a join | 10,000 tasks |
| steal | One compute child | 32 parents with 512 children each |
| chain | One task in a dependency chain | 24 chains of 4,096 tasks |
| idle | One empty pump call | 500,000 calls |
| remote, remote-delay | One cross-pool completion | 4,000 completions with two participants |
| fanin | One task with eight pending inputs | Five batches of 8,192 tasks |
| burst0 | One empty scope | 131,072 scopes |
| burst1, burst8, burst128 | One scope with the specified task count | 131,072 tasks |
| observe1, observe8, observe128 | One scope with the specified task count | 131,072 tasks, workers only |
| compute1, compute8, compute128 | One scope with the specified task count | 32,768 tasks, 2,048 iterations each |
| pair32-224, pair8-248 | Two successive batches | 128 pairs of 256 tasks, 2,048 iterations per task |
| short1024 | One batch of 1,024 tasks | 256 batches, 128 iterations per task |

The [chain client](chain.crs) holds the first task until all tasks have
their input events. It completes the first input, joins the scope and
checks the final result. The interval includes submission and cleanup.
Compare widths one, four and eight to measure the cost of a chain with
and without competition from other workers.

The [idle client](idle.crs) calls `pool_pump` on an empty pool. Each call
must return false. Widths seven and eight test the cost of a full search
at two adjacent pool sizes. Width one gives the host cost without peers.

The [burst client](burst.crs) submits tasks from the host, closes the
scope and joins its finish event. Each callback returns success
immediately. The driver tests each nonempty burst three ways. The first
case drops each result handle immediately. The `.detached` case uses
`spawn_detached` to submit the same work without individual results. The
`.batch` case adds the tasks to one `TaskBatch` and submits it once.

The number of extra arguments is `4 * (width - 1) + mode`. Modes 0
through 3 select 0, 1, 8 and 128 tasks. Add 32 extra arguments for
detached submission or 64 for a batch. Divide the time for a nonempty
scope by its task count to include the share of the scope cost for each
task. The steal case includes the compute loop. Use it to check parallel
progress.

The [worker tests](worker.crs) use detached tasks at width eight. In
the observe cases the host polls the finish event. Only workers can
run the tasks. In the compute cases each callback updates a word in
a loop and the host joins the finish event. Use these cases to check
that a change to worker notification preserves progress and starts
parallel work promptly. Zero, one and two extra arguments select the
observe cases. Add three arguments for the compute cases. Add six to
either count for batch submission. Compare the same task counts and
callbacks. The batch interval includes the time to prepare all tasks
before the first callback can start.

Use 12 extra arguments for alternating batches of 32 and 224 tasks.
Use 13 for batches of 8 and 248 tasks. The host joins each batch before
it submits the next one. Use 14 extra arguments for the short compute
loop with 1,024 tasks. These three cases always use batch submission.

### Measure contention on a batch

For the control, return `1usize` from
[`ts_group_size`](../../lib/tasks/queues.crs). Compare this build with
the default group size. Use the same host poll limit in both builds.
Repeat with limits of 1,024 and 1,536 to separate host waits from
the cost of a steal. Alternate the build order. Compare wall time and
process CPU time for eight and 128 tasks.

For a separate count of failed steals, use eight words per participant
at the end of `TsWorker`. Pass the searching participant to `ts_steal`.
Count attempts and failures at the compare-and-exchange on `top`.
Write only to the searching participant's counters. Count completions
in `ts_finish` before `ts_retire`. Read all counters after the worker
joins. Divide each total by the number of tasks. Remove the counters
for timing. On AMD CPUs that support the event, use
`perf stat -e ls_dmnd_fills_from_sys.local_ccx:u` on the timing build
to count demand fills from the local L3 or another local L2.

For a third build, remove the entire `if` block that starts with
`excess > 0isize` in `ts_group_size`. This keeps the usual group size even when
the participant that submits the batch did most of the work.

To check oversubscription, run the [worker client](worker.crs) with 11
extra arguments on two CPUs. Use `taskset` on the process so all eight
participants can use both CPUs. Compare the three builds in rotation.
Divide each process time by 256 to get the time per 128-task batch.
Repeat on four, six and eight CPUs. On eight CPUs, use one CPU per
participant. Also run the two-CPU test with a pool width of two.
Set the width in the call to `pool_open`. Keep the task count, compute
loop and CPU set fixed when you compare builds.

For the alternating cases, count how often the scheduler switches
between individual tasks and groups. Divide by the number of batches.
A decision based on the new batch size can attribute the work of a
large batch to the small batch that follows it. Compare each pair with
two batches of 128 tasks.

For a separate delay measurement, read the monotonic clock after a
successful pop or steal, before notification. Read it again after the
participant publishes the remaining tasks in the group. Count intervals
over 10 microseconds and worker wakes per batch. These intervals include
time off the CPU. Intervals on different workers can overlap. Use a
build without the clock calls for the time comparison.

To check the cost of overflow, change the count for the short compute
loop from 1,024 to 8,192 in all three builds. Keep the total number of
tasks a multiple of 8,192. Compare the time per batch
and the number of tasks that go to inboxes.

### Check the effect of code alignment on Linux x64

With the default C backend and GNU linker, build the same client at
four code addresses. Check the addresses in the disassembly. Select a
range that leaves space for the startup sections on your system.

```sh
for offset in 00 10 20 30; do
    out="build/worker-$offset"
    build/crust examples/tasks/main.crs --ldflag="-Wl,-Ttext=0x4011$offset" \
        -o "$out" benchmarks/tasks/worker.crs
    objdump -d "$out" > "$out.asm"
done
```

Run the four files on the same four CPUs with 11, 12 and 14 extra
arguments. Rotate the file order between trials. Keep the pool width
at eight. Compare the range of median times. Use a separate run with
`perf record -e cycles:u` to locate the samples in the worker poll
loop. Check whether the loop crosses a 64-byte boundary. Moving all
code can also change the alignment of the callback.

### Check the task callback result on Linux x64

Build [burst.crs](burst.crs) with each compiler revision. Use the LLVM
task adapter at `-O3` and the four code addresses from the alignment
test. In the LLVM IR for [`ts_run`](../../lib/tasks/task.crs), find the
indirect call that initializes `next_step`. Check that its last argument
points to the local that supplies the next field load. Check the machine
code for a copy of the complete `Step` after the call.

Use 66 and 67 extra arguments for batches of 8 and 128 tasks at width
one. Use 94 and 95 at width eight. Each process runs 131,072 tasks.
Alternate the two builds for 20 trials at each address. Divide each
process time by the number of batches. Compare the medians at each
address. Use [the compute comparison](#measure-the-effect-of-worker-backoff)
to check the effect of longer callbacks.

### Pin the participants

For a second timing series, add `--pin-bursts`. During startup the
driver assigns each thread in a nonempty burst, observe or compute
case to a different CPU.
It uses the first CPUs in the selected set. Compare the same widths
with and without this option. Check process CPU time as well as elapsed
time. A short burst can finish on the host while the workers sleep.

With `--perf`, the driver runs each case again under `perf stat`. These
separate runs use the shared CPU set, including with `--pin-bursts`. The CSV
files contain user cycles, instructions, branches, branch misses and
context switches. Divide the counts by `units` in the report. Keep these
runs separate from the timing samples.

The default build uses the task library's native C operations. With
`--inline`, the driver compares the stock C backend and the native task
adapter. The case without a suffix uses `libatomic`. The `.inline` case
uses GCC builtins. Both use the same task source and compiler flags.
The two providers have different poll limits. The comparison includes
the cost of these wait policies.

### Compare oneTBB

Supply an installation with `include/oneapi/tbb` and `lib/libtbb.so`.
The [C++ client](group.cpp) uses one arena and a new task group for each
burst. It submits empty functions and waits for the group. Both clients
use the same concurrency limit and task count. The Crust tasks also
support individual results, events and suspension. The comparison measures
the cost of each public interface for this use case.

```sh
git clone https://github.com/uxlfoundation/oneTBB.git build/onetbb
git -C build/onetbb checkout ad6a3a59dc385370a9a648b5e78fbb47c759e26c
cmake -S build/onetbb -B build/onetbb-build -DCMAKE_BUILD_TYPE=Release \
  -DTBB_TEST=OFF -DTBBMALLOC_BUILD=OFF -DCMAKE_INSTALL_LIBDIR=lib \
  -DCMAKE_INSTALL_PREFIX="$PWD/build/onetbb-install"
cmake --build build/onetbb-build --parallel 8
cmake --install build/onetbb-build
taskset -c 16-23 python3 benchmarks/tasks/profile.py --trials 10 \
  --inline --perf --tbb build/onetbb-install
```

### Measure the effect of worker backoff

Use [groups.py](groups.py) on Linux x64 with the LLVM task adapter and
G++ at `-O3`. Use the oneTBB build procedure above with tag `v2023.3.0`
and `-DTBB_STRICT=OFF` for both builds.
Select one physical core first. Then select eight physical cores that
share one L3 cache. Check the CPU numbers with `lscpu -e=CPU,CORE,CACHE`.

```sh
for cpus in 64 64-71; do
  taskset -c "$cpus" python3 benchmarks/tasks/groups.py \
    --include build/onetbb-install/include --library build/onetbb-install/lib
done
```

The driver builds a copy of each client for each loop count. Each
process executes 524,288 callbacks. The Crust host submits one batch
per scope. The oneTBB host calls `task_group::run` for each task. Both
hosts join each group. Test 8, 16, 32, 64 and 128 tasks at each loop
count. At width eight, the first two sizes require separate slots.
The scheduler can use groups from 32 tasks up. Check both sides of
this boundary with empty callbacks and with long compute jobs.
For nonempty callbacks, both clients start with the task index plus
one and use the shift, XOR and multiply loop from
[worker.crs](worker.crs). Check the one-core times before you compare
the parallel times. The compilers can emit different loops.

The driver reverses the order on alternate trials. The times include
process startup and shutdown. The output directory contains the client
sources, binaries and `samples.json`. This file gives the build commands,
CPU mask, hashes, elapsed time, process CPU time and voluntary context
switches. Divide each process total by the number of groups.

To isolate the delay after an unsuccessful steal, make a second build
of the same oneTBB revision with the same flags. In
[`stealing_loop_backoff::pause`](https://github.com/uxlfoundation/oneTBB/blob/v2023.3.0/src/tbb/scheduler_common.h#L290)
add a Boolean parameter with a default value of false. Call
`machine_pause(1)` when the parameter is true. Keep `prolonged_pause()`
when it is false. In
[`waiters.h`](https://github.com/uxlfoundation/oneTBB/blob/v2023.3.0/src/tbb/waiters.h#L36)
pass the parameter through `waiter_base::pause`. Supply true only in
`outermost_worker_waiter::pause`. Keep the host wait and yield thresholds
unchanged. Add `--alternate build/onetbb-short-install/lib` to the driver
command. The driver checks which library the same executable loads.

Count callbacks in separate runs. Use a private counter for each
thread on a separate cache line. In Crust count entries to `ts_run`
by worker. In oneTBB count calls inside the lambda by thread. Record
the host thread before the first submission. Verify the total and
divide the host count by 524,288. A high host share can reduce the
cost of an empty group and increase the time for a compute group.
Process CPU time also includes workers that wait for work.

### Attribute context switches on Linux x64

Set `OUT` to the profile directory. For eight threads, use 30 arguments
for eight tasks or 31 for 128 tasks. Add 32 for detached submission
or 64 for batch submission.

```sh
taskset -c 16-23 perf record -e context-switches -c 1 --call-graph dwarf,128 \
  -o "$OUT/switches.perf" -- "$OUT/burst" $(printf 'x %.0s' $(seq 30))
perf script -D -i "$OUT/switches.perf" > "$OUT/switches.txt"
objdump -d "$OUT/burst" > "$OUT/burst.asm"
```

Use the return addresses in the user stack to identify the call to
`ts_sleep` and its caller. Check the stack offsets in the disassembly
of that executable. The syscall adapter can stop automatic stack
decoding. Verify that the syscall is a private futex wait. Separate
host joins, worker startup, worker parking and lock contention. For
a contended lock, identify the caller of `ts_lock` as well. A worker
and a lock can both wait for the value two. Count samples outside
the wait paths separately. Use the profile driver for timing because
stack capture changes the schedule.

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
at revision `d8bf10f`. Use Python 3.10 or later. In the game checkout,
build `build/scheduling-bench` with each scheduler. Keep the same compiler,
controller, game sources and build options. Force a rebuild after you
change the task sources. Save both executables in the game build directory.

If the game root lists provider files directly, include
`lib/tasks/atomic.crs` and `lib/syscall/api.crs` with the Linux task
sources. For the native build, add `lib/tasks/register.crs` and
`lib/tasks/llvm.crs` to the game LLVM package. Export and select
`tasks_llvm_build`. Use `llvm_backend_build` for the external operations.
Keep `-latomic` after objects that use external operations.

For a separate submission comparison, keep the same scheduler in
both builds. In the second build, change `launchLanes` in
`src/native/jobs.crs` to use `spawn_detached!(Lane)` and remove
`drop handle`. Keep rejection handling and the scope join in place.

For the batch comparison, use the detached build as the control.
In `launchLanes`, call `batch_open(read ctx)` before the loop. Replace
each submission with `batch_add!(Lane)(mut batch, move lane, runLane)`.
Return the first error. After the loop, return the result of
`batch_submit(move batch)`. Keep the same scope join and lane callback.

Run the driver from the game directory. Set `DRIVER` to the path of
`benchmarks/tasks/flight.py` in this repository. Select eight physical
cores that share an L3 cache.

```sh
taskset -c 8-15 python3 "$DRIVER" build/before build/after
```

The driver assigns the host to the first CPU and each worker to a
different CPU during startup. It runs both builds in order and then
in reverse order. Each replay discards one flight and measures five
flights of 18,000 ticks. Compare the medians for one script, seven
additional counters and seven additional compute tasks. Check the
orbit tests and the update times at maximum warp. The CPU times and
context switches include all cases, startup and shutdown.

For a separate test with large batches, set `driftBlock` to `1usize`
in `src/native/particles.crs` in both game builds. This gives each
exhaust particle its own task. Run both `measureWarp` cases. Check
the block count at tick 120 to verify that the batch is large enough
for grouping.
Compare the mean update time and the number of updates that exceed
the frame budget. Keep these results separate from the standard replay.

Use separate runs for timing and event counts. Performance counters
can change the wake latency. For counts, run only the eight-script
counter case. Count worker notifications, returns to idle without a
task, kernel wake calls for workers and the parking lock, and inbox lock
acquisitions. Divide totals by six to include the warm-up flight.

### Check cache locality

Use the Apsides ascent benchmark from revision `a35ece2` with the game
LLVM adapter at `-O3`. Build `build/ascent-bench` with each scheduler.
Keep both binaries in the game build directory. Use `lscpu -e=CPU,CORE,CACHE`
to select two groups of eight physical cores. The commands below assume
that CPUs 64–71 share an L3 cache and CPUs 72–79 share a different one.

```sh
taskset -c 64-79 python3 "$DRIVER" build/before build/after
taskset -c 64-79 python3 "$DRIVER" --interleave build/before build/after
taskset -c 64-71 python3 "$DRIVER" build/before build/after
```

The second command alternates CPUs from the two caches in worker order.
The last command checks a single cache. Compare ascent time, CPU time
and voluntary context switches. Repeat with `build/vehicle-bench` to
check powered flight, fragmentation and the pad crash.

For sustained compute, use [the worker client](worker.crs). Change the
pool width to 16, the task count in the compute case to 524,288 and
the iteration count in `compute_step` to 16,384.
Use 11 extra arguments for 4,096 batches of 128 tasks. Pin the threads
with [the same helper](affinity.py) and alternate the two builds.

### Separate host waits from worker polling

Use separate builds for these experiments. Keep the queue scan,
waiter registration, final status check and final queue check in place.

1. In [ts_host_polls](../../lib/tasks/event.crs), compare native limits
   of 0, 1,024, 1,536 and 4,096. Check short cross-pool waits with one and two
   CPUs. A long poll can delay the producer when both threads share a CPU.
2. In [ts_worker_polls](../../lib/tasks/queues.crs), compare native limits
   of 12,288, 65,536, 81,920, 98,304, 131,072 and 163,840. Keep the same host wait
   policy. Check the compute case after each change. An increase in
   sleep frequency can delay the next batch.
3. In [ts_park_spins](../../lib/tasks/queues.crs), compare 16 and
   2,048 native attempts. Keep the same limit for registration and
   notification. Keep all other lock limits at 16. Compare the number
   of waits for the parking lock with the number of waits on a private
   word. Use the [switch traces](#attribute-context-switches-on-linux-x64)
   for attribution and separate runs for timing.
4. In [ts_entry](../../lib/tasks/queues.crs), divide the native poll
   count by four, six or eight after a miss. Keep the same initial
   limit. Compare each divisor with both parking lock limits. Check
   eight and 128 tasks with host joins and with worker execution alone.
   Repeat the compute cases and the flight replay. For a test with
   fewer CPUs than participants, run the same burst and worker commands
   from the report under `taskset -c 0,1` without thread pinning.

The [cross-pool client](remote.crs) uses a pool of width one and a
service pool of width two. It alternates direct event joins and joins
that need new work in the host inbox. An extra argument adds 32,768
compute iterations before each completion. For the single-CPU control,
use the same executables as the profile driver. Set `OUT` to its output
directory. Alternate the order over an even number of trials.

```sh
taskset -c 32 "$OUT/remote"
taskset -c 32 "$OUT/remote.inline"
taskset -c 32,33 "$OUT/remote" delay
taskset -c 32,33 "$OUT/remote.inline" delay
```

Compare elapsed time, total CPU time and voluntary switches per operation.
For the flight replay, also compare the update times at maximum warp.
To measure the cost of the check before the parking lock, compare
`ts_retry_search` with an immediate return of `false`. Keep the check
under the lock in both builds. A long poll before registration can
delay a worker that needs a direct notification for a compute task.

To measure the cost of a late wake, pass `false` for `exhausted` in
[`ts_wait_for_owner`](../../lib/tasks/queues.crs) in the control build.
This skips the wait for an empty deque. To isolate the check for owner
progress instead, keep the original call and omit the `batch_probe`
store in [`ts_group_size`](../../lib/tasks/queues.crs). To isolate the
cost of a second wake after a short burst, return from `ts_wait_for_owner`
when the deque becomes empty during a sample instead of setting
`depth` to zero. Keep the reservation release and the final steal in
all builds.

Use [the group comparison](#measure-the-effect-of-worker-backoff)
for the empty and compute cases. Compare host share, elapsed time,
process CPU time and voluntary switches. To check a pool with eight
participants on fewer CPUs, run the generated `crust-0` executable
with 115 extra arguments for eight tasks or 119 for 128 tasks. Keep
the argument count fixed. Restrict the CPU mask to two, four and six
cores in turn. Use the worker client to check progress with an idle
host and alternating batch sizes. Check the flight replay with both
builds.

For a separate CPU profile, run the replay under
`perf record -e cycles:u -F 399 --call-graph dwarf,256`. For the native build, inspect
the load instructions in the worker loop. For the external build, use
the caller of `__atomic_load_8` to distinguish the private wait word from other
atomic loads. If stack decoding fails on x64, check the return address at
the top of the sampled stack against the call in the worker loop. Check
the disassembly of the load function first. The return address is at the
top only if the function has kept the entry stack pointer.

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
