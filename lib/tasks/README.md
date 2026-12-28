<!-- SPDX-License-Identifier: Apache-2.0 -->

# Owned native tasks

Use a pool when tasks can create more tasks or wait for external operations.
For an array of independent jobs with borrowed input, see
[native jobs](../../stages/parallel/README.md).

## Build

Run these commands from the repository root.

```sh
make all
build/crust examples/tasks/main.crs
build/tasks-example
make check-tasks
```

On Linux, `make check-tasks` includes ThreadSanitizer. Install `clang-20`
and `libclang-rt-20-dev` on Ubuntu 24.04. To select a different linker
for this check, set `TSAN_CC`.

On [Windows](../../docs/windows.md#build-and-check), install
`mingw-w64-ucrt-x86_64-libatomic` in the MSYS2 UCRT64 shell.
The task builder passes `-latomic` to the linker for all backends.

The [example](../../examples/tasks/program.crs) runs on the host. The parent
spawns a child, suspends, and checks the child's result. Exit status zero
means that the result was 42.

Use [the example root](../../examples/tasks/main.crs) to build other clients.

```sh
build/crust examples/tasks/main.crs -o build/task-suite tests/tasks/suite.crs
build/task-suite
```

The root selects the conditional ownership stage and the union layout.
[The package builder](build.crs) supplies the trusted scheduler sources,
the checked [Result library](../result.crs), and native link arguments.
Pass the scheduler directory relative to the application root. The root
must keep all input sources live during compilation.

For the default entry point, define this function in the checked client.

```text
fn task_main(host: read TaskHost, argc: i32, argv: **u8) -> i32
```

The [trusted entry point](entry.crs) creates the only `TaskHost` and lends
it to `task_main`. Pass `read host` to open, pump, or shut down a pool
or to join an event. The checker rejects attempts to create a `TaskHost`
or transfer it to a task. Library builds and executables with a different
entry point omit this startup code.

The [Linux provider](linux.crs) uses pthreads and the
[syscall library](../../lib/syscall/README.md)
for futex waits and wakes. Windows uses the UCRT and address waits.

### Select a scheduler allocator

The [default provider](allocator.crs) calls `malloc` and `free`. To select
another trusted source, put `--task-allocator PATH` after the backend
selection and before the target options. The example root resolves this
path from the working directory. For example, use the
[trace provider](../../tests/tasks/allocator.crs) to fill new storage
with `0xA5`. It prints `A` for each successful allocation and `F` for each
release of a non-null pointer.

```sh
build/crust examples/tasks/main.crs --task-allocator tests/tasks/allocator.crs \
  -o build/tasks-trace examples/tasks/program.crs
build/tasks-trace
```

In a custom root, pass the allocator path as the third argument to
`tasks_build`. Use `"allocator.crs"` for the default. The builder resolves
relative paths from the scheduler directory. Use `host_path` to resolve
a path from the root file. Check its result before you call the builder.
If you list trusted sources directly, include exactly one allocator
source with [storage.crs](storage.crs).

Use Crust0 functions or external declarations in the allocator file.
Give helper functions a distinct prefix because the provider and client
share a namespace. The builder checks both signatures in the selected
file. The root must trust the provider to meet the following requirements.

- `ts_alloc(bytes: usize) -> *u8` must return at least `bytes` bytes of
  storage with the alignment of `malloc`. The storage can contain any
  byte values. Return null if allocation fails.
- `ts_free(data: *u8) -> unit` must release storage from the same
  provider. Accept a null pointer without effect.
- Support concurrent calls and release on a different thread. Keep the
  allocator available until the last reference to the pool expires.
  An event can keep this reference after `pool_shutdown`.

All pools in the build use the selected functions. Selection leaves
client allocation calls and storage internal to the operating system
and the native thread library unchanged.

### Atomic operations

The example root uses [the C adapter](c.crs) by default. To use
[the LLVM adapter](llvm.crs), select its package before the target options.

```sh
build/crust examples/tasks/main.crs --backend lib/tasks/llvm-package.crs tasks_llvm_build \
  --cflag=-O2 -o build/tasks-llvm tests/tasks/suite.crs
build/tasks-llvm
```

For a custom backend package, include [the operation table](register.crs)
and the adapter for your backend. Call `tasks_c_register` or
`tasks_llvm_register` after stage initialization and before emission.
Use these functions only with the trusted [task operations](atomic.crs).
They require a 64-bit target and all the task operation signatures.
If registration fails, discard the stage and report the error.

Each memory operation has a fixed memory order and requires a word-aligned
address. `ts_cas` uses strong compare-and-exchange. It uses sequential
consistency on success and acquire ordering on failure. The caller's
expected value stays unchanged.

Without registration, the [task operations](atomic.crs) call
`libatomic`. The builder supplies the link argument. To use these
functions with the stock C backend, select
`--backend stages/c/package.crs c_backend_build` in the example root.

## Choose a pool width

Call `available_parallelism()` to count the logical CPUs in the current
affinity mask. The result type is `Result!(u32, usize)`. The count includes
the host. Pass it directly to `pool_open` or select a smaller width.

```text
let value(width) = available_parallelism() else error(code) {
    return code as i32;
}
let value(pool) = pool_open(read host, width) else error(code) {
    return code as i32;
}
```

On Linux, the count applies to the calling thread. On Windows, the count
applies to the process mask in the caller's primary processor group.
The count measures CPU affinity only. A CPU time quota can reduce the
available processing time.

Each call reads the current mask. A change to the mask leaves the width
of an open pool unchanged. You can also select an explicit width without
calling `available_parallelism`.

The function returns `TASK_PLATFORM` if the system query fails or the
mask is empty. It returns `TASK_CAPACITY` if the mask needs more storage
than the function can allocate or the count exceeds the range of `u32`.

## Submit work

1. Call `pool_open(read host, width)` with a positive width. The width
   includes the host. A pool of width four starts three worker threads.
   For compute tasks, start with one participant per available CPU.
   If several workers share a CPU, a worker can lose its time slice
   before it makes the rest of a group available.
   Call `scope_open` for each group. Both operations return a `Result`
   with a `usize` error.
2. Get a `Context` with `scope_context(read scope)`. End its loan before
   `scope_finish(mut scope)`.
3. Call `spawn!(S)(read ctx, move state, callback, move deps)`. Use
   `deps_new()` for an independent task. On rejection, `Rejected!(S)`
   contains the original state and an error. Submission consumes the
   dependencies in both cases.
4. Save the `Task!(S)` for exclusive access to the result. Call
   `task_poll!(S)(read task)` to check the status. To get an event for
   a join or a dependency, call `task_event!(S)(read task)`. Pass the event to
   another task with `deps_add`. Check its return code. The list retains
   an error until submission or drop.
5. Call `scope_finish` to close root submission. Its event includes
   descendants and external operations. A callback can still submit
   children with its own `Context`. A child can start before `spawn` returns.
   The parent can finish independently or await the child event.

### Submit a task without a result handle

Use `spawn_detached!(S)` when the caller only needs the outcome of the
scope. It takes the same arguments as `spawn!(S)`. On success, the
`Result` contains `true`. On rejection, it contains `Rejected!(S)` with
the error code and the original state. Both paths consume the dependencies.

```text
let value(accepted) = spawn_detached!(S)(read ctx, move state, callback, move deps) else error(e) {
    return fail(e.error);
}
```

The task stays in its scope. It can yield, wait for inputs and submit
children. The scheduler destroys its state once before it retires the
task. This also applies if cancellation or input failure prevents the
first callback. Join the finish event to observe the scope outcome.
Use `spawn` if you need a separate completion event or the final state.

### Submit a batch of independent tasks

Use a `TaskBatch` to submit several ready tasks to one scope. The batch
borrows its `Context`. Keep it on the submitting thread. Each task can
have a different state type and callback. Use the same callback and
transfer rules as for `spawn_detached`.

```text
var batch: TaskBatch = batch_open(read ctx);
var i: usize = 0usize;
while i < count {
    var status: usize = batch_add!(usize)(mut batch, i, run_index);
    if status != TASK_OK {
        return status;
    }
    i = i + 1usize;
}
return batch_submit(move batch);
```

`batch_add` consumes the state on every call. If allocation fails, the
call destroys that state and returns `TASK_CAPACITY`. Later additions
also destroy their inputs and return the same error. Dropping the batch
destroys all stored states without running a callback.

`batch_submit` consumes the batch. It admits all tasks or rejects the
whole batch. On rejection it destroys the stored states and returns the
allocation error, `TASK_CANCELLED` or `TASK_CLOSED`. An empty batch with
no error returns `TASK_OK`. On success, callbacks can start before
`batch_submit` returns. Execution order is unspecified. Each task can
yield, wait and submit children. Join the scope to check their outcome.

The batch uses the task slots for storage. It needs no separate array.
In a pool with more than one participant, the scheduler can group tasks
when the batch contains at least four tasks per participant. Divide the
batch count by the pool width and round down to get the share per
participant. The usual group size is this share, up to 16 tasks. The
last group can be smaller. Each group uses one deque slot.

The scheduler estimates how much help each participant gets. Each queue
search or direct successor counts as one turn. This includes searches
that find no task. At each successful nonempty submission, the scheduler
compares the turn counter with the target from the previous submission.
The initial target is zero.

If the counter exceeds the target, the scheduler uses one slot per task
when all tasks fit. This lets a second worker take a task while the first
worker waits for CPU time. If there are too few slots, the usual group
size applies. Tasks that do not fit in the deque go to inboxes individually.

If the new batch has fewer tasks than participants, it cannot show how
many participants can help. The scheduler sets the next target to the
current counter plus the pool width. It discards the previous adjustment.

For other batches, start with three times the share for the new batch.
If the pool can check the owner's progress, limit this value to half
the batch count, rounded down. In a small pool, three shares can cover
the full batch. Add the value to the current counter.

Adjust this target for recent work. Subtract the old target from the
current counter. Divide this signed difference by four, round toward
zero and multiply by three. Subtract the result from the new target.
This reduces changes between individual tasks and groups when
successive batches have different sizes.

The participant that takes a group puts the remaining tasks in its
own deque or in shared inboxes before it runs the first callback.
Other participants can take those tasks. Each task still has its own
state and contributes to scope completion. A pump runs at most one step.

Tasks stay private until submission. For long compute jobs, compare
smaller batches with individual submissions so workers can start while
the caller prepares more tasks. Use `spawn_detached` for initial
dependencies or to recover the state on rejection.

See the [burst client](../../benchmarks/tasks/burst.crs) for all three
submission methods.

### Callback requirements

A [checked callback](../../docs/ownership-model.md#transfer-and-sharing-capabilities)
has the type `fn(mut S, read Context) -> Step`. Move all necessary data into
`S`. The checker requires closed ownership, transfer permission, and
domain-free cleanup. A callback has exclusive access during each invocation.
Each invocation receives a new `Context` for the thread that runs it.
The next invocation can run on a different thread. Keep callbacks and
destructors bounded. Never block a worker on a device, task, or lock held
by a suspended task.

| Step | Effect |
| --- | --- |
| `done()` | Publish success. |
| `fail(code)` | Publish an error or cancellation. |
| `yield_task()` | Return the worker and queue another invocation. |
| `await_tasks(move deps)` | Resume when all inputs succeed. An empty list yields. |

Save the next phase in the state before a yield or wait. Use `task_empty`
and `task_replace` to store a child handle in a state field. The first
observed input failure ends the wait and skips the next invocation.
Concurrent failures can arrive in any order.

**Keep dependencies acyclic.** Never wait for the finish event of your own
scope. Submission examines only the supplied inputs. It costs `O(1 + k)`
for `k` dependencies, excluding allocation and contention. A cycle can
stall until cancellation. Events can cross scopes in one pool. Use an
external completion to connect pools.

## Host participation

The host submits work to its own deque. Workers can steal from this
deque while the host runs application code. The host can run any ready
task in the pool during a join, a pump call, or shutdown. Release locks
that these tasks need before you call these functions.

- `event_join(read host, read event)` runs work in the event's pool until
  the event has a terminal status. With native atomics, an empty search
  starts a short poll of the event. An inbox entry or a change in the
  notification counter ends the poll early. Before sleep, the host
  registers for wakeup and checks the event and queues again. Either
  completion or new work can wake the host.
- `pool_pump(read host, read pool)` runs at most one ready task step or
  external notification. It returns true if it ran one. It returns false
  if it finds no work or the pool has stopped. It never waits for work
  to arrive. A callback runs until it returns.
- `task_poll!(S)(read task)` and `event_poll(read event)` only read the
  status. Neither call waits or runs work.

At width one, the host is the only executor. Use a join or pump to make
progress before shutdown. If an event loop supplies external completions,
alternate device service with pump calls. Limit the number of calls per
iteration so that a task that yields often cannot delay device service.
When one pool depends on a second pool, make sure that the second pool
can run while the host waits in the first pool.

When a task or external notification makes a successor ready, a worker
can run that successor directly. A host in `event_join` can do the same
while the target event is pending. After at most three direct steps,
the participant checks the queues again. This gives inbox entries and
tasks that yield a turn during a long chain. A pump always puts a ready
successor in a queue.

## Worker notification

The first task in a deque requests a worker. If a worker is already
on its way to that deque, it checks the deque first. After a successful
steal, the worker can request another worker before it starts the
callback. The decision uses the remaining queue depth and the number
of workers on their way to the deque. A burst can use all workers.

For a deque request, the scheduler prefers an idle worker that shares
a cache with the thread that requests help. This thread can be the
deque owner or a worker that took a task. The scheduler checks up to
16 workers, starting at the head of the idle list. It selects the first
match. If there is no match, it selects the head. Requests from shared
inboxes and requests during shutdown always use the head.

Pools with at least three participants check the cache layout at startup.
Linux uses the L3 cache lists in sysfs for CPUs in the initial affinity
mask. Windows uses the processor group and last-level cache index from
the system CPU sets. If the system reports only one cache or the cache
layout is unavailable, the scheduler uses the head of the idle list.

Each worker samples its CPU before it joins the idle list. A thread that
requests help samples its CPU before it takes the parking lock. A thread
can move after either sample. A CPU outside the map has no preference.
The pool leaves thread placement to the operating system. To refresh
the cache map after a change to the set of CPUs, open a new pool.

With native atomics, the first worker that receives a batch request
can give the owner time to finish short tasks. This applies to pools
with at least three participants. At startup, the operating system
must report at least one available logical CPU per participant. If
the pool has more participants than available CPUs, a waiting worker
could use the CPU that the owner needs.

The batch must have at least one task per participant. All tasks must
fit in separate deque slots. If the owner's turn count exceeds the
previous target, the scheduler records the first position for a steal.
Separate slots alone give no information about callback time. Batches
with fewer than four tasks per participant always use separate slots.

A worker that finds this position unchanged and at least two slots
available checks the owner's progress. It keeps its reservation for
up to 16 rounds of 2,048 checks of the
notification counter. It stops on a new notification. If the initial
slot count was at most the pool width and the deque becomes empty,
the worker uses the remaining rounds for the empty deque check below.
Otherwise, it stops if the owner takes fewer than four slots in a
round or adds work. The worker then releases the reservation and tries
to steal. A successful steal advances the position. Other workers can
take work throughout this interval.

The owner can finish a task before the requested worker arrives. With
native atomics, a worker that used all its private polls and finds the
deque empty keeps its reservation for a short time. This lets one
worker cover repeated requests from the same deque. It checks the
notification counter up to 2,048 times per round. It stops on a new
notification, an unchanged owner index at the end of a round, or
after 16 rounds. The worker releases the reservation and checks the
deque again. The host can stop helping at any time.

External completions and overflow tasks go to shared inboxes. An empty
inbox needs only an atomic read. The first entry requests a search.
Each participant that takes an entry requests another search if more
entries remain.

Workers search the queues outside the parking lock. The search starts
at a random participant and wraps at the pool width. An empty search
checks all participants, including the host. A worker records
the notification counter before the search. With native atomics it checks
the counter before it takes the parking lock. After useful work it can
repeat this check up to 512 times. A change starts another search.
Otherwise the worker registers as idle and checks the counter again
under the lock. This last check covers arrivals during registration.

Several workers can finish a burst together. During registration or
notification, a thread tries to acquire the parking lock up to 2,048
times with native atomics or 16 times with `libatomic`. If the lock
state shows that a thread can be asleep, the caller stops polling
and uses the wait protocol immediately.
A producer releases the parking lock before it calls the operating
system to wake a worker.

After useful work, a worker polls its own wait word for a short time
before it sleeps. A notification during this poll ends the poll
immediately. A longer poll reduces the risk of a late wake between
compute batches, but can use more CPU time when the host only observes
completion. With native atomics, the initial limit is 81,920 loads.
Each miss divides the limit by six. With `libatomic`, the initial limit
is 12,288 calls. Each miss divides the limit by four. A task resets the
limit.
The host uses at most 1,536 native status checks and skips
the poll with `libatomic`. See [the benchmark procedure](../../benchmarks/tasks/README.md#separate-host-waits-from-worker-polling)
to test these limits on your system.

## Task storage

The scheduler checks array sizes for overflow before allocation. At
startup it clears the pool header, worker metadata and CPU cache map.
It writes each deque entry before it makes the entry available to other
threads.

The host and each worker have separate [arenas](storage.crs). Each arena
allocates slabs of 128 slots on demand. The arena clears the requested
object in each slot when it issues the slot. On x64, each task uses one 256-byte
slot. This includes 104 bytes for the callback, the result flag, padding,
and state. If the payload exceeds 104 bytes, the scheduler allocates it
separately.

Each scope and its finish event share one 256-byte slot in the host
arena. The slot stays in use until the work ends and you release the
scope and all references to the finish event.

Each pending input uses one 64-byte slot for its dependency edge. A
task with an inline payload and eight pending inputs uses 768 bytes of
slot storage. A dependency list stores its first eight event references
inline. For each additional group of up to eight references, the list
allocates one block. The list releases these blocks when you drop it.

Workers reuse local slots directly. A worker uses an atomic compare
and exchange to add up to 16 slots to a remote free list. When the
local list is empty, the owner takes the entire remote list with one
atomic exchange. A worker sends a partial batch
when the destination changes, before it parks, and before it exits.
Releases without a worker context return slots immediately. The pool
frees its slabs when the last pool reference expires.

## Observe results

Use `task_poll!(S)(read task)` to check a task directly. The handle
keeps its result claim. An empty handle causes a trap. If you already
have an event, use `event_poll(read event)`. Use `event_clone` to make
another observer.

Both polls return `TASK_PENDING` or a terminal code. A terminal code
makes the task's writes visible to the caller.
Use [a host join](#host-participation) to wait for
the terminal code. In a callback, use `await_tasks` to
release the worker during the wait.

`TASK_OK` means success. `TASK_CANCELLED` indicates cancellation. The
[status constants](types.crs) also identify closed admission, allocation
failure, pool mismatch, and thread startup failure. Use codes from 16
through `0xfffffffe` for application errors.

After any terminal outcome, `try_take!(S)(move task)` returns the state.
On a pending or empty handle it returns the handle in the error case.
`task_take!(S)(mut task)` requires a terminal task and empties the handle.
A failed task can have partial results. Check the event before using them.
Dropping a handle releases its result claim. Accepted work continues.
The last owner destroys untaken state. An event can retain slab storage
after state destruction.

## External work and shutdown

Call `external_begin(read ctx)` before dispatch. On success, use
`external_event(read pair)` to obtain the event. Move the pair into
`external_completion` to get the unique token. Give the token and all
required buffers to the provider. The provider can finish inline or on
another thread.

Call `complete(move token, status)` once, after the last buffer access.
On dispatch failure, recover the token and buffers, then complete with
an error. Dropping an unresolved token traps. Completion publishes the
status and queues the notifications. A pool participant delivers them and retires
the operation. The provider executes no task callbacks.

`scope_cancel(read scope)` closes admission and releases suspended tasks
from their waits. Running callbacks can poll `cancelled(read ctx)`.
A cancellation request leaves accepted external operations live. Wait
for the provider to confirm retirement before reusing its buffers.

Finish or cancel each scope before drop. A dropped closed scope can still
have live work. Keep external services active until retirement. If the
host services device events, pump the pool and the device queue until
the finish event completes. Call `pool_shutdown(read host, mut pool)` before pool drop.
It closes roots, drains accepted work, and joins workers. Terminal handles
remain valid after shutdown.

See the [tests](../../tests/tasks/suite.crs) for nested submission,
external completion, and cancellation. The [steal test](../../tests/tasks/steal.crs)
forces two competing claims on the same queue. See the
[benchmark](../../benchmarks/tasks/README.md) for scheduling measurements.
