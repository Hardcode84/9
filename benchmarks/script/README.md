<!-- SPDX-License-Identifier: Apache-2.0 -->

# Script JIT comparison

Use Linux x86-64 and Python 3.10 or later. Run the commands from the repository
root. Select a baseline that has the same integration test and trace format.
Keep the compiler, flags and CPU affinity the same for both builds.

```sh
set -eu
base=ed2adc3
cpu=8  # Select an available CPU.
mkdir -p build
run=$(mktemp -d build/script-builds-XXXXXXXX)
git rev-parse "$base" HEAD > "$run/revisions"
git diff HEAD > "$run/candidate.diff"
cc --version > "$run/compiler"
mkdir "$run/base"
git archive "$base" | tar -x -C "$run/base"
for root in "$run/base" .; do
    make -C "$root" all
    make -C "$root" build/script-test-integration build/script-test-trace
done > "$run/build.log" 2>&1
taskset -c "$cpu" python3 benchmarks/script/compare.py "$run/base/build" build
```

The first output line gives the report directory. The report contains the
input and executable hashes, CPU affinity, code sizes and raw samples.
File suffix `-0` identifies the baseline. Suffix `-1` identifies the
candidate. The tool excludes the first pair and prints the median of 13
pairs. It reverses the order for each pair.

Each test compiles the same integration script 100 times. Emission includes
lowering and the module fingerprint. Publication includes the executable
memory protection change. The remaining time includes parsing, checking
and module release. The test checks the numerical results and poll counts.
The update times apply to the integration loop.

## Snapshot experiment

Use a 4096-byte page size. On Windows x64, run the stock and full
providers with the UCRT64 toolchain. Select one CPU for the process
and its children when you compare timings.

```sh
export BUILD=build/windows
make PROFILE=windows_x64 all script
python3 benchmarks/script/snapshots.py
```

On Linux x86-64 with glibc, run all six modes. The kernel and its user headers
must support `PAGEMAP_SCAN` and asynchronous `userfaultfd` write protection.
The process must have access to its own page map and to user-mode faults.
Select an available CPU.

```sh
make all
make script
taskset -c 8 python3 benchmarks/script/snapshots.py
```

The first line gives the report directory. It contains the build commands,
input hashes, executables and samples. The test reverses the order on each
pass. It discards the first pass and prints the median of nine passes.
Use the same compiler and optimization level (`cc -O2`) for all builds.
The Linux worker sets the glibc mapping threshold to 128 KiB to keep large
allocations separate across trials.

The stock executable uses the script library. The full executable uses
the portable page provider. The Linux probe uses a private copy of the
script stage in the report directory. Each worker checks the size and
bytes against a full scan of the same instance. The checks include a short
buffer, a write into the padding page, a split store, a change to a
constant and a second save after restore. The module fingerprint includes
the emitted code. Compare images within one build and mode.

| Mode | Candidate pages |
| --- | --- |
| `full` | All logical pages and the padding page |
| `stock` | Production selection with a dedicated mapping for large arenas |
| `scan` | Linux page map query over a `calloc` allocation |
| `uffd` | All pages written since the worker protected the new mapping |
| `bitmap` | One bit per page. Also check the next page for a split scalar store |
| `bytes` | One byte per page. Mark both possible pages on a scalar store. Clear a mark only when the page matches its initial contents |

The Linux query modes open the page map for each pass. They read up to 128 ranges
per call and continue from `walk_end`. The `scan` mode rounds the ranges
out to logical page boundaries and removes overlaps. The `uffd` mode uses
a separate aligned mapping. It keeps write history across saves.

The two software modes mark host writes, entry frames, restored pages and
scalar JIT stores. They reject guest calls and aggregate transfers.
The experimental store instructions have no Lean validation. Use the
probe only with the supplied programs. The test runs one instance at a time.

The first four rows per mode use the [integration loop](../../tests/script/integrate.crs).
The first two give nanoseconds per element without a save in 128 KiB
and 64 MiB arenas.
The next two give microseconds for one or 64 calls of 4096 updates each,
including one size query and one save in a 64 MiB arena.

The other rows use one host write (`sparse`), a read per page (`read`),
a write and reset per page (`revert`), a write every fourth page (`stride`)
or a write per page (`dense`). Each case also runs a script store across
the end of the arena. Times are in microseconds.

| Column | Measurement |
| --- | --- |
| create | Instance creation, including tracking setup |
| fill | Host reads or writes |
| first, faults | First size query and process page faults during the query. Linux counts minor faults only. |
| size, save | Mean time per repeated size query or copy into a reusable buffer |
| pair | Sum of the two means in each sample |
| bytes | Exact image length |
| destroy, restore | Release of a freshly restored instance and restoration from the measured image |

The last two columns exclude the full scan for verification. That scan
can populate the page tables of a sparse arena.

On Linux with swap, set `report` to the printed directory. Run these
extra checks. Each check requires at least one swapped page before the
first size query.

```sh
"$report/stock" stock swap
"$report/probe" scan swap
"$report/probe" uffd swap
```

On a host that supports 2 MiB transparent huge pages, run
`"$report/stock" stock huge`. This check requires a confirmed huge page
that contains a write to its last byte.
