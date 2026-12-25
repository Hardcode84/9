#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Check the script proofs, generated emitter and native function capture."""

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from script_capture import check_capture, corrupt_captures, write_patterns
from script_templates import assemble, generate

PROOFS = Path("proofs/script")
STAGE = Path("stages/script")


def check(lean, build, work, regenerate, guests, interface, *, executable=False):
    def run(*args, **kwargs):
        return subprocess.run(
            [lean, "-DwarningAsError=true", *args],
            env={**os.environ, "LEAN_PATH": str(work), "LEAN_ABORT_ON_PANIC": "1"},
            check=True,
            **kwargs,
        )

    write_patterns(work)
    objects = []

    def compile_module(module, root):
        src = root / f"{module}.lean"
        args = [f"--root={root}", "-o", work / f"{module}.olean"]
        if executable and module not in ("Validated", "Snapshot"):
            generated = work / f"{module}.c"
            args.extend(["-c", generated])
            objects.append(generated)
        run(*args, src)

    compile_module("Patterns", work)
    for module in (
        "Memory",
        "Blocks",
        "Emission",
        "Isolation",
        "Control",
        "Transfers",
        "Native",
        "Snapshot",
        "Decode",
        "Validator",
        "Validated",
    ):
        compile_module(module, PROOFS)
    if executable:
        compile_module("Fuzz", PROOFS)
        leanc = Path(shutil.which(lean)).with_name("leanc")
        subprocess.run([leanc, "-O1", "-o", work / "validate", *objects], check=True)
    with (work / "templates.crs").open("wb") as target:
        run("--run", PROOFS / "Generate.lean", stdout=target)
    generated = (work / "templates.crs").read_text().encode()
    native = generate(work)
    if regenerate:
        (STAGE / "templates.crs").write_bytes(generated)
        (STAGE / "native.crs").write_bytes(native)
        return
    if (
        native != (STAGE / "native.crs").read_text().encode()
        or generated != (STAGE / "templates.crs").read_text().encode()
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
    _, data, _ = assemble(work, Path("tests/script/templates.s"))
    spans = work / "spans.txt"
    check_capture(work, capture, data, spans)
    places = work / "places.txt"
    with places.open("wb") as target:
        subprocess.run(
            [build / "script-test-trace", "tests/script/places.crs"], stdout=target, check=True
        )
    captures = [capture, places]
    api = []
    if interface:
        text = interface.read_bytes()
        if b"\0" in text:
            raise ValueError("interface contains NUL")
        path = work / "interface"
        path.write_bytes(text + b"\0")
        api = [path]
    for i, guest in enumerate(guests):
        path = work / f"guest-{i}.txt"
        with path.open("wb") as target:
            subprocess.run([build / "script-test-trace", guest, *api], stdout=target, check=True)
        captures.append(path)
    run(
        "--run",
        PROOFS / "Check.lean",
        spans,
        data,
        *captures,
        *corrupt_captures(work, capture, data),
    )
    print("Script proofs and generated Crust emitter match")


def fuzz_validator(lean, build, work):
    # Publish only after the proofs, emitter checks and negative fixtures all pass.
    inputs = [
        *sorted(PROOFS.glob("*.lean")),
        PROOFS / "native.s",
        *sorted(STAGE.glob("*.crs")),
        Path("tests/script/templates.s"),
        Path("tests/script/places.crs"),
        build / "script-test-trace",
        Path(__file__),
        Path("tools/script_capture.py"),
        Path("tools/script_templates.py"),
    ]
    digest = hashlib.sha256(subprocess.check_output([lean, "--version"]))
    for path in inputs:
        digest.update(path.name.encode())
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    binary = build / "fuzz" / ("validator-" + digest.hexdigest())
    if not binary.exists():
        proofs = work / "proofs"
        proofs.mkdir()
        check(lean, build, proofs, False, [], None, executable=True)
        (proofs / "validate").replace(binary)
    return binary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lean", default="lean")
    parser.add_argument("--build", type=Path, default=Path("build"))
    parser.add_argument(
        "--regenerate", action="store_true", help="write the generated emitter and exit"
    )
    parser.add_argument(
        "--guest", action="append", type=Path, default=[], help="Also validate this script"
    )
    parser.add_argument("--interface", type=Path, help="Interface for additional scripts")
    args = parser.parse_args()
    if args.interface and not args.guest:
        parser.error("--interface requires --guest")
    if args.regenerate and args.guest:
        parser.error("regeneration does not run the validator")
    args.build.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=args.build) as work:
        check(args.lean, args.build, Path(work), args.regenerate, args.guest, args.interface)


if __name__ == "__main__":
    main()
