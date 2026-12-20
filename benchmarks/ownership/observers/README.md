<!-- SPDX-License-Identifier: Apache-2.0 -->

# Replace values with active observers

This [experiment](../../../docs/exploration/systems-capabilities.md#acceptance-experiments)
compares the [checked client](client.crs) with a [direct C control](control.c).
Both programs edit a graph with two blocks and one value type.

## Source boundaries

- LLVM [inserts a replacement before the old instruction](https://github.com/llvm/llvm-project/blob/cdefaf466d8e446586b06649b952d281c71a66f4/llvm/lib/Transforms/Utils/BasicBlockUtils.cpp#L645-L662).
  [Replacement of all uses](https://github.com/llvm/llvm-project/blob/cdefaf466d8e446586b06649b952d281c71a66f4/llvm/lib/IR/Value.cpp#L513-L541)
  calls the observers before it changes the ordinary uses.
- The [notification loops](https://github.com/llvm/llvm-project/blob/cdefaf466d8e446586b06649b952d281c71a66f4/llvm/lib/IR/Value.cpp#L1221-L1310)
  put a temporary hook after the current observer. A callback can remove
  its own hook. The loop continues from the temporary hook.
- Each [use](https://github.com/llvm/llvm-project/blob/cdefaf466d8e446586b06649b952d281c71a66f4/llvm/include/llvm/IR/Use.h#L80-L106)
  points back to the slot that holds its address.
  [Operand growth](https://github.com/llvm/llvm-project/blob/cdefaf466d8e446586b06649b952d281c71a66f4/llvm/lib/IR/User.cpp#L61-L86)
  preserves the order of the use list.
- [Transfer within a function](https://github.com/llvm/llvm-project/blob/cdefaf466d8e446586b06649b952d281c71a66f4/llvm/lib/IR/SymbolTableListTraitsImpl.h#L98-L130)
  changes the parent of each transferred instruction.
  [Function cleanup](https://github.com/llvm/llvm-project/blob/cdefaf466d8e446586b06649b952d281c71a66f4/llvm/lib/IR/Function.cpp#L628-L638)
  disconnects references across all blocks before it deletes the blocks.

The programs keep the observer list head in each value. LLVM keeps the
heads in a context table. The experiment covers ordinary uses and callbacks
on the current registration. Metadata, unique constants, symbol table changes
and recursive graph edits are outside this comparison.

## Expected changes

Run `make check-ownership`. Each letter inside parentheses names an operand.
The vertical line separates the blocks.

```text
FUSDB(CCC)C(B)|D()T
```

1. Insert A and B. Give B one use of A. Insert C before A. Give C one use
   of B. Grow the operands of B twice to get `B(AAC)`. Check the addresses
   and order of both uses of A after the move.
2. Replace A with C. Each callback must see both uses of A. The first
   observer follows C (`F`). The second removes itself (`U`). The third
   stays on A (`S`).
3. Redirect both uses. Erase A. Its last observer must see zero uses and
   remove itself (`D`).
4. Transfer B to the front of the first block. Insert D in the second block.
   The test allocator gives D the address of A. Check both parent links,
   the use counts, the back links and the printed graph.
5. Disconnect all four operands before release. B and C form a cycle.
   The observer on C must see zero uses and remove itself (`T`).
   All three observers must be empty after cleanup.

On a 64-bit target each value occupies 64 bytes. Each use and each observer
occupies 32 bytes. The eight allocation requests are 64, 64, 32, 64, 32, 64,
96 and 64 bytes. Peak live storage on the heap is 384 bytes. Growth moves
three uses in total. The three observers, the temporary hook and the callback
notice use stack storage. No allocation remains live after cleanup.

## Ownership boundary

The root trusts [the provider](provider.crs) to manage allocation, links,
callback dispatch and release. A position selects a block and an index.
An edit can change the value at that position. The C control keeps local
pointers to values. The Crust client looks up positions and can borrow
a use from the body. The loan blocks mutation of the entire body until
the last access to the use.

The checked client selects the callbacks and controls the order of edits.
Each callback borrows a temporary `mut Notice`. It can inspect the event,
remove its registration or follow the replacement. The provider checks
at run time that a deletion callback removed its registration. The ownership
stage checks the lifetime of the notice and exclusive access to it.

The [tests](../../../tests/ownership_observers.py) compare both traces at
`-O0` and `-O2` and fail each allocation in turn. They also retire an observer
first, move a replacement to a new index and destroy a cycle across blocks.
A callback that stays on a deleted value must cause a trap. The compiler must
reject stale operand loans, observer movement, conflicting access, private
pointer access, forged notices, notice escape and loss of a callback access
contract. Verification must preserve the emitted C and symbol map.

## Measure on Linux

Select one allowed CPU and a new directory under `build/`.

```sh
make all build/ownership-cost build/crust-ownership-erasure
python3 benchmarks/ownership/ssa.py --case observers --cpu 4 --rounds 30 \
  --llvm build/toolchains/llvm/release-llvmorg-23.1.3 \
  --work build/observer-run
```

Use the [same timing boundaries as the PHI experiment](../ssa/README.md#measure-on-linux).
The report separates fresh root checks, complete backend output, optional
ownership verification and native execution. Each native process runs
100000 edits with all callbacks and graph checks active and output disabled.
