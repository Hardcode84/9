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
union Choice{Some:Token;None:unit;}
union Result!(T,E){Ok:T;Err:E;}
"""


def rejection_cases():
    cases = {
        "no-move": (
            "fn bad(x:Choice)->unit{match Choice(x){Some{} None{}}}",
            "copy of a resource requires an explicit move",
        ),
        "second-use": (
            "fn bad(x:Choice)->unit{match Choice(move x){Some{} None{}} drop x;}",
            "value is uninitialized or has been moved",
        ),
        "live-loan": (
            "fn look(x:read Choice)->unit{} fn bad(x:Choice)->unit{var loan:read Choice=read x;"
            "match Choice(move x){Some{} None{}} look(read loan);}",
            "access conflicts with an active payload loan",
        ),
        "copy-payload": (
            "fn bad(t:Token)->unit{var x:Choice=uninit;construct Choice.Some(x,t);}",
            "copy of a resource requires an explicit move",
        ),
        "use-payload": (
            "fn bad(t:Token)->unit{var x:Choice=uninit;construct Choice.Some(x,move t);drop t;}",
            "value is uninitialized or has been moved",
        ),
        "double-drop": (
            "fn bad(x:Choice)->unit{match Choice(move x){Some(t){drop t;drop t;} None{}}}",
            "value is uninitialized or has been moved",
        ),
        "escaped-binding": (
            "fn bad(x:Choice)->unit{match Choice(move x){Some(t){} None{}} drop t;}",
            "place requires a visible local or constant",
        ),
        "unchecked-generic": (
            "fn bad!(T,E)(x:Result!(T,E))->unit{match Result!(T,E)(move x){"
            "Ok(v){var z:T=v;} Err{}}}",
            "schema transfer requires movable owned or fresh storage",
        ),
        "unchecked-provider": (
            "resource Bad{v:i32;} drop bye;fn bye(x:mut Bad)->unit{var y:Bad=move x;}"
            "union BadResult{Ok:Bad;}",
            "cannot move out of a borrowed value",
        ),
        "overwrite": (
            "fn bad(x:Choice)->unit{construct Choice.None(x);}",
            "assignment would overwrite a live owner",
        ),
        "opaque": (
            "fn bad(x:read Choice)->i32{return x.Some.value.id;}",
            "opaque fields are private",
        ),
        "private": (
            "fn bad(x:mut Choice)->Token{return __ou_take_0_0(mut x);}",
            "__ou_ names are private",
        ),
        "domain": ("domain Graph(Choice);", "owned union requires domain-free cleanup"),
        "domain-payload": (
            "record Cell{v:i32;}domain Graph(Cell);union Edge{Good:Cell;}",
            "movable closed record with domain-free cleanup",
        ),
        "raw": ("union Bad{P:*u8;}", "owned variant requires"),
        "borrow": ("union Bad{P:read Token;}", "owned variant requires"),
        "duplicate": ("union Bad{X:i32;X:unit;}", "duplicate union variant"),
        "wrong-type": (
            "fn bad()->unit{var x:Choice=uninit;construct Choice.Some(x,1i32);}",
            "incompatible type or borrow mode",
        ),
        "missing-payload": (
            "fn bad()->unit{var x:Choice=uninit;construct Choice.Some(x);}",
            "construction payload does not match variant",
        ),
        "extra-payload": (
            "fn bad()->unit{var x:Choice=uninit;construct Choice.None(x,1i32);}",
            "construction payload does not match variant",
        ),
        "arity": (
            "fn bad(x:Result!(Token,i32))->unit{match Result!(Token)(move x){Ok{} Err{}}}",
            "wrong number of owned union arguments",
        ),
        "unit-binding": (
            "fn bad(x:Choice)->unit{match Choice(move x){Some{} None(v){}}}",
            "unit variant has no payload to bind",
        ),
        "repeated-arm": (
            "fn bad(x:Choice)->unit{match Choice(move x){Some{} Some{}}}",
            "duplicate owned union arm",
        ),
        "unknown-arm": (
            "fn bad(x:Choice)->unit{match Choice(move x){Some{} Other{}}}",
            "unknown owned union variant",
        ),
        "missing-arm": (
            "fn bad(x:Choice)->unit{match Choice(move x){Some{}}}",
            "owned match must cover every variant",
        ),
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
        start = example.index("union Result")
        end = example.index("fn open_file")
        client = directory / "client.crs"
        client.write_text(example[:start] + example[end:])
        types = directory / "types.crs"
        types.write_text(example[start:end])
        for name, inputs, output in (
            ("files", [client, types], b"FF"),
            ("nested", [ROOT / "tests/owned_union.crs"], b"ABCDE"),
        ):
            generated, symbols = emit_c(compiler, directory, name, inputs)
            execute(generated, symbols, directory, name, True, output)
        cases = rejection_cases()
        rejected(compiler, directory, cases)
    print(f"Owned unions passed at O0 and O2 with sanitizers and {len(cases)} rejection cases")


if __name__ == "__main__":
    main()
