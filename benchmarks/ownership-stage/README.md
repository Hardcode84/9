<!-- SPDX-License-Identifier: Apache-2.0 -->

# Production-stage ownership gate

This experiment measures the production union stage through
the ownership and generics checker. It preserves the stage's arena storage,
layout algorithm, reader callbacks, and generated target program.

Build the seed and native test tools. Select a CPU allowed by the host:

```sh
make all test-tools
python3 benchmarks/ownership-stage/measure.py \
    --cpu 4 --rounds 20 --output build/ownership-stage-run \
    --raw-stage build/raw-control
```

Select preserved raw `layout.crs`, `nodes.crs`, `lower.crs`, `read.crs`, and
`program.crs` implementations as the control. Use the version with the
one-argument function `union_program(request)`. Keep these files under
`build/` with their capture metadata.
The harness records their exact bytes and hashes. It uses current reader and
backend dependencies for both candidates.
Use a new output directory for each run. The script captures source bytes,
hashes, commands, toolchain identity, diagnostics, timings, and generated code
under that directory. Results stay outside version control.

## Boundary under test

The union stage stores AST pointers in records and hash tables. Its layout
pass publishes a cached layout before recursive calls, then completes that
layout and changes the declaration's storage fields. The owning context keeps
all of these allocations live.

The experiment gets the source lists from the production package. The seed
reader locates each function definition in the reader and C backend sources.
The harness copies each signature into `imports.crs` and exports the same
name from `dependencies.o`. Each executable links this object once.

The ownership checker reads `imports.crs` as a trusted source interface.
This lets the union stage store `c_backend_build` as a callback. Foreign
declarations stay in the main source. A separate test checks that the
checker rejects `crust0_host_free` as a callback.

The generated candidates test these changes:

1. Check the source with its original record and function interfaces.
2. Mark records with pointer, function, or array fields as opaque. Explicitly
   trust those representations. Check each union function separately while
   trusting the remaining functions. Retain each first diagnostic.
3. Change `su_layout_record` to take `mut SuStage` and `read CrustDecl`.
   Preserve its control flow and adapt its raw call arguments. Check this
   function against the same native and stage interfaces. Also test access to
   the stage's scalar serial field through a shared borrow.
4. Replace the layout cache's pointer cast with a typed generic lookup. Check
   `SuLayout` as its type argument, including with explicit body trust.

The report counts opaque annotations, generic parameters and applications,
borrow parameters, and physical function-body lines covered by trust. It
records the attempted restructuring. The tutorial client budgets exclude
provider code; they supply no numerical budget for this compiler stage.
The per-function checks measure the selected interfaces. They do not establish
the minimum trust possible after a different API design.

## Controls and costs

Five builds must produce identical target C and symbol maps:

1. The raw stage.
2. Opaque records with all stage bodies trusted.
3. Typed cache lookup through standalone generics.
4. Typed cache lookup through ownership, with all stage bodies trusted.
5. The production stage with its grammar, layout, lowering, and pass bodies checked.

The harness first compiles all five valid inputs. It then checks the expected
diagnostics for invalid inputs. The first four builds use a caller that passes
only the request. The harness gets its declaration from the raw definition.
The production caller uses the [current interface](../../stages/union/api.crs)
and passes the request and `c_backend_build`.

Each build exports `verify` to exercise the symbol map. It runs the union
runtime corpus and rejects the union error corpus. The caller, stage,
dependencies, and generated target use ASan and UBSan. Timing starts after
these checks pass. Each round must reproduce the validated stage C files
and symbol maps.

The compiled measurement driver times source reading, semantic checks, and
emission separately. Samples use fresh processes and a randomized paired order
on one CPU. Input file I/O, context initialization, symbol naming, teardown,
target GCC compilation, and linking stay outside these intervals. The report
contains each sample, the median trust-only/raw ratio, and its bootstrap interval.
The trust-only control measures compiler work with union body checks bypassed.
It supplies no checked-port speed result.

## Checked production code

The production package selects four checked inputs: grammar, layout, lowering,
and pass control. The [stage reference](../../stages/union/README.md#checked-implementation-boundary)
lists each file and its contract. The harness uses these exact files as a
separate untrusted input. It selects the same provider implementations as the
normal package. The production run uses the
[conditional field reader](../../stages/conditional/README.md) for the
provider and the checked input. The four controls retain their original
grammars.

Opaque scoped handles keep arena addresses behind typed interfaces. Mutable
cursors express iteration; checked code controls token order, pass order,
recursion, layout arithmetic, construction, and match coverage. The retained
variant-name map serves layout, construction, and matching. The provider
performs reader calls, type adaptation, allocation, map access, AST writes,
cursor steps, native calls, and file-buffer release. Model initialization also
retains explicit trust. These responsibilities remain in the trust count.

The report separates checked source lines, borrow and effect annotations,
provider lines and functions, model lines, and dependency source lines. Small
pointer adapters increase source size. A checked algorithm count alone is
insufficient to assess this cost. The raw-interface rejection inventory and
the production port counts are separate report entries.

Invalid checked clients must fail for private representation access, destruction
of a borrowed value, access to an inactive layout field, mutation through
a shared borrow, and insufficient edit authority. Probes cover layout, AST building, parser state, branch chains,
declaration cursors, and the driver. The package tests apply invalid edits to
the actual checked files and require normal bootstrap to fail.

Every native control must emit the same target C and symbol map, execute the
union corpus, and reject the complete error corpus under ASan and UBSan.
The corpus includes many variants, reversed arm order, payload replacement,
recursive storage, malformed grammar, and excessive generated lowering depth.
The normal stage tests also cover multiple inputs, empty units, input errors,
library output, evaluator execution, and allocation failure.

The report includes the complete port's frontend time and its ratio to the raw
control. This measures the implementation with its explicit provider trust.
It does not assert that provider pointer operations were checked. Per-phase
medians separate reading, checking, and emission. GCC and linking remain outside
the intervals. Package bootstrap and cache validation are separate costs.

Use the measured source growth, trust burden, and frontend costs together when
assessing this design for another stage. The port establishes a working arena
boundary. A performance improvement requires its own measured comparison.

## Compare a frontend change

Use two captures that contain `imports.crs`. Keep the baseline capture.
Run `measure.py` into a new candidate directory. Then run both compiled
drivers on the same baseline sources, including the dependency interface.

```sh
python3 benchmarks/ownership-stage/compare.py \
    --baseline build/ownership-stage-baseline \
    --candidate build/ownership-stage-candidate \
    --output build/ownership-stage-comparison --cpu 4 --rounds 40
```

The comparison verifies driver hashes, copies the input bytes, randomizes the
paired process order, and checks every emitted C file and symbol map against
the baseline. Its report includes phase medians, paired frontend ratios,
bootstrap intervals, commands, and hashes. This isolates a compiler change from
changes to the program being compiled. Use `measure.py` results for the native
execution and rejection checks.

### Compare proof preparation

Use the default comparison with identical C files and symbol maps. Check the
`check_ns` medians and the paired frontend ratio for `opaque`. This input
uses the ownership checker with no generic definitions. It trusts all union
function bodies. The `generic` and `arena` inputs each declare a trusted
generic lookup function. Both require an abstract interface check. The
`raw` and `generic-raw` inputs bypass the ownership checker.

Use `arena` to measure a change to the checks for mixed inputs. Compare
the medians for reading, checking, and emission separately. Use the paired
frontend ratio and its interval for the total effect. A change in the
executable layout can affect the raw reader time. Check the same phase in
the raw control before you attribute a change to the ownership checker.

Run `make check-ownership-generics` to check a program with ordinary
definitions and a checked client. The allocation test checks that a fresh
call to `og_check` uses zero bytes of separate proof storage for this class
of input. The test also adds source after `og_prove` and checks instance
reuse when several generic functions take the same type argument.

### Compare changes to resource lowering

Add `--compare-lowering` to the comparison command if the change affects
the C code for the checked stages. First run `measure.py` for each compiler.
Use the same raw control, union sources, dependencies, and runtime program.

The comparison requires identical stage inputs, stage symbol maps, and C
code for both raw controls. All five builds must produce identical target
C code and target symbol maps across the two runs. Each timed build must
reproduce the stage output from its own validated run.

The report gives the size in bytes of each stage C file. It counts distinct
`r_l` identifiers for parameters and local variables. It also counts `goto`
statements. These counts describe the C code before target optimization.
