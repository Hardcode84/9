<!-- SPDX-License-Identifier: Apache-2.0 -->

# Crust language fuzzer

Run these checks from the repository root on Linux x86-64. Use Python
3.10 or later and the [seed build tools](bootstrap.md). The coverage
check uses GCC and the matching `gcov-dump`. The backend checks also
use the project LLVM release and Bun. The proof check uses Lean 4.19.0.

```sh
make all
make check-fuzz
make fetch-llvm-release
make check-fuzz-backends
make check-fuzz-proof LEAN=lean
```

Each Make target builds its test tools. Run the applicable target after a
source change. Use `FUZZ_SEED` to change the first seed. Normal compiler and
JIT builds have no dependency on the fuzzer.

## Campaigns

Run a longer campaign with the [driver](../tests/fuzz.py). Each case
uses the next integer seed. Without a corpus, a seed selects the same
case regardless of the starting seed or batch size.

```sh
python3 tests/fuzz.py --seed 12345 --count 1000
python3 tests/fuzz.py --targets jit,snapshot,coverage --count 1000 --corpus build/fuzz/jit
python3 tests/fuzz.py --targets backends --count 16
python3 tests/fuzz.py --targets proof --lean lean --count 32
```

The default group is `fast`. Use a group name or a comma-separated
list of individual targets. Use `all` for every target.

| Group | Target | Check |
| --- | --- | --- |
| fast | reader | Compare both readers on generated and edited text. Compare the syntax trees or the first diagnostic and byte offset. |
| fast | eval, jit | Execute both equivalent programs and compare their results with the reference model. |
| fast | snapshot | Yield at each poll. Compare ordinary resumption with restoration into a new instance at each yield. Check the results and the number of yields. |
| fast | negative | Require a specific syntax, name or type error. Check integer traps in the evaluator and JIT separately. |
| fast | ownership | Check a pair of mutable arguments. Require rejection when both arguments refer to the same variable. |
| backends | asm, c, llvm | Compile, link and execute both programs and a required trap. Check C and LLVM at optimization levels 0 and 2. Verify LLVM IR with `llvm-as`. |
| backends | wasm | Execute the LLVM wasm32 output at optimization level 2 with Bun. |
| Individual | coverage | Record GCC arc counters for a separate build of the script stage. |
| Individual | proof | Run the [script proof checks](script-jit-design.md). Validate the final code for each base program. Change one continuation field and require the specific rejection. |

Use `--llvm DIRECTORY` to select an installed project toolchain.
Use `--build DIRECTORY` to select the test tool directory.
The default time limit for each case command is 30 seconds. Use
`--timeout SECONDS` to change it. One Lean command can check up to
32 cases. The limit excludes tool preparation.

## What the model checks

The [generator](../tests/fuzz_model.py) tracks the types of available
names. It generates expressions, local variables, conditional updates
and bounded loops. The Python model evaluates fixed-width signed and
unsigned integers, casts and boolean conditions. It applies the width
after each operation. Signed division truncates toward zero.

Each program updates two initialized records. The test varies field
offsets, record nesting, aggregate copies, indexing, pointers, and
direct and indirect calls. A destination can advance the cursor before
evaluation of the right operand. Each input checks both final values,
the record tags and the cursor. A nonzero result identifies the first
input that failed. The equivalent form reverses the conditional and
exchanges its branches. It also uses explicit array counts.

Only the reader check receives arbitrary text edits. The negative
checks use separate inputs with specified errors. The Lean check never
executes a modified capture. Its acceptance criteria concern the
modeled isolation properties. The execution checks test program results.

## Corpus and failures

Use an empty directory under `build/` for a new corpus. The driver
saves cases that add a feature. It combines saved generation choices
with new choices on alternate seeds. The default features describe types,
operators and control flow. With `coverage`, the driver uses the index
and binary magnitude of each positive arc count instead. The proof
target adds the names of decoded templates. A feature count is specific
to the selected checks. Use a new coverage directory if the script stage
or GCC version changes.

On failure, the driver prints a path under `build/fuzz/`. Keep the
directory. It contains the generated sources and a JSON record of the
choices, expected values, commands, revision and result. The seed alone
cannot identify a case that used a corpus. Supply the printed JSON path
in place of `FILE` below. Supply the same tool paths for LLVM and Lean.

```sh
python3 tests/fuzz.py --replay FILE
python3 tests/fuzz.py --reduce FILE
```

Replay verifies that the choices still produce the saved sources.
Reduction removes subexpressions and simplifies choices. Each accepted
change must reproduce the same check and failure category. The driver
writes the reduced case to a new directory. Keep a reduced source as a
regression test after you confirm the cause.
