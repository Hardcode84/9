# SPDX-License-Identifier: Apache-2.0
"""Run generated Crust cases in isolated processes and check each observation."""

import copy
import hashlib
import os
import re
import signal
import subprocess
import sys
from pathlib import Path

from fuzz_batches import CAPTURES, POSITIVE, combine, discrepancies, state_faults
from run import trap_environment
from source_order import string

ROOT = Path(__file__).resolve().parents[1]
FAST = ("reader", "eval", "jit", "snapshot", "negative", "ownership", "state", "generics")
BACKENDS = ("asm", "c", "llvm", "wasm")
ALL = FAST + BACKENDS + ("proof", "coverage", "mutation")


class Inputs(dict):
    def __init__(self, work, index, sources):
        super().__init__()
        self.work = work
        self.index = index
        self.sources = sources

    def __missing__(self, name):
        path = self.work / f"{self.index}-{name}.crs"
        path.write_text(self.sources[name][0])
        self[name] = path
        return path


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
            from check_script_proof import fuzz_validator

            self.validator = fuzz_validator(options.lean, self.build, work)

    def worker(self, index):
        worker = copy.copy(self)
        worker.work = self.work / f"worker-{index}"
        worker.work.mkdir()
        worker.commands = []
        if "coverage" in self.targets:
            # libgcov records absolute paths. Redirect this process's data to a private tree.
            worker.coverage_root = self.work
        return worker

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
                self.build / "script-abi.o",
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

    def counters(self, paths):
        data = self.work / "jit.gcda"
        data.unlink(missing_ok=True)
        root = getattr(self, "coverage_root", self.work)
        env = {
            **os.environ,
            "GCOV_PREFIX": str(self.work),
            "GCOV_PREFIX_STRIP": str(len(root.parts) - 1),
        }
        for path in paths:
            self.command(
                "coverage.execute",
                [root / "runner"],
                input_data=path.read_bytes(),
                output=b"0\n",
                env=env,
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
            elif phase.startswith(("snapshot.", "state.", "jit.batch.")) and result.stdout:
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

    def native(self, phase, path, target, traps):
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
            self.command(label + ".execute", [binary], env=trap_environment())
            for i in range(traps):
                self.command(
                    label + ".trap",
                    [binary, *(["t"] * (i + 1))],
                    status=-signal.SIGILL,
                    env=trap_environment(),
                )

    def wasm(self, phase, path, traps):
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
                "-mbulk-memory",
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
                "const run=instance.exports.probe;console.log(run(1));"
                "for(let i=0;i<Number(process.argv[2]);i++){"
                "try{run(i+2)}catch(e){if(e instanceof WebAssembly.RuntimeError && /unreachable/i.test(e.message))continue;throw e}"
                "throw Error('missing integer trap '+i)}",
                binary,
                traps,
            ],
            output=b"0\n",
        )

    def state(self, paths, phase="state.execute", error=None):
        self.command(
            phase,
            [
                self.build / "script-test-fuzz",
                paths["state"],
                paths["interface"],
                paths["schedule"],
            ],
            status=int(error is not None),
            output=error or b"",
        )

    def mutation(self, sources, paths):
        for key in ("base", "numeric"):
            self.jit("mutation.control." + key, paths[key])
        self.state(paths, "mutation.control.state")
        detected = []
        path = self.work / "mutant.crs"
        for name, source, code in discrepancies(sources):
            if name == "first-write":
                path.write_text(source)
                self.command(
                    "mutation.snapshot", [self.build / "script-test-fuzz", "--mutant", path]
                )
            self.command(
                "mutation." + name,
                [self.build / "script-test-runner"],
                input_data=source.encode(),
                output=f"{code}\n".encode(),
            )
            detected.append(name)
        for name, source, error in state_faults(sources):
            path.write_text(source)
            self.state({**paths, "state": path}, "mutation." + name, error)

            detected.append(name)
        return detected

    def generic(self, sources, paths):
        tool = self.build / "crust-ownership-generics-test"
        binary = self.work / "generic"
        self.command("generic.compile", [tool, "-o", binary, paths["generic"]])
        self.command("generic.execute", [binary], output=sources["generic"][1].encode())
        for key in ("retired", "loan"):
            self.command(
                "generic." + key, [tool, "--check", paths[key]], status=1, message=sources[key][1]
            )

    def check(self, entry, slot, paths):
        sources = entry["sources"]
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
            elif target == "state":
                self.state(paths)
            elif target == "generics":
                self.generic(sources, paths)
            elif target == "asm":
                self.command(
                    "asm.float",
                    [self.build / "crust0", "-S", "-o", self.work / "float.s", paths["numeric"]],
                    status=1,
                    message="ASM backend requires C or LLVM backend for f32 or f64 values",
                )
            elif target == "mutation":
                entry["mutations"] = self.mutation(sources, paths)
            elif target == "coverage":
                entry["hits"] = self.counters([paths[k] for k in POSITIVE])
            elif target == "proof":
                for key in CAPTURES:
                    capture = self.work / f"case-{slot}-{key}.capture"
                    api = [paths["interface"]] if key == "state" else []
                    capture.write_bytes(
                        self.command(
                            "proof.capture." + key,
                            [self.build / "script-test-trace", paths[key], *api],
                        )
                    )
            elif target in ("snapshot", "eval"):
                for key in POSITIVE:
                    if target == "snapshot":
                        self.command(
                            "snapshot." + key, [self.build / "script-test-fuzz", paths[key]]
                        )
                    else:
                        self.evaluator("eval." + key + ".execute", paths[key])

    def batch(self, entries):
        self.commands = []
        for target in BACKENDS:
            (self.work / f"{target}.crs").unlink(missing_ok=True)
        for old in self.work.glob("case-*.capture"):
            old.unlink()
        paths = []
        for i, entry in enumerate(entries):
            files = Inputs(self.work, i, entry["sources"])
            paths.append(files)
            self.check(entry, i, files)
        if "jit" in self.targets:
            if len(entries) == 1:
                for key in POSITIVE:
                    self.jit(f"jit.{key}.execute", paths[0][key])
            else:
                self.command(
                    "jit.batch.execute",
                    [
                        self.build / "script-test-fuzz",
                        "--batch",
                        *(files[key] for files in paths for key in POSITIVE),
                    ],
                )
        for target in self.targets:
            if target not in BACKENDS:
                continue
            path = self.work / f"{target}.crs"
            path.write_text(combine(entries, target, "mutation" in self.targets))
            if target == "wasm":
                self.wasm(target, path, len(entries))
            else:
                self.native(target, path, target, len(entries))
        if "proof" in self.targets:
            return self.validate(len(entries))
        return [([], 0) for _ in entries]

    def validate(self, count):
        captures = [self.work / f"case-{i}-{key}.capture" for i in range(count) for key in CAPTURES]
        result = self.command(
            "proof.validate",
            [self.validator, *captures],
            env={**os.environ, "LEAN_ABORT_ON_PANIC": "1"},
        )
        rows = [
            line.split()[1:]
            for line in result.decode().splitlines()
            if line.startswith("Templates ")
        ]
        if len(rows) != len(captures):
            raise Failure("proof.validate", "missing template report", str(rows))
        output = []
        for i in range(0, len(rows), len(CAPTURES)):
            group = rows[i : i + len(CAPTURES)]
            output.append(
                (sorted({op for row in group for op in row[1:]}), sum(int(row[0]) for row in group))
            )
        return output
