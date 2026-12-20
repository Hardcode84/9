<!-- SPDX-License-Identifier: Apache-2.0 -->

# Ownership compilation cost

Measure a compiled stage in fresh processes. The driver separately records
source reading, resource lowering, local ownership checking, and C emission.
Target GCC compilation and linking are excluded. No application artifact cache
is used. Backend construction and automatic cache validation are separate costs.

```sh
make build/ownership-cost build/crust-ownership-erasure
python3 benchmarks/ownership/measure.py --pairs 20 --work build/ownership-cost-run
```

Run without concurrent builds or checks. On Linux, prefix the Python command
with `taskset -c CPU` to pin both sides to the same permitted CPU. The report
records affinity. Use a new output directory for each capture. The script retains source hashes,
driver hash, commands, raw samples, and bootstrap intervals. It compares paired
runs of the same input with and without ownership verification. The unchecked
path exists only in this measurement driver and does not provide a safety claim.

The six workloads use the intrusive client, tree with parent links, one-way
index, native handles, stored views, and exclusive heap owners. The script
repeats independent function bodies at three sizes.
It randomizes each pair and reports the verification pass separately. The
selected gate is a median total frontend ratio at most `2.0` for each workload
and size. This budget is not a C-level speed claim.

The report records the build command, compiler version, flags, and hashes of
stage sources. Keep machine-specific results under ignored `build/` storage.
Do not overwrite earlier captures or commit timing numbers. The script also publishes a trusted provider and measures a source-free client.
It reports artifact capture and validation separately. Provider publication
includes native object compilation and is reported outside the frontend gate.

The report also measures each tutorial through a fresh compilation root. These
samples include interface input, explicit trust selection, library loading,
checking, and complete C and symbol files. The emitted programs must run at
`-O0` and `-O2`. The erasure check must produce identical C before and after
ownership verification. These root costs have no independent C-speed claim.

A separate stress case puts 32, 64, and 128 live loans and branches in one
function. It measures branch-join growth rather than independent-body scaling.
The checker visits all visible slots and objects at each join. When both paths
retain the incoming slot value, the join reuses that binding. When both paths
consume the value, the join must replace the incoming binding. This prevents
unchanged slot facts from extending the lookup chains at each branch. Object,
loan, and initialization checks still run. The report records this cost
separately and does not classify it as C-level.

All samples include child CPU time. A separate observation records peak RSS
for each route. At least 20 paired samples are required. The source-free client
also contributes to the acceptance result.

To compare a stage change, save the compiled `ownership-cost` driver, its
revision, and its build flags before the change. Build the candidate with the
same flags. Run the comparison on an idle machine:

```sh
python3 benchmarks/ownership/compare.py \
    --baseline build/ownership-baseline/ownership-cost \
    --baseline-revision BASELINE_REVISION \
    --work build/ownership-comparison
```

This compares candidate and baseline verification on identical inputs, at three
sizes. It reports the ownership-pass and total-frontend ratios separately.
Each ratio has paired samples and a bootstrap interval. The report records
source and driver hashes, flags, commands, and CPU affinity. Keep it under
ignored `build/` storage.

## Edit SSA uses

The [PHI relocation experiment](ssa/README.md) compares a checked client
and a direct C program. It measures mutable traversal, changes to operand
storage, and the cost of ownership verification on the same input.

The [replacement experiment](observers/README.md) uses the same driver
with `--case observers`. It checks callbacks that change their own
registration, transfer between blocks and cleanup of a cycle.

## Separate graph construction from lowering

Run `build/ownership-cost flow examples/ownership-basics/last-use.crs`.
The driver collects declarations, builds each graph once, and reuses it
during lowering and verification. Use `verify` for the normal compilation
order and the paired comparison.

The first field on standard error gives the final reservation of the target
context arena in bytes. This arena grows until context destruction. The
next five fields give nanoseconds for each phase in order.

1. Read the inputs and collect declarations.
2. Build the statement graphs.
3. Lower cleanup and run the seed checks.
4. Verify ownership.
5. Emit C.

To count stage calls on Linux x86-64, build a separate instrumented driver
with GNU linker wrapping. Use the same compiler flags as the timed build.
The commands below use the default optimization and debug flags.

```sh
cc -std=c99 -pedantic-errors -Wall -Wextra -Werror -Iinclude -O2 \
    -c benchmarks/ownership/counts.c -o build/ownership-counts.o
python3 tests/prepare.py --build build --output build/ownership-flow \
    --compile-package benchmarks/ownership/driver-package.crs --cflags='-O2 -g' \
    --ldflags='build/ownership-clock.o build/ownership-counts.o build/libcrust0.a build/libcrust0_host.a -Wl,--wrap=crust_try_alloc,--wrap=crust_map_get,--wrap=ownership_clock_ns'
build/ownership-flow flow examples/ownership-basics/last-use.crs
build/ownership-flow flow trusted examples/intrusive/links.crs examples/intrusive/program.crs
```

Standard output has one row per phase. The columns count calls to
`crust_try_alloc`, requested bytes, and calls to `crust_map_get`.
The counters cover calls from the stage to these external symbols.
They exclude internal seed calls and allocations through other APIs.
Graph construction must issue zero map lookups. Measure elapsed time
with the ordinary driver to exclude the counters.
