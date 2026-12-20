<!-- SPDX-License-Identifier: Apache-2.0 -->

# Select one reader callback

Use this optional stage to combine independent syntax extensions. It supplies
one [reader hook set](../reader/README.md). The root selects the providers and
the rule for ambiguous input.

## Set up the reader

1. Load the reader model, [model.crs](model.crs), and
   [extension.crs](extension.crs). Load [package.crs](package.crs) with the
   stage loader. For a single compiled package, include [sources.crs](sources.crs).
2. Make one `RcProvider` for each extension. Give it a unique, nonempty,
   zero-terminated name, a `matches` callback, and a `CrustReaderHooks` pointer.
   Set each hook set's `next` pointer to null.
3. Call `rc_compose(context, providers, count, resolve)` with at least one
   provider. Stop if it returns null. The context contains the diagnostic.
4. Pass the returned hooks to `rr_read` or `rr_init`. Keep the context, provider
   array, names, hooks, callback code, and user data live through the last read.
   Keep the provider array, names, and hooks unchanged. Use each composition
   for one read at a time.

The [composition example](../../examples/composition/build.crs) uses the
[ownership selector](../ownership/select.crs) and the
[overload selector](../overload/select.crs). Its
[package](../../examples/composition/reader-package.crs) compiles both
selectors with the composition stage.

## Select a parser

The reader calls each `matches(input)` before it calls a parser. Return true
only if the provider can parse this production. The same word can have
different meanings in different productions.

| Input production | Selected hook |
| --- | --- |
| `RC_DECLARATION` | `declaration` |
| `RC_STATEMENT` | `statement` |
| `RC_PREFIX` | `prefix` |
| `RC_TYPE` | `type_syntax` |
| `RC_FUNCTION_END` | `function_end` |

`kind` is the current token kind. `offset` is its original source offset.
`text` points to the first token byte. Read at most `length` bytes for the
token or `available` bytes for lookahead to the end of the selected range.
Use `rc_word(input, word)` to match a complete identifier. For a function
ending, `declaration_kind` distinguishes a function from an extern declaration.

| Number of matches | Result |
| --- | --- |
| Zero | The reader uses the standard production. |
| One | The reader calls the matching parser with its own user data. |
| Two or more | The reader calls the resolver once. A null resolver rejects the input. |

Supply a resolver of type `fn(*RcInput, **RcProvider, usize) -> *RcProvider`.
It receives all matches in byte order by provider name. Return a pointer from
this array to select a parser. Return null to reject the ambiguity. Any other
pointer causes an error. The [nested expression test](../../tests/reader_composition.crs)
shows how to select a resource operation when a generic name also matches.

Selectors and resolvers must leave their inputs and stage state unchanged.
They must finish before another read starts. The input view and candidate list
are valid only during the callback. Raw Crust relies on the provider to obey
these rules.

The selected parser must consume its production or report an error. A missing
parser or an unhandled result is an error. Nested productions use the same
composition. A conflict stops the read at the token offset before any parser
for that production runs. The reader publishes no unit for the failed range.
The stage checks only the syntax that the reader encounters.

Run `make check-reader-composition` to test both provider orders, nested
selection, errors, and all five productions.
