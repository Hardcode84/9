# SPDX-License-Identifier: Apache-2.0

"""Build the CRUST reader and compare its syntax with the seed reader."""

import argparse
import ast
import importlib
import re
import shlex
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))
host = importlib.import_module("host")
WINDOWS = host.WINDOWS
host_run = host.run

READER = [ROOT / "stages/reader" / name for name in ("model.crs", "lex.crs", "parse.crs")]


def run(arguments, **kwargs):
    host_run([str(argument) for argument in arguments], check=True, cwd=ROOT, **kwargs)


def check_keywords(api):
    # Crust0 static initializers require literals for the kind and type fields.
    constants = dict(
        re.findall(
            r"const (\w+): u32 = (\d+)u32;",
            READER[0].read_text() + (api / "crust0.crs").read_text(),
        )
    )
    seed = (ROOT / "src/read.c").read_text()
    expected = {}
    for word, token in re.findall(r'KEYWORD\("([a-z0-9]+)",\s*TOK_(\w+)\)', seed):
        expected[word] = (constants["RR_" + token], constants["CRUST_T_UNIT"])
    for word, kind in re.findall(r'TYPEWORD\("([a-z0-9]+)",\s*(CRUST_T_\w+)\)', seed):
        expected[word] = (constants["RR_TYPE"], constants[kind])
    rows = re.findall(
        r'text:\s*"([a-z0-9]+)",\s*size: (\d+)usize,\s*kind: (\d+)u32,\s*type: (\d+)u32',
        READER[1].read_text(),
    )
    assert expected and [row[0] for row in rows] == sorted(expected, key=lambda w: (len(w), w))
    for word, size, token, kind in rows:
        assert int(size) == len(word) and (token, kind) == expected[word], word
    return expected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=ROOT / "build")
    parser.add_argument("--work", type=Path, help="output directory (default: BUILD/reader-tests)")
    parser.add_argument("--cc", default="cc")
    parser.add_argument("--ldflags", default="")
    parser.add_argument("--backend", choices=("seed", "c"), default="seed")
    parser.add_argument("--cflag", action="append", default=[])
    args = parser.parse_args()
    build = args.build.resolve()
    work = args.work.resolve() if args.work else build / "reader-tests"
    work.mkdir(parents=True, exist_ok=True)
    api = build / "profile/api" if WINDOWS else ROOT / "api"
    sources = [
        api / "crust0.crs",
        api / "crust0_host.crs",
        api / "crust0_eval.crs",
        ROOT / "stages/ascii.crs",
        *READER,
        ROOT / "stages/reader/test.crs",
    ]
    run([build / "crust0", "--check", *sources])
    if args.backend == "seed":
        run([build / "crust0", "-S", "-o", work / "reader-test.s", *sources])
        run(["as", "--64", work / "reader-test.s", "-o", work / "reader-test.o"])
    else:
        run(
            [
                build / "crust-c",
                "--object",
                "-o",
                work / "reader-test.o",
                *("--cflag=" + flag for flag in args.cflag),
                *sources,
            ]
        )
    run(
        [
            *shlex.split(args.cc),
            "-no-pie",
            work / "reader-test.o",
            build / "libcrust0_run.a",
            build / "libcrust0.a",
            build / "libcrust0_host.a",
            "-lffi",
            *(["-lbcrypt"] if WINDOWS else ["-ldl"]),
            *shlex.split(args.ldflags),
            "-o",
            work / "reader-test",
        ]
    )

    literal = r'"(?:\\.|[^"\\])*"'
    cases = re.findall(
        r"SYNTAX\(\s*(" + literal + r")\s*,\s*((?:" + literal + r"\s*)+),\s*(true|false)\s*\)",
        (ROOT / "tests/read_test.c").read_text(),
    )
    assert len(cases) >= 100, "the seed corpus extraction is incomplete"
    paths = []
    for index, (_, strings, _) in enumerate(cases):
        data = b"".join(ast.literal_eval("b" + part) for part in re.findall(literal, strings))
        path = work / f"syntax-{index:03}.crs"
        path.write_bytes(data)
        paths.append(path)
    for depth in (1, 30, 120, 250, 253, 254, 256, 260, 500):
        for name, data in (
            ("types", b"record R { x:" + b"*" * depth + b"u8; }"),
            ("groups", b"fn f()->unit{" + b"(" * depth + b"1u8" + b")" * depth + b";}"),
            ("blocks", b"fn f()->unit{" + b"{" * depth + b"}" * depth + b"}"),
            ("else-if", b"fn f()->unit{if true{}" + b"else if false{}" * depth + b"}"),
        ):
            path = work / f"depth-{name}-{depth}.crs"
            path.write_bytes(data)
            paths.append(path)
    symbol = "".join(f"\\x{byte:02x}" for byte in range(1, 128))
    extra = {
        "native-all-ascii": f'extern fn f()->unit="{symbol}";'.encode(),
        "large-string": b'const value:*u8="' + b"x" * 70000 + b'";',
        "large-name": b"fn " + b"n" * 70000 + b"()->unit{}",
        "all-string-bytes": b'const value:*u8="'
        + b"".join(f"\\x{byte:02x}".encode() for byte in range(256))
        + b'";',
    }
    for word in check_keywords(api):
        for name in (word, word[:-1], word + "x", "x" + word):
            extra["keyword-" + name] = f"fn {name}()->unit{{}}".encode()
    for name, data in extra.items():
        path = work / (name + ".crs")
        path.write_bytes(data)
        paths.append(path)
    production = [
        *sorted((ROOT / "api").glob("*.crs")),
        *sorted((ROOT / "stages/c").glob("*.crs")),
        ROOT / "stages/ascii.crs",
        *READER,
        ROOT / "stages/reader/test.crs",
        ROOT / "tests/runtime.crs",
        ROOT / "examples/intrusive/raw.crs",
        ROOT / "examples/custom-stage/stage.crs",
    ]
    run([work / "reader-test", *paths, *production])
    print(
        f"CRUST reader: {len(cases)} seed cases, {len(paths)-len(cases)} boundary cases, "
        f"{len(production)} production files; exact AST/diagnostic comparisons passed"
    )
    print(
        "CRUST hooks: four production hooks, thirteen contract errors, token limit, "
        "allocation failure, and two source ranges passed"
    )


if __name__ == "__main__":
    main()
