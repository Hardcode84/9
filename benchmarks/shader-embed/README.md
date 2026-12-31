<!-- SPDX-License-Identifier: Apache-2.0 -->

# Measure the embedded compute build

Use Linux x86-64. Build the [shader tools](../../examples/shader/README.md#build-the-shader)
and install the Vulkan loader and a compute driver. From the repository
root, select a new report directory under `build/`.

```sh
make all
export LLVM_DIRECTORY="$CRUST_LLVM"
export SPIRV_TOOLS="$(dirname "$(command -v spirv-val)")"
python3 benchmarks/shader-embed/measure.py build/exchange-profile --rounds 11
```

The script copies the stages to the report directory. It adds monotonic
clock calls to this copy. It builds the standalone module for comparison.
It then alternates the order of two builds with the same host flags.

- The mixed input calls the provider and runs the Vulkan dispatch.
- The host control replaces the final provider call with `return 0i32;`.
  It keeps the compute entry and all declarations in the input.

Each run checks the executable output and the number of copies of the
standalone module. The script discards two warm-up pairs. It records
commands, CPU affinity and input hashes in `inputs.json`. It writes raw
samples to `samples.json` and prints the median of each column.

Times are in milliseconds. Preparation includes reading and checking the
program. Device selection includes construction and checking of the device
declarations. The tool intervals include file operations and process
startup. The host tool interval includes linking. Each interval includes
the cost of printing the previous timestamp. Stage bootstrap and execution
of the compiled program are outside the timed region.

`arena-bytes` is the sum of the three arena reservations before release.
It excludes backend buffers and external processes.
