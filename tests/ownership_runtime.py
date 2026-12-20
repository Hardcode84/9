#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Run ownership clients with exact-address reuse and allocation failures."""

import os

from host import WINDOWS, run, sanitizer_compiler, sanitizer_flags
from ownership_support import ROOT, command, execute


def instrument_allocator(source):
    return source.replace('= "malloc";', '= "ownership_test_allocate";').replace(
        '= "free";', '= "ownership_test_release";'
    )


def check_runtime(
    build,
    directory,
    root,
    sanitize,
    source_path=None,
    outputs=None,
    arguments=(),
    client_path=None,
    trusted=True,
):
    if source_path is None:
        source_path = root / "examples/intrusive/links.crs"
    if outputs is None:
        outputs = (b"OK\n",)
    if client_path is None:
        client_path = root / "examples/intrusive/program.crs"
    source = directory / "allocator-program.crs"
    source.write_text(instrument_allocator(source_path.read_text()))
    generated = directory / "allocator-program.c"
    symbols = directory / "allocator-program.rsp"
    command(
        [
            build / "crust-ownership-test",
            *(["trusted", source] if trusted else [source]),
            "--emit",
            "--symbols",
            symbols,
            "-o",
            generated,
            client_path,
        ]
    )
    execute_allocations(generated, symbols, root, sanitize, outputs, arguments)


def execute_allocations(
    generated, symbols, root, sanitize, outputs, arguments=(), *, cell_order=None
):
    directory = generated.parent
    for optimization in ("-O0", "-O2"):
        compiler = sanitizer_compiler() if sanitize else "gcc"
        flags = sanitizer_flags() if sanitize else []
        flags += ["-std=c99", "-pedantic-errors", optimization]
        if sanitize and not WINDOWS:
            flags.append("-no-pie")
        original = directory / "allocator-input.o"
        renamed = directory / "allocator.o"
        executable = directory / f"allocator{optimization}"
        command([compiler, *flags, "-c", generated, "-o", original])
        command(["objcopy", f"@{symbols}", original, renamed])
        command([compiler, *flags, renamed, root / "tests/ownership_runtime.c", "-o", executable])
        for failure, output in enumerate(outputs):
            environment = dict(os.environ, CRUST_TEST_ALLOCATION_FAILURE=str(failure))
            if cell_order is not None:
                environment["CRUST_TEST_CELL_ORDER"] = cell_order[failure]
            result = run(
                [executable, *arguments],
                env=environment,
                capture_output=True,
                timeout=15,
                text_output=True,
            )
            expected = 1 if failure else 0
            if result.returncode != expected or result.stdout != output or result.stderr:
                raise RuntimeError(
                    f"allocation {failure}: {result.returncode}, {result.stdout!r}, {result.stderr!r}"
                )


def check_native_pair(build, work, sanitize, folder, outputs):
    """Check the direct C and checked Crust clients against the same traces."""
    provider, client = folder / "provider.crs", folder / "client.crs"
    work.mkdir()
    cc = sanitizer_compiler() if sanitize else "gcc"
    flags = ["-std=c99", "-pedantic-errors", "-Wall", "-Wextra", "-Werror"]
    if sanitize:
        flags += ["-fsanitize=address,undefined", "-fno-sanitize-recover=all"]
        if not WINDOWS:
            flags.append("-no-pie")
    control = work / "control"
    for level in ("-O0", "-O2"):
        command([cc, *flags, level, folder / "control.c", "-o", control])
        assert command([control]).stdout == outputs[0]
    instrumented = work / "control.c"
    instrumented.write_text(
        "#include <stdlib.h>\n"
        "void *ownership_test_allocate(size_t);\n"
        "void ownership_test_release(void *);\n"
        "#define malloc ownership_test_allocate\n"
        "#define free ownership_test_release\n" + (folder / "control.c").read_text()
    )
    renames = work / "control.rsp"
    renames.write_text("")
    execute_allocations(instrumented, renames, ROOT, sanitize, outputs)
    compiler = [build / "crust-ownership-test", "trusted", provider]
    generated, symbols = work / "client.c", work / "client.rsp"
    command([*compiler, "--emit", "-o", generated, "--symbols", symbols, client])
    command([build / "crust-ownership-erasure", "trusted", provider, client])
    execute(generated, symbols, work, folder.name, sanitize, outputs[0])
    check_runtime(
        build,
        work,
        ROOT,
        sanitize,
        source_path=provider,
        client_path=client,
        outputs=outputs,
    )
    return compiler, generated, symbols
