# SPDX-License-Identifier: Apache-2.0
"""Run generated Crust cases in isolated processes and check each observation."""

import hashlib
import os
import re
import signal
import subprocess
import sys
from pathlib import Path

from run import trap_environment
from source_order import string

ROOT = Path(__file__).resolve().parents[1]
FAST = ("reader", "eval", "jit", "snapshot", "negative", "ownership")
BACKENDS = ("asm", "c", "llvm", "wasm")
ALL = FAST + BACKENDS + ("proof", "coverage")


class Failure(Exception):
    def __init__(self, phase, kind, detail):
        self.signature = (phase, kind)
        super().__init__(f"{phase} {kind}\n{detail}")


class Targets:
    def __init__(self, options, work):
        self.build = options.build.resolve()
        self.work = work
        self.targets = options.targets
        self.timeout = options.timeout
        self.commands = []
        if set(self.targets) & {"llvm", "wasm"}:
            llvm = options.llvm
            if llvm is None:
                llvm = Path(
                    subprocess.check_output(
                        [sys.executable, "tools/fetch_llvm.py", "release", "--locked"], text=True
                    ).strip()
                )
            self.bin = llvm.resolve() / "bin"
        if "coverage" in self.targets:
            self.instrument()
        if "proof" in self.targets:
            sys.path.insert(0, str(ROOT / "tools"))
            from check_script_proof import check

            self.lean = options.lean
            self.proofs = work / "proofs"
            self.proofs.mkdir()
            check(self.lean, self.build, self.proofs, False, [], None)

    def instrument(self):
        # Instrument the stage translation unit only. Keep counters private to this campaign.
        obj = self.work / "jit.o"
        mapped = self.work / "mapped.o"
        source = self.build / "script-stage.c"
        self.command(
            "coverage.compile",
            [
                "gcc",
                "--coverage",
                "-O0",
                "-std=c99",
                "-pedantic-errors",
                "-fPIC",
                "-c",
                source,
                "-o",
                obj,
            ],
        )
        self.command(
            "coverage.symbols", ["objcopy", f"@{self.build}/script-stage.symbols", obj, mapped]
        )
        self.command(
            "coverage.link",
            [
                "gcc",
                "-O2",
                "-Iinclude",
                "-Istages/script",
                "-std=c99",
                "-pedantic-errors",
                "tests/script/runner.c",
                mapped,
                self.build / "libcrust0.a",
                "-lgcov",
                "-latomic",
                "-lm",
                "-pthread",
                "-o",
                self.work / "runner",
            ],
        )
        compiler = self.command("coverage.version", ["gcc", "-dumpfullversion"])
        self.layout = hashlib.sha256(compiler + source.read_bytes()).hexdigest()[:16]

    def counters(self, path):
        data = self.work / "jit.gcda"
        data.unlink(missing_ok=True)
        self.command(
            "coverage.execute", [self.work / "runner"], input_data=path.read_bytes(), output=b"0\n"
        )
        dump = self.command(
            "coverage.read", ["gcov-dump", "-l", data], env={**os.environ, "LC_ALL": "C"}
        )
        counts = b" ".join(re.findall(rb": +\d+: ([ 0-9]+)$", dump, re.M)).split()
        total = sum(map(int, re.findall(rb"COUNTERS arcs (\d+) counts", dump)))
        if not counts or len(counts) != total:
            raise Failure(
                "coverage.read", "invalid counter data", f"{len(counts)} counts for {total} arcs"
            )
        # A hit count in [2^k, 2^(k+1)) has one stable bucket.
        return [f"{i}/{int(v).bit_length()}" for i, v in enumerate(counts) if v != b"0"]

    def command(self, phase, args, *, input_data=None, status=0, message="", output=None, env=None):
        command = list(map(str, args))
        self.commands.append(command)
        try:
            result = subprocess.run(
                command,
                input=input_data,
                capture_output=True,
                env=env,
                timeout=self.timeout,
                cwd=ROOT,
            )
        except subprocess.TimeoutExpired as e:
            raise Failure(phase, "timeout", str(e)) from e
        code = result.returncode
        err = result.stderr.decode(errors="replace")
        detail = f"expected exit {status} {message!r}, got {code}\n{err}\n{result.stdout[-1600:]!r}"
        if output is not None:
            detail = f"expected stdout {output!r}, " + detail
        if code != status:
            if code < 0:
                kind = f"signal {-code}"
            elif status:
                kind = "unexpected success" if code == 0 else f"unexpected exit {code}"
            elif phase == "proof.validate":
                reason = err.partition(".capture: ")[2]
                kind = re.sub(r" at [0-9]+", "", reason.strip()) or f"exit {code}"
            elif phase.startswith(("jit.", "coverage.")) and err.startswith("at "):
                kind = re.sub(r"^at [0-9]+: ", "", err.strip())
            elif phase.startswith("snapshot.") and result.stdout:
                kind = result.stdout.decode(errors="replace").strip()
            elif phase.endswith(".execute") and not err:
                kind = "wrong result"
            else:
                kind = f"exit {code}"
            raise Failure(phase, kind, detail)
        if message and message not in err:
            raise Failure(phase, f"missing diagnostic {message!r}", detail)
        if output is not None and result.stdout != output:
            raise Failure(phase, "wrong result", detail)
        return result.stdout

    def evaluator(self, phase, path, trap=False):
        root = self.work / "root.crs"
        root.write_text(f"host_source(run,{string(path)});return main((*run).argc,(*run).argv);\n")
        self.command(
            phase,
            [self.build / "crust", root],
            status=-signal.SIGABRT if trap else 0,
            message="required execution trap" if trap else "",
            env=trap_environment(),
        )

    def jit(self, phase, path, diagnostic=""):
        return self.command(
            phase,
            [self.build / "script-test-runner"],
            input_data=path.read_bytes(),
            status=int(bool(diagnostic)),
            message=diagnostic,
            output=b"" if diagnostic else b"0\n",
        )

    def native(self, phase, path, target, trap=False):
        obj = self.work / "test.o"
        binary = self.work / "test"
        levels = (0, 2) if target != "asm" else (None,)
        if target == "llvm":
            ir = self.work / "module.ll"
            symbols = self.work / "symbols"
            self.command(
                phase + ".emit",
                [
                    self.build / "llvm-test-driver",
                    "raw",
                    "--emit",
                    "-o",
                    ir,
                    "--symbols",
                    symbols,
                    path,
                ],
            )
            self.command(
                phase + ".verify", [self.bin / "llvm-as", ir, "-o", self.work / "module.bc"]
            )
        for level in levels:
            label = phase if level is None else f"{phase}.O{level}"
            if target == "llvm":
                raw = self.work / "raw.o"
                self.command(
                    label + ".compile",
                    [
                        self.bin / "clang",
                        "--no-default-config",
                        "-x",
                        "ir",
                        f"-O{level}",
                        "-c",
                        ir,
                        "-o",
                        raw,
                    ],
                )
                self.command(label + ".symbols", ["objcopy", f"@{symbols}", raw, obj])
            elif target == "asm":
                asm = self.work / "module.s"
                self.command(label + ".emit", [self.build / "crust0", "-S", "-o", asm, path])
                self.command(label + ".assemble", ["as", "--64", asm, "-o", obj])
            else:
                self.command(
                    label + ".compile",
                    [self.build / "crust-c", "--object", "-o", obj, f"--cflag=-O{level}", path],
                )
            self.command(
                label + ".link",
                ["cc", "-no-pie", obj, self.build / "libcrust0_host.a", "-o", binary],
            )
            self.command(
                label + ".execute",
                [binary],
                status=-signal.SIGILL if trap else 0,
                env=trap_environment(),
            )

    def wasm(self, phase, path):
        ir = self.work / "wasm.ll"
        binary = self.work / "probe.wasm"
        self.command(
            phase + ".emit",
            [
                self.build / "crust",
                "tests/llvm_wasm32.crs",
                "--library",
                "--emit",
                "--export=probe",
                "-o",
                ir,
                path,
            ],
        )
        self.command(
            phase + ".compile",
            [
                self.bin / "clang",
                "--no-default-config",
                "--target=wasm32-unknown-unknown",
                "-ffreestanding",
                "-nostdlib",
                "-O2",
                "-Werror",
                "-Wl,--no-entry",
                "-Wl,--export=probe",
                ir,
                "-o",
                binary,
            ],
        )
        self.command(
            phase + ".execute",
            [
                "bun",
                "-e",
                "const {instance}=await WebAssembly.instantiate(await Bun.file(process.argv[1]).arrayBuffer());"
                "console.log(instance.exports.probe())",
                binary,
            ],
            output=b"0\n",
        )

    def check(self, sources, slot=0):
        self.commands = []
        paths = {}
        for name, (text, _) in sources.items():
            paths[name] = self.work / f"{name}.crs"
            paths[name].write_text(text)
        for target in self.targets:
            if target == "reader":
                self.command(
                    "reader.compare",
                    [
                        self.build / "reader-tests/reader-test",
                        *(paths[k] for k in ("base", "alternate", "reject", "trap", "edited")),
                    ],
                )
            elif target == "ownership":
                for key in ("owned", "conflict"):
                    self.command(
                        f"ownership.{key}",
                        [self.build / "crust-ownership-test", "--check", paths[key]],
                        status=int(key == "conflict"),
                        message=sources[key][1],
                    )
            elif target == "negative":
                diag = sources["reject"][1]
                for compiler in ("crust0", "crust-c"):
                    self.command(
                        compiler + ".reject",
                        [self.build / compiler, "--check", paths["reject"]],
                        status=1,
                        message=diag,
                    )
                self.jit("jit.reject", paths["reject"], diag)
                self.jit("jit.trap", paths["trap"], sources["trap"][1])
                self.evaluator("eval.trap", paths["trap"], True)
            elif target == "coverage":
                self.hits = self.counters(paths["base"])
            elif target == "proof":
                capture = self.work / f"case-{slot}.capture"
                capture.write_bytes(
                    self.command("proof.capture", [self.build / "script-test-trace", paths["base"]])
                )
            else:
                for key in ("base", "alternate"):
                    path = paths[key]
                    phase = f"{target}.{key}"
                    if target == "jit":
                        self.jit(phase + ".execute", path)
                    elif target == "snapshot":
                        self.command(phase, [self.build / "script-test-fuzz", path])
                    elif target == "eval":
                        self.evaluator(phase + ".execute", path)
                    elif target == "wasm":
                        self.wasm(phase, path)
                    else:
                        self.native(phase, path, target)
                if target in ("asm", "c", "llvm"):
                    self.native(target + ".trap", paths["trap"], target, True)

    def validate(self, count):
        captures = [self.work / f"case-{i}.capture" for i in range(count)]
        result = self.command(
            "proof.validate",
            [
                self.lean,
                "-DwarningAsError=true",
                "--run",
                "proofs/script/Check.lean",
                "fuzz",
                *captures,
            ],
            env={**os.environ, "LEAN_PATH": str(self.proofs), "LEAN_ABORT_ON_PANIC": "1"},
        )
        rows = [
            line.split()[1:]
            for line in result.decode().splitlines()
            if line.startswith("Templates ")
        ]
        if len(rows) != count:
            raise Failure("proof.validate", "missing template report", str(rows))
        return rows
