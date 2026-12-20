# SPDX-License-Identifier: Apache-2.0
"""Check PHI relocation, mutable use traversal and the lifetime of saved operands."""

from ownership_runtime import check_native_pair
from ownership_support import ROOT, command, execute

FOLDER = ROOT / "benchmarks/ownership/ssa"
PARTIAL = b"A1x3x5xB2x4x\nA1x5xB2x4x\n[5!A1x50B2x4x\n"
TRACE = PARTIAL + b"[6][1][42]A1050B2040C60\n"


def rejections():
    growth = "if !append(mut g,0usize,5usize){trap;}"
    cache = "var saved:read usize=location_of(read g,0usize,1usize);var cache:Cache=remember(read saved);"
    use = "if cache.location!=3usize{trap;}"
    remove = "remove_arg(mut g,0usize,1usize);"
    yield "swap", growth + cache + remove + use, "active payload loan"
    tail = "var last:read usize=location_of(read g,0usize,2usize);"
    yield "tail", growth + tail + remove + "if last!=5usize{trap;}", "active payload loan"
    for name, edit in (
        ("grow", growth),
        ("retire", "drop g;"),
        ("forward", "rewrite(mut g,false,false);"),
    ):
        yield name, cache + edit + use, "active payload loan"
    cursor = "var cursor:Cursor=first(read g);"
    yield "escape", (
        "var saved:Cursor=uninit;edit SSA {" + cursor + "saved=move cursor;}"
    ), "outlive its access scope"
    yield "reclaim", (
        "edit SSA {" + cursor + "remove_arg(mut g,0usize,1usize);}"
    ), "stronger domain authority"
    yield "move", (
        "var m:Marker=uninit;marker_init(&m);var other:Marker=move m;"
    ), "address-stable storage cannot move"
    yield "private", "var p:*Phi=g.defs[0usize];", "opaque fields are private"


def check_ssa(build, directory, sanitize):
    work = directory / "ssa"
    outputs = (TRACE, b"", b"", b"", PARTIAL)
    compiler, generated, symbols = check_native_pair(build, work, sanitize, FOLDER, outputs)
    client = (FOLDER / "client.crs").read_text()
    helpers = client.split("fn main(")[0]
    setup = """
    domain SSA {
        var g:Graph=uninit;
        graph_init(&g);
        if !append(mut g,0usize,1usize)||!append(mut g,0usize,3usize){trap;}
"""
    # Grow a PHI with detached uses. Then retire the graph before the attached marker.
    alternate = work / "detached.crs"
    alternate.write_text(
        helpers
        + "fn main(argc:i32,argv:**u8)->i32 {"
        + setup
        + """
        rewrite(mut g,false,false);
        if !append(mut g,0usize,5usize){trap;}
        remove_arg(mut g,0usize,0usize);
        dump(read g,true);
        var m:Marker=uninit;
        marker_init(&m);
        edit SSA {
            var c:Cursor=first(read g);
            group(read c,mut m);
        }
        drop g;
    }
    return 0i32;
}
"""
    )
    command([*compiler, "--emit", "-o", generated, "--symbols", symbols, alternate])
    execute(generated, symbols, work, "detached", sanitize, b"A5x30\n")
    for name, body, diagnostic in rejections():
        source = work / f"{name}.crs"
        source.write_text(client + "fn test()->unit{" + setup + body + "}}")
        result = command([*compiler, "--check", source], expected=1)
        assert diagnostic in result.stderr.decode(), (name, result.stderr)
    print("SSA: PHI relocation, use order, marker cleanup, erasure, reuse and 4 failures passed")
