<!-- SPDX-License-Identifier: Apache-2.0 -->

# Edit SSA uses during PHI relocation

This experiment tests the [GCC case](../../../docs/exploration/systems-capabilities.md#acceptance-experiments)
for static single assignment (SSA). The [checked client](client.crs) and the
[direct C control](control.c) change the same graph.

## Source boundaries

- The [GCC iterator in the source study](https://github.com/gcc-mirror/gcc/blob/b71f1de6e9cf7181a288c0f39f9b1ef6580cf5c8/gcc/ssa-iterators.h#L851-L966)
  groups the uses of one statement. It puts a marker after that group.
  The marker is part of the iterator on the stack. Cleanup removes it on
  early return. This experiment retains that lifetime requirement.
- [GCC changed the iterator](https://github.com/gcc-mirror/gcc/commit/9ded9b80c111559ece589197a17d6e7e512dd449).
  The [later iterator](https://github.com/gcc-mirror/gcc/blob/f98fb4d062de2d21dbaef50ca886c78ada763891/gcc/ssa-iterators.h#L932-L1011)
  saves the next use. The two versions have different rules for mutation.
- [PHI growth](https://github.com/gcc-mirror/gcc/blob/f98fb4d062de2d21dbaef50ca886c78ada763891/gcc/tree-phinodes.cc#L245-L305)
  moves the statement and its embedded uses. Each use needs a new statement
  pointer, a new operand address and two repaired list links.
  [Edge removal](https://github.com/gcc-mirror/gcc/blob/f98fb4d062de2d21dbaef50ca886c78ada763891/gcc/tree-phinodes.cc#L395-L423)
  fills the empty slot with the last operand and its source location.

The graph has one SSA input, three result slots and a circular use list.
The cache stores a loan of an operand location. The experiment covers this
loan and PHI storage reuse. GCC also has a scalar evolution cache for SSA
names and a control flow graph with edge vectors. Those are separate objects
outside this experiment.

## Expected changes

Run `make check-ownership`. Each letter names a result. Each digit pair
or digit and letter gives a source location and its value. The input is
`x`. A rewrite replaces it with zero.

```text
A1x3x5xB2x4x
A1x5xB2x4x
[5!A1x50B2x4x
[6][1][42]A1050B2040C60
```

1. Insert the uses of A and B in alternate order. End the cached loan.
   Grow A from two slots to four. Check both directions of the list and
   the operand and statement addresses.
2. Remove the middle operand of A. Location 5 takes the slot of location 3.
3. Group the two uses of A. Place the marker after them. Remove use 5.
   Return before the end of the group. The marker must be absent when
   the client checks the graph.
4. Allocate C. The test allocator gives it the exact address of the first A.
   Visit C, A and B. Brackets record the visits to each statement. Each
   use must occur once. No use of the input can remain.

On a 64-bit target the PHI header occupies 16 bytes. Each use occupies
48 bytes. The four allocation requests are 112, 112, 208 and 112 bytes.
The peak live allocation is 432 bytes during growth. Growth repairs two
uses. Removal moves one use. The four groups examine seven argument slots
in total and rewrite five uses. The graph releases all PHIs at exit.
The marker requires no heap storage.

## Ownership boundary

The root trusts [the provider](provider.crs). It owns the allocation,
intrusive links, slot addresses, grouping and link repair. The checked
client controls traversal, mutation order, the cache and early return.
The marker has a stable address. The cursor is valid only inside its
access scope. Growth and removal require reclamation authority. A loan
from the graph prevents these calls until its last use. This rule also
blocks an edit to a different PHI through the same borrowed graph.

The [tests](../../../tests/ownership_ssa.py) compare both traces at
`-O0` and `-O2`. They fail each allocation in turn. They also check
growth after a rewrite and destruction of the graph before the marker.
The compiler must reject stale loans of the removed and moved operands,
use after growth or retirement, a conflicting helper call, cursor escape,
reclamation during traversal, marker movement and private field access.
Verification must preserve the emitted C and symbol map.

## Measure on Linux

Select one allowed CPU and the project LLVM release. Use a new directory
under `build/` each time.

```sh
make all build/ownership-cost build/crust-ownership-erasure
python3 benchmarks/ownership/ssa.py --cpu 4 --rounds 30 \
  --llvm build/toolchains/llvm/release-llvmorg-23.1.3 \
  --work build/ssa-run
```

The report records randomized pairs, commands, hashes, phase times and
95% bootstrap intervals. It gives the total CPU time for the timed runs
and the peak resident memory for a separate warm-up run. A zero reading
from `/usr/bin/time` gives `null` in the report. The peak is unavailable
in this case. Each root loads compiled stages in a fresh process.
Compare checking with the faster C syntax check. Compare complete C and
symbol output with Clang LLVM text output with LLVM passes disabled.
The C input includes its standard headers. Preparation of the stage libraries,
target GCC compilation and linking occur outside these intervals.

A second driver runs identical inputs with and without ownership verification.
Its frontend time includes reading, lowering, checks and C emission.
The native comparison runs 100000 edits per process at `-O2`. Each edit
includes allocation, verification of graph links and cleanup. Trace output
is disabled during timing.
