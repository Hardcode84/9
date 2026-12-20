<!-- SPDX-License-Identifier: Apache-2.0 -->

# Backend bootstrap and cache measurements

Run from the repository root. Use the same C compiler and flags for both
checkouts. Preserve the baseline before changing the implementation.

```sh
mkdir -p build/backend-before
git archive HEAD | tar -x -C build/backend-before
make -C build/backend-before all test-tools build/crust0
make all test-tools build/crust0
python3 benchmarks/backend-cache/measure.py --before build/backend-before --rounds 20 --output build/backend-cache.json
```

`--before` is optional. `--cpu` pins the process and its children to an allowed
CPU. The output path must be new. Each run creates a separate work directory.
Keep reports under the ignored build directory.

Each case uses paired fresh processes in random order. A miss has an empty
artifact cache. A hit has a completed entry. OS file caches are warm. The report
retains raw samples, commands, inputs, hashes, flags, output checks, and the
paired hit/miss interval. Source and tool files must remain unchanged during
measurement.

The endpoint includes root capture, input hashing, backend preparation or
lookup, loading, native continuation compilation, target checks, complete C
and symbol output, and cleanup. Final target GCC compilation and linking run
outside the samples. The final intrusive-list program must execute correctly.
The prepared assembly comparison verifies identical output from the frozen
and current compilers. Do not combine prepared and source-bootstrap timings.

The report also separates input capture from cache lookup or construction.
On a hit, their sum is the validation cost: source and tool snapshots, input
hashing, and artifact checksum verification. It excludes library loading,
continuation preparation, and target work. This measurement uses the
tutorial's interpreted cache prefix. The
[compiled-backend application gate](../source-order/README.md) is a separate
configuration and has no automatic cache lookup.

The intrusive case also records GCC syntax checking of its C reference. The
other cases measure cache and backend costs; they do not establish the full
language performance gate. Keep miss, hit, and prepared application results
separate.

## Reuse the ownership compiler across roots

On Linux, use the same seed and tools for both sets of stage sources.
Select an available CPU. Use a new directory for the report.

```sh
make all
mkdir -p build/roots-before
git archive 761da33 -- api stages lib examples | tar -x -C build/roots-before
taskset -c 0 python3 benchmarks/backend-cache/roots.py --before build/roots-before --output build/roots-report
```

Each checkout starts with an empty stage cache. The first root emits the
last-use tutorial. The second emits the ownership index with the same cache.
Each row gives the checkout, application, number of new artifacts, first
elapsed time, and median time for ten more runs. Times are in nanoseconds.
Each run starts a new process. The interval ends after C and symbol emission.
It includes native tool invocations to build stages. Target compilation and
linking are outside the interval.

Compare the output hashes and the new artifacts in `report.json`.
The second root must reuse the prepared stages. Run `make check-cache` to
check the two executables and invalidation after a preparation source edit.
