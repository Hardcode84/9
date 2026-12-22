#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Check the script proofs, generated emitter and native block capture."""

import argparse
import os
import re
import subprocess
import tempfile
from pathlib import Path

PROOFS = Path("proofs/script")
STAGE = Path("stages/script")


def check_dispatch_tags():
    declarations = (STAGE / "internal.h").read_text()
    expected = {}
    for kind in ("ScriptExit", "ScriptCopyKind"):
        fields = re.search(r"typedef enum \{([^}]+)\} " + kind + ";", declarations)
        if not fields:
            raise SystemExit(f"Cannot read {kind} in internal.h")
        for value, name in enumerate(fields[1].split(",")):
            expected[name.strip().removeprefix("SCRIPT_")] = value
    tags = {}
    for path in STAGE.glob("*.crs"):
        for name, value in re.findall(r"const SJ_(\w+): u32 = (\d+)u32;", path.read_text()):
            tags[name] = int(value)
    if tags != expected:
        raise SystemExit("Crust and C script dispatcher tags differ")


def check(lean, build, work, regenerate):
    def run(*args, **kwargs):
        return subprocess.run(
            [lean, "-DwarningAsError=true", *args],
            env={**os.environ, "LEAN_PATH": str(work)},
            check=True,
            **kwargs,
        )

    for module in ("Memory", "Blocks", "Emission", "Isolation", "Control", "Transfers"):
        run(
            f"--root={PROOFS}",
            "-o",
            work / f"{module}.olean",
            PROOFS / f"{module}.lean",
        )
    check_dispatch_tags()
    with (work / "templates.crs").open("wb") as target:
        run("--run", PROOFS / "Generate.lean", stdout=target)
    generated = (work / "templates.crs").read_bytes()
    if regenerate:
        (STAGE / "templates.crs").write_bytes(generated)
        return
    if generated != (STAGE / "templates.crs").read_bytes():
        raise SystemExit("Run tools/check_script_proof.py with --regenerate")
    for path in STAGE.glob("*.crs"):
        if path.name != "templates.crs" and "script_append" in path.read_text():
            raise SystemExit(f"Raw byte emission outside the generated templates in {path}")
    capture = work / "blocks.txt"
    with capture.open("wb") as target:
        subprocess.run([build / "script-test-trace"], stdout=target, check=True)
    obj = work / "templates.o"
    data = work / "templates.bin"
    subprocess.run(["as", "--64", "-o", obj, "tests/script/templates.s"], check=True)
    subprocess.run(["objcopy", "-O", "binary", "--only-section=.text", obj, data], check=True)
    run("--run", PROOFS / "Check.lean", capture, data)
    print("Script proofs and generated Crust emitter match")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lean", default="lean")
    parser.add_argument("--build", type=Path, default=Path("build"))
    parser.add_argument(
        "--regenerate", action="store_true", help="write the generated emitter and exit"
    )
    args = parser.parse_args()
    args.build.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.build) as work:
        check(args.lean, args.build, Path(work), args.regenerate)


if __name__ == "__main__":
    main()
