<!-- SPDX-License-Identifier: Apache-2.0 -->

# Ownership: a practical tutorial

Ownership answers two questions: who must clean up a value, and who can use it
before that cleanup? Crust checks these rules during compilation. An owner can
transfer a value. A borrower can use it for a shorter time. Destruction must
wait until conflicting uses have ended.

This tutorial teaches the ownership stage. It combines local owners and loans
with explicit domain access for opaque containers. The
[stage contract](ownership-model.md) defines the rules used by the examples.

Opaque container implementations require explicit root-selected trust; their
clients use checked interfaces. Transparent owners of exclusive allocations
can have checked constructors and destructors.

Start here if you can already write a function and a record. You do not need
to know the compiler implementation or a proof language.

Read the sections in order:

1. [Select the stage and run a program](#1-select-the-stage-and-run-a-program).
2. [Give a value a cleanup action](#2-give-a-value-a-cleanup-action).
3. [Transfer ownership](#3-transfer-ownership).
4. [Borrow for reads or changes](#4-borrow-for-reads-or-changes).
5. [Return a borrowed field](#5-return-a-borrowed-field).
6. [Own a heap allocation](#6-own-a-heap-allocation).
7. [Use an opaque container](#7-use-an-opaque-container)
8. [Defer a call](#8-defer-a-call)
9. [Choose the boundary](#9-choose-the-boundary)

The [Rust comparison](ownership-rust.md) explains corresponding concepts,
differences in accepted code, and obligations for container authors.

The [stage contract](ownership-model.md) gives the declaration and checking rules.

## 1. Select the stage and run a program

Run these commands from the repository root:

```sh
make all
build/crust examples/ownership-basics/main.crs
build/ownership-basics
```

The output is `BC`
and a newline. The [root file](../examples/ownership-basics/main.crs) loads the
ownership stage and compiles [program.crs](../examples/ownership-basics/program.crs).

To check a target file without producing an executable:

```sh
build/crust examples/ownership-basics/main.crs --check \
    examples/ownership-basics/program.crs
```

The root can also compile a copy of the target file. Pass `-o OUTPUT FILE` in
place of `--check FILE`. Target paths on this command line are relative to your
working directory.

The raw seed has no ownership guarantee. Selecting this stage is part of the
program's safety contract. The [resource stage tutorial](../stages/resources/README.md)
describes a different selection: local cleanup and `defer`, with raw memory
operations inside explicit `unsafe` adapters. Do not combine its guarantees
with this stage's guarantees without selecting and checking that composition.

## 2. Give a value a cleanup action

A `resource` is a record with automatic cleanup. The example uses a small
resource whose destructor prints one character:

```crust
resource Ticket { code: i32; } drop ticket_drop;

fn ticket_drop(ticket: mut Ticket) -> unit {
    var result: i32 = emit(ticket.code);
    if result < 0i32 { trap; }
}
```

The complete file declares `emit` as the C `putchar` function with a scalar-only
foreign contract. This printing action makes cleanup visible. A real resource
can instead release an allocation or another native resource. Its fields can
hold integer handles, such as file descriptors or API object identifiers.
`resource` assigns cleanup to the wrapper value. `owns(field)` also checks
ownership of a native handle. `owns(field: storage)` adds allocation ownership.

A local such as `ticket` owns one `Ticket` value. The type defines its cleanup;
the owning local determines when cleanup runs. `mut Ticket` gives the destructor
access to the value without creating a second owner. Section 4 explains this
borrowed type.

Unless stated otherwise, the following statement examples replace the body of
`main` in `program.crs`. Add `return 0i32;` at the end. Other declarations in
that file supply the helpers.

```crust
{
    var first: Ticket = make Ticket { code: 65i32 };
    var second: Ticket = make Ticket { code: 66i32 };
}
```

The block prints `BA`. Local resources drop in reverse declaration order.
Normal returns also run applicable cleanup. `break` and `continue` run cleanup
for the scopes they leave, including deferred calls.
A process exit or `trap` does not unwind scopes. RAII is the name for this
association between a value's lifetime and its cleanup.

```crust
var index: i32 = 0i32;
while index < 3i32 {
    var ticket: Ticket = make Ticket { code: 65i32 + index };
    index = index + 1i32;
    if index < 3i32 { continue; }
    break;
}
```

This loop prints `ABC`. Each `continue` drops `ticket` before the next condition
test. The third iteration reaches `break`, which also drops `ticket`.
Owners outside the loop must be ready for another iteration on each `continue`
path. All exits must agree on whether each outer owner remains available.
A `while true` loop can consume an outer owner before `break` when all its exits
consume that owner. Other loops also include the condition-false exit in this check.

Use `drop` to perform cleanup before scope exit:

```crust
var ticket: Ticket = make Ticket { code: 65i32 };
drop ticket;
ticket = make Ticket { code: 66i32 };
```

This prints `AB`: the first value drops explicitly, and the replacement drops
at scope exit. There is no second cleanup of the consumed value. A `record`
with only scalar fields has no cleanup action; reading an integer copies it.

### Own a native handle

The ownership rules apply to integers and opaque pointers. A file descriptor
uses an integer representation:

```crust
resource File { fd: i32; } owns(fd = -1i32) drop file_drop;
extern fn acquire_fd(fd: i32) -> i32 foreign(acquire File.fd) = "dup";
extern fn close_fd(fd: i32) -> i32 foreign(move fd: File.fd) = "close";

fn file_drop(file: mut File) -> unit {
    if file.fd != -1i32 {
        var status: i32 = close_fd(move file.fd);
        if status != 0i32 { trap; }
    }
}

fn file_new() -> File {
    var fd: i32 = acquire_fd(1i32);
    return make File { fd: move fd };
}
```

`owns(fd = -1i32)` defines an owned field with an invalid value of `-1`.
`acquire File.fd` returns a fresh owner or that invalid value. The acquired
integer cannot be copied into another owner. `move` transfers it to the field.
The destructor checks the invalid value before it consumes the handle. This
example traps if closing fails. That is the wrapper's explicit error policy.
The native close contract consumes the handle even if it reports an error.

If the wrapper must always contain a valid handle, use `owns(fd)`.
Put the failure value on the acquisition with
`foreign(acquire File.fd invalid -1i32)`. Check the result before you
construct the wrapper. The destructor can then consume the handle directly.
The [owned result example](../examples/owned-result/README.md) returns a
file on success and an error code on failure.

For the wrapper that permits an empty field, a native operation can borrow
a handle and acquire another in the same call.

```crust
extern fn duplicate(fd: i32) -> i32
    foreign(read fd: File.fd, acquire File.fd) = "dup";
```

Check `file.fd != -1i32` before `duplicate(file.fd)`. `read` permits shared use
for the duration of the native call. `mut` requires exclusive use. Neither
permits the native function to retain access after return. Ordinary source
helpers borrow `read File` or `mut File` and return or consume `File` values.

The [complete example](../examples/ownership-basics/handles.crs) also declares
`Stream.handle: *u8` with `owns(handle = null(*u8))`. It uses the same acquisition,
move, borrow, and cleanup rules. The pointer is opaque: it grants no permission
to dereference, reinterpret, or free memory. Memory owners use the additional
`storage` contract in section 6.

Raw integers cannot initialize these owned fields, even when their bits equal
a live descriptor. Different owned-field declarations identify different
resource kinds. To contain an existing kind, embed its resource wrapper.
A plain `fd: i32` field without `owns` remains copyable; cleanup alone does not
check the underlying native ownership.

Foreign effect declarations are trusted. The native implementation must obey
them. The checker rejects source violations of those contracts but cannot prove
a native library's implementation. A function with a scalar-only contract
cannot receive an owned handle. This prevents accidental loss of ownership
through an unannotated call.

The wrappers contain their declared integer or pointer handles. The foreign
calls keep their original C ABI. Failure tests use the declared integer or null
literal with `==` or `!=`.

## 3. Transfer ownership

Use `move` when another local or function must take responsibility for cleanup:

```crust
var first: Ticket = make Ticket { code: 65i32 };
var second: Ticket = move first;
```

This prints `A` once when `second` leaves scope. `first` is no longer usable.
A move transfers the value; it does not clone the owned resource or increase
a reference count.

**Rejected: copying a resource.**

```crust
var first: Ticket = make Ticket { code: 65i32 };
var second: Ticket = first;
```

Two cleanup obligations would refer to one resource. Add `move` if the second
local must own it. Use a borrow if both pieces of code need temporary access.

Resource moves consume a whole local owner. Moving an embedded resource, such
as `move h.inner`, would leave its owner's cleanup without an initialized
field. The diagnostic says that cleanup requires the whole owner. Borrow the
field for temporary access, or move its containing owner.

Taking a raw address of an owner or one of its inline records makes that
storage immovable for the rest of its lifetime. Use a loan for temporary
access. An address inside a heap allocation leaves its separate owning handle
movable; the allocation stays in place.

**Rejected: using a moved value.**

```crust
var first: Ticket = make Ticket { code: 65i32 };
var second: Ticket = move first;
drop first;
```

Remove the last line. `second` now owns the cleanup obligation. A by-value
resource parameter transfers the same obligation to the callee; a resource
result transfers it back to the caller. The caller uses the signature to check
this transfer. It does not inspect the function body.

## 4. Borrow for reads or changes

A *loan* is the compiler's record of a borrow. A `read T` view permits reads.
A `mut T` view permits exclusive changes. Borrowing does not transfer cleanup.
The source spells both the requested borrow and the parameter type:

```crust
fn set_code(ticket: mut Ticket, code: i32) -> unit {
    ticket.code = code;
}
```

A borrowed parameter remains owned by the caller. `move ticket` reports
`cannot move out of a borrowed value`; `drop ticket` reports
`cannot drop a borrowed value`. To transfer cleanup to the function, take a
`Ticket` by value and pass it with `move`.

Call it with `set_code(mut ticket, 66i32)`.
The view uses ordinary field access. A borrowed scalar also uses its name
directly: write `view = 7i64`, rather than `*view = 7i64`.

Several shared views can coexist. An exclusive view excludes conflicting
reads and writes through other access paths. A local view ends after its last
use, at a statement boundary, once its child views and deferred uses also end.

```crust
var count: i64 = 1i64;
var view: read i64 = read count;
var saved: i64 = view;
count = 2i64;
if saved != 1i64 { trap; }
```

Copying the integer into `saved` ends the need for `view`. The assignment to
`count` is valid. A pointer or another view keeps its source loan alive.

**Rejected: changing the source before a later view use.**

```crust
var count: i64 = 1i64;
var view: read i64 = read count;
count = 2i64;
if view != 1i64 { trap; }
```

Put the change after the last use of `view`. The same rule applies before
moving or destroying a borrowed owner.

`drop` also ends an ordinary integer or Boolean binding without target cleanup.
Its loans must end first. Later access to that binding is rejected.

`drop view` can end the local binding explicitly. The borrowed value stays
alive, and this operation emits no code. Later use of `view` is an error.
End all child loans and deferred uses first. Borrowed parameters keep their
function contract, so `drop` rejects them.

A reborrow temporarily borrows through an existing view:

```crust
var count: i64 = 0i64;
var view: mut i64 = mut count;
var child: mut i64 = mut view;
child = 3i64;
view = 7i64;
if count != 7i64 { trap; }
```

The write through `child` is its last use. The parent view becomes available
for the next write. The write through `view` then ends its loan too.

Branches can end a view after their own last use. An outer view used inside a
loop remains live at the loop backedge. A view declared inside the loop can
end in that iteration. After a loop exit, only later uses retain the view.
A deferred call keeps its captured views until that call runs. Resources keep
their usual cleanup order, even when their last read occurs earlier.

### Borrow separate fields

Fields of an ordinary record can have independent loans. Add this declaration
beside the other records, then use the statements in `main`:

```crust
record Pair { left: i64; right: i64; }
```

```crust
var pair: Pair = make Pair { left: 1i64, right: 2i64 };
var left: mut i64 = mut pair.left;
var right: mut i64 = mut pair.right;
left = 3i64;
right = 4i64;
drop left;
drop right;
if pair.left + pair.right != 7i64 { trap; }
```

A loan of the whole `pair` covers both fields. Moving, replacing, or destroying
the record requires all conflicting field loans to have ended.

## 5. Return a borrowed field

A function can return a view if its signature states where the view comes from:

```crust
fn ticket_code(ticket: read Ticket) -> read i32 from ticket.code {
    return read ticket.code;
}
```

`from ticket.code` binds the result to that input field. It does not extend
the input's lifetime. The function body must return a view that satisfies this
relationship. A view of a local temporary or a different input is rejected.

```crust
var ticket: Ticket = make Ticket { code: 65i32 };
var code: read i32 = ticket_code(read ticket);
if code != 65i32 { trap; }
drop code;
drop ticket;
```

The field view ends before `drop ticket`. A helper that returns `mut T` needs
an exclusive input and a matching result origin. A node view uses the same
syntax. The [intrusive tutorial](../examples/intrusive/README.md#traverse-and-borrow-payload)
shows scoped cursors and payload views behind an opaque interface.

### Store views in a record

Use a view record when a helper needs to retain borrowed access:

```crust
record Editing { value: mut i64; }

fn editing_new(value: mut i64) -> Editing from value {
    return make Editing { value: mut value };
}

fn editing_set(view: mut Editing, value: i64) -> unit { view.value = value; }
```

`view.value = value` writes the borrowed integer. It does not replace the
reference. The caller keeps the source alive and excludes conflicting access:

```crust
var count: i64 = 1i64;
{
    var view: Editing = editing_new(mut count);
    editing_set(mut view, 7i64);
    var moved: Editing = move view;
    drop moved;
    count = 9i64;
}
```

The move transfers the held loan. `drop moved` ends that loan; it does not
destroy `count`. A last use or scope exit also ends a local view. A record with
`read` fields uses the same move rule, but permits shared access to its targets.
A shared loan of an `Editing` record also permits only reads of `value`.

**Rejected:** moving the view outside its source scope, copying it without
`move`, or changing `count` while the mutable view remains active. Keep the
source alive and put direct access after the last view use.

The result contract gives every borrowed result field the same set of possible origins.
A helper cannot return a view of a local variable or replace stored origins
through a borrowed record. Use a fresh result with `from` instead. View records
are scoped values; persistent graph links belong inside an explicitly trusted opaque implementation.

Run [views.crs](../examples/ownership-basics/views.crs) with the
[example instructions](../examples/ownership-basics/README.md#stored-views).
It also shows nested records and returned loans through stored fields.
`Comparison` combines independent factory results in a local record. To change
a local view's source, drop the old view and assign a new factory result:

```crust
var first: i64 = 1i64;
var second: i64 = 2i64;
var view: Editing = editing_new(mut first);
drop view;
view = editing_new(mut second);
first = 3i64;
drop view;
second = 4i64;
```

Each assignment uses the existing single-origin factory interface. No
replacement-origin contract is needed for a local whose old loan has ended.

### Select an input

List each possible source after `from`:

```crust
fn pick(left: read i64, right: read i64, first: bool) -> read i64 from left, right {
    if first { return read left; }
    return read right;
}

var left: i64 = 1i64;
var right: i64 = 2i64;
var selected: read i64 = pick(read left, read right, false);
if selected != 2i64 { trap; }
left = 3i64;
right = 4i64;
```

The result keeps both inputs borrowed until its last use. Move either assignment
before the use of `selected` and the checker rejects it. The caller uses the
function's contract even when the branch argument is a constant. A forwarding
function must also declare both origins. A path can name a field, as in
`from pair.left, pair.right`.

Use `mut` on both parameters and the result to return an exclusive selection.
Writes through that result affect the selected input. The checker discards
validity facts for all possible targets. Restore any moved fields before the
loan ends. Check a nullable field again before access through an original owner.

The [complete example](../examples/ownership-basics/origins.crs) also returns a
view record and passes a selected view to a deferred call. Each borrowed field
of a returned record retains the declared origin set.

## 6. Own a heap allocation

For heap storage, a resource can own the allocation addressed by a pointer
field. The [heap example](../examples/ownership-basics/heap.crs) declares the
handle and its allocation separately:

```crust
record Cell { value: i64; }
resource CellOwner { cell: *Cell; } owns(cell: storage) drop cell_drop;
```

`owns(cell: storage)` gives the handle responsibility for that allocation.
Unique ownership and local loans control its lifetime. The constructor creates
an allocation, and the destructor releases it:

```crust
fn cell_new(value: i64) -> CellOwner {
    var cell: *Cell = allocate(sizeof(Cell)) as *Cell;
    if cell != null(*Cell) { (*cell).value = value; }
    return make CellOwner { cell: move cell };
}

fn cell_drop(owner: mut CellOwner) -> unit {
    var cell: *Cell = move owner.cell;
    if cell != null(*Cell) { release(cell as *u8); }
}

fn cell_view(owner: read CellOwner) -> read Cell from owner.cell {
    if owner.cell == null(*Cell) { trap; }
    return read *owner.cell;
}
```

The allocation can contain scalar fields, embedded resources, and further
uniquely owned allocations. These types must have transparent fields and must
be outside storage domains. Stored borrowed fields are rejected, including in
embedded records: the owning result interface carries no origin for them.

Independent owners have independent lifetimes:

```crust
var first: CellOwner = cell_new(65i64);
var second: CellOwner = cell_new(66i64);
var view: read Cell = cell_view(read first);
drop second;
if view.value != 65i64 { trap; }
drop view;
drop first;
```

`cell_view` checks for null and returns `read Cell` with `from owner.cell`.
Dropping `first` while `view` remains live is rejected.

The file declares `allocate` and `release` as foreign allocation and release
operations. Those declarations are trusted adapters to `malloc` and `free`.
They are not proof that arbitrary foreign code obeys the contract.

`sizeof(Cell)` supplies both the byte count and the record type whose fields
the checker tracks. `allocate(8usize)` supplies only a byte count, so it is
rejected even when `Cell` occupies eight bytes. Use `allocate(sizeof(Cell))`;
parentheses around the size expression are accepted. Checked allocation
requires a record type, including for a single scalar payload.

Direct allocation calls are restricted to bodies outside loops. To allocate
per iteration, call an owning constructor such as `cell_new` in the loop.
The checker uses its returned resource contract to track each owner and its
cleanup. An arbitrary byte buffer requires a trusted provider that supplies
its storage and access contracts.

The constructor returns a nullable owned field. Its caller checks allocation
failure before use. The destructor consumes the field and releases it once.
The stage rejects a missing release, a second release, or access after release.

```mermaid
flowchart LR
    H["CellOwner handle"] -->|"owns cell"| A["Cell allocation"]
    V["read Cell view"] -. "temporary access" .-> A
```

The solid arrow denotes the cleanup obligation. The dashed arrow denotes a
loan. Neither arrow adds a field to the generated program. A view must end
before the owning handle is destroyed.

Run the example:

```sh
build/crust examples/ownership-basics/main.crs -o build/ownership-heap \
    examples/ownership-basics/heap.crs
build/ownership-heap
```

The output is `AB` and a newline. The first owner is destroyed before the
replacement is created. The allocator can reuse the address. A new allocation
has a new checked lifetime; expired pointers and views remain unusable.

## 7. Use an opaque container

The [intrusive tutorial](../examples/intrusive/README.md) contains a direct
pointer implementation and a checked client. The compilation root selects the
implementation as trusted. Checked code cannot access its private fields.

The provider's declaration `domain Graph(Node, Owner, ReadyHead, ActiveHead,
Cursor)` assigns those types to one storage domain. Each type can belong to
one domain. The domain controls access to objects with internal retained aliases.

| Function contract | Permitted use of its domain |
| --- | --- |
| `access(read, Graph)` | Read through valid views. |
| `access(edit, Graph)` | Change valid storage and checked links. Preserve owners. |
| `access(reclaim, Graph)` | Create and destroy owners when conflicting uses have ended. |

Reclamation permission also permits read and edit calls. A function can narrow
its permission inside `read Graph { ... }` or `edit Graph { ... }`. The block
ends before the function recovers its outer permission. Owners must survive
until their views end. Domain permissions exist only during compilation.
Concurrent access still requires synchronization.

```crust
domain Graph {
    var owner: Owner = owner_new(65i64);
    var head: ReadyHead = uninit;
    ready_init(&head);
    ready_insert(mut head, read owner);
    read Graph {
        var cursor: Cursor = ready_first(read head);
        var value: read i64 = cursor_value(read cursor);
        if value != 65i64 { trap; }
    }
    drop owner;
}
```

The domain block creates a fresh compile-time identity. It adds no runtime
object. The head is constructed in its final stack location. Insertion borrows
the owner handle; the trusted container can retain the node pointer in that
domain. Node cleanup unlinks the node before release. Head cleanup detaches any
survivors. Each implementation must uphold these obligations.

Move `drop owner` inside `read Graph` and compilation fails: the destructor
requires reclamation access. Move `cursor` outside that block and compilation
fails: a scoped view cannot outlive its access. Holding a mutable payload view
also blocks other operations that could alias the payload. End that loan before
editing or navigating through a conflicting handle.

A loan of an opaque handle protects the local handle. Other handles in the
same domain can still be used. A payload view, such as the result of
`cursor_value`, also protects the shared storage behind the handle. End that
view before an operation that can conflict with its access. The same rule
applies to arena cursors used by compiler stages.

A fresh nested `domain Graph` is a different instance. An outer owner cannot
be inserted into its head. The compiler compares static identities, not pointer
bits. No node registry or generation check is required.

## 8. Defer a call

A deferred call captures its arguments now and executes at scope exit:

```crust
fn consume(ticket: Ticket) -> unit {}

fn later() -> unit {
    var ticket: Ticket = make Ticket { code: 65i32 };
    defer consume(move ticket);
}
```

The capture owns the ticket until `consume` runs. A borrowed capture keeps its
loan until the call runs. Later conflicting writes, moves, or destruction are
rejected. The required access permission must be available during cleanup.
Deferred calls return `unit`; wrap foreign calls in a checked source function.
In-place constructors cannot be deferred. Checked code cannot call or defer a
destructor function directly. Use `drop`, or defer a helper that consumes an
owner by value, as above. This prevents a second cleanup of the same resource.

## 9. Choose the boundary

Local ownership checks do not prove a raw graph algorithm. Use an opaque
library when internal aliases need that algorithm. Test its implementation with
native tests and sanitizers, and test its client interface with rejected programs.
The [owning tree](../examples/ownership-graphs/README.md) uses the same rules.
It transfers ownership through ordinary child links and returns an owner on
removal. The stage has no tree-specific rule.

The [one-way index](../examples/ownership-index/README.md) owns symbols and
separate aliases to them. A symbol has no reverse alias link. Its retirement
operation scans and clears incoming aliases before it frees the symbol.
The client uses the same read, edit, and reclamation scopes as the list.

Returned views state their possible input paths with `from`. A result can use
`from left, right` to select either input. The caller retains loans against both
inputs. Each borrowed field in a returned view record uses that same origin
set. Separate factory calls let fields retain independent origins. Replacing
origins through a borrowed view record requires an origin-replacement contract;
this stage rejects that operation. A local view can be replaced after `drop`.

Independent libraries retain the same types, effects, origins, and selected
trust in their receipts. See the [stage contract](ownership-model.md#independent-libraries).
The guarantee depends on the root selecting the checker and correct trusted
implementations. Selecting the raw seed provides raw-pointer semantics.

### Checked optional storage

Use the [conditional field stage](../stages/conditional/README.md)
for a transparent record with an explicit tag. For example, declare
`value: T when active;` next to `active: bool;`. Omit `value` when you set
`active` to `false` in a constructor. The stage checks field access and
selects cleanup from the tag.

### Trusted optional storage

A trusted opaque resource can use `manual drop destructor`. Its destructor
must release all active fields. The stage adds no automatic field cleanup for
that resource. This contract permits an inline payload that is inactive in some
states. A transparent resource cannot use `manual`. Ordinary resources retain
automatic field cleanup after their destructor.

A trusted initializer can use `initializes(output)` for a domain-free opaque
owner. On return, the complete abstract owner must be valid and droppable. The
provider controls which hidden fields are active. Checked clients cannot access
those fields. Domain-bound owners retain their domain access requirements.

To construct an inactive resource field, use a raw pointer write inside the
trusted provider. Direct field assignment performs replacement cleanup. Its
destination must already contain a live value. The raw pointer form below
requires inactive storage and transfers one owner into that storage:

```crs
fn optional_put!(T)(owner: mut Optional!(T), value: T) -> unit {
    if owner.active { trap; }
    var destination: *T = &owner.value;
    *destination = move value;
    owner.active = true;
}
```

Here `Optional!(T)` has an `active: bool` field, a `value: T` field, and a
trusted manual destructor. The provider must keep the flag consistent with
the payload lifetime. To replace an active value, first destroy or move out
that value, then use the same initialization operation. This rule also applies
to tagged owners with several payload types.

## 10. Reuse a definition for several payload types

The [generic ownership tutorial](../examples/generics/ownership/README.md)
uses declaration-local parameters:

```crust
fn transfer!(Value)(value: Value) -> Value {
    return move value;
}
```

The ownership-generic stage checks this body once. `Value` represents a movable
record with closed ownership and cleanup that requires no domain access.
The body uses `move` because the value can own resources. A call such as
`transfer!(Ticket)(move ticket)` supplies the concrete resource type. A plain
record can also be passed, with its ordinary copy behavior at the call boundary.

Closed opaque payloads are permitted when their cleanup requires no domain
access. Declared stored loans are rejected, including loans in nested fields.
Trusted hidden pointers stay inside the opaque provider.

A generic function can require `transfers(value)` for a direct type parameter.
The definition then checks with that transfer capability, and each call checks
the concrete argument. A transferred `read Value` requires sharing capability.
This inference also applies through arrays. It does not infer capabilities
through a generic container such as `Box!(Value)`.

The same tutorial uses a generic intrusive node and owner. The root selects the
pointer provider once. Each new payload gets its own layout and complete cleanup.
The definitions and their parameter declarations stay beside the source code.

## Combine ownership with overloads

The root can select ownership and overloads through ordered reader and source
query chains. Resolve calls while `read T` and `mut T` still have their source
types. Then call ownership lowering and verification before output. The
[composition tutorial](../examples/composition/README.md) has the setup and a
complete program with overloaded functions, a destructor, and `defer`.

## Inline arrays

Use a complete constructor before indexed access:

```crust
record Sample { value: f32; }
fn samples() -> f32 {
    var data: [Sample; 2] = make [Sample; 2] {
        make Sample { value: 1f32 }, make Sample { value: 2f32 }
    };
    var i: usize = 0usize;
    while i < 2usize {
        data[i].value = data[i].value + 1f32;
        i = i + 1usize;
    }
    return data[1usize].value;
}
```

Dynamic indices have bounds checks. Element loans conservatively cover all
indices. Array elements must be scalar values, nested arrays, or transparent
records without pointers, resources, or stored loans.

Initialize every field before copying, passing, or returning a record. A record
declared with `uninit` can receive field assignments before that transfer.
Copying a partially initialized record into an initialized destination is an
error. This rule also applies to array elements and assignments inside loops.
