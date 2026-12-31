<!-- SPDX-License-Identifier: Apache-2.0 -->

# Measure the embedded compute build

Use Linux x86-64. Build the [shader tools](../../examples/shader/README.md#build-the-shader)
and install the Vulkan loader and a compute driver. From the repository
root, select a new report directory under `build/`.

```sh
make all
export LLVM_DIRECTORY="$CRUST_LLVM"
export CRUST_LLVM_DIRECTORY="$(python3 tools/fetch_llvm.py release --locked)"
export SPIRV_TOOLS="$(dirname "$(command -v spirv-val)")"
python3 benchmarks/shader-embed/measure.py build/exchange-profile --rounds 11
```

The script copies the stages to the report directory. It adds monotonic
clock calls to this copy. It builds the standalone module for comparison.
It alternates the order of the C, LLVM and assembly builds. Each backend
uses the same host flags for the two inputs.

- The mixed input calls both provider operations and runs two Vulkan dispatches.
- The host control replaces both provider calls with `return 0i32;`.
  It keeps the compute entries and all declarations in the input.

Each run checks the executable output and the number of copies of the
standalone module. The script discards two warm-up rounds. It records
commands, CPU affinity and input hashes in `inputs.json`. It writes raw
samples to `samples.json` and prints the median of each column.

Times are in milliseconds. Preparation includes reading and checking the
program. Device selection includes construction and checking of the device
declarations. Device times sum the two module intervals. The tool intervals
include file operations and process startup. The host tool interval includes
linking. Each interval includes
the cost of printing the previous timestamp. Stage bootstrap and execution
of the compiled program are outside the timed region.

`arena-bytes` is the largest sum of live arena reservations at each device
release and at the final host and provider release.
It excludes backend buffers and external processes.
