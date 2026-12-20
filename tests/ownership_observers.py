# SPDX-License-Identifier: Apache-2.0
"""Check replacement callbacks, operand lifetime and cyclic graph cleanup."""

from ownership_runtime import check_native_pair
from ownership_support import ROOT, command, execute

FOLDER = ROOT / "benchmarks/ownership/observers"
TRACE = b"FUSDB(CCC)C(B)|D()T\n"
SETUP = """
    domain IR {
        var body:Body=uninit;
        body_init(&body,true);
        var a:Position=make Position{block:0usize,index:0usize};
        var b:Position=make Position{block:1usize,index:0usize};
        if !insert(mut body,0usize,A)||!insert(mut body,1usize,B)||!append(mut body,read b,read a){trap;}
"""


def rejections():
    loan = "var u:read Use=operand(read body,read b,0usize);"
    use = "if operand_name(read u)!=A{trap;}"
    for name, edit in (
        ("grow", "if !append(mut body,read b,read a){trap;}"),
        ("replace", "replace(mut body,read a,read b);"),
        ("destroy", "drop body;"),
        ("transfer", "transfer(mut body,read b,0usize);"),
    ):
        yield name, loan + edit + use, "active payload loan"
    observer = "var o:Observer=uninit;observer_init(&o,once);"
    yield "move", observer + "var x:Observer=move o;", "address-stable storage cannot move"
    yield "retire", (
        observer + "watch(mut body,read a,mut o);var n:read Observer=read o;drop o;drop n;"
    ), "active payload loan"
    yield "private", "var x:*Value=body.blocks[0usize].first;", "opaque fields are private"
    yield "erase", "edit IR {replace(mut body,read a,read b);}", "stronger domain authority"
    yield "direct", "destroy(mut body);", "destructor calls require drop"
    yield "pointer", "var v:*Value=at(read body,read a);", "pointer results require a declared cursor lifetime"
    yield "forge", (
        "var n:Notice=uninit;open_notice(&n,null(*Hook),null(*Value),null(*Value));"
    ), "pointer argument requires a declared domain interface"


def invalid_callbacks():
    yield "effect", "access(edit,IR) {cancel(mut e);}", "function value cannot erase an ownership contract"
    yield "escape", "{var saved:Notice=move e;}", "cannot move out of a borrowed value"
    yield "hook", "{var h:*Hook=e.hook;}", "opaque fields are private"
    yield "exclusive", "{var live:read Notice=read e;cancel(mut e);drop live;}", "active payload loan"


def check_observers(build, directory, sanitize):
    work = directory / "observers"
    outputs = (TRACE, *([b""] * 7), b"FUSDT")
    compiler, generated, symbols = check_native_pair(build, work, sanitize, FOLDER, outputs)
    client = (FOLDER / "client.crs").read_text()
    helpers = client.split("fn main(")[0]
    main = "fn main(argc:i32,argv:**u8)->i32 {" + SETUP
    # Retire the observer first. Form a cycle across blocks and erase a predecessor.
    alternate = work / "cycle.crs"
    alternate.write_text(
        helpers
        + main
        + """
        {
            var o:Observer=uninit;
            observer_init(&o,once);
            watch(mut body,read a,mut o);
        }
        if !append(mut body,read a,read b)||!insert(mut body,0usize,C){trap;}
        var second:Position=make Position{block:0usize,index:1usize};
        replace(mut body,read a,read second);
        dump(read body);
    }
    return 0i32;
}
"""
    )
    command([*compiler, "--emit", "-o", generated, "--symbols", symbols, alternate])
    execute(generated, symbols, work, "cycle", sanitize, b"A(B)|B(A)")
    bad = work / "refuse.crs"
    bad.write_text(
        helpers
        + "fn refuse(e:mut Notice,print:bool)->unit {}"
        + main
        + "var o:Observer=uninit;observer_init(&o,refuse);watch(mut body,read a,mut o);"
        + "drop body;}return 0i32;}"
    )
    binary = work / "refuse"
    command([*compiler, "-o", binary, bad])
    command([binary], expected=-4)

    def reject(name, source, diagnostic):
        path = work / f"{name}.crs"
        path.write_text(client + source)
        result = command([*compiler, "--check", path], expected=1)
        assert diagnostic in result.stderr.decode(), (name, result.stderr)

    test = "fn test()->unit{" + SETUP
    for name, body, diagnostic in rejections():
        reject(name, test + body + "}}", diagnostic)
    for name, body, diagnostic in invalid_callbacks():
        callback = "fn bad(e:mut Notice,print:bool)->unit " + body
        reject(name, callback + test + "var o:Observer=uninit;observer_init(&o,bad);}}", diagnostic)
    print(
        "Observers: replacement, self-removal, cyclic teardown, erasure, reuse and 8 failures passed"
    )
