<!-- SPDX-License-Identifier: Apache-2.0 -->

# In-process script JIT

Design proposal, 2026-12-22. The first target is Linux x86-64 with the
System V host ABI. The current [seed](bootstrap.md) and
[source runner](source-runner.md) keep their execution contracts.

Use a **trusted code generator with constrained emission**. Compile a script
once. Give each instance a private data arena and a protected stack of
script frames. At an interrupt point, a running instance can return control
to the host. The host can run another instance on the same thread and then
resume the first one.

The host selects when to request an interrupt. There is no instruction
counter, execution budget, or automatic time limit.

## First application

A simulation host updates two independent sets of positions. It loads the
same script for both sets. The host copies each set into its own instance
and passes offsets to the script.

```crust
fn integrate(positions: *f64, velocities: *f64, count: usize, dt: f64) -> unit {
    var i: usize = 0usize;
    while i < count {
        positions[i] = positions[i] + velocities[i] * dt;
        i = i + 1usize;
    }
}
```

For instance A, use positions `[1, 2]`, velocities `[4, -2]`, and `dt = 0.5`.
Request an interrupt at the first loop back edge in A. Run B to completion
with positions `[7, 9]` and velocities `[2, 4]` at the same offsets. Use the
same time step. Resume A. The host must read `[3, 1]` from A and `[8, 11]`
from B. Repeating the first update in A would give `[5, 1]`.

## Trust boundary

Treat the source, all script values, and every byte in the data arena as
untrusted. Require the following properties even if the script breaks the
[raw memory contract](crust0-spec.md#8-storage-and-raw-memory).

- Script data accesses stay inside the current arena.
- The emitter controls all native branch targets and protected storage
  addresses. The runtime keeps host addresses private.
- A script can use only the host operations that its instance grants.
- A script trap stops that invocation. Other instances can continue.

Trust the host, frontend, code generator, runtime, platform adapter, and
each granted host operation. A defect in any of them can compromise the
process. The runtime accepts only code that this generator produces in
the current process. There is no independent machine-code verifier.

The script can corrupt its own writable data. Confinement gives no guarantee
of object bounds, ownership, or lifetime. The design also excludes timing
and speculative side channels, resource exhaustion, and guaranteed progress.
A host that never requests an interrupt can wait forever.

## Compile and publish a module

Link the [frontend](../include/crust0.h), a trusted Crust backend built
with the application, and a small platform adapter into the host. Keep
the backend separate from the C99 seed. Execution requires no external
assembler, linker, JavaScript engine, WebAssembly runtime, or child process.

1. Read a declaration unit with `crust_read`. Run `crust_collect`,
   `crust_resolve`, and `crust_check` in a fresh context. Keep the host in
   control of all inputs. Never execute a script as a compilation program.
2. Check the selected script profile. Reject unsupported operations and
   imports outside the host interface with a source location.
3. Plan the data layout, frame slots, branch labels, and interrupt points.
   Emit machine instructions into a private writable, non-executable mapping.
   Resolve all labels. Check buffer capacity and relative branch ranges.
4. Seal the code as read-only and executable. Keep no writable alias.
   Require the platform adapter to enforce these permissions. For Linux,
   see [mprotect(2)](https://man7.org/linux/man-pages/man2/mprotect.2.html).
   On failure, release the mapping and report the error.
5. Publish the immutable module only after all steps succeed. Retain its
   layout, initial data, entry points, resume targets, and source locations.
   Copy all required data before the frontend context is destroyed.

Bound source nesting during parsing and traversal. Check all size
calculations before allocation. On any failure, release all resources
of the incomplete module and return a diagnostic to the host.

A live instance holds a reference to its module, including while suspended.
Release the code only after the last reference is gone. Reject external
machine code, cached code images, and script-supplied backend operations.

The current [assembly stage](../stages/asm/README.md) emits text for native
programs. Its [emitter](../stages/asm/emit.crs) can take a native stack
address and copy bytes through native pointers. Its
[Linux target](../stages/asm/target_linux.crs) rejects floating-point code.
Use a dedicated byte emitter for the script profile.

## Instance memory

Allocate all instance storage before entry. Keep three regions separate.

| Region | Contents | Access |
| --- | --- | --- |
| Module | Code and immutable tables | Shared by instances of this module |
| Data arena | Constants, host input and output, script objects, addressable locals | Script offsets and checked host copies |
| Protected instance storage | Arena base, frame stack, resume state, interrupt flag, import bindings | Runtime and fixed emitter operations only |

Choose one power-of-two arena size `N` per module. For example, use 16 MiB.
Zero the arena before its first use and before reuse by another instance.
Copy the module's initial data into the cleared arena.
Reserve a low interval for null. Put constants and strings next, then
writable data. Allocate addressable local storage down from the high end.
Fix the lower limit for this stack when the host sets up the data area.
Keep the cursor and its saved values in protected storage. Check space
before each frame allocation. Never wrap a stack cursor with the arena mask.

### Pointers and memory operations

Keep the 64-bit pointer layout and the normal field sizes and alignments.
A data pointer contains an unsigned byte offset. Null is zero. Pointer
comparison and casts to and from `usize` use the stored bits. Taking an
address produces an offset. Only a memory operation forms a native address.

For each nonempty access, apply these steps as one emission template.

1. Compute the complete effective offset, including scaled indices and field
   offsets. Use unsigned 64-bit arithmetic for the machine calculation.
2. Set `o = effective & (N - 1)`. This gives the unsigned remainder modulo `N`.
3. Trap if `o` is in the null interval. For a write, also trap if `o` is
   below the first writable offset.
4. For a width of `w` bytes, require `w <= N` and `o <= N - w`.
   Perform the subtraction only after the first check succeeds.
5. Access exactly `w` bytes at `base + o`. Add no further displacement.

An eight-byte store at `N - 1` would write seven bytes beyond the arena
with a start mask alone. Trap before the store. Use the same rule for
scalars and blocks. This avoids extra tail storage and gives the host one
rule for the last legal byte. The mask confines invalid pointer arithmetic.
The language rules for valid pointer arithmetic still apply.

Check both spans of a block copy before the first write. A zero-byte copy
accesses no memory. Preserve left-to-right evaluation and take a snapshot
of an aggregate value before a store can overwrite its source. Use private
temporary storage for snapshots. Never copy native pointers, saved registers,
or uninitialized host padding into the arena.

## Constrained emission

Give the backend operations for arithmetic, arena access, fixed frame slots,
branches, calls, polls, and exits. Keep instruction encoding private to these
operations. Use fixed instruction forms and a fixed set of scratch registers.
Encode literal values only in designated data fields. Provide no raw byte,
arbitrary native address, or inline assembly operation to the script.

- Reserve `r15` for the arena base and `r12` for protected instance state.
  Only the entry stub loads them. Keep the host stack pointer under the
  control of the stub and the host ABI.
- Bind direct branches to labels that the emitter creates at operation
  boundaries. Never expose a target inside an access, poll, or call sequence.
- Represent a function value by a module table index. Before an indirect
  call, check the index, entry kind, and exact function type. Use the target
  from the immutable table. Keep return and resume targets in separate
  protected tables.
- Check integer divisors, signed division overflow, and shift counts before
  the corresponding instructions. Route failures and explicit `trap`
  statements to the common trap exit.
- Use scalar SSE2 operations for the example. Follow the
  [numeric profile](crust0-spec.md#floating-point-operations) on each entry
  and resume. Restore the host floating-point environment on each exit.

## Calls and suspension

Use one native entry from the host for each run or resume. Implement script
calls as jumps between generated functions.

1. Evaluate the callee and arguments once. Check both stack capacities
   before changing either cursor. Stack exhaustion traps.
2. Save the caller's live values and return target in protected storage.
   Set up the callee's frame and arguments. Poll at the callee entry.
3. On return, release the callee's frame, restore both cursors, and transfer
   the result to the saved continuation. A return from the outermost frame
   completes the invocation.

Keep all addressable script objects in the arena. Use fixed protected slots
for compiler temporaries and saved values. A saved script value remains
untrusted. Only the emitter can write a continuation slot. Recursion consumes
instance storage without growing the native call stack.

### Interrupt points

Poll at every function entry, including the initial invocation and recursive
calls. Poll after each host operation. Within each function, poll on each
taken edge whose destination is at or before the branch in the final code
layout. Include `continue`, `goto`, and loops that the emitter creates.
Every cycle must pass a poll. Keep each poll outside host callbacks and
outside the sequence from an address check to its memory access.

Use a per-instance interrupt bit in protected memory. The platform adapter
defines the atomic operations for the host and the generated code. A host
thread sets the bit with an atomic store. Repeated requests can coalesce.
On the common path, load the bit atomically and branch only if it is set.
Keep the load at every poll even if the script never writes the bit.

When the bit is set, clear it with an atomic exchange and take these steps.

1. Save all live values, including floating-point values, in the current
   protected frame. Save the ID of the next operation. For a taken edge,
   save the destination after the branch decision. At a function entry,
   save the start of the body after frame setup and the entry poll.
2. Return `yielded` through the normal exit stub. Restore the host registers
   and floating-point environment. Keep both instance stacks intact.
3. On resume, load the instance registers, restore the live values, and
   jump to the recorded target in the same module. Never repeat a completed
   operation or re-evaluate a condition.

A request after the exchange remains pending for the next poll. The bit
belongs to the instance. A request that arrives after the last poll can
therefore cause an immediate yield on the next invocation. Keep the instance
alive until all request senders have released it.

Use normal native returns for all exits. The host can return from its own
scheduler function between a yield and a resume. A
[setjmp](https://man7.org/linux/man-pages/man3/setjmp.3.html) environment
from that function would then be invalid.

### Host scheduler

The host owns the ready queue. Only one thread can run or resume an instance
at a time. Reject re-entry and invalid state transitions. For a running
instance, only the interrupt request may run concurrently with execution.

| Initial state | Host action or execution result | Next state |
| --- | --- | --- |
| Ready | Start an exported function with checked arguments | Running |
| Running | Return `yielded` to the host | Suspended |
| Suspended | Resume the saved invocation | Running |
| Running | Return `done` and the result | Ready |
| Running | Return `trapped` with the cause and source location | Failed |

On `yielded`, put the instance at the end of the ready queue. Run the next
instance. For example, a host event thread can request a yield from A when
B becomes ready. A scheduler on the execution thread alone cannot request
a switch while A runs an infinite loop. A blocking host operation can also
delay a switch. There is no maximum interrupt latency.

The host can discard any instance that is not running. Release its resources
without executing script cleanup. A trap is terminal for that instance.
Do not roll back earlier stores or host effects. This trap policy is specific
to the proposed embedding API. The [seed contract](crust0-spec.md#9-evaluation-and-control-flow)
requires abnormal process termination.

## Host operations

Bind each import by name and exact signature to a host-approved operation
for that instance. Reject missing bindings. Never resolve a script string
as a native symbol. Keep native addresses and resource ownership in the
host. Check every resource handle against the grants of the calling instance.

Pass scalars and explicit byte spans through a trusted adapter. For a host
copy, require a canonical offset in the arena and check the complete span
and permissions before forming a pointer. Reject an invalid offset instead
of masking it at this boundary. Treat script results as untrusted input.
Keep the arena private while the instance runs.

Save live values before the host call. Switch to the host numeric environment.
On success, restore the script environment and record the result before the
poll. On failure, trap after the callback returns. Never suspend inside a
callback or retain a borrowed arena pointer across a yield.

## First implementation gate

Start with the example, scalar arguments, direct script calls, and no
imports. Reject all operations outside this subset. Run through the actual
embedding API. Use the C backend on the same valid program as the reference.

- Compare the final host arrays for uninterrupted and interleaved runs.
  Request a yield at each poll in separate runs. Repeat with the update
  inside a called function and a live `f64` value in its caller. Check
  requests before entry, after the last poll, and while suspended.
- Request a yield from another thread during an infinite loop. Run B on
  the same execution thread. Resume A, interrupt it again, and discard it.
- Test the last legal and first illegal start for each access width, high
  pointer bits, null aliases, read-only writes, and both stack limits.
  Check that a trap in A leaves B and host sentinel bytes unchanged.
- Inspect emitted instructions and mapping permissions. Force allocation,
  fixup, and publication failures. Check release on every exit path.
- Measure frontend time, emission and publication time, steady execution,
  and yield and resume cost separately. Compare the same arrays and update
  counts with the native C build. Report the no-request path separately.

Stop if any result differs, a switch repeats an effect, a cycle misses its
poll, or any access can leave the instance. Review the evidence before
adding imports, indirect calls, or aggregate copies. For each extension,
test its rejection paths and suspension behavior before enabling it.
