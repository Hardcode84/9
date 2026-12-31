<!-- SPDX-License-Identifier: Apache-2.0 -->

# Source annotations

Select this stage to attach data to a function, an extern function, a record,
a constant, or a local variable. The compilation program selects the names
and the stages that use them. The initial Crust0 reader rejects `@`.

```crust
@tests.case("empty")
@trace.event(level = 2)
fn example() -> unit {
    @trace.value
    var count: usize = 0usize;
}
```

## Syntax

Put each annotation before its declaration. For an extern function, put
the annotation before `extern`. A local annotation must precede `var`.
Use the token rules in the [language specification](../../docs/crust0-spec.md).

```text
Annotations = Annotation { Annotation } ;
Annotation  = "@" Name { "." Name } [ "(" [ Arguments ] ")" ] ;
Arguments   = Argument { "," Argument } [ "," ] ;
Argument    = [ Name "=" ] Value ;
Value       = Name | Count | Integer | Float | String | "true" | "false" ;
```

Use a different name for each named argument in one list. A decimal count
has no suffix. An identifier is a source name. Each consumer specifies the
meaning of its arguments. The reader accepts no expressions in this list.

## Read and query

1. Load the [reader model](../reader/model.crs), [annotation model](model.crs)
   and [API](api.crs). Import [package.crs](package.crs).
2. Call `an_create(context)` with the syntax context. Stop on a null result.
3. Call `an_register` once for each name. Use a zero-terminated name, a set of
   targets and a Boolean value. Use `true` to permit repeated annotations on
   one node. Stop on a false result.
4. Call `an_read` for each input. Supply a null final argument for the standard
   grammar or a chain of [reader hooks](../reader/README.md). To use a different
   read function, call `an_hooks` and put its result first in the hook chain.
   Use the same context for the reader and the stage.
5. On failure, report the context diagnostic and discard the context.
   Keep the source descriptors, source bytes and context live through the last
   query. The context owns all annotation storage.

```crust
fn read_tests(tags: *AnStage, input: *CrustSource) -> bool {
    return an_register(tags, "tests.case", AN_FUNCTION, true)
        && an_register(tags, "trace.event", AN_FUNCTION | AN_EXTERN, false)
        && an_register(tags, "trace.value", AN_VARIABLE, false)
        && an_read(tags, input, null(*CrustReaderHooks)) != null(*CrustUnit);
}
```

Use `AN_RECORD` for a record and `AN_CONST` for a constant. The reader rejects
unknown names, invalid targets and prohibited repetitions. Registration does
not reserve any identifiers in ordinary code.

| Query | Result |
| --- | --- |
| `an_declarations(tags, decl)` | First annotation on a declaration |
| `an_statements(tags, stmt)` | First annotation on a local variable |
| `an_find(list, "trace.event")` | First matching annotation in the list |
| `an_argument(item, 0usize)` | First argument in source order, including named arguments |
| `an_named(item, "level")` | Argument with the specified name |

An absent result is null. Supply a non-null annotation to the argument queries.
Follow `next` in source order. Treat all results as read-only. The location
of an annotation points to `@`. The value token has its original offset, kind,
spelling and decoded data. A positional argument has a null name.

## Composition

The [parser](parse.crs) uses ownership checks. The [reader handles](read.crs)
use trusted access to the syntax arena. The hooks and tables use the raw
compiler API. No annotation adds a field to a seed syntax node.

For [source generics](../generics/README.md), load the generic models, source
API and [extension API](../generics/source_extension.crs). Import the generic
package and load [generics.crs](generics.crs). Call `an_generic_init` after
`gp_init`. Register names on `tags.source`, call `an_generic_read` for each
input and call `gp_check`. Query each concrete declaration and local variable
through `tags.output`. Keep `tags` live until `gp_destroy`.
See [the test program](../../tests/annotations.crs).

This adapter uses the generic clone callbacks. If another adapter owns these
callbacks, call `an_clone_declaration` and `an_clone_statement` from that
adapter for equivalent nodes. Supply a fresh destination node. The new key
refers to the immutable source annotations. Keep the source context live.
Names in the arguments retain their source spelling. A consumer that treats
a name as a binding must resolve it and transfer its meaning to each instance.

For transformations that split a node, select the correct output for each
fact. For example, transfer a storage requirement to the new storage location.
Include interface requirements in [source contracts](../source/README.md)
and in the keys of cached results that depend on them.

The [SIMD adapter](../../lib/simd/register.crs) queries the source definition
of each concrete instance. Only the selected library can register operations.
A source annotation alone gives no authority to replace a function body.

Run `make check-reader check-simd` to test the stage and the SIMD adapter.
