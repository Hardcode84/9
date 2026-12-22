#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Check the script proofs, generated emitter and native function capture."""

import argparse
import os
import re
import subprocess
import tempfile
from pathlib import Path

from script_capture import check_capture
from script_templates import generate

PROOFS = Path("proofs/script")
STAGE = Path("stages/script")


def check(lean, build, work, regenerate):
    def run(*args, **kwargs):
        return subprocess.run(
            [lean, "-DwarningAsError=true", *args],
            env={**os.environ, "LEAN_PATH": str(work)},
            check=True,
            **kwargs,
        )

    for module in ("Memory", "Blocks", "Emission", "Isolation", "Control", "Transfers", "Native"):
        run(
            f"--root={PROOFS}",
            "-o",
            work / f"{module}.olean",
            PROOFS / f"{module}.lean",
        )
    with (work / "templates.crs").open("wb") as target:
        run("--run", PROOFS / "Generate.lean", stdout=target)
    generated = (work / "templates.crs").read_bytes()
    native = generate(work)
    if regenerate:
        (STAGE / "templates.crs").write_bytes(generated)
        (STAGE / "native.crs").write_bytes(native)
        return
    if (
        native != (STAGE / "native.crs").read_bytes()
        or generated != (STAGE / "templates.crs").read_bytes()
    ):
        raise SystemExit("Run tools/check_script_proof.py with --regenerate")
    for path in STAGE.glob("*.crs"):
        if path.name in ("templates.crs", "native.crs"):
            continue
        source = path.read_text()
        if path.name == "builder.crs":
            source = re.sub(r"^fn script_append\(", "", source, count=1, flags=re.MULTILINE)
        if path.name != "builder.crs" and re.search(r"\bsj_(patch|link)\b", source):
            raise SystemExit(f"Raw patch outside the generated templates in {path}")
        if re.search(r"\bscript_append\b", source):
            raise SystemExit(f"Raw byte emission outside the generated templates in {path}")
    capture = work / "functions.txt"
    with capture.open("wb") as target:
        subprocess.run([build / "script-test-trace"], stdout=target, check=True)
    obj = work / "templates.o"
    data = work / "templates.bin"
    subprocess.run(["as", "--64", "-o", obj, "tests/script/templates.s"], check=True)
    subprocess.run(["objcopy", "-O", "binary", "--only-section=.text", obj, data], check=True)
    spans = work / "spans.txt"
    check_capture(work, capture, data, spans)
    run("--run", PROOFS / "Check.lean", spans, data)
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
