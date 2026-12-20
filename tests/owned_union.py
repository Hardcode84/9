#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Exercise consuming matches and cleanup through the owned union package."""

import argparse
import tempfile
from pathlib import Path

from ownership_generics import emit_c
from ownership_support import ROOT, execute, rejected

DEFINITIONS = """
resource Token{id:i32;} drop finish;
fn finish(x:mut Token)->unit{}
union Storage!(A,B){value:A;error:B;}
record Result!(T,E){ok:bool;data:Storage!(T when ok,E when !ok);}
record Choice{ok:bool;data:Storage!(Token when ok,i32 when !ok);}
record Opt{ok:bool;value:Token when ok;}
record Flag{ok:bool;value:i32 when ok;}
"""


def rejection_cases():
    moved = "value is uninitialized or has been moved"
    proof = "conditional field requires proof of its active tag"
    copy = "copy of a resource requires an explicit move"
    exact = "initializer must supply exactly the active fields"
    escape = "union storage cannot escape its tag"
    replace = "conditional tag requires whole-record replacement"
    cases = {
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
        "bare-argument": ("fn bad(x:Storage!(i32,i32))->unit{}", "bare union"),
        "nested-move": (
            "record Outer{inner:Opt;}fn bad(x:Outer)->unit{if x.inner.ok{var y:Token=move x.inner.value;return;}}",
            "cannot leave the enclosing value live",
        ),
        "bare-result": ("fn bad(x:Choice)->Storage!(Token,i32){return move x.data;}", "bare union"),
        "invalid-integer-init": (
            "record Status{kind:u8;v:i32 when kind==1u8;}fn bad()->Status{return make Status{kind:257u8};}",
            "out of range",
        ),
        "optional-domain": ("domain Graph(Opt);", "domain-free"),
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
            "union member does not match",
        ),
        "two-arms": (
            "fn bad(t:Token)->Choice{return make Choice{ok:true,data:make Storage!(Token,i32){value:move t,error:0i32}};}",
            "requires one inline union member",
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
        "unbound": ("fn bad(x:read Storage!(Token,i32))->i32{return x.error;}", "bare union"),
        "detached": ("fn bad(x:Result!(i32,i32))->unit{var s:Storage!(i32,i32)=x.data;}", escape),
        "bare": (
            "fn bad()->unit{var s:Storage!(i32,i32)=make Storage!(i32,i32){value:1i32};}",
            "requires an enclosing tag",
        ),
        "absent-guard": (
            "record Bad{ok:bool;data:Storage!(Token,i32);}",
            "each overlapping member",
        ),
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
            "wrong number of match arguments",
        ),
        "repeated-arm": (
            "fn bad(x:Choice)->unit{match Choice(move x){value{} value{}}}",
            "duplicate owned union arm",
        ),
        "unknown-arm": (
            "fn bad(x:Choice)->unit{match Choice(move x){value{} other{}}}",
            "unknown owned union member",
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
    return {name: (DEFINITIONS + text, expected) for name, (text, expected) in cases.items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=ROOT / "build")
    build = parser.parse_args().build.resolve()
    compiler = build / "crust-owned-union-test"
    with tempfile.TemporaryDirectory(dir=build, prefix="owned-union-") as tmp:
        directory = Path(tmp)
        # Read both the operations and the payload definition before the union.
        example = (ROOT / "examples/owned-result/program.crs").read_text()
        start = example.index("union Storage")
        end = example.index("fn open_file")
        client = directory / "client.crs"
        client.write_text(example[:start] + example[end:])
        types = directory / "types.crs"
        types.write_text(example[start:end])
        for name, inputs, output in (
            ("files", [client, types], b"FF"),
            ("nested", [ROOT / "tests/owned_union.crs"], b"ABCDEFGH"),
        ):
            generated, symbols = emit_c(compiler, directory, name, inputs)
            execute(generated, symbols, directory, name, True, output)
        cases = rejection_cases()
        rejected(compiler, directory, cases)
    print(f"Owned unions passed at O0 and O2 with sanitizers and {len(cases)} rejection cases")


if __name__ == "__main__":
    main()
