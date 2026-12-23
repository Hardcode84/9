# SPDX-License-Identifier: Apache-2.0
"""Link the CrVim WebAssembly module and assemble the static site."""

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ("index.html", "mark.svg", "style.css", "app.js", "editor.js")


def main():
    directory = subprocess.check_output(
        [sys.executable, ROOT / "tools/fetch_llvm.py", "release", "--locked"], text=True
    ).strip()
    tools = Path(directory) / "bin"
    build = ROOT / "build"
    site = build / "crvim-web"
    site.mkdir(exist_ok=True)
    for entry in site.iterdir():
        if entry.is_symlink() or not entry.is_file() or entry.name not in (*ASSETS, "crvim.wasm"):
            raise SystemExit(f"Unexpected file in site output directory: {entry}")
    with tempfile.TemporaryDirectory(dir=build) as temp:
        wasm = Path(temp) / "crvim.wasm"
        subprocess.run(
            [
                tools / "clang",
                "--no-default-config",
                "--target=wasm32-unknown-unknown",
                "-Werror",
                "-mbulk-memory",
                "-O2",
                "-nostdlib",
                "-Wl,--no-entry,--export-dynamic,--export=__heap_base,--import-undefined",
                "-Wl,--stack-first,-z,stack-size=2097152,--strip-all",
                build / "crvim.ll",
                "-o",
                wasm,
            ],
            check=True,
        )
        for asset in ASSETS:
            shutil.copyfile(ROOT / "examples/vim/web" / asset, site / asset)
        wasm.replace(site / wasm.name)
    print("Static site ready in build/crvim-web")


if __name__ == "__main__":
    main()
