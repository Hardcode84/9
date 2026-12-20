<!-- SPDX-License-Identifier: Apache-2.0 -->

# A structured IR library and an ownership bootstrap

The [first implementation](../../lib/ir/README.md) shares statement exits
between resource lowering, liveness, and ownership. Expressions stay in
the source tree. The [bootstrap](../../stages/conditional/README.md#bootstrap-the-compiler)
checks the graph shape and transfer rules, backward liveness, loan
expiration, statement and expression evaluation, state joins, and loops.
It also checks access to storage, moves, calls, and cleanup at scope exit.
The stage trusts the graph and state accessors. Raw Crust allocates and
links graph nodes, applies type and field contracts, and emits cleanup.
The remaining sections specify the design and the criteria for wider use.
The [ownership contract](../ownership-model.md) applies.

Give compiler stages an optional Crust library for a structured intermediate
representation (IR). The library manages the graph. The stages define what
the graph means. Use the same description of control flow to check a program
and to generate its cleanup.

The [source program](../source-runner.md) selects the library and the stages
that use it. Keep the C99 seed unchanged. A compilation that omits the library
pays no cost to construct or maintain the IR.

## Why share control flow?

Consider the first two allocations in the
[heap client](../../examples/owned-result/README.md#heap-ownership).
Each binding evaluates a call once. On success, the caller takes the active
payload. On failure, the caller returns the error code. Both error blocks
contain the same return statement, but only the second return must release
the first cell.

Before this change, the conditional stage expanded each binding. Liveness analysis,
ownership verification, and resource lowering then determined which paths
continued. Both the ownership and resource stages checked whether the error
block could fall through. A change to an exit rule can make the checker and
the generated cleanup disagree.

Define the legal exits once. Keep the source location of each operation
and the scopes that each exit leaves. Let each analysis determine its own
facts on those paths. The resource stage must use the same paths when it
emits the program.

## Library and stage responsibilities

| Subject | IR library | Participating stages |
|---|---|---|
| Structure | Maintain containment, order, and links | Define legal nesting and operation order |
| Values | Connect a definition to each use | Define types, visibility, and legal uses |
| Control flow | Store regions, block arguments, and successor references | Define entry, repetition, exits, and value transfer |
| Effects | Preserve operation identity and source location | Define reads, writes, moves, calls, and cleanup |
| Verification | Check structural integrity at construction and edit boundaries | Check the contracts required by each consumer |

Stages supply operation and type definitions through ordinary library calls.
For example, two stages can share branch operations and define different
arithmetic operations. The root selects the definitions and their callbacks
for one compilation. A consumer requests only the interfaces it needs.
Reject an operation if a required interface is missing. For example, an
analysis that requires call effects must reject a call with unknown effects.

Use callbacks where their types express the complete contract. The current
[callback rules](../ownership-model.md#inline-value-arrays-and-text-literals)
exclude functions whose domain permissions would be lost in an indirect
call. Use direct checked calls for those edits. Keep any necessary trusted
adapter inside the boundary that the root explicitly approves.

## Regions and values

An operation can contain regions. A region contains ordered blocks. A block
has arguments and an ordered sequence of operations. This permits nested
control flow without a fixed set of loop or branch operations in the library.

Each value has one definition, either an operation result or a block
argument. An operand is one use of a value. A transfer to a block supplies
values for its arguments in order. The source of a transfer determines the
incoming values. The destination needs no phi operation.

For example, a stage can define a loop with one carried value.

| Transfer | Value supplied | Destination |
|---|---|---|
| Enter the loop | Initial value | Loop body argument |
| Continue | Next value | Same body argument |
| Break | Final value | Result of the enclosing loop operation |
| Return from the function | Return value | Function exit |

The control-flow stage specifies which transfers can occur, their targets,
and which values cross each boundary. It checks argument counts, types, and
visibility. It also specifies which outer values a region can use. In this
example, an ordinary branch stays in its region. An exit from a nested
region follows the contract of the enclosing operation.

Liveness analysis follows the transfers in reverse. Ownership analysis
follows them in execution order. Cleanup lowering uses the destination and
the list of scopes that each transfer leaves. A new stage can supply a new
control operation if it defines these transfers for all three consumers.

For Crust, preserve operand evaluation order and short-circuit evaluation.
Keep an exit that returns, an exit that traps, and a path that continues
distinct. A trap terminates execution without normal scope cleanup. Reject
a binding if any path through its error block reaches the success binding.
Use the [bounded loop rules](../ownership-model.md#local-flow-and-loops)
for ownership. Check one abstract iteration and each continuing backedge.

## Ownership in the compiled program

The ownership stage distinguishes a computed value from a place. A place
identifies storage, such as a local or one of its fields. A store can change
the value in a place while the storage keeps its identity. Keep this identity
through moves, loans, and replacement. The number of uses of an IR value
cannot establish how many owners exist.

Check each body against declared interfaces. Check a generic definition
before a client specializes it. Preserve its binding identities and source
locations. A concrete instance has its own places and cleanup requirements.
Independent clients can use the same verified interface.

The conditional stage connects a field to its explicit tag. A test refines
the facts for that instance on each path. The same conditions select one
active member in separate record fields or in overlapping union storage.
The layout stage determines addresses. The IR library needs no knowledge
of a particular result type or tag convention.

On each return, jump, or normal scope exit, identify the live owners and
deferred calls in the scopes that end. Check destructor access in each scope.
Emit the actions in the required reverse order. A move transfers the cleanup
obligation. At a join, reject incompatible ownership states. Erase proof
state before emission. Add no hidden drop flags or runtime ownership checks.

## Ownership of the IR

Give each body one storage owner and a fresh access domain. Keep that owner
alive through all analyses and edits. The provider creates one body in the
domain. A handle belongs to that body and expires at the end of its access
scope. To transfer an operation to another body, construct it there and
remap its references.

Use intrusive links for operation order, uses, and predecessors. The body
owns the storage for these links. A use never owns its definition. Keep
addresses stable while handles exist. Apply the
[opaque storage rules](../ownership-model.md#opaque-storage-and-explicit-trust)
to the small provider that maintains the links. The root must identify any
trusted pointer operations. Check the clients of that provider.

| Permission | Allowed work |
|---|---|
| Read | Inspect the graph and compute analysis results |
| Edit | Construct, detach, reconnect, or replace nodes while storage stays live |
| Reclaim | Release storage after all scoped handles and views expire |

Detaching an operation removes it from its block. An edit can insert it
again. To erase it, first replace or remove all uses of its results.
Remove incoming edges to blocks that the edit erases. Disconnect operands
and successors, including references from nested regions. A handle to
detached storage gives no guarantee of membership.
An edit must restore all structural invariants before it publishes the body.
If construction fails, report the failure and discard the incomplete body.

Require zero hash lookups for graph navigation, operand replacement, and
successor changes. Replacing all uses must visit only the affected uses.
Allow dense local numbering for temporary analysis tables. An edit that
changes the facts or numbering invalidates the affected tables. Keep name
lookup and type interning separate from graph traversal.

## Break the bootstrap cycle

The full ownership compiler needs the IR library. The library and its clients
use ownership syntax. To build both from source, supply a bootstrap compiler
in raw Crust that can translate the compiler without the checked IR interface.
Share the raw graph operations to keep one set of cleanup rules.
Share the reader and executable lowering rules with the full compiler
wherever their dependencies permit.

The bootstrap compiler skips ownership proofs. It must still translate
borrows, moves, calls, conditional fields, and scope exits correctly. Keep
the resource analysis necessary to emit explicit drops, implicit destructors,
and deferred calls. Retain ordinary language and target checks. Reject any
construct for which the bootstrap compiler cannot preserve execution.

Skipping a destructor can change the result of a compilation. In the
[intrusive list example](../../examples/intrusive/README.md), a destructor
removes a node from two lists before it releases memory. Omitting the release
alone leaves both list lengths correct. Omitting the destructor leaves an
extra node in each list. A compiler that relies on a destructor to detach
a use could then visit an obsolete operand.

Build from the same captured sources with caches disabled.

| Generation | Built by | Purpose |
|---|---|---|
| 0 | Seed and raw Crust stages | Translate the compiler and IR library without ownership proofs |
| 1 | Generation 0 | Run the full checker on its own sources and the library |
| 2 | Generation 1 | Rebuild the same sources under the full policy |
| 3 | Generation 2 | Check that the generated code and native symbol maps match generation 2 |

The root selects bootstrap explicitly. A failed check ends the build.
Never retry a failed verification with the bootstrap compiler.
Keep bootstrap artifacts separate from checked artifacts. Generation 0
cannot issue verified ownership receipts. Generation 1 is a trusted compiler
input. Its successful checks establish the first checked build in generation 2,
subject to the declared provider trust. Agreement between generations tests
reproducibility. It cannot prove the trusted compiler or provider correct.

## First experiment and adoption criteria

Use the heap client with its independently published generic library. Capture
the current compiler as the control. Run both storage layouts and force each
allocation to fail in turn. Identify cells by their initial values so that
address reuse cannot hide an error.

| Failed allocation | Exit status | Output | Cell values in release order |
|---|---|---|---|
| First | 1 | Empty | None |
| Second | 1 | Empty | 65 |
| Third | 1 | `A` | 67, 65 |
| None | 0 | `AB` and a newline | 67, 65, 66 |

Require the checker and cleanup generator to consume the same exit
description. Remove the independent fallthrough decisions. Compare diagnostics,
generated code, symbol maps, and executable behavior with the control.
Exercise nested loops, short-circuit conditions, and early exits. Reject
inactive member access, a second move, and a binding whose error block
can continue.

Test edits on live use lists and predecessor lists. Check allocation failure,
handle escape, cross-body references, and reclamation during access. Run
native memory checks on the provider separately from checked-client
rejections. Preserve the
[ownership validation criteria](../ownership-design.md#9-validation).

Measure graph construction, analysis, lowering, and emission separately.
Record peak arena storage, allocation counts, and hash lookups. Include
bodies that need no loan analysis. Report cold bootstrap and target toolchain
costs separately under the
[measurement rules](../crust0-spec.md#14-conformance-and-performance-gates).

Stop if the graph duplicates the source tree while consumers still determine
exits independently. A correctness failure blocks adoption. Review the
removed logic, measured costs, and trust boundary before extending the
library to another stage.
