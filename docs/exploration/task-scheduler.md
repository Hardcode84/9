<!-- SPDX-License-Identifier: Apache-2.0 -->

# An owned task library for Crust

2026-12-22. Design proposal. The signatures below describe a proposed library.
See the [task library guide](../../lib/tasks/README.md) for the implemented interface.

Build `lib/tasks` as an optional native package. Give each pool exactly `N > 0`
persistent workers. A task owns data and a step function. Each invocation runs
to return. To suspend, the function saves its next phase in its data and returns
the events it needs. This releases the worker and its stack.

**The caller must keep dependencies acyclic.** Never search for cycles on
submission, resumption, or completion. Keep only the edges that active waits
need. No central graph, topological order, or task history is necessary.

## First application

Use the Spinward frame loop as the first integration test. Start prediction and
sound work in parallel. Start room generation in a streaming scope. Move its
result into an upload request. The renderer owns the request until the GPU
finishes. Make the frame depend on its upload event and prediction result.
Keep window operations and presentation on the application thread.

With one worker, hold the GPU completion and verify that sound work still
finishes. Cancel the frame while another frame uses the same room. The room
must stay live. Release the GPU completion and check the displayed frame,
buffer releases, and scope results. This tests real ownership across scopes
and a device boundary.

## Sources for the design

- Crust [native jobs](../../stages/parallel/README.md) split an array by
  stride. [The runner](../../stages/parallel/jobs.crs) joins before return.
  Keep this entry point for borrowed batches. Long-lived tasks need owned data.
- Use [oneTBB scheduling rules](https://uxlfoundation.github.io/oneTBB/main/tbb_userguide/How_Task_Scheduler_Works.html)
  for local execution and stealing. The [preview dependency API](https://uxlfoundation.github.io/oneTBB/main/reference/source/task_scheduler/task_group/dynamic_dependencies.html)
  connects predecessors before submission of the successor.
  [Async nodes](https://uxlfoundation.github.io/oneTBB/main/reference/source/flow_graph/async_node_cls.html)
  use a [gateway](https://uxlfoundation.github.io/oneTBB/main/reference/source/named_requirements/flow_graph/gateway_type.html)
  to account for work outside the pool. Give that obligation to a unique owner.
- Spinward revision `05feb4c` describes tasks and external events in
  `docs/runtime/scheduler.md`. Keep its ownership split and acyclicity rule.
  See `src/game/tasks/root-frame.crs` and `src/app/streaming/tasks.crs` for
  consumers. In `src/runtime/scheduler/`, `node.crs` and `event.crs` use a
  common gate, `memory.crs` locks shared bins, and `platform.crs` posts on
  enqueue. Measure these costs separately.

## Ownership and interface

| Value | Owner and rights |
| --- | --- |
| `TaskHost` | The trusted entry point lends this capability to the application. |
| `Pool` | One host owns the workers and queues. |
| `Scope` | One host admits roots, cancels work, and requests a finish event. |
| `Context` | Borrowed submission authority. The host gets root authority. A running step gets child authority. |
| `Task!(S)` | One movable owner can take the final state once. |
| `Event` | A transferable, shareable observation of pending, success, failure, or cancellation. Clone explicitly. |
| `Dependencies` | Owns event references. Submission or suspension consumes the list. |
| `Completion` | One movable owner must resolve an external operation once. |
| `ExternalPair` | Owns the initial event and completion token. Split them before dispatch. |

Proposed signatures use [Result](../../lib/result.crs). `Rejected!(S)` contains
an error and the original state. `Outcome` contains a terminal status and cause.
`Status` also permits pending. `deps_add` consumes the reference and reports
success or an allocation or size error. On error, discard the list and
propagate the error before scheduling.

```text
pool_open(host: read TaskHost, workers: u32) -> Result!(Pool, Error)
scope_open(pool: read Pool) -> Result!(Scope, Error)
scope_context(scope: read Scope) -> Context from scope
spawn!(S)(ctx: read Context, state: S, run: fn(mut S, read Context) -> Step,
          after: Dependencies) -> Result!(Task!(S), Rejected!(S)) transfers(state)
task_event!(S)(task: read Task!(S)) -> Event
try_take!(S)(task: Task!(S)) -> Result!(S, Task!(S))
event_clone(event: read Event) -> Event
event_poll(event: read Event) -> Status
deps_new() -> Dependencies
deps_add(deps: mut Dependencies, event: Event) -> AddStatus
external_begin(ctx: read Context) -> Result!(ExternalPair, Error)
complete(token: Completion, result: Outcome) -> unit
scope_cancel(scope: read Scope) -> unit
scope_finish(scope: mut Scope) -> Event
event_join(host: read TaskHost, event: read Event) -> Outcome
pool_shutdown(host: read TaskHost, pool: mut Pool) -> unit
```

Use the [ownership stage](../ownership-model.md) at the package boundary.

- Require closed, movable `S` with domain-free cleanup. Check `transfers(state)`
  directly at every public entry that sends state. A generic container alone
  cannot establish this property. Reject stored loans, raw pointers and
  thread-bound owners, including nested fields.
- Accept a named checked function with the indicated borrow modes. A step
  has exclusive access to `S` until return. It can run on a different worker
  next time. Neither borrow can escape. Only the trusted provider can make a
  child context. Keep pool, scope, and context outside transferable state.
  End the root context loan before calling `scope_finish`.
- Declare the opaque task and completion owners `send`. Declare events `send`
  and `share`. Keep constructors and erased pointers private. A task handle
  has one pointer. Only a successful transfer can create a live handle.
- `try_take` returns the handle if pending. After any terminal outcome it
  returns the state, including partial state on failure. Check the event for
  the outcome. A dependent that needs the data must also receive the moved
  task handle. Other observers get only an event.
- Dropping a handle releases the result claim. Accepted work continues.
  The last execution or result owner destroys untaken state exactly once.
  Event observers cannot extend the lifetime of the contents of `S`.

## Running and waiting

A step returns `done()`, `fail(cause)`, `yield_task()`, or
`await_tasks(move deps)`. Yield places the task behind other ready work.
An empty wait yields. A successful wait schedules the next invocation.
The first unsuccessful input observed supplies the cause. Skip the next
invocation and propagate that outcome. Concurrent causes have no fixed order.

### Spawn from a running task

Every step can call `spawn` with its borrowed `Context`. The child belongs
to the same scope and receives its own context when it runs. This rule
also applies to resumed steps and to all descendants. The host can call
`scope_finish` before the first step runs. Only root admission closes.

Push a ready child onto the current worker's deque. A peer can steal it
before `spawn` returns. Never invoke the child on the parent's call stack.
With one worker, the parent must return a step before the child can run.

For example, split an input into two owned parts and combine the results.
In this pseudocode, `?` handles rejection by releasing the returned input
and returning `fail(cause)`.

```text
parent_step(state: mut Parent, ctx: read Context) -> Step
    if state.phase == start
        left, right = split_input(mut state)
        a = spawn!(Part)(read ctx, move left, part_step, deps_new())?
        b = spawn!(Part)(read ctx, move right, part_step, deps_new())?
        save both handles in state and set state.phase to combine
        return await_tasks(events of both saved handles)
    take both completed states and combine their values into state
    return done()
```

If the second spawn fails, the scope still accounts for the first child.
A parent that needs no result can drop the child handle and return `done()`.
The parent event can then signal before the child event. The scope finish
event must wait for both.

### Wait across scopes

Allow events from another scope of the same pool. Reject foreign pool events
before registration. Bridge separate pools through an external operation.
Initial dependencies refer to issued events. Later waits and external
providers can create cycles. For example, a child that waits for its own
scope to finish prevents that scope from finishing. Such waits can stall
until the host cancels them. Cancellation cannot retire a device operation.

Only a host can open a pool, join an event, or shut down a pool. Require
a loan of the opaque `TaskHost` for these operations. The trusted entry
point supplies this loan to `task_main`. Give `TaskHost` no transfer or
sharing permission. A join never executes tasks.
Steps and state cleanup must be bounded and nonblocking. The type checker
cannot prove this property for arbitrary application code.

## External completion

1. To delay a launch, submit a short launch step after its inputs. Once ready,
   call `external_begin`. Reserve the event, notification link, and one scope
   obligation before the provider can call back.
2. Keep the event. Give the provider the token and the buffers it needs.
   A rejected request must return both. Resolve the token with the submission
   error and reclaim the buffers. The provider can also complete inline.
3. Return `await_tasks` on the event, or give the event to downstream tasks.
   The renderer can drain a request queue on the application thread.
   A blocking driver needs an independently serviced thread outside the pool.
4. After the last device access, the provider publishes the outcome with
   `complete`. Use the reserved link to queue notification work. The caller
   publishes one entry independent of the number of waiters. It
   never executes a task or waits for a worker to accept the notification.
5. A worker drains the notifications and retires the scope obligation.
   A cancelled request needs confirmation that the provider released the
   buffers. Dropping an unresolved token is a contract error. Report it
   immediately. Treating that drop as completion would permit premature reuse.

Keep the application event pump active until the finish event is terminal.
Joining on the only thread that can signal a pending event would deadlock.
Use `event_poll` in the pump. The event reports status only. To deliver data,
move a separate owned reply channel or buffer lease into the request.

## Scheduling and storage

- Pass the current worker in the borrowed `Context` for each step. Use a
  null worker for root submissions. A resumed task can change workers.
  Keep the worker pointer out of the saved task state.
- Give each worker a bounded [Chase–Lev deque](https://doi.org/10.1145/2517327.2442524).
  Push and pop the newest item locally. Start a steal at a random peer and
  take its oldest item. Use atomic slots and one winner for the last item.
  A thief can dereference a slot value only after it wins. Keep the rings
  alive through worker join. Test index wrap and slot reuse.
- Place root submissions, external notifications, and deque overflow in
  sharded FIFO queues with intrusive links. Any worker can drain a batch.
  Keep yields in a local FIFO. Service both FIFO sources at bounded intervals
  even under continuous local spawning. Run a sole yielding task again
  without waking a peer. Check incoming work between invocations.
- Before parking, register as idle, then recheck all work sources and the
  wake sequence. Sleep only if the sequence still matches. Order publication
  and idle registration so the producer sees the sleeper or the sleeper
  sees the work. Wake one idle worker when work becomes available. A worker
  that finds a backlog can wake another. Avoid a system call per local push.
- Allocate a task header, event, and small aligned state in one worker-local
  slab slot. Use separate storage for large state. Only the current worker
  can return a slot directly to its local list. For other workers and for
  drops without a worker, use the remote list of the original arena.
  Collect these slots in batches. An event can pin a slot after state
  destruction. Retain the slab until the last handle and internal reference
  retire, even after shutdown.
- Keep the scheduling policy in Crust. Compile the queue and wait code once
  and specialize the step and drop adapters for each state type. Select Linux
  x64 and Windows x64 thread, parking, and atomic providers in the package.
  Follow [native jobs](../../stages/parallel/README.md) and the script
  [Linux](../../stages/script/platform_linux.crs) and
  [Windows](../../stages/script/platform_windows.crs) adapters. Keep the C99
  seed unchanged. The package requires neither SDL nor oneTBB.

## Dependency protocol

Use the same registration operation for spawn and await. Skip registration
for a ready task with no inputs. Give each pending event a short lock and a
list of waiters. Divide the parked tasks of each scope into shards.

1. Register an await only after the step returns. Consume the initial run of
   terminal inputs with acquire reads. If all inputs are terminal, queue the
   outcome directly. No waiter, shard lock, or event lock is necessary.
2. At the first pending input, reserve space for all remaining links before
   publishing any. Keep a small list inline. Check counts and allocation
   sizes. Return the original state on spawn rejection. Fail an accepted
   task if the wait allocation fails. Its result owner can take the state.
3. Take the wait's shard lock and check cancellation. Under each event lock,
   recheck the status. Either consume the outcome or insert a link and add
   one to the pending count. Each occurrence of a repeated event counts
   separately. Park the task only if the count is positive. Apply any
   observed failure before unlocking.
4. Publish the outcome once with release ordering. Remove each waiter under
   the event lock. Release that lock before taking the wait's shard lock.
   Decrement the count under the shard lock. At zero, remove the wait and
   queue exactly one continuation or terminal action. Publish the queue
   entry with release ordering and acquire it before execution.
5. On cancellation or the first failed input, use the shard lock to unlink
   remaining subscriptions under their event locks. Give each link a back
   pointer for constant-time removal. Decrement only for links still present.
   A notifier that already removed a link owns its decrement. Keep the wait
   and its event references alive until the count reaches zero. Process
   failure chains iteratively. Never call user code or cleanup under a lock.

An inline completion publishes before the first subscription. The acquire
read in step 1 observes the result. A completion during registration must
pass the recheck in step 3 or deliver its notification after the shard
unlocks. A notifier that races with cancellation keeps the count positive.
Its target cannot enter a later wait early.

For `k` inputs, registration costs `O(1 + k)` and a successful completion
with `d` waiters costs `O(1 + d)`. Failure also pays for the other links it removes. Charge
each link once for insertion and once for removal. These bounds exclude
contention, allocation, and user code from these bounds. Submission cost
is independent of graph depth.

## Scope lifetime

Count accepted tasks and external operations before they become visible.
Use one atomic count per scope. Serialize host admission with closure.
A child needs only its parent's live reference and a count increment.
If cancellation races with admission, either reject the request or account
for it through retirement. A running parent keeps its scope live until it
registers all its children and retires. `scope_finish`
closes root admission and returns immediately. Signal the finish event when
the closed scope reaches zero. Report the first failure or cancellation.

Cancellation closes admission, sets a flag, and visits only the parked lists
of that scope. Queued tasks check the flag before entry. Running tasks can
poll `cancelled(ctx)`. At return, cancellation suppresses further steps.
Cancellation leaves other scopes and their producers intact.

Require an explicit finish or cancellation before scope drop. Retain the
internal scope until retirement. Shutdown closes new scopes and roots,
drains accepted work with child admission intact, then joins workers.
Require explicit shutdown before pool drop. Report lifecycle violations.
No destructor may block waiting for an external callback.

## Acceptance tests

- Run the frame test first. Compare with Spinward at matched input, worker
  count, compiler flags, and output. Record event order constraints, final
  frame bytes, resource lifetimes, throughput, and median and p99 latency.
- With one worker, submit a parent behind an external event. Call
  `scope_finish` and then signal the event. Have the parent spawn and await
  a child. Have the child spawn a grandchild and return immediately.
  Hold the grandchild on a second external event from another scope.
  Verify that the parent completes and the finish event stays pending.
  Release the grandchild and verify that the scope finishes.
- Repeat the Spinward `tests/scheduler/behaviour.crs` benchmark with one
  and four workers. Run 10,000 yields and 10,000 waits on eight copies of
  one complete event. Also test eight distinct producers, a wide fork and
  join, an uneven tree, and a deep chain. Compare equivalent CPU work with
  oneTBB. Measure pool startup separately.
- Proposed gates after warmup and reservation are zero system allocations
  per small task, zero park or wake calls per sole-task yield, and no
  pool-wide lock on local spawn or completion. Target a four-worker median
  below twice the one-worker cost on the serial yield test. Reject a change
  that regresses matched frame p99 by more than 5% across repeated trials.
- Hold fan-in fixed and increase the live chain length from 100 to 100,000.
  Count inspected edges per submission. Only the supplied inputs may be
  visited. Measure steals, queue overflow, wake latency, and retained bytes
  with long-lived observers.
- Test inline, late, failed, and racing completions, cancellation during
  registration, scope closure during child launch, last-item steals, idle
  transitions, partial pool startup, and allocation failure. Count moves,
  drops, and callback entries. Check progress with one worker and a delayed
  external producer. Run native stress tests on both targets and use address,
  undefined behavior, and thread sanitizers on supported builds.
- Compile checked clients against imported interfaces. Reject borrowed and
  nontransferable state, retained contexts, forged owners, and token reuse.
  Test the trusted provider separately for exactly one terminal publication,
  valid callback loans, and cleanup after worker shutdown.
