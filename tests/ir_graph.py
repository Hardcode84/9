# SPDX-License-Identifier: Apache-2.0
"""Exercise the raw storage provider under the native sanitizers."""

from host import WINDOWS, api_path, sanitizer_compiler, sanitizer_flags
from ownership_support import ROOT, command
from prepare import sources


def run_graph(build, generated, symbols, sanitize):
    output = generated.with_suffix("")
    compiler = sanitizer_compiler() if sanitize else "gcc"
    flags = sanitizer_flags() if sanitize else ["-O2"]
    raw = generated.with_suffix(".raw.o")
    obj = generated.with_suffix(".o")
    command([compiler, "-std=c99", "-pedantic-errors", *flags, "-c", generated, "-o", raw])
    command(["objcopy", f"@{symbols}", raw, obj])
    if sanitize and not WINDOWS:
        flags.append("-no-pie")
    command([compiler, *flags, obj, build / "libcrust0.a", "-o", output])
    command([output])


def check_graph(build, directory, sanitize):
    generated = directory / "graph.c"
    symbols = directory / "graph.rsp"
    command(
        [
            build / "crust-c",
            "--emit",
            "-o",
            generated,
            "--symbols",
            symbols,
            api_path(build, "crust0.crs"),
            *sources(build, "../lib/ir/sources.crs"),
            ROOT / "tests/ir.crs",
        ]
    )
    run_graph(build, generated, symbols, sanitize)
