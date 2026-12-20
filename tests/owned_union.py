#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Check conditional ownership with independent record and union layouts."""

import argparse
import tempfile
from pathlib import Path

from ownership_generics import emit_c
from ownership_support import ROOT, command, execute, rejected
from prepare import sources

DEFINITIONS = """
resource Token{id:i32;} drop finish;
fn finish(x:mut Token)->unit{}
union Storage!(A,B){value:A;error:B;}
record Result!(T,E){ok:bool;data:Storage!(T when ok,E when !ok);}
record Choice{ok:bool;data:Storage!(Token when ok,i32 when !ok);}
record Opt{ok:bool;value:Token when ok;}
record Flag{ok:bool;value:i32 when ok;}
"""


def rejection_cases(overlap=True):
    moved = "value is uninitialized or has been moved"
    proof = "conditional field requires proof of its active tag"
    copy = "copy of a resource requires an explicit move"
    exact = "initializer must supply exactly the active fields"
    escape = "conditional storage cannot escape its tag"
    replace = "conditional tag requires whole-record replacement"
    cases = {
        "short-circuit-missing-proof": (
            "fn bad(x:read Choice,b:bool)->i32{if !x.ok || b{return x.data.error;}return 0i32;}",
            proof,
        ),
        "skipped-reset": (
            "fn clear(x:mut Flag)->bool{x=make Flag{ok:false};return true;}"
            "fn bad(x:Flag,b:bool)->i32{if x.ok && (b || clear(mut x)){return x.value;}return 0i32;}",
            proof,
        ),
        "inactive-write": ("fn bad(r:mut Choice)->unit{if r.ok{r.data.error=4i32;}}", proof),
        "inactive-loan": (
            "fn bad(r:read Choice)->unit{if !r.ok{var t:read Token=read r.data.value;}}",
            proof,
        ),
        "after-storage-join": ("fn bad(r:read Choice)->i32{if r.ok{}return r.data.error;}", proof),
        "other-storage": (
            "fn bad(x:read Choice,y:read Choice)->i32{if !x.ok{return y.data.error;}return 0i32;}",
            proof,
        ),
        "missing-storage": (
            "fn bad()->Choice{return make Choice{ok:true};}",
            "requires one inline storage member",
        ),
        "partial-guards": (
            "record Bad{ok:bool;data:Storage!(Token when ok,i32);}",
            "each storage member",
        ),
        "override-storage": (
            "fn bad(x:mut Result!(i32,i32),y:read Result!(i32,i32))->unit{x.data=y.data;}",
            escape,
        ),
        "borrow-storage": (
            "fn bad(x:read Result!(i32,i32))->unit{var s:read Storage!(i32,i32)=read x.data;}",
            escape,
        ),
        "after-storage-call": (
            "fn touch(x:mut Result!(i32,i32))->unit{}fn bad(x:Result!(i32,i32))->i32{if x.ok{touch(mut x);return x.data.value;}return 0i32;}",
            proof,
        ),
        "unknown-tag-constant": (
            "record M{kind:u32;value:i32 when kind==ABSENT;}",
            "when requires a typed integer constant",
        ),
        "boolean-tag-constant": (
            "const ON:bool=true;record M{kind:bool;value:i32 when kind==ON;}",
            "when requires a typed integer constant",
        ),
        "negative-tag-constant": (
            "const BAD:i8=-1i8;record M{kind:i8;value:i32 when kind==BAD;}",
            "when requires a typed integer constant",
        ),
        "computed-tag-constant": (
            "const ON:u32=1u32+0u32;record M{kind:u32;value:i32 when kind==ON;}",
            "when requires a typed integer constant",
        ),
        "computed-constructor-tag": (
            "const ON:u32=1u32+0u32;record M{kind:u32;value:i32 when kind==1u32;}"
            "fn bad()->M{return make M{kind:ON,value:7i32};}",
            "conditional construction requires a literal tag or integer constant",
        ),
        "wrong-tag-constant-type": (
            "const ON:u16=1u16;record M{kind:u32;value:i32 when kind==ON;}",
            "unconditional sibling tag",
        ),
        "out-of-range-tag-constant": (
            "const BAD:i8=128i8;record M{kind:i8;value:i32 when kind==BAD;}",
            "out of range",
        ),
        "generic-hides-tag": (
            "const ON:u32=1u32;record M!(ON){kind:u32;value:ON when kind==ON;}",
            "when requires a typed integer constant",
        ),
        "local-hides-tag": (
            "const ON:u32=1u32;record M{kind:u32;value:i32 when kind==ON;}"
            "fn bad(x:M,ON:u32)->i32{if x.kind==ON{return x.value;}return 0i32;}",
            "local name conflicts with a top-level declaration",
        ),
        "duplicate-named-values": (
            "const ONE:u32=1u32;const ALSO_ONE:u32=1u32;"
            "record M{kind:u32;data:Storage!(Token when kind==ONE,i32 when kind==ALSO_ONE);}",
            "disjoint cases",
        ),
        "inactive-named-field": (
            "const OFF:u8=0u8;const ON:u8=1u8;record M{kind:u8;value:i32 when kind==ON;}"
            "fn bad(x:M)->i32{if OFF==x.kind{return x.value;}return 0i32;}",
            proof,
        ),
        "inactive-named-initializer": (
            "const OFF:u8=0u8;record M{kind:u8;value:i32 when kind==1u8;}"
            "fn bad()->M{return make M{kind:OFF,value:0i32};}",
            exact,
        ),
        "wrong-named-initializer-type": (
            "const ON:u32=1u32;record M{kind:u8;value:i32 when kind==1u8;}"
            "fn bad()->M{return make M{kind:ON,value:0i32};}",
            "conditional tag has incorrect type",
        ),
        "narrow-tag": (
            "record M{kind:u32;value:i32 when kind==1u32;}fn bad(x:M)->i32{if (x.kind as u8)==1u8{return x.value;}return 0i32;}",
            proof,
        ),
        "negated-tag": (
            "fn bad(x:Flag)->i32{if (!x.ok)==true{return x.value;}return 0i32;}",
            proof,
        ),
        "complement-tag": (
            "record M{kind:u32;value:i32 when kind==1u32;}fn bad(x:M)->i32{if (~x.kind)==1u32{return x.value;}return 0i32;}",
            proof,
        ),
        "write-after-change": (
            "fn clear(x:mut Flag)->i32{x=make Flag{ok:false};return 1i32;} fn bad(x:Flag)->unit{if x.ok{x.value=clear(mut x);}}",
            proof,
        ),
        "stale-loop": (
            "fn clear(x:mut Flag)->unit{x=make Flag{ok:false};}fn bad(x:Flag,b:bool)->unit{if x.ok{while b{var y:i32=x.value;clear(mut x);}}}",
            "loop backedge must preserve the proven tag",
        ),
        "live-field-loan": (
            "fn use(x:read Token)->unit{} fn bad(x:Choice)->unit{if x.ok{var loan:read Token=read x.data.value;var t:Token=move x.data.value; use(read loan);return;}}",
            "access conflicts with an active payload loan",
        ),
        "live-loan-replace": (
            "fn use(x:read i32)->unit{} fn bad(x:Flag)->unit{if x.ok{var loan:read i32=read x.value;x=make Flag{ok:false};use(read loan);}}",
            "access conflicts with an active payload loan",
        ),
        "scalar-after-move": (
            "fn bad(x:Choice)->i32{if !x.ok{var a:i32=move x.data.error;return x.data.error;}return 0i32;}",
            moved,
        ),
        "nested-move": (
            "record Outer{inner:Opt;}fn bad(x:Outer)->unit{if x.inner.ok{var y:Token=move x.inner.value;return;}}",
            "cannot leave the enclosing value live",
        ),
        "invalid-integer-init": (
            "record Status{kind:u8;v:i32 when kind==1u8;}fn bad()->Status{return make Status{kind:257u8};}",
            "out of range",
        ),
        "optional-domain": ("domain Graph(Opt);", "domain-free"),
        "let-no-move": (
            "fn bad(x:Choice)->unit{let Choice.value(t)=x else error(e){return;}}",
            copy,
        ),
        "let-reuse": (
            "fn bad(x:Choice)->unit{let Choice.value(t)=move x else error(e){return;}drop x;}",
            moved,
        ),
        "let-double-move": (
            "fn bad(x:Choice)->unit{let Choice.value(t)=move x else error(e){return;}drop t;drop t;}",
            moved,
        ),
        "let-escaped-error": (
            "fn bad(x:Choice)->unit{let Choice.value(t)=move x else error(e){return;}drop e;}",
            "place requires a visible local or constant",
        ),
        "let-early-success": (
            "fn bad(x:Choice)->unit{let Choice.value(t)=move x else error(e){drop t;return;}}",
            "place requires a visible local or constant",
        ),
        "let-fallthrough": (
            "fn bad(x:Choice)->unit{let Choice.value(t)=move x else error(e){}}",
            "else block must exit",
        ),
        "let-partial-return": (
            "fn bad(x:Choice)->unit{let Choice.value(t)=move x else error(e){if e==0i32{return;}}}",
            "else block must exit",
        ),
        "let-scalar-fallthrough": (
            "fn bad(x:Result!(i32,i32))->unit{let Result!(i32,i32).value(t)=move x else error(e){}}",
            "else block must exit",
        ),
        "let-duplicate": (
            "fn bad(x:Choice)->unit{let Choice.value(t)=move x else value(e){return;}}",
            "duplicate storage member in conditional binding",
        ),
        "let-unknown": (
            "fn bad(x:Choice)->unit{let Choice.value(t)=move x else other(e){return;}}",
            "unknown storage member",
        ),
        "let-no-storage": (
            "fn get()->i32{return 0i32;}fn bad()->unit{let value(t)=get() else error(e){return;}}",
            "conditional binding requires two storage members",
        ),
        "let-arity": (
            "fn bad(x:Result!(Token,i32))->unit{let Result!(Token).value(t)=move x else error(e){return;}}",
            "wrong number of conditional record type arguments",
        ),
        "let-no-type": (
            "fn bad(x:Choice)->unit{let value(t)=move x else error(e){return;}}",
            "requires an explicit conditional record type",
        ),
        "let-call-arity": (
            "fn id!(T)(x:T)->T{return move x;}fn bad(x:Choice)->unit{let value(t)=id(move x) else error(e){return;}}",
            "wrong number of generic call arguments",
        ),
        "let-missing-binding": (
            "fn bad(x:Choice)->unit{let Choice.value(t)=move x else error{return;}}",
            "expected '('",
        ),
        "no-move": ("fn bad(x:Choice)->unit{match Choice(x){value{} error{}}}", copy),
        "second-use": (
            "fn bad(x:Choice)->unit{match Choice(move x){value{} error{}}drop x;}",
            moved,
        ),
        "live-loan": (
            "fn look(x:read Choice)->unit{} fn bad(x:Choice)->unit{var loan:read Choice=read x;match Choice(move x){value{} error{}} look(read loan);}",
            "access conflicts with an active payload loan",
        ),
        "copy-payload": ("fn bad(t:Token)->unit{var x:Opt=make Opt{ok:true,value:t};}", copy),
        "use-payload": (
            "fn bad(t:Token)->unit{var x:Opt=make Opt{ok:true,value:move t};drop t;}",
            moved,
        ),
        "double-drop": (
            "fn bad(x:Choice)->unit{match Choice(move x){value(t){drop t;drop t;}error{}}}",
            moved,
        ),
        "escaped-binding": (
            "fn bad(x:Choice)->unit{match Choice(move x){value(t){}error{}}drop t;}",
            "place requires a visible local or constant",
        ),
        "unchecked-generic": (
            "fn bad!(T,E)(x:Result!(T,E))->unit{match Result!(T,E)(move x){value(v){var z:T=v;} error{}}}",
            "schema transfer requires movable owned or fresh storage",
        ),
        "unchecked-provider": (
            "resource Bad{v:i32;} drop bye;fn bye(x:mut Bad)->unit{var y:Bad=move x;}",
            "cannot move out of a borrowed value",
        ),
        "overwrite": (
            "fn bad(x:Opt)->unit{x=make Opt{ok:false};}",
            "assignment would overwrite a live owner",
        ),
        "missing-payload": ("fn bad()->Opt{return make Opt{ok:true};}", exact),
        "extra-payload": ("fn bad(t:Token)->Opt{return make Opt{ok:false,value:move t};}", exact),
        "unknown-tag": ("record Bad{v:i32 when missing;}", "unconditional sibling tag"),
        "conditional-tag": (
            "record Bad{i:bool;t:bool when i;v:i32 when t;}",
            "unconditional sibling tag",
        ),
        "wrong-tag-type": ("record Bad{i:u32;v:i32 when i==1i32;}", "unconditional sibling tag"),
        "nonliteral": ("fn bad(b:bool)->Opt{return make Opt{ok:b};}", "requires a literal tag"),
        "wrong-type": (
            "fn bad()->Opt{return make Opt{ok:true,value:1i32};}",
            "incompatible type or borrow mode",
        ),
        "wrong-arm": (
            "fn bad()->Choice{return make Choice{ok:true,data:make Storage!(Token,i32){error:0i32}};}",
            "storage member does not match",
        ),
        "two-arms": (
            "fn bad(t:Token)->Choice{return make Choice{ok:true,data:make Storage!(Token,i32){value:move t,error:0i32}};}",
            "requires one inline storage member",
        ),
        "overlap": (
            "record Bad{ok:bool;data:Storage!(Token when ok,i32 when ok);}",
            "disjoint cases",
        ),
        "independent": (
            "record Bad{ok:bool;b:bool;data:Storage!(Token when ok,i32 when b);}",
            "disjoint cases",
        ),
        "unguarded": ("fn bad(x:read Opt)->i32{return x.value.id;}", proof),
        "other-instance": (
            "fn bad(x:read Opt,y:read Opt)->i32{if y.ok{return x.value.id;}return 0i32;}",
            proof,
        ),
        "inactive-scalar": (
            "fn bad(x:read Choice)->i32{if x.ok{return x.data.error;}return 0i32;}",
            proof,
        ),
        "after-join": ("fn bad(x:read Opt)->i32{if x.ok{}return x.value.id;}", proof),
        "after-call": (
            "fn clear(x:mut Flag)->unit{x=make Flag{ok:false};}fn bad(x:Flag)->i32{if x.ok{clear(mut x);return x.value;}return 0i32;}",
            proof,
        ),
        "after-replace": (
            "fn bad(x:Flag)->i32{if x.ok{x=make Flag{ok:false};return x.value;}return 0i32;}",
            proof,
        ),
        "change-tag": ("fn bad(x:mut Choice)->unit{x.ok=false;}", replace),
        "borrow-tag": (
            "fn clear(b:mut bool)->unit{b=false;}fn bad(x:mut Choice)->unit{clear(mut x.ok);}",
            replace,
        ),
        "detached": ("fn bad(x:Result!(i32,i32))->unit{var s:Storage!(i32,i32)=x.data;}", escape),
        "not-field": ("fn bad(x:i32 when ok)->unit{}", "when requires an inline field"),
        "move-borrow": (
            "fn bad(x:read Opt)->unit{if x.ok{var t:Token=move x.value;}}",
            "whole owned local",
        ),
        "move-twice": ("fn bad(x:Opt)->unit{if x.ok{var t:Token=move x.value;drop x;}}", moved),
        "abandon": (
            "record Bad{ok:bool;x:Token when ok;y:Token;}fn bad(x:Bad)->unit{if x.ok{var t:Token=move x.x;return;}}",
            "abandon a sibling owner",
        ),
        "arity": (
            "fn bad(x:Result!(Token,i32))->unit{match Result!(Token)(move x){value{} error{}}}",
            "wrong number of conditional record type arguments",
        ),
        "repeated-arm": (
            "fn bad(x:Choice)->unit{match Choice(move x){value{} value{}}}",
            "duplicate storage member in conditional binding",
        ),
        "unknown-arm": (
            "fn bad(x:Choice)->unit{match Choice(move x){value{} other{}}}",
            "unknown storage member",
        ),
        "missing-arm": (
            "fn bad(x:Choice)->unit{match Choice(move x){value{}}}",
            "owned match must cover every member",
        ),
        "domain-payload": (
            "record Cell{v:i32;}domain Graph(Cell);fn bad(x:Result!(Cell,i32))->unit{}",
            "movable closed record with domain-free cleanup",
        ),
        "raw": ("record Bad{ok:bool;v:*u8 when ok;}", "when requires an inline field"),
        "borrow": ("record Bad{ok:bool;v:read Token when ok;}", "when requires an inline field"),
        "duplicate": ("union Bad!(T,E){x:T;x:E;}", "duplicate"),
        "range": ("record Bad{i:u8;v:i32 when i==256u8;}", "out of range"),
    }
    if overlap:
        cases.update(
            {
                "bare-argument": ("fn bad(x:Storage!(i32,i32))->unit{}", "bare union"),
                "bare-result": (
                    "fn bad(x:Choice)->Storage!(Token,i32){return move x.data;}",
                    "bare union",
                ),
                "unbound": (
                    "fn bad(x:read Storage!(Token,i32))->i32{return x.error;}",
                    "bare union",
                ),
                "bare": (
                    "fn bad()->unit{var s:Storage!(i32,i32)=make Storage!(i32,i32){value:1i32};}",
                    "requires an enclosing tag",
                ),
                "absent-guard": (
                    "record Bad{ok:bool;data:Storage!(Token,i32);}",
                    "each storage member",
                ),
            }
        )
    else:
        cases["partial-ordinary"] = (
            "fn bad()->Storage!(i32,i32){return make Storage!(i32,i32){value:1i32};}",
            "must initialize every field",
        )
        cases["overwrite-guarded"] = (
            "fn bad(x:mut Result!(i32,i32),s:Storage!(i32,i32))->unit{x.data=s;}",
            escape,
        )
        cases["repack"] = (
            "fn bad(s:Storage!(Token,i32))->Choice{return make Choice{ok:true,data:move s};}",
            "requires one inline storage member",
        )
        cases["cross-instance"] = (
            "record Mixed{ok:bool;a:Storage!(i32 when ok,i32 when !ok);b:Storage!(i32,i32);}fn bad(x:read Mixed)->i32{if x.ok{return x.a.error;}return 0i32;}",
            proof,
        )
        cases["partial-generic"] = (
            "fn bad!(T)(x:T)->Storage!(T,i32){return make Storage!(T,i32){value:move x};}",
            "interface requires initialized storage",
        )
    definitions = DEFINITIONS if overlap else DEFINITIONS.replace("union ", "record ")
    return {
        name: (definitions + (text if overlap else text.replace("union ", "record ")), expected)
        for name, (text, expected) in cases.items()
    }


def check_tag_widths(compiler, directory):
    source = directory / "tag-width.crs"
    for bits, flags in ((32, ["layout32"]), (64, [])):
        for kind, width in (("isize", bits - 1), ("usize", bits)):
            maximum = (1 << width) - 1
            for value in (maximum, maximum + 1):
                source.write_text(
                    f"const READY:{kind}={value}{kind};"
                    f"record M{{kind:{kind};value:i32 when kind==READY;}}"
                    "fn build()->M{return make M{kind:READY,value:7i32};}"
                    "fn get(m:M)->i32{if m.kind==READY{return m.value;}return 0i32;}"
                )
                result = command(
                    [compiler, *flags, "--check", source], expected=int(value > maximum)
                )
                if value == 1 << 64:
                    assert b"integer token exceeds 64 bits" in result.stderr, result.stderr
                elif value > maximum:
                    assert b"conditional tag is out of range" in result.stderr, result.stderr


def check_package_boundaries(build):
    stages = ROOT / "stages"
    for path in sources(build, "conditional/package.crs"):
        assert stages / "union" not in path.parents, path
    for path in sources(build, "union/storage/package.crs"):
        assert stages / "conditional" not in path.parents, path
        assert stages / "ownership" not in path.parents, path
        assert path != stages / "resources/conditional.crs", path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=ROOT / "build")
    build = parser.parse_args().build.resolve()
    check_package_boundaries(build)
    combined = build / "crust-owned-union-test"
    records = build / "crust-conditional-test"
    with tempfile.TemporaryDirectory(dir=build, prefix="owned-union-") as tmp:
        directory = Path(tmp)
        # Read both the operations and the payload definition before the union.
        client = ROOT / "examples/owned-result/program.crs"
        types = ROOT / "lib/result.crs"
        example = client.read_text()
        common = ROOT / "tests/conditional_payloads.crs"
        plain = [common, ROOT / "tests/conditional_records.crs"]
        for compiler, name, inputs, output in (
            (combined, "files", [client, types], b"FF"),
            (combined, "nested", [common, ROOT / "tests/owned_union.crs"], b"ABCDEFGHLMNLONOPN"),
            (combined, "plain-with-layout", plain, b"IJKABCDEFGHLMNLONOPN"),
            (records, "plain", plain, b"IJKABCDEFGHLMNLONOPN"),
        ):
            generated, symbols = emit_c(compiler, directory, name, inputs)
            execute(generated, symbols, directory, name, True, output)
        check_tag_widths(records, directory)
        mixed = directory / "mixed-tags.crs"
        mixed.write_text(
            "const READY:u32=1u32;const ALSO_READY:u32=1u32;"
            "record M{kind:u32;value:i32 when kind==READY;}"
            "fn build()->M{return make M{kind:1u32,value:7i32};}"
            "fn get(m:M)->i32{if m.kind==ALSO_READY{return m.value;}return 0i32;}"
            "fn test(m:M)->i32{if m.kind!=1u32{return 0i32;}return m.value;}"
        )
        command([records, "--check", mixed])
        union_cases = rejection_cases(True)
        record_cases = rejection_cases(False)
        unchecked = types.read_text() + (
            example[: example.index("    if raw == -1i32")]
            + example[example.index("    var file: File = make File") :]
        )
        for cases, text in (
            (union_cases, unchecked),
            (record_cases, unchecked.replace("union Storage", "record Storage")),
        ):
            cases["unchecked-result"] = (
                text,
                "owned field requires a successful acquisition check",
            )
        rejected(combined, directory, union_cases)
        record_cases["no-layout-reader"] = ("union Data!(T){a:T;}", "expected a declaration")
        rejected(records, directory, record_cases)
    print(
        f"Conditional ownership passed at O0 and O2 with sanitizers, {len(union_cases)} union and {len(record_cases)} record rejections"
    )


if __name__ == "__main__":
    main()
