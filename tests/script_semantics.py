#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Run the seed arithmetic cases through the embedding API."""

import subprocess
import sys
from pathlib import Path

from run import TYPES, integer_cases


def execute(source):
    return int(
        subprocess.run(
            [sys.argv[1]], input=source, text=True, check=True, stdout=subprocess.PIPE, timeout=30
        ).stdout
    )


def main():
    for test in sys.argv[2:]:
        subprocess.run([test], check=True, timeout=30)
    status = execute(Path("tests/script/places.crs").read_text())
    if status:
        raise SystemExit(f"nested place evaluation returned {status}")
    print("script: nested addresses, assignment order and final returns passed")
    total = 0
    for kind, layout in TYPES.items():
        cases = integer_cases(kind, *layout)
        body = "\n".join(
            f"if ({expr}) != ({expected}) {{return {i}i32;}}"
            for i, (expr, expected) in enumerate(cases, 1)
        )
        status = execute("fn main(argc:i32, argv:**u8)->i32 {" + body + "return 0i32;}")
        if status:
            raise SystemExit(f"{kind} failed on {cases[status - 1]}")
        total += len(cases)
    print(f"script: {total} integer comparisons passed")

    # Supply the fixture callbacks as script functions with the same argument order.
    for name, result in (
        ("float", "callback(a+b+c+d+e+f+g+h+i) + (tag as f32)"),
        ("double", "callback(a+c+d+e+f+g+h+i,b) + (tag as f64)"),
    ):
        source = Path(f"tests/{name}.crs").read_text()
        declaration, body = source.split(f' = "native_{name}";')
        definition = declaration.replace("extern fn", "fn") + f" {{return {result};}}"
        status = execute(definition + body)
        if status:
            raise SystemExit(f"{name} returned {status}")
    print("script: binary32 and binary64 cases passed")


if __name__ == "__main__":
    main()
