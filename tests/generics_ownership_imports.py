#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Check frozen generic ownership providers and independent client specializations."""

import argparse
import hashlib
import shutil
from pathlib import Path

from host import WINDOWS
from ownership_support import execute
from prepare import sources as package_sources
from source_order import ROOT, Suite

TAG = (
    b"crust-generic-ownership-v2-signature-contracts-"
    + (b"windows" if WINDOWS else b"linux")
    + b"-x64\n"
)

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
    sources = package_sources(suite.build, "generics/ownership/package.crs")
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


def publish(suite, driver, name, sources, trusted=False, ranged=False):
    cache = suite.work / name / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    mode = "publish-trusted" if trusted else "publish"
    if ranged:
        mode = "publish-range"
    result = suite.command([driver, mode, cache, *sources])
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
