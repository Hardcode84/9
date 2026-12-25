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
