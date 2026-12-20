<!-- SPDX-License-Identifier: Apache-2.0 -->

# Structured IR

Use this Crust library to store a graph for one function. A stage supplies
the operation data, type identities, and rules for each transfer.
The [resource stage](../../stages/resources/flow.crs) uses the graph for
statements. It keeps expressions and source locations in the source tree.

## Build a body

Include [the raw sources](sources.crs) after the host API. Pass a live
context to `ir_body`. Its arena keeps node addresses stable.
Keep the context and all data that the stage supplies alive until the last
use of the graph. If a constructor returns null, report the context error
and discard the incomplete body.

1. Append operations to the entry block with `ir_operation`.
2. Use `ir_region` to insert a region at the front of an operation.
   Use `ir_block` to append a block to a region.
3. Append block arguments with `ir_argument` and operation results with
   `ir_result`. Each call defines a value. Use `ir_operand` to append a use.
4. Use `ir_successor` to insert a successor at the front of an operation.
   Call `ir_forward` once for each destination argument, in argument order.

All links must stay in the same body. Before publication, the stage must
check the target, argument count, type, and visibility of each transfer.
For example, the [graph test](../../tests/ir.crs) passes an initial value
and a later result to the same loop argument.

## Inspect and edit a body

Start at the root operation. Call `ir_next_inside(root, current)` to visit
its descendants in preorder. Stop at null. Keep containment and order
fixed during the walk. Operation indices remain stable after edits.
The body count includes erased operations. Rebuild analysis tables when
an edit changes the facts that they contain.

| Operation | Contract |
|---|---|
| `ir_replace` | Change one use. |
| `ir_replace_all` | Change only the uses of the old definition. The same definition is a valid replacement. |
| `ir_redirect` | Change one successor. Keep the arguments on the edge. |
| `ir_detach` | Remove an attached operation from its block. Keep all references live. |
| `ir_move` | Append a live operation to a block. Reject a containment cycle. |
| `ir_erase` | Remove an attached subtree. Reject external uses or incoming edges first. |

A rejected edit leaves the links intact. After erasure, discard **all**
pointers into the removed subtree. Only the raw provider can erase or
move operations. The caller must enforce this lifetime rule.
Order, reverse uses, and predecessors use intrusive links. Navigation
and edits require no hash table.

## Checked clients

Include [the checked interface](checked-sources.crs) in a package that
selects the ownership compiler. This selection trusts the opaque handle
provider and includes the raw graph code. The stage must explicitly
trust each adapter that converts its own pointers to handles.

Use a fresh `IrGraph` domain for each body. For independent storage, call
`ir_storage_init` on an uninitialized stable owner. On failure, leave the
scope to release the initialized context. A stage that already owns a
compilation context can lend its body for one access scope.

Under read access, start a preorder walk with `ir_visit(root)`. While
`ir_more` is true, use `ir_current` to get the node. Call `ir_advance` to
go to the next node in the subtree.

To walk through a block, get the regions with `ir_regions`.
Use `ir_has_region` before `ir_blocks` and `ir_has_block` before you get a node.
Use `ir_next_region` and `ir_next_block` to advance each cursor.
Start with `ir_first` and advance with `ir_next` for a forward walk.
Use `ir_last` and `ir_previous` for a reverse walk.
Each walk stays in one block. Test `ir_present` before each step.
An empty block gives an absent node in both directions.
Advancing an absent region, block, or node traps.

Use `ir_substitute` under edit access after the stage permits replacement
at every use. The provider rejects a replacement from another body.
Handles expire at the end of the access scope. Destruction requires
reclaim access. The [bootstrap](../../stages/conditional/README.md#bootstrap-the-compiler)
checks the forward branch walk and backward liveness walk under this contract.
