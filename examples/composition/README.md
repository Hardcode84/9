<!-- SPDX-License-Identifier: Apache-2.0 -->

# Combine ownership and overloads

This example selects ownership checking and function overloads in one
compilation program. `read Ticket` and `mut Ticket` select different functions.
The resource destructor and `defer` run when the target function returns.

## Run

From the repository root:

```sh
make all
build/crust examples/composition/main.crs
build/composition
```

The output is `!B`, with no newline. `!` comes from the deferred call. `B` comes
from the destructor after the mutable overload changes the ticket value from
65 to 66.

## Select the stages

[main.crs](main.crs) is the compilation program. It loads [setup.crs](setup.crs),
calls `composition_stages(run, stages, &backend)`, and loads
[build.crs](build.crs). The setup loads the public models and interfaces, then loads the ownership, overload,
and [reader composition](reader-package.crs) libraries. The build helper takes
a context, source, output options, and an emitter callback. Call it once for
the complete target source.

Keep the source descriptor and bytes live through context destruction. Check
the returned Boolean before using the target. On failure, the context retains
the diagnostic. The root copies that diagnostic to the runner before it destroys
the target context.

## Write the target

[program.crs](program.crs) contains only target declarations. It defines a
resource with an integer payload:

```crust
resource Ticket { value:i32; } drop finish;
fn finish(ticket:mut Ticket)->unit { emit(ticket.value); }
```

Two functions share the name `choose`:

```crust
fn choose(ticket:read Ticket)->i32 { return ticket.value; }
fn choose(ticket:mut Ticket)->i32 {
    ticket.value=ticket.value+1i32;
    return ticket.value;
}
```

The call states the access it needs:

```crust
var ticket:Ticket=make Ticket { value:65i32 };
if choose(read ticket)!=65i32 { return 1i32; }
if choose(mut ticket)!=66i32 { return 2i32; }
defer emit(33i32);
```

Each call's loan ends after that call. Moving `ticket` and then using it fails
ownership checking. Keeping a shared view alive while passing `mut ticket`
also fails. The [ownership tutorial](../../docs/ownership.md) explains those
rules. The [overload tutorial](../../stages/overload/README.md) explains exact
selection and typed function values.

## How the compilation program works

The build helper passes the ownership and overload hook sets to the
[reader composition stage](../../stages/composition/README.md). The
ownership selector recognizes resource declarations, access blocks, and
loan syntax. The overload selector recognizes a semicolon after an ordinary
function signature. The root supplies a null resolver. If two selectors match
the same production, the reader reports the conflict at that token.

The source query chain combines ownership contracts with resource type and
traversal rules. The build helper sets up the chain before it reads the source.

After reading, the helper calls `ov_prepare`, `os_lower`, and `os_verify` in that
order. Overload selection needs the original `read` and `mut` types. Ownership
checking then validates the selected calls. Cleanup is explicit in the lowered
seed bodies. The default emitter is `c_backend_build`.

Each stage supplies its own rules through the shared
[source query interface](../../stages/source/README.md). The root selects the
providers and call order. The [build helper](build.crs) also chooses a single
`main` entry and gives generated helpers private linkage.

`make check-overload` checks the output, matching source declarations, ownership
errors, and contract mismatches. `make check-examples` runs this root from a
copied source tree and a different working directory.
