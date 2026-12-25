<!-- SPDX-License-Identifier: Apache-2.0 -->

# In-process script JIT

Use the [Crust script interface](../stages/script/api.crs) on Linux x86-64
or [Windows x64](windows.md). The [seed](bootstrap.md) and
[source runner](source-runner.md) keep their execution contracts.

Use a **trusted code generator with constrained emission**. Compile a script
once. Give each instance a private data arena and a protected stack of
script frames. At an interrupt point, a running instance can return control
to the host. The host can run another instance on the same thread and then
resume the first one.

The host can supply a poll function or request an interrupt from another
thread. There is no instruction
counter, execution budget, or automatic time limit.

## Build and run

Build the library. Then run the [application root](../examples/script/main.crs)
to compile the [Crust host](../examples/script/host.crs).

On Linux, use these commands.

```sh
make script
build/crust examples/script/main.crs
build/script-host
```

On Windows, use an MSYS2 UCRT64 shell.

```sh
make PROFILE=windows_x64 script
build/windows/crust.exe examples/script/main.crs
build/windows/script-host.exe
```

If you select a different build directory, pass its absolute path as the
argument after `examples/script/main.crs`.

The host puts 20 in the arena and supplies its offset as an input.
The initializer saves the offset in a global and registers a handler.
The host calls the interface dispatcher. The handler calls a Crust callback.
The callback adds one, writes 21 to the arena and returns 21. The host
poll function sees the completed call and requests suspension. The host
checks the arena, saves a [snapshot](#sparse-instance-snapshots) and
destroys the instance. It restores the snapshot and resumes the script.
The script adds the callback result to the stored value. The host
checks that the result is 42 and that the callback ran once.

To embed the JIT in your own program, include `stages/script/api.crs`
in the target sources. Link `libcrust_script.a` before `libcrust0.a`.
Keep the module, instance and view handles opaque.
Pass each handle only to functions that accept that handle type.
All three use `*u8` in the Crust interface. Use the
[C header](../stages/script/script.h) for a C host.

Build the Crust package with the C backend and GNU binutils.
On Linux, the build links the necessary functions from the static
`libatomic` archive into `libcrust_script.a` and gives them local linkage.
On Windows, the [assembly adapter](../stages/script/abi_windows.s) supplies
the atomic operations. Keep the COFF objects separate in the archive.
A partial link can change the order of the unwind entries before the
linker resolves their addresses.
The host needs no external compiler, assembler, linker, JavaScript engine,
WebAssembly runtime, proof tools or child process.

1. Call `crust_script_compile` with a source buffer, its byte count, the
   arena size and an optional trusted interface. Keep the combined source
   length below `UINT32_MAX` bytes. Exclude the final string terminators.
   A null result indicates an error. Read the source flag, byte offset
   and message from `CrustScriptError`.
2. Get the first free offset with `crust_script_data_start`.
   Use `crust_script_input` to get the layout of each named input.
   Select the exclusive end of the host data and a positive frame count.
   Include the initial function in this count. Call `crust_script_create`
   for each instance. Supply one binding for each import.
   To make scheduling decisions on the execution thread, call
   `crust_script_set_poll(instance, poll, user)`. Check the Boolean result.
   See [Interrupt points](#interrupt-points).
3. Put inputs in the arena with `crust_script_write`. If
   `crust_script_has_initializer(module)` is true, call
   `crust_script_initialize(instance, result)` once. Wait for
   `CRUST_SCRIPT_DONE` before you start a function.
4. Call `crust_script_start` with the source name of a script or interface
   function.
   Pass one `u64` per scalar argument. Use the low bits for narrow
   values, IEEE bits for floats and offsets for data pointers. Use
   zero or one for a Boolean. The host supplies the correct signature.
   The runtime checks the name and argument count.
5. Pass a pointer to a `CrustScriptResult` as the last argument to
   `crust_script_initialize`, `crust_script_start` and `crust_script_resume`. Pass
   `null(*CrustScriptResult)` if you need only the status.
   Check the returned `u32` status. On `CRUST_SCRIPT_DONE`,
   read the scalar bits in `value` and use
   `crust_script_read` for output data. On `CRUST_SCRIPT_YIELDED`,
   schedule a call to `crust_script_resume`. On `CRUST_SCRIPT_TRAPPED`,
   read `offset` and `reason`. A rejected API operation returns
   `CRUST_SCRIPT_INVALID` and preserves the invocation.
6. Stop all users of an instance before you call `crust_script_destroy`.
   Release the initial module reference with `crust_script_release`
   after you create the instances. Check both return values. If the
   system cannot release a published mapping, the caller retains the
   reference or instance. Retry release or destruction. If the module
   release succeeded and data release failed, only destruction can proceed.

## Script programs

A script can contain declarations and root statements. End each root
statement with a semicolon. Include the semicolon after a root block,
`if` or `while`. Use labels and jumps inside a block. Use `return` only
in a function.

Each top-level `var` reserves storage for the life of one instance.
Block variables use the current call frame. A name cannot hide a visible
name. Records, constants and functions are visible throughout the script.
A root statement can refer directly to earlier variables. A function can
refer to all script globals, including those declared after its body.

The initializer executes root statements once in source order. The arena
starts with zero bytes in the global region. An initializer can call a
function that reads a later global. The function sees its current bytes.
A declaration with `uninit` leaves those bytes unchanged.

The initializer has no name or function index. It uses one call frame
and has the same polls and traps as a function. Resume a suspended
initializer with `crust_script_resume`. A second initialization request
returns `CRUST_SCRIPT_INVALID`. A script with only declarations starts
ready and rejects initialization. After a trap, create a new instance
to try again. Keep registrations and other host changes pending until
initialization succeeds.

### Named inputs and handlers

Use a trusted interface to define shared types, constants, inputs,
operations and functions. For example, the host can supply this interface.

```crust
record Sample {
    step: u64;
    time: f64;
}
var sample: Sample = uninit;
extern fn subscribe(handler: fn() -> unit) -> unit = "subscribe";
fn dispatch(handler: fn() -> unit) -> unit {
    handler();
}
```

The script can register a handler during initialization.

```crust
var count: u64 = sample.step;
fn update() -> unit {
    count = count + 1u64;
}
subscribe(update);
```

Declare each interface input with `var` and `uninit`. The compiler rejects
other interface statements. Interface functions can use only interface
names and local names. They execute with the same permissions as the script.

Call `crust_script_input(module, "sample", &layout)` before you release the
module. Check the return value. Compare `size`, `alignment` and the field
offsets with your host type. The [program test](../tests/script/program.c)
uses `offsetof` for the field check. Copy the input to `layout.offset`
before initialization and before each call that needs new data. The
checker rejects direct assignments to inputs. A script can change its
copy through a pointer. Keep authoritative values in the host. Use only
arena offsets in data pointer fields.

In the registration callback, check the phase and reject a null handler.
Keep the opaque function value with the instance. Pass it as one argument
to `crust_script_start` with the name `dispatch`.

The compiler makes one name index per module. It sorts interface names
and script names in separate ranges. The index excludes imports and the
initializer. Function IDs stay in declaration order within each group.
All instances of the module share the index.

`crust_script_start` uses binary search in the interface range first.
It searches the script range only if the interface has no match.
Thus, more script functions cannot increase the number of comparisons
for the interface dispatcher. Each name is unique. The runtime checks
the argument count after it finds the function.

The indirect call accepts a script function, an interface function or
an import with the required signature. Apply host policy on every import.
Never use a function value as a native address or transfer it to another
module.

### Source locations

On a compilation error, yield or trap, read `in_interface` and `offset`.
A true flag selects the interface source. A false flag selects the script.
Offsets count bytes from zero in that source. Keep both sources if you
need line and column numbers. Rebuild hosts with the matching result
and error records.

An entry poll identifies the function declaration or the first root
statement. A backward branch identifies the loop, `continue` or `goto`.
A poll after an import identifies the opening parenthesis of the call.
During the callback, use `crust_script_view_location(view, &location)`
to copy that location. Keep the copy with any request that the host will
check after the callback returns.

## Floating-point environment

The compiler, script, poll function and imported functions use the current
thread's floating-point environment. The host controls this environment.
Each instance uses the settings of the thread that starts or resumes it.

For the [Crust numeric profile](crust0-spec.md#floating-point-operations),
use round-to-nearest with ties to even. Mask floating-point exceptions
and enable subnormal numbers. Check these settings before you compile,
initialize, start or resume a script. An unmasked exception can interrupt the host
process before the runtime can return a status.

Rounding affects decimal literals during compilation and arithmetic during
execution. With round-to-nearest, the compiler rejects `1e309f64` because
the conversion gives infinity. With downward rounding, the same literal
can give the largest finite `f64` value.

If the thread already has these settings, you can leave them in place.
If a callback changes the settings, restore them before you return to
the script. A callback can read exception flags from script arithmetic.
Compilation and execution can also set flags that the host can read.

If the host needs its original settings or flags, save the environment
before each call. Restore it after each return, including errors, yields
and traps. See the [host test](../tests/script/fenv.c) and the
[callback test](../tests/script/boundary.c).

## Simulation example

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

- Script data accesses stay inside the current instance's padded arena.
- The emitter controls all native branch targets and protected storage
  addresses. The runtime keeps host addresses private.
- A script can use only the host operations that its instance grants.
- A script trap stops that invocation. Other instances can continue.

Trust the host, frontend, code generator, runtime, platform adapter, and
each granted host operation. A defect in any of them can compromise the
process. The runtime accepts only code that this generator produces in
the current process. There is no independent machine-code verifier.

The script can corrupt all its data, including constants, strings and
input copies. Confinement gives no guarantee
of object bounds, ownership, or lifetime. The design also excludes timing
and speculative side channels, resource exhaustion, and guaranteed progress.
A host that never requests an interrupt can wait forever.

## Compile and publish a module

The [Crust package](../stages/script/package.crs) contains the
[lowering pass](../stages/script/lower.crs), [x86-64 emitter](../stages/script/x64.crs),
[aggregate operations](../stages/script/aggregate.crs) and
[numeric helpers](../stages/script/numeric.crs). Build this package into
the host library. The [module compiler](../stages/script/compile.crs) uses
the seed reader and checker. It sets the layout of symbols and constants.
The [builder](../stages/script/builder.crs) allocates module storage and
resolves block targets. Use the checked seed functions to report errors
without a nonlocal jump across Crust calls. The
[instance functions](../stages/script/instance.crs) retain the module for
each instance and release it when the host destroys that instance.

1. Check the interface before the script in a fresh context. The
   [program reader](../stages/script/program.crs) uses `crust_read_one`.
   Collect and resolve declarations. Check each root statement with
   `crust_check_root`. Add each root variable to the global name table.
   Check the function bodies and constants with `crust_check_unit`.
   Never execute a script as a compilation program.
2. Reject a script that declares an external function. Require a script
   function or a root statement. Use the seed profile for records, arrays, constants,
   expressions and statements. Functions have scalar parameters and a
   scalar or unit result. Reject unsupported operations with a diagnostic.
3. Assign data offsets, temporary slots and block targets. Emit bytes
   into a private buffer. Bind direct jumps and script calls to compiler labels.
   Write the signed displacement from the end of the instruction.
   Limit the code image to 2³¹ − 1 bytes so that all displacements fit.
   Discard the labels after compilation.
4. Copy the bytes to a private, writable mapping. Give the mapping read
   and execute access and keep no writable alias.
   The [Linux adapter](../stages/script/platform_linux.crs) rejects
   `READ_IMPLIES_EXEC` and uses [mprotect(2)](https://man7.org/linux/man-pages/man2/mprotect.2.html).
   The [Windows adapter](../stages/script/platform_windows.crs) uses
   `VirtualAlloc` and [VirtualProtect](https://learn.microsoft.com/en-us/windows/win32/api/memoryapi/nf-memoryapi-virtualprotect).
   It calls `FlushInstructionCache` and registers the unwind table with
   [RtlAddFunctionTable](https://learn.microsoft.com/en-us/windows/win32/api/winnt/nf-winnt-rtladdfunctiontable).
   Reject publication if any step fails.
5. Publish the immutable module only after all steps succeed. Retain its
   layout, initial data, entry points, resume targets and source locations.
   Copy all required data before the frontend context is destroyed.

Apply the frontend depth limits to source nesting. Check sizes before
allocation. On failure, release the incomplete module and report a
diagnostic. If the kernel also rejects the release of an incomplete mapping,
the diagnostic identifies this failure. The kernel retains the mapping.

On Windows, remove the unwind table before you release the mapping.
If `VirtualFree` fails, the runtime registers the table again. If this
registration also fails, the last owner can retry release. The runtime
rejects new instances and further execution of this module.
See the [Windows failure tests](../tests/script/failure_windows.c).

A live instance holds a reference to its module, including while suspended.
Release the code only after the last reference is gone. Reject external
machine code, cached code images and script-supplied backend operations.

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
| Data arena | Constants, host input and output, script objects, addressable locals and padding | Script offsets and checked host copies |
| Protected instance storage | Arena base, frame stack, resume state, interrupt flag, import bindings | Runtime and fixed emitter operations only |

Choose one power-of-two arena size `N` from 16 through 2³¹ bytes per module.
For each instance, allocate and clear `N + 4096` bytes. The last 4096 bytes
form one private page of writable padding. Keep the logical size at `N`.
Copy the initial data into the cleared arena. Start object allocation at
offset 8 to keep zero available for null. Put constants and strings first.
Follow them with named inputs, script globals and the host transfer area.
Align each object to its type. Start the transfer area at the next
eight-byte boundary.

Host reads start at offset 8 or above. Host writes with `crust_script_write`
can start at the first input. Callback view writes must start after all
inputs. Keep all host copies within the first `N` bytes. Set `data_end` between
`crust_script_data_start(module)` and `N`, inclusive. Allocate addressable local storage
down from `N`. Check space above `data_end` before each frame allocation.
Never wrap a stack cursor with the arena mask. The script can change
every byte in the arena, including locals in older calls.

Allocate one protected row per call level. Start each row with three
eight-byte words. Store the return address, caller's arena cursor and
result address in these words. Follow them with eight-byte temporary slots.
Use the largest slot count across the initializer and all functions.
Recursion requires no host allocation.

### Pointers and memory operations

Keep the 64-bit pointer layout and the normal field sizes and alignments.
A data pointer contains an unsigned byte offset. Null is zero. Pointer
comparison and casts to and from `usize` use the stored bits. Taking an
address produces an offset. Only a memory operation forms a native address.

For a script access of width `w`, reject aggregates larger than `N` at
compile time. Use these steps in the generated code.

1. Compute the complete effective offset, including scaled indices and field
   offsets. Use unsigned 64-bit arithmetic for the machine calculation.
2. Set `o = effective & (N - 1)`. This gives the unsigned remainder modulo `N`.
3. Only for aggregates larger than 4097 bytes, use an unsigned conditional
   move to set `o = min(o, N + 4096 - w)`.
4. Access exactly `w` bytes at `base + o`. Add no further displacement.

Each scalar template has one mask instruction and one load or store.
An eight-byte store at `N - 1` writes one byte in the logical arena and
seven bytes in the padding. The bytes at the start of the arena stay
unchanged. Even a 4097-byte copy at that offset fits. The language
rules for valid pointer arithmetic still apply.

A zero-byte copy accesses no memory. Use forward copies within a protected
row only when the destination starts at or below the source. Check each
dynamic index into a temporary array before the copy. Preserve left-to-right
evaluation and take a snapshot of an aggregate value before a store can
overwrite its source. Use private temporary storage for snapshots. Never
copy native pointers, saved registers, or uninitialized host padding into
the arena.

## Constrained emission

Give the backend operations for arithmetic, arena access, fixed frame slots,
branches, calls, polls, and exits. Keep instruction encoding private to these
operations. Use fixed instruction forms and a fixed set of scratch registers.
Encode literal values only in designated data fields. Provide no raw byte,
arbitrary native address, or inline assembly operation to the script.

The [runtime](../stages/script/run.crs) enters generated code once per
start or resume. The [native templates](../proofs/script/native.s) implement
branches, script calls, returns, aggregate transfers, checked arithmetic,
conversions and interrupt points. The only native calls out of this code
are host operations and interrupt checks. A trap, a yield or the final
return transfers control to the host through the original return address.

Use `ENDBR64` at each indirect entry. Reserve eight readable bytes before
each host entry for the Clang function type check. Store the instance
address at `rsp + 8`. On Linux, this is the seventh System V argument.
The [Windows x64 adapter](../stages/script/abi_windows.s) puts the address
in the same location. It saves `rdi`, `rsi` and `r12` on entry. It reserves
32 bytes of home space and aligns the stack before each Windows callback.
Keep `r12` equal to the stack pointer at script entry on Windows. The
[unwind table](https://learn.microsoft.com/en-us/cpp/build/exception-handling-x64)
uses this register to find the return address during a stack walk.

Keep these register assignments at the boundaries of scalar sequences.

| Register | Use |
| --- | --- |
| `rdi` | Base of the active temporary row |
| `rsi` | Arena base |
| `rdx` | Guest frame offset |
| `rcx` | Arena mask |
| `rax`, `r9`, `r10`, `r11`, `xmm0`, `xmm1` | Temporary values |

- Preserve the first four registers across host calls. Change the row and
  frame cursor only on a script call or return. Use aligned, nonnegative
  displacements for scalar slots. Restore the host stack pointer before
  each exit.
- Bind script branches to instruction boundaries. Never expose a target
  inside an access, poll or call sequence.
- Represent a function value by a module table index. Before an indirect
  call, check the index, entry kind, and exact function type. Use the target
  from the immutable table. Index zero is invalid. Keep return and
  resume targets in protected frames.
- Check integer divisors, signed division overflow, and shift counts before
  the corresponding instructions. Route failures and explicit `trap`
  statements to the common trap exit.
- Use scalar SSE2 operations for `f32` and `f64` with the
  [floating-point environment](#floating-point-environment) of the execution thread.

## Calls and suspension

A direct script call jumps to the callee's frame setup code. For a named
import, the compiler selects the binding index and argument count. The
generated code gets the callback and user pointer from the current
instance and calls the callback with the platform ABI.

A call through a function value checks the function ID and signature.
If the ID selects an import, the service function in the instance calls
the callback. Both paths record the call site for the callback.
Script code has no operation to address the host stack.
Polls and imports must return normally. Catch host exceptions inside the
callback. A nonlocal exit can leave the instance busy.

1. Evaluate the callee and arguments once. Check both stack capacities
   before changing either cursor. Stack exhaustion traps.
2. Save the caller's live values and return target in protected storage.
   Set up the callee's frame and arguments. Poll at the callee entry.
3. On return, release the callee's frame, restore both cursors, and transfer
   the result to the saved continuation. A return from the outermost frame
   completes the invocation.

Keep all addressable script objects in the arena. Use fixed protected slots
for compiler temporaries and saved values. A saved script value remains
untrusted. During execution, only the call, return and suspension
templates can save or restore continuation addresses. The snapshot reader
rebuilds the links before it gives the instance to the host. A zero
return address marks the initial row. Recursion consumes instance
storage without growing the native stack.

### Interrupt points

Poll at every function entry, including the initial invocation and recursive
calls. Poll after each host operation. Within each function, poll on each
taken edge whose destination is at or before the branch in the final code
layout. Include `continue`, `goto`, and loops that the emitter creates.
Every cycle must pass a poll. Keep each poll outside host callbacks and
outside the sequence from an address check to its memory access.

The default poll reads the aligned interrupt bit in protected memory.
If the bit is clear and the host supplied no poll function, execution
continues in generated code. A host thread can call
`crust_script_interrupt` to set the bit. Repeated requests can coalesce.
An atomic exchange clears a pending request and takes priority over
the host poll function.

Use `crust_script_set_poll` before initialization, between calls or during suspension to install
a function of type `fn(*u8) -> bool`. Pass a null function to remove it.
Keep the user pointer valid until replacement or destruction. Return
false to continue or true to yield. Do not start or resume the same
instance from the poll function. An explicit interrupt requested inside
the function remains pending for the next poll.

On a yield, take these steps.

1. Keep the live values, including floating-point values, in the protected
   row. Save the row address, the arena cursor and the instruction address
   after the poll. A loop resumes at the jump to its selected destination.
   A function resumes after frame setup and the entry poll.
2. Return `CRUST_SCRIPT_YIELDED` through the host ABI.
   Keep both instance stacks intact.
3. On resume, enter the recorded block in the same module. Never repeat
   a completed operation or re-evaluate a condition.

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
| Pending initialization | Call `crust_script_initialize` | Running |
| Ready | Start a script function with the correct arguments | Running |
| Running | Return `yielded` to the host | Suspended |
| Suspended | Resume the saved invocation | Running |
| Running | Return `done` and the result | Ready |
| Running | Return `trapped` with the cause and source location | Failed |

On `yielded`, put the instance at the end of the ready queue. Run the next
instance. For example, a host event thread can request a yield from A when
B becomes ready. A single-threaded host can check its own scheduler
in the poll function, even during an infinite loop. Each host operation
and poll function must return before execution can switch. There is no maximum interrupt latency.

The host can discard any instance that is not running. Release its resources
without executing script cleanup. A trap is terminal for that instance.
Do not roll back earlier stores or host effects. This trap policy is specific
to the embedding API. The [seed contract](crust0-spec.md#9-evaluation-and-control-flow)
requires abnormal process termination.

### Sparse instance snapshots

Use the [snapshot API](../stages/script/api.crs) to save one instance.
The script needs no save code. The [example host](../examples/script/host.crs)
saves a suspended call after an import and resumes it in a new instance.

1. Stop scheduling the instance. If it is running, request an interrupt
   and wait for execution to return. Save the operation status with the
   host state. A busy or trapped instance rejects the request.
2. Call `crust_script_snapshot_size(instance)` for the exact byte count.
   A zero result indicates failure. Supply a separate writable buffer to
   `crust_script_snapshot(instance, buffer, capacity, error)`. Keep the
   instance unchanged between calls. If you already have a buffer, you
   can omit the size query. Use the returned byte count. On zero, discard
   the output and read the diagnostic. The original instance stays valid.
3. Keep the module or compile it again with the same source, interface,
   arena size, target and compiler version. Keep the original `data_end`
   and frame count. These host values limit the allocation on restore.
4. Supply fresh import bindings to `crust_script_restore`. Pass the module,
   host data limit, frame count, snapshot buffer, byte count, bindings,
   binding count and error pointer in that order. Keep the buffer stable
   until the call returns. On failure, the result is null. The new instance
   owns a separate copy of the state. You can release the buffer or use
   it to create more instances.
5. Restore the host resources and scheduler state. Use
   `crust_script_set_poll` if you need a poll function.
   Keep the same meaning for resource handles in the arena. Use the
   original floating-point controls. A completed import stays complete.

| Saved state | Next operation |
| --- | --- |
| Pending initialization | `crust_script_initialize` |
| Ready | `crust_script_start` |
| Suspended function or initializer | `crust_script_resume` |

The saved interrupt bit is the value at the atomic load during the copy.
Later requests apply to the original instance. Stop interrupt senders
before the copy if you need to transfer all requests to the new instance.

The [writer](../stages/script/snapshot.crs) compares candidate 4096-byte
pages with the initial module data and zeros. Each snapshot is independent.
The check includes the low eight bytes, constants and the padding page.
Only changed pages need space in the output. Each full page adds 4104 bytes.
The size query and the copy each inspect all temporary rows. On hosts
with 4096-byte pages, arenas of 1 MiB or more use Linux page maps or
Windows write tracking to select candidate pages. The portable path
compares every page. Guest instructions stay the same.

Version 1 uses little-endian x86-64 values. The 72-byte header contains
the checksum, format identifier, module fingerprint, arena size, host
limit, frame capacity, active frame count, saved row count, execution
state and pending interrupt bit. The last two fields use 32 bits each.
The other fields use 64 bits. Three sections follow in order.

1. One 64-bit [continuation index](../stages/script/continuations.crs)
   per active frame, from the first caller to the suspended poll.
2. Temporary rows in increasing order. Each record contains a 64-bit
   row index, a 64-bit word count and the words through the last nonzero
   word. A reused row can supply padding bytes in an aggregate.
3. Changed pages in increasing order. Each record contains a 64-bit
   arena offset and the page bytes. The last page ends at the end of
   the padded allocation.

The [reader](../stages/script/restore.crs) checks the header, call chain,
frame capacities, row bounds and page ranges. It gets return addresses
and result slots from the destination module and computes frame cursors
from the declared frame sizes. The snapshot contains no native frame
links or executable code.

The checksum detects accidental damage. The module fingerprint covers
the source, interface, initial data and generated code. Both values use
a noncryptographic 64-bit hash. Authenticate externally supplied images
in the host before restore. Protect snapshot contents as private data.
They can include bytes from earlier calls.
See the [round-trip and rejection tests](../tests/script/snapshot.crs).
See [portable page selection and OS queries](script-snapshot-pages.md).

## Host operations

Pass a trusted, null-terminated string as `interface_source`. Use
`extern fn` for each import. Bind each import by its link name. The host callback
must implement the declared signature. Reject missing or duplicate
bindings. Never resolve a script string as a native symbol. Keep native
addresses and resource ownership in the host. Check every resource handle
against the grants of the calling instance.

The callback borrows the argument array and a `CrustScriptView`.
The C callback uses `void *` parameters to match the Crust ABI.
Use the view as `CrustScriptView *`, the arguments as `const uint64_t *`
and the result as `uint64_t *` inside the callback.
Use `crust_script_view_read` and `crust_script_view_write` only during
that call. Set the result bits and return true for success. Return false
for a trap. Keep the user data live for the lifetime of the instance.
See the [callback tests](../tests/script/boundary.c).

Pass scalars and explicit byte spans through a trusted adapter. For a host
copy, require a canonical offset in the arena and check the complete span
and permissions before forming a pointer. Reject an invalid offset instead
of masking it at this boundary. Treat script results as untrusted input.
Keep the arena private while the instance runs.

Save live values before the host call. Clear the result word before entry.
On success, keep only the declared result bits. Use zero for a unit result.
For a Boolean result, convert any nonzero word to one. Store the result
before the poll. On failure, trap after the callback returns. Never suspend
inside a callback or retain a borrowed arena pointer across a yield.

## Proof boundary

Use Lean 4.19.0 for the proof checks. Only the checks require Lean.
On Windows, add `PROFILE=windows_x64` to both commands. Use the Windows
Lean executable and the UCRT64 binutils.

```sh
make check-script
make check-script-proof LEAN=lean
```

- [Memory](../proofs/script/Memory.lean) interprets the bytes of each
  scalar load and store. `confinement` proves the exact masked address and
  width for every input offset. `access_span` proves that the access
  fits in the padded allocation.
- [Blocks](../proofs/script/Blocks.lean) and [Emission](../proofs/script/Emission.lean)
  prove bounds for every sequence of the typed operations. This includes
  immediate data and signed slot displacements.
  [Isolation](../proofs/script/Isolation.lean) proves that each modeled
  scalar span preserves every byte outside the padded arena and the active
  temporary row. Place the native return address, frame links, other
  instances and module tables outside both regions.
- [Control](../proofs/script/Control.lean) proves call and return order,
  single use of a saved continuation, isolation of instance state and
  poll coverage for the native control model. Between polls, forward edges
  reduce the number of remaining blocks and returns reduce the call depth.
- [Snapshot](../proofs/script/Snapshot.lean) proves that each byte in the
  padded arena survives page selection. It proves that valid frame stacks
  retain their cursors and that reconstructed frames fit above the host
  limit. The model assumes decoded continuation indices, slot values and
  module frame sizes. The runtime tests check the byte format and native
  links.
- [Transfers](../proofs/script/Transfers.lean) proves span and value
  properties for aggregate copies and argument rows. `arenaSpan` proves
  that the start offset stays unchanged when the masked span fits in the
  allocation. It proves that all transfers fit after the limit applies.
  Function resolution requires an in-range index and an exact signature.
  The proof assumes that equal signature IDs imply equal arity.
- [Native](../proofs/script/Native.lean) proves the relative displacement
  calculation, bounds on the selected function record, separation of row
  headers, and space for the parameters and protected row after a push.
  For a named import, `namedImport` checks the encoded binding index,
  argument count and slot displacement against the table and row bounds.
  The model assumes that the compiler selected the declared import.
  It also checks the arithmetic for aligned global storage and the source
  offset in a yield result.

[Generate.lean](../proofs/script/Generate.lean) writes the Crust
[scalar templates](../stages/script/templates.crs) from the modeled
encodings. The [assembly generator](../tools/script_templates.py) uses
GNU binutils to write the [native templates](../stages/script/native.crs).
Only the generator and tests need the assembly source.
After an encoding change, run
`python3 tools/check_script_proof.py --regenerate` and repeat both checks.

The [proof check](../tools/check_script_proof.py) compares both generated
files byte for byte. It checks that only generated templates call
`script_append` and examines the proof dependencies for extra axioms.
It compares the scalar forms with an independent
[assembly source](../tests/script/templates.s).
The optional [capture check](../tools/script_capture.py) reads the final
code, function table, parameter layouts and continuation points from
the [compiled library](../tests/script/trace.crs). The standard
[fixture](../tests/script/trace_guest.crs) must exercise all native
templates for the target ABI. The check compares the scalar spans with
the Lean model. It also supplies damaged captures to the validator.
The validator must reject each damaged capture.

The [Lean decoder](../proofs/script/Decode.lean) reads all function
bytes and the optional initializer. The reference assembly fixes the
registers and protected field offsets. The
[validator](../proofs/script/Validator.lean) checks the patched fields,
branch targets, entry points, poll sites and transfer bounds. It checks
call rows against function signatures and import bindings. It compares
the saved continuation table with the call sites and polls in the code.
The initializer cannot be a call target.

[Validated](../proofs/script/Validated.lean) proves that the modeled
guest data operations in an accepted capture preserve each byte outside
the padded arena and all live temporary rows. The proof permits these
operations in any order. It assumes the specified effects of native
templates on registers, frame links and other runtime storage.

To check another script, build the test library and capture tool first.
Repeat `--guest` for more scripts. Use `--interface FILE` to supply a
shared interface. These extra captures use a 65536-byte arena. The tool
compiles the scripts without executing them. Normal JIT builds require
no validator or Lean installation.

```sh
make build/script-test-trace
python3 tools/check_script_proof.py --lean lean --guest tests/script/integrate.crs
```

The proof uses a restricted x86 model. It assumes correct effects for
register instructions, normal user mode, stable mappings, disjoint
allocations and the host ABI. Arithmetic results can be arbitrary in the
confinement proof. The control proof assumes exclusive instance ownership
and atomic interrupt operations. The proofs cover the models. To establish
the same theorem for the linked library, verify the correspondence of
the instruction model with the full ISA and the compiled emitter and
native templates with the Lean transitions. The capture checks specific
outputs. The assembly templates, including their register and stack
effects, remain part of the trusted code generator. The Windows ABI
adapter and its unwind records are outside the Lean model.
The frontend, build tools, host callbacks and operating system remain trusted.

## Acceptance checks

Use the [simulation program](../tests/script/integrate.crs) through the
embedding API. Use the C backend on the same valid program as the reference.

- Compare the final host arrays for uninterrupted and interleaved runs.
  Request a yield at each poll. Repeat with the update
  inside a called function and a live `f64` value in its caller. Check
  requests before entry, after the last poll, and while suspended.
- Request a yield from another thread during an infinite loop. Run B on
  the same execution thread. Resume A, interrupt it again, and discard it.
- Test each scalar width at the last byte. Test copies of 4097 and 4098
  bytes, high pointer bits, null aliases, writes to input copies and
  constants, host copy bounds and both stack limits.
  Check that a trap in A leaves B and host sentinel bytes unchanged.
- Inspect emitted instructions and mapping permissions. Force allocation,
  publication and release failures. Check release on every exit path.
- Measure frontend time, emission and publication time, steady execution,
  and yield and resume cost separately. Compare the same arrays and update
  counts with the native C build. Report the no-request path separately.

The [timing test](../tests/script/integration.c) compares 256 calls on
4096 elements at `-O2`. It measures the default poll and a host poll
function separately. It also measures 100 module builds and 10000 empty
calls with and without a requested yield. A separate loop calls a named
increment import 250000 times. Compare it with the same loop that adds
one in the script. Check the result, call count and poll count with and
without a host poll function. The dispatch test reports the build time
for each module. It measures 101 batches of 600 calls after one warm-up
batch. Each call updates an input, dispatches
a typed handler, calls an import and updates a global. Compare an interface
dispatcher with zero and 1000 extra functions. Compare the latter with the
same dispatcher after the 1000 functions in the script.
The [interleaving test](../tests/script/interleave.c) inserts
a request after the first store in a separate executable.
Check the numerical result before you compare times.

Stop if any result differs, a switch repeats an effect, a cycle misses its
poll or any access can leave the instance. For each extension, test its
rejection paths and suspension behavior before you enable it.
