# SPDX-License-Identifier: Apache-2.0
"""Check PHI relocation, mutable use traversal and the lifetime of saved operands."""

from host import WINDOWS, sanitizer_compiler
from ownership_runtime import check_runtime, execute_allocations
from ownership_support import ROOT, command, execute

SSA = ROOT / "benchmarks/ownership/ssa"
PROVIDER = SSA / "provider.crs"
CLIENT = SSA / "client.crs"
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
    work.mkdir()
    cc = sanitizer_compiler() if sanitize else "gcc"
    flags = ["-std=c99", "-pedantic-errors", "-Wall", "-Wextra", "-Werror"]
    if sanitize:
        flags += ["-fsanitize=address,undefined", "-fno-sanitize-recover=all"]
        if not WINDOWS:
            flags.append("-no-pie")
    control = work / "control"
    for level in ("-O0", "-O2"):
        command([cc, *flags, level, SSA / "control.c", "-o", control])
        assert command([control]).stdout == TRACE
    outputs = (TRACE, b"", b"", b"", PARTIAL)
    instrumented = work / "control.c"
    instrumented.write_text(
        "#include <stdlib.h>\n"
        "void *ownership_test_allocate(size_t);\n"
        "void ownership_test_release(void *);\n"
        "#define malloc ownership_test_allocate\n"
        "#define free ownership_test_release\n" + (SSA / "control.c").read_text()
    )
    renames = work / "control.rsp"
    renames.write_text("")
    execute_allocations(instrumented, renames, ROOT, sanitize, outputs)
    compiler = [build / "crust-ownership-test", "trusted", PROVIDER]
    generated, symbols = work / "ssa.c", work / "ssa.rsp"
    command([*compiler, "--emit", "-o", generated, "--symbols", symbols, CLIENT])
    command([build / "crust-ownership-erasure", "trusted", PROVIDER, CLIENT])
    execute(generated, symbols, work, "ssa", sanitize, TRACE)
    check_runtime(
        build,
        work,
        ROOT,
        sanitize,
        source_path=PROVIDER,
        client_path=CLIENT,
        outputs=outputs,
    )
    client = CLIENT.read_text()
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
