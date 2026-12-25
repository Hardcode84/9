<!-- SPDX-License-Identifier: Apache-2.0 -->

# Crust language fuzzer

Run these checks from the repository root on Linux x86-64. Use Python
3.10 or later and the [seed build tools](bootstrap.md). The coverage
check uses GCC and the matching `gcov-dump`. The backend checks also
use the project LLVM release and Bun. The proof check uses Lean 4.19.0
and the adjacent `leanc` executable.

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

Run a longer campaign with the [driver](../tests/fuzz.py). Each new case
starts with the next integer seed. Without a corpus, a seed selects the
same initial program for all batch sizes and worker counts.

```sh
python3 tests/fuzz.py --seed 12345 --count 1000 --jobs 4
python3 tests/fuzz.py --targets jit,snapshot,coverage --count 1000 --corpus build/fuzz/jit
python3 tests/fuzz.py --targets backends,mutation --count 16
python3 tests/fuzz.py --targets proof --lean lean --count 32
python3 tests/fuzz.py --targets backends,proof --promote build/fuzz/jit --lean lean
```

The default group is `fast`. Use a comma-separated list of groups and
individual targets. Use `all` for every target.

| Group | Target | Check |
| --- | --- | --- |
| fast | reader | Compare both readers on generated and edited text. Compare the syntax trees or the first diagnostic and byte offset. |
| fast | eval, jit | Execute both equivalent programs and the numeric and memory tests. Compare the results with the reference model. |
| fast | snapshot | Yield at each poll. Compare ordinary resumption with restoration into a new instance at each yield. Check results and yield counts. |
| fast | state | Interleave two instances and two copies. Check initialization, global data, host calls, interrupts, restoration and traps. |
| fast | negative | Require a specific syntax, name or type error. Check integer traps in the evaluator and JIT separately. |
| fast | ownership | Check a pair of mutable arguments. Require rejection when both arguments refer to the same variable. |
| fast | generics | Move nested resources, borrow the payload and check the cleanup order. Reject a second drop and a drop during a loan. |
| backends | asm, c, llvm | Compile, link and execute both programs and a required trap. Check C and LLVM at optimization levels 0 and 2. Verify LLVM IR with `llvm-as`. Require the ASM diagnostic for floating-point code. |
| backends | wasm | Execute LLVM wasm32 output at optimization level 2 with Bun. Check the result and each required trap. |
| Individual | coverage | Record GCC arc counters for a separate build of the script stage. |
| Individual | proof | Run the [script proof checks](script-jit-design.md). Validate final code and check specific rejection reasons. |
| Individual | mutation | Require the expected effect of each deliberate change to a valid source program. |

Use `--llvm DIRECTORY` to select an installed project toolchain.
Use `--build DIRECTORY` to select the test tool directory.
The default time limit for each command is 30 seconds. Use
`--timeout SECONDS` to change it. The limit excludes tool preparation.

Use `--jobs N` to run independent workers. Each worker has a private
directory and private coverage counters. Use `--batch-size N` to select
1 to 32 cases per batch. The defaults are one worker and eight cases.
A JIT batch uses one process with a new module and instance for each
program. Compiled backends use separate names in a common translation
unit. Each native trap runs in a separate process. Use a batch size of
one to isolate cases.

## What the model checks

The [generator](../tests/fuzz_model.py) tracks the types of available
names. It generates expressions, locals, nested loops, conditional
updates, loop exits and early returns. The loop counters advance before
a possible `continue`. Recursive calls have a decreasing depth argument.
Calls can pass up to 14 arguments to the recursive function.

The Python model applies the integer width after each operation.
Signed division truncates toward zero. Variable divisors in valid
expressions are positive. Separate tests check invalid operations.
The input selector tries boundary values to exercise both outcomes
of the main condition. If these values give only one outcome, the
generator adds a short-circuit condition and a distinguishing input.

Each program updates two initialized records. The test varies field
offsets, record nesting, aggregate copies, indexing, pointers, and
direct and indirect calls. A destination can advance the cursor before
evaluation of the right operand. After each update, the program checks
the branch outcome, both values, record tags and cursor. A nonzero
result from the program identifies the first input that failed. The
equivalent form reverses the conditional and exchanges its branches.
It also uses explicit array counts.

The [additional cases](../tests/fuzz_profiles.py) check pointer aliases,
target layout, large aggregate copies, binary32 rounding, binary64
arithmetic, casts, infinities and NaNs. The state test compares each
uninterrupted instance with a copy that moves after each yield. It checks
callback arguments and counts, saved local values, results, global data
and the final trap location. An explicit interrupt test disables the poll
callback until the first yield.

The mutation test first checks valid controls. It then changes the first
write, a tag, a branch result, sign extension, arithmetic width, evaluation
order, the destination, a live value and a poll count. The first-write
test also runs after snapshot restoration and on each selected backend.
Only the reader check receives arbitrary text edits.

The [Lean check](../proofs/script/Fuzz.lean) reads five captures per case.
It checks both equivalent programs, the numeric program, the state program
and the integer trap. It changes capture bytes, metadata and decoded
instructions separately. Each change must give the specified diagnostic.
The test never executes changed machine code. Acceptance concerns the
modeled isolation properties. Execution checks test program results.
The driver reuses the compiled validator under `build/fuzz/` for the
same Lean version, proof and emitter inputs, and capture tool.

## Corpus and failures

Use an empty directory under `build/` for a new corpus. The driver
saves cases that add a feature. It reports distinct base sources,
generator features, modeled guest outcomes, native templates, compiler
arcs and hit-count buckets separately. A bucket contains counts from
2^k through 2^(k+1) minus one for one arc. The guest outcomes come from
the Python model. The arc counters measure the script stage.
Use a new coverage directory if GCC or the script stage changes.

After each group of 32 cases, the driver updates the corpus in seed
order. It favors saved cases with rare features. On alternate seeds it
can copy an expression into a fresh program with the same type, scope
and depth budget. It discards duplicate base sources before compilation.
Use `--promote DIRECTORY` to run saved cases in file name order without
mutation. Use `--count` to limit the number of cases.

On failure, the driver prints a path under `build/fuzz/`. Keep the
directory. It contains the generated sources and a JSON record of the
choices, expected values, commands, revision and result. For a batch
failure, the driver saves the ordered inputs and available captures
before it retries individual cases. A seed alone cannot identify a
case that used a corpus. Supply the printed JSON path in place of
`FILE` below. Supply the same tool paths for LLVM and Lean.

```sh
python3 tests/fuzz.py --replay FILE
python3 tests/fuzz.py --reduce FILE
```

Replay verifies that the choices still produce the saved sources.
Use the recorded revision for version 1 records. Version 2 uses the
new program model. Reduction first removes groups of cases. It can
then remove inputs, locals and statements, replace an expression with
a compatible child and simplify generation choices. Each accepted
change must reproduce the same check and failure category. The driver
writes the reduced case to a new directory. Keep a reduced source as a
regression test after you confirm the cause.
