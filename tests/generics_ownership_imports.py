#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Check frozen generic ownership providers and independent client specializations."""

import argparse
import hashlib
import shutil
from pathlib import Path

from host import WINDOWS
from ownership_runtime import execute_allocations, instrument_allocator
from ownership_support import execute
from prepare import sources as package_sources
from source_order import ROOT, Suite

DRIVER_SOURCES = "union/ownership/sources.crs"
TAG_PREFIX = b"crust-generic-ownership-v3-extensions-"
TAG = TAG_PREFIX + (b"windows" if WINDOWS else b"linux") + b"-x64\n"

HELPERS = """
fn transfer!(Payload)(value:Payload)->Payload {return move value;}
fn discard!(Payload)(value:Payload)->unit {drop value;}
fn answer()->i32 {return 37i32;}
fn pick!(Payload)(left:read Payload,right:read Payload,first:bool)->read Payload from left,right {
    if first{return read left;}return read right;
}
"""

CLIENT = """
extern fn emit(value:i32)->i32 foreign(scalar)="putchar";
resource Value {code:i32;} drop value_drop;
record Number {value:i64;}
fn value_drop(value:mut Value)->unit {emit(value.code);}
fn main(argc:i32,argv:**u8)->i32 {
    var scalar:i64=transfer!(i64)(42i64);if scalar!=42i64{trap;}discard!(i64)(scalar);
    var first:Value=make Value {code:65i32};
    var second:Value=transfer!(Value)(move first);
    discard!(Value)(move second);
    var a:Number=make Number{value:1i64};var b:Number=make Number{value:2i64};
    var selected:read Number=pick!(Number)(read a,read b,false);
    if selected.value!=2i64 {trap;}
    return answer()-37i32;
}
"""


def build_driver(suite):
    sources = package_sources(suite.build, DRIVER_SOURCES)
    sources.append(ROOT / "tests/generics_ownership_import_driver.crs")
    libraries = [suite.build / "libcrust0.a", suite.build / "libcrust0_host.a", *suite.ldflags]
    if WINDOWS:
        libraries.append("-lbcrypt")
    flags = [item for flag in suite.cflags for item in ("--cflag", flag)]
    flags += [item for flag in libraries for item in ("--ldflag", flag)]
    driver = suite.work / "generics-ownership-imports"
    suite.command([suite.build / "crust-c", "-o", driver, *sources, *flags])
    if WINDOWS:
        # Windows can attach compatibility images on the first launch. Receipts
        # below require the same loaded-image set in both independent processes.
        suite.command([driver], expected=2)
    return driver


def publish(suite, driver, name, sources, trusted=False, ranged=False, profile=()):
    cache = suite.work / name / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    mode = "publish-trusted" if trusted else "publish"
    if ranged:
        mode = "publish-range"
    result = suite.command([driver, *profile, mode, cache, *sources])
    artifact, digest, status = result.stdout.decode().splitlines()
    receipt = Path(artifact), digest, status
    assert hashlib.sha256(receipt[0].read_bytes()).hexdigest() == digest
    assert status == ("trusted" if trusted else "checked")
    return cache, receipt


def import_args(suite, driver, name, cache, receipt, sources):
    output = suite.work / name / "program.c"
    symbols = output.with_suffix(".rsp")
    output.parent.mkdir(parents=True, exist_ok=True)
    return [driver, "import", cache, *receipt, output, symbols, *sources]


def compile_client(suite, driver, name, cache, receipt, sources, expected, sanitize):
    args = import_args(suite, driver, name, cache, receipt, sources)
    result = suite.command(args)
    assert not result.stdout and not result.stderr, (result.stdout, result.stderr)
    output, symbols = args[6:8]
    execute(output, symbols, output.parent, "program", sanitize, expected)
    return args


def check_checked_library(suite, driver, sanitize):
    provider = suite.write("checked/provider.crs", HELPERS)
    cache, receipt = publish(suite, driver, "checked", [provider])
    provider.unlink()
    client = suite.write("checked/client.crs", CLIENT)
    args = compile_client(suite, driver, "checked/first", cache, receipt, [client], b"A", sanitize)
    second = suite.write(
        "checked/second.crs", CLIENT.replace("Value", "Other").replace("65i32", "66i32")
    )
    compile_client(suite, driver, "checked/second", cache, receipt, [second], b"B", sanitize)
    rejected = suite.write("checked/copy.crs", CLIENT.replace("move first", "first"))
    result = suite.command(
        import_args(suite, driver, "checked/bad", cache, receipt, [rejected]), expected=1
    )
    assert b"explicit move" in result.stderr, result.stderr
    for name, text, diagnostic in (
        (
            "domain-argument",
            CLIENT + "domain Graph(Node);record Node{value:i64;}"
            "fn use(a:read Node,b:read Node)->unit access(read,Graph){pick!(Node)(read a,read b,true);}",
            b"borrowed value requires its declared domain authority",
        ),
        ("borrow-second", CLIENT.replace("if selected", "b.value=3i64;if selected"), b"active"),
        (
            "narrow-origin",
            CLIENT + "fn bad(a:read Number,b:read Number)->read Number from a{"
            "return pick!(Number)(read a,read b,true);}",
            b"declared source",
        ),
    ):
        source = suite.write(f"checked/{name}.crs", text)
        result = suite.command(
            import_args(suite, driver, f"checked/{name}", cache, receipt, [source]), expected=1
        )
        assert diagnostic in result.stderr, result.stderr
    return args, receipt


CONDITIONAL_HELPERS = """
fn consume!(T,E)(r:Result!(T,E))->unit {
    match Result!(T,E)(move r) {
        value(payload){drop payload;}
        error(code){drop code;}
    }
}
record Box!(K){item:K;}
record Wrapped!(T,E){ok:bool;data:Storage!(Box!(T) when ok, E when !ok);}
fn take(r:Wrapped!(i32,i32))->i32{
    match Wrapped!(i32,i32)(move r){value(b){return b.item;}error(e){return e;}}
}
fn split!(E,T)(r:Wrapped!(T,E))->Result!(Box!(T),E){
    let Wrapped!(T,E).value(b) = move r else error(e) {return err!(Box!(T),E)(move e);}
    return ok!(Box!(T),E)(move b);
}
fn check!(Box,T)(r:Wrapped!(Box,T))->unit{
    let value(b) = split!(T,Box)(move r) else error(e){return;}
    drop b;
}
record Fixed{id:i32;}
record Reply!(A){ok:bool;data:Storage!(Fixed when ok,A when !ok);}
fn extract!(Fixed)(r:Reply!(Fixed))->i32{
    let Reply!(Fixed).value(x)=move r else error(e){return 0i32;}
    return x.id;
}
record Optional!(T){kind:u32;value:T when kind==PRESENT;}
const PRESENT:u32=7u32;
"""

CONDITIONAL_CLIENT = """
extern fn emit(c:i32)->i32 foreign(scalar)="putchar";
resource Token{id:i32;} drop finish;
fn finish(t:mut Token)->unit {emit(t.id);}
fn main(argc:i32,argv:**u8)->i32 {
    var a:Result!(Token,Token)=ok!(Token,Token)(make Token{id:65i32});
    consume!(Token,Token)(move a);
    var b:Result!(Token,Token)=err!(Token,Token)(make Token{id:66i32});
    consume!(Token,Token)(move b);
    var c:Result!(Token,Token)=err!(Token,Token)(make Token{id:67i32});
    drop c;
    var d:Optional!(Token)=make Optional!(Token){kind:PRESENT,value:make Token{id:68i32}};
    if d.kind==PRESENT {var t:Token=move d.value;drop t;}else{trap;}
    var e:Result!(Token,i32)=ok!(Token,i32)(make Token{id:69i32});
    match Result!(Token,i32)(move e){value(t){drop t;}error{trap;}}
    return 0i32;
}
"""


BINDING_CLIENT = """
extern fn emit(c:i32)->i32 foreign(scalar)="putchar";
resource Token{id:i32;} drop finish;
fn finish(t:mut Token)->unit {emit(t.id);}
fn let(x:i32)->unit{if x!=7i32{trap;}}
fn make_token(id:i32)->Result!(Token,i32){emit(70i32);return ok!(Token,i32)(make Token{id:id});}
fn main(argc:i32,argv:**u8)->i32 {
    let(7i32);
    let value(t) = make_token(71i32) else error(code){return code;}
    drop t;
    var w:Wrapped!(i32,i32)=make Wrapped!(i32,i32){
        ok:true,data:make Storage!(Box!(i32),i32){value:make Box!(i32){item:5i32}}
    };
    if take(move w)!=5i32{trap;}
    var r:Reply!(i32)=make Reply!(i32){
        ok:true,data:make Storage!(Fixed,i32){value:make Fixed{id:6i32}}
    };
    if extract!(i32)(move r)!=6i32{trap;}
    var x:Wrapped!(Token,i32)=make Wrapped!(Token,i32){
        ok:true,data:make Storage!(Box!(Token),i32){value:make Box!(Token){item:make Token{id:72i32}}}
    };
    check!(Token,i32)(move x);
    var y:Wrapped!(i32,Token)=make Wrapped!(i32,Token){
        ok:false,data:make Storage!(Box!(i32),Token){error:make Token{id:73i32}}
    };
    check!(i32,Token)(move y);
    let error(n)=err!(Token,i32)(7i32) else value(unused){trap;}
    if n!=7i32{trap;}
    var i:i32=0i32;
    while true{
        i=i+1i32;
        let error(code) = ok!(Token,i32)(make Token{id:73i32+i}) else value(item){
            if i==1i32{continue;}else{break;}
        }
        return code;
    }
    return 0i32;
}
"""


def check_conditional_library(suite, driver, layout, sanitize):
    definitions = (
        (ROOT / "lib/result.crs").read_text().replace("union Storage", layout + " Storage")
    )
    files = (ROOT / "examples/owned-result/program.crs").read_text()
    heap = (ROOT / "examples/owned-result/heap.crs").read_text()
    if layout == "record":
        files = files.replace("!= 8usize", "!= 12usize").replace("!= 4usize", "!= 8usize")
    provider = suite.write(f"{layout}/provider.crs", definitions + CONDITIONAL_HELPERS)
    cache, receipt = publish(suite, driver, layout, [provider], profile=[layout])
    result = suite.command([driver, layout, "prove", provider], expected=1)
    assert b"requires a complete check" in result.stderr, result.stderr
    if layout == "record":
        result = suite.command([driver, "unnamed", "publish", cache, provider], expected=1)
        assert not result.stdout and b"requires a profile name" in result.stderr, result.stderr

    def client_args(name, text):
        path = suite.write(f"{layout}/{name}.crs", text)
        return import_args(suite, driver, f"{layout}/{name}", cache, receipt, [path])

    cases = [
        (client_args("files", files), b"FF"),
        (client_args("heap", heap), b"AB\n"),
        (client_args("tokens", CONDITIONAL_CLIENT), b"ABCDE"),
        (client_args("bindings", BINDING_CLIENT), b"FGHIJK"),
    ]
    for args, _ in cases:
        output, symbols, client = args[6:]
        suite.command([driver, layout, "emit", output, symbols, provider, client])
    provider.unlink()
    for args, expected in cases:
        output, symbols = args[6:8]
        direct = output.read_bytes(), symbols.read_bytes()
        output.unlink()
        symbols.unlink()
        suite.command([driver, layout, *args[1:]])
        assert direct == (output.read_bytes(), symbols.read_bytes()), (layout, output)
        execute(output, symbols, output.parent, "program", sanitize, expected)

    allocation = client_args("allocation", instrument_allocator(heap))
    suite.command([driver, layout, *allocation[1:]])
    execute_allocations(
        *allocation[6:8],
        ROOT,
        sanitize,
        (b"AB\n", b"", b"", b"A"),
        cell_order=("CAB", "", "A", "CA"),
    )

    for profile in ([], ["record" if layout == "union" else "union"]):
        result = suite.command([driver, *profile, *args[1:]], expected=1)
        assert b"extension profile differs" in result.stderr, result.stderr

    for name, body, diagnostic in (
        (
            "inactive-move",
            "if a.ok{var x:Token=move a.data.error;return 0i32;}",
            b"proof of its active tag",
        ),
        ("inactive-read", "if a.ok{return a.data.error.id;}", b"proof of its active tag"),
        (
            "double-move",
            "if a.ok{var x:Token=move a.data.value;var y:Token=move a.data.value;return 0i32;}",
            b"has been moved",
        ),
        (
            "drop-after-move",
            "if a.ok{var x:Token=move a.data.value;drop a;return 0i32;}",
            b"has been moved",
        ),
        ("retag", "a.ok=false;", b"whole-record replacement"),
        ("overwrite", "a=err!(Token,Token)(make Token{id:70i32});", b"live owner"),
        ("double-drop", "drop a;drop a;", b"has been moved"),
    ):
        source = CONDITIONAL_CLIENT.replace("consume!(Token,Token)(move a);", body)
        args = client_args(name, source)
        result = suite.command([driver, layout, *args[1:]], expected=1)
        assert diagnostic in result.stderr, (name, result.stderr)
    args = client_args("shadow", "const PRESENT:u32=3u32;" + CONDITIONAL_CLIENT)
    result = suite.command([driver, layout, *args[1:]], expected=1)
    assert b"duplicate" in result.stderr, result.stderr

    for name, source, diagnostic in (
        ("unbound", "record Bad{tag:u32;payload:i32 when tag==ABSENT;}", b"typed integer constant"),
        ("overlap", definitions.replace("when !ok", "when ok"), b"disjoint cases"),
        ("wrong-member", definitions.replace("ok: true", "ok: false"), b"does not match"),
        (
            "provider-fallthrough",
            definitions
            + "fn bad!(T,E)(r:Result!(T,E))->unit{let Result!(T,E).value(x)=move r else error(e){drop e;}drop x;}",
            b"else block must exit",
        ),
        (
            "provider-inactive-move",
            definitions
            + "fn bad!(T,E)(r:Result!(T,E))->E{if r.ok{return move r.data.error;}trap;}",
            b"proof of its active tag",
        ),
    ):
        path = suite.write(f"{layout}/{name}.crs", source)
        result = suite.command([driver, layout, "publish", cache, path], expected=1)
        assert not result.stdout and diagnostic in result.stderr, (name, result.stderr)


def check_native_acquisition(suite, driver, sanitize):
    from ownership_native import REQUIRED, REQUIRED_CLIENT

    provider = suite.write("native/provider.crs", REQUIRED + HELPERS)
    cache, receipt = publish(suite, driver, "native", [provider])
    provider.unlink()
    program = REQUIRED_CLIENT.replace(
        "query(copy.handle);",
        "var forwarded:File=transfer!(File)(move copy);query(forwarded.handle);",
    )
    client = suite.write("native/client.crs", program)
    compile_client(suite, driver, "native/valid", cache, receipt, [client], b"FSF", sanitize)
    client.write_text(program.replace("if raw==null(*u8) {return 1i32;}", ""))
    result = suite.command(
        import_args(suite, driver, "native/unchecked", cache, receipt, [client]), expected=1
    )
    assert b"successful acquisition" in result.stderr, result.stderr


def check_transfer_contracts(suite, driver):
    from ownership_transfers import PROVIDER, VALID

    provider = suite.write("capabilities/provider.crs", PROVIDER)
    cache, receipt = publish(suite, driver, "capabilities", [provider], trusted=True)
    provider.unlink()
    client = suite.write("capabilities/client.crs", VALID)
    compile_client(suite, driver, "capabilities/valid", cache, receipt, [client], b"", False)
    for name, text in (
        ("authority", "fn bad(v:LocalAuthority)->unit transfers(v){}"),
        ("borrow", "fn bad(v:read Exclusive)->unit transfers(v){}"),
        (
            "generic",
            "fn bad!(T)(v:read T)->unit transfers(v){} fn use(v:read Exclusive)->unit{bad!(Exclusive)(read v);}",
        ),
    ):
        client.write_text(text + "fn main(argc:i32,argv:**u8)->i32{return 0i32;}")
        result = suite.command(
            import_args(suite, driver, f"capabilities/{name}", cache, receipt, [client]),
            expected=1,
        )
        assert b"transfer" in result.stderr, result.stderr


def check_trusted_container(suite, driver, sanitize):
    original = ROOT / "examples/generics/ownership"
    provider = suite.write("container/provider.crs", (original / "provider.crs").read_bytes())
    helpers = suite.write("container/checked.crs", (original / "checked.crs").read_bytes())
    cache, receipt = publish(suite, driver, "container", [provider, helpers], trusted=True)
    provider.unlink()
    helpers.unlink()
    payloads = suite.write("container/payloads.crs", (original / "payloads.crs").read_bytes())
    client = suite.write("container/client.crs", (original / "program.crs").read_bytes())
    compile_client(
        suite, driver, "container/client", cache, receipt, [payloads, client], b"HFBFOK\n", sanitize
    )
    other_payloads = suite.write(
        "container/other-payloads.crs", payloads.read_text().replace("Plain", "Point")
    )
    other_client = suite.write(
        "container/other-client.crs", client.read_text().replace("Plain", "Point")
    )
    compile_client(
        suite,
        driver,
        "container/other",
        cache,
        receipt,
        [other_payloads, other_client],
        b"HFBFOK\n",
        sanitize,
    )


def check_ranged_provider(suite, driver, sanitize):
    prefix = "host_bootstrap(run);\n// target\n"
    suffix = "// end target\ncompiler actions outside parser range\n"
    provider = suite.write("ranged/provider.crs", prefix + HELPERS + suffix)
    cache, receipt = publish(suite, driver, "ranged", [provider], ranged=True)
    provider.unlink()
    client = suite.write("ranged/client.crs", CLIENT)
    compile_client(suite, driver, "ranged/client", cache, receipt, [client], b"A", sanitize)


def check_tampering(suite, driver, args, receipt):
    artifact = receipt[0]
    original = artifact.read_bytes()
    assert original.startswith(TAG) and b"return move value" in original
    altered = original.replace(b"return move value", b"return      value", 1)
    assert len(altered) == len(original) and altered != original
    try:
        for payload in (altered, original[:-1], original + b"extra"):
            artifact.write_bytes(payload)
            result = suite.command(args, expected=1)
            assert b"trusted digest receipt" in result.stderr, result.stderr
    finally:
        artifact.write_bytes(original)
    wrong_trust = list(args)
    wrong_trust[5] = "trusted"
    result = suite.command(wrong_trust, expected=1)
    assert b"root trust receipt differs" in result.stderr, result.stderr
    changed = suite.work / "changed-checker"
    shutil.copy2(driver, changed)
    with changed.open("ab") as stream:
        stream.write(b"different checker image")
    result = suite.command([changed, *args[1:]], expected=1)
    assert b"checker host changed" in result.stderr, result.stderr


def check_frozen_domains(suite, driver):
    cases = {
        "record": (
            "record Cell{value:i32;} fn cell_value(value:read Cell)->i32{return value.value;}",
            "domain Added(Cell); fn main(argc:i32,argv:**u8)->i32 {domain Added {"
            "var value:Cell=make Cell{value:5i32};return cell_value(read value)-5i32;}}",
        ),
        "family": (
            "record Cell!(Payload){value:Payload;}",
            "record Value{code:i32;} domain Added(Cell);"
            "fn main(argc:i32,argv:**u8)->i32 {return sizeof(Cell!(Value)) as i32 - 4i32;}",
        ),
    }
    for name, (provider_source, client_source) in cases.items():
        provider = suite.write(f"domains/{name}-provider.crs", provider_source)
        cache, receipt = publish(suite, driver, f"domains/{name}", [provider])
        provider.unlink()
        client = suite.write(f"domains/{name}-client.crs", client_source)
        result = suite.command(
            import_args(suite, driver, f"domains/{name}", cache, receipt, [client]), expected=1
        )
        assert b"domain" in result.stderr, result.stderr


def check_frozen_bindings(suite, driver):
    cases = {
        "value": "fn wrapper!(T)(value:T)->T {return missing(value);}",
        "type": "record Node!(T) {value:Missing;} opaque;",
        "argument": "record Box!(T) {value:T;} record Node!(T) {value:Box!(Missing);} opaque;",
        "drop": "resource Owner!(T) {value:T;} opaque drop missing!(T);",
        "domain": "domain Graph(Missing);",
        "access": "fn wrapper!(T)(value:T)->T access(read,Missing) {return move value;}",
        "use-before-local": "fn wrapper!(T)(value:T)->T {missing();var missing:i32=0i32;return move value;}",
    }
    for name, source in cases.items():
        provider = suite.write(f"bindings/{name}.crs", source)
        cache = provider.parent / "cache"
        cache.mkdir(exist_ok=True)
        result = suite.command([driver, "publish-trusted", cache, provider], expected=1)
        assert b"frozen provider" in result.stderr, (name, result.stderr)
    invalid = suite.write(
        "bindings/invalid-proof.crs", HELPERS.replace("return move value", "return value")
    )
    result = suite.command([driver, "publish", cache, invalid], expected=1)
    assert (
        b"schema transfer requires movable owned or fresh storage" in result.stderr
    ), result.stderr


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=ROOT / "build")
    parser.add_argument("--cc", default="gcc")
    parser.add_argument("--cflags", default="-O2")
    parser.add_argument("--ldflags", default="")
    parser.add_argument("--sanitize", action="store_true")
    arguments = parser.parse_args()
    suite = Suite(arguments)
    suite.work = suite.build / "generics-ownership-import-tests"
    suite.work.mkdir(exist_ok=True)
    driver = build_driver(suite)
    args, receipt = check_checked_library(suite, driver, arguments.sanitize)
    for layout in ("record", "union"):
        check_conditional_library(suite, driver, layout, arguments.sanitize)
    check_native_acquisition(suite, driver, arguments.sanitize)
    check_transfer_contracts(suite, driver)
    check_trusted_container(suite, driver, arguments.sanitize)
    check_ranged_provider(suite, driver, arguments.sanitize)
    check_tampering(suite, driver, args, receipt)
    check_frozen_bindings(suite, driver)
    check_frozen_domains(suite, driver)
    print(f"generic ownership imports: {suite.checks} process checks passed")


if __name__ == "__main__":
    main()
