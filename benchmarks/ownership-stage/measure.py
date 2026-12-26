#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Measure the production union stage through ownership and generics."""

import argparse
import hashlib
import json
import os
import random
import re
import shlex
import statistics
import subprocess
import sys
from pathlib import Path

from compare import MODES, PHASES

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
RAW_FILES = ("layout.crs", "nodes.crs", "lower.crs", "read.crs", "program.crs")
PROVIDER_FILES = (*RAW_FILES, "layout_handles.crs", "passes.crs")
CHECKED_FILES = (
    "layout_checked.crs",
    "lower_checked.crs",
    "read_checked.crs",
    "passes_checked.crs",
)


class Experiment:
    def __init__(self, output):
        self.output = output
        self.commands = []
        self.hashes = {}

    def run(self, command, expected=0):
        command = list(map(str, command))
        self.commands.append(command)
        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=300)
        if result.returncode != expected:
            raise RuntimeError(f"{command}\n{result.stdout}{result.stderr}")
        return result

    def capture(self, path):
        path = Path(path).resolve()
        target = self.output / "inputs" / path.relative_to(ROOT)
        target.parent.mkdir(parents=True, exist_ok=True)
        data = path.read_bytes()
        if target.exists() and target.read_bytes() != data:
            raise RuntimeError(f"input changed during the experiment: {path}")
        target.write_bytes(data)
        self.hashes[str(path.relative_to(ROOT))] = hashlib.sha256(target.read_bytes()).hexdigest()
        return target

    def write(self, name, text):
        path = self.output / name
        path.write_text(text)
        return path

    def declarations(self, path):
        saved = self.capture(path)
        data = saved.read_bytes()
        result = self.run([ROOT / "build/crust", HERE / "inspect.crs", saved])
        declarations = []
        for line in result.stdout.splitlines():
            function, begin, body, end, opaque, name = line.split()
            is_function = bool(int(function))
            begin, body, end = map(int, (begin, body, end))
            declarations.append(
                {
                    "function": is_function,
                    "name": name,
                    "opaque": bool(int(opaque)),
                    "text": data[begin:end].decode(),
                    "header": data[begin:body].decode().strip(),
                    "body_lines": len(data[body:end].splitlines()) if is_function else 0,
                    "path": str(path.relative_to(ROOT)),
                }
            )
        return declarations


def opaque(declaration):
    return declaration["text"] + (" opaque;" if declaration["opaque"] else "")


def external(declaration):
    return f'extern {declaration["header"]} = "{declaration["name"]}";'


def prepare(experiment, sources, raw_stage):
    dependencies, target, exports = [], [], {}
    dependency_paths = []
    for path in sources:
        if path.parent == ROOT / "stages/union" and path.name in (
            "layout_handles.crs",
            "passes.crs",
            *CHECKED_FILES,
        ):
            continue
        selected = (
            raw_stage / path.name
            if path.parent == ROOT / "stages/union" and path.name in RAW_FILES
            else path
        )
        declarations = experiment.declarations(selected)
        if path.parent == ROOT / "stages/union":
            target.extend(declarations)
            continue
        dependency_paths.append(experiment.output / "inputs" / path.relative_to(ROOT))
        for declaration in declarations:
            if declaration["function"]:
                exports[declaration["name"]] = external(declaration)
            else:
                dependencies.append(declaration)
    experiment.write("imports.crs", "\n".join(exports.values()))
    (entry,) = (d for d in target if d["function"] and d["name"] == "union_program")
    experiment.write("raw-api.crs", external(entry))
    raw = "\n".join(d["text"] for d in dependencies + target)
    port = "\n".join(opaque(d) for d in dependencies + target)
    experiment.write("raw.crs", raw)
    experiment.write("opaque.crs", port)
    experiment.write(
        "unannotated.crs",
        "\n".join([opaque(d) for d in dependencies] + [d["text"] for d in target]),
    )
    experiment.write(
        "main-imports.crs",
        "\n".join(d["text"] for d in dependencies if not d["name"].startswith("CRUST_ABI_")),
    )
    lookup = "crust_map_get(&stage->layouts,decl as usize) as *SuLayout"
    assert port.count(lookup) == 1
    helper = "\nfn su_cache_get!(Value)(cache:*CrustMap,key:usize)->*Value { return crust_map_get(cache,key) as *Value; }\n"
    generic = (
        port.replace(lookup, "su_cache_get!(SuLayout)(&stage->layouts,decl as usize)") + helper
    )
    experiment.write("generic.crs", generic)
    experiment.write(
        "generic-raw.crs",
        raw.replace(lookup, "su_cache_get!(SuLayout)(&stage->layouts,decl as usize)") + helper,
    )
    function = next(d["text"] for d in target if d["name"] == "su_layout_record")
    borrowed = function.replace("fn su_layout_record(", "fn probe_layout_record(")
    for before, after in (
        ("stage:*SuStage", "stage:mut SuStage"),
        ("decl:*CrustDecl", "decl:read CrustDecl"),
        ("stage->", "stage."),
        ("decl->", "decl."),
        ("decl as usize", "&decl as usize"),
        ("layout->declaration=decl", "layout->declaration=&decl"),
    ):
        borrowed = borrowed.replace(before, after)
    for name in ("su_error", "su_alloc", "su_layout_variants", "su_layout_fields", "su_round"):
        borrowed = borrowed.replace(name + "(stage,", name + "(&stage,")
    experiment.write("borrow.crs", port + "\n" + borrowed)
    experiment.write(
        "field.crs",
        port + "\nfn probe_serial(stage:read SuStage)->usize { return stage.serial; }\n",
    )
    experiment.write(
        "foreign.crs",
        port
        + "\nfn probe_foreign() -> unit { var callback: fn(*u8) -> unit = crust0_host_free; }\n",
    )
    provider = "\n".join(
        experiment.capture(ROOT / "stages/union" / name).read_text() for name in PROVIDER_FILES
    )
    checked = "\n".join(
        experiment.capture(ROOT / "stages/union" / name).read_text() for name in CHECKED_FILES
    )
    candidate = port
    for declaration in target:
        if declaration["path"] in {str((raw_stage / name).relative_to(ROOT)) for name in RAW_FILES}:
            candidate = candidate.replace(declaration["text"], "")
    experiment.write("arena.crs", candidate + "\n" + provider)
    experiment.write("arena-checked.crs", checked)
    return dependencies, target, dependency_paths, exports


def compile_driver(experiment):
    clock = experiment.output / "clock.o"
    experiment.run(
        [
            "gcc",
            "-std=c99",
            "-pedantic-errors",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-O2",
            "-c",
            experiment.capture(ROOT / "benchmarks/ownership/clock_linux_x64.c"),
            "-o",
            clock,
        ]
    )
    driver = experiment.output / "driver"
    # Resolve relative imports and the bootstrap compiler from the same snapshot.
    for folder in ("api", "stages", "lib/ir", "lib/syscall"):
        for path in sorted((ROOT / folder).rglob("*.crs")):
            experiment.capture(path)
    experiment.capture(HERE / "driver.crs")
    manifest = experiment.capture(HERE / "driver-package.crs")
    experiment.run(
        [
            "python3",
            ROOT / "tests/prepare.py",
            "--build",
            ROOT / "build",
            "--compile-package",
            manifest,
            "--output",
            driver,
            "--cflags=-O2",
            "--ldflags=" + shlex.join([str(clock), "build/libcrust0.a", "build/libcrust0_host.a"]),
        ]
    )
    return driver


def probe(experiment, driver, source, selected="*", mode="checked", expected=0, client=None):
    return experiment.run(
        [
            driver,
            mode,
            selected,
            experiment.output / f"{source}.crs",
            experiment.output / f"{source}.c",
            experiment.output / f"{source}.rsp",
            experiment.output / "imports.crs",
            *([experiment.output / client] if client else []),
        ],
        expected,
    )


def compile_mode(experiment, driver, mode):
    result = probe(
        experiment,
        driver,
        mode,
        mode=MODES[mode],
        client="arena-checked.crs" if mode == "arena" else None,
    )
    return dict(zip(PHASES, map(int, result.stdout.split()), strict=True))


def compile_object(experiment, name, flags):
    work = experiment.output
    experiment.run(
        [
            "gcc",
            "-std=c99",
            "-pedantic-errors",
            *flags,
            "-c",
            work / f"{name}.c",
            "-o",
            work / f"{name}.input.o",
        ]
    )
    result = work / f"{name}.o"
    experiment.run(["objcopy", f"@{work / (name + '.rsp')}", work / f"{name}.input.o", result])
    return result


def native_checks(experiment, dependency_paths, exports, corpus):
    work = experiment.output
    flags = ["-O2", "-fsanitize=address,undefined", "-fno-sanitize-recover=all", "-fno-pie"]
    dependencies = work / "dependencies.o"
    experiment.run(
        [
            ROOT / "build/crust-c",
            "--library",
            "--object",
            "-o",
            dependencies,
            *dependency_paths,
            *[arg for name in exports for arg in ("--export", name)],
            *[arg for flag in flags for arg in ("--cflag", flag)],
        ]
    )
    main = experiment.capture(HERE / "main.crs")
    callers = {}
    for variant, api, arguments in (
        ("raw", work / "raw-api.crs", "request"),
        ("arena", experiment.capture(ROOT / "stages/union/api.crs"), "request, c_backend_build"),
    ):
        entry = experiment.write(
            f"{variant}-entry.crs",
            f"fn benchmark_union(request: *CrustBuild) -> i32 {{ return union_program({arguments}); }}\n",
        )
        callers[variant] = work / f"{variant}-main.o"
        experiment.run(
            [
                ROOT / "build/crust-c",
                "--object",
                "-o",
                callers[variant],
                work / "main-imports.crs",
                work / "imports.crs",
                api,
                entry,
                main,
                *[arg for flag in flags for arg in ("--cflag", flag)],
            ]
        )
    runtime = experiment.write("runtime.crs", corpus.RUNTIME)
    artifacts = []
    for name in MODES:
        obj = compile_object(experiment, name, flags)
        compiler = work / f"{name}-union"
        experiment.run(
            [
                "gcc",
                *flags,
                "-no-pie",
                callers["arena" if name == "arena" else "raw"],
                obj,
                dependencies,
                ROOT / "build/libcrust0.a",
                ROOT / "build/libcrust0_host.a",
                "-o",
                compiler,
            ]
        )
        c_output, symbols = work / f"{name}-target.c", work / f"{name}-target.rsp"
        experiment.run(
            [
                compiler,
                "--emit",
                "-o",
                c_output,
                "--symbols",
                symbols,
                "--export",
                "verify",
                runtime,
            ]
        )
        names = symbols.read_bytes()
        assert b'=verify"' in names, (name, "missing verify export")
        artifacts.append((c_output.read_bytes(), names))
        obj = compile_object(experiment, name + "-target", flags)
        binary = work / f"{name}-target"
        experiment.run(["gcc", *flags, "-no-pie", obj, "-o", binary])
        experiment.run([binary])
        for case, (text, diagnostic) in corpus.REJECT.items():
            path = experiment.write(f"reject-{case}.crs", text)
            result = experiment.run([compiler, "--check", path], expected=1)
            assert diagnostic in result.stderr, (case, result.stderr)
    assert all(
        artifact == artifacts[0] for artifact in artifacts
    ), "stage transformation changed target output"
    return {
        "sanitizers": "address,undefined",
        "target_bytes_equal": True,
        "runtime_cases": len(artifacts),
        "rejections_per_compiler": len(corpus.REJECT),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--raw-stage",
        type=Path,
        required=True,
        help="directory with preserved raw layout, nodes, lower, read and program .crs files under build/",
    )
    parser.add_argument("--rounds", type=int, default=7)
    parser.add_argument("--cpu", type=int, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    if output.exists() or not output.is_relative_to(ROOT / "build") or args.rounds < 3:
        parser.error("use a new directory under build/ and at least three rounds")
    raw_stage = args.raw_stage.resolve()
    if not raw_stage.is_relative_to(ROOT / "build") or not all(
        (raw_stage / name).is_file() for name in RAW_FILES
    ):
        parser.error("raw control must contain all five raw implementation files under build/")
    os.sched_setaffinity(0, {args.cpu})
    output.mkdir(parents=True)
    sys.path.insert(0, str(ROOT / "tests"))
    import prepare as packages
    import union as corpus

    experiment = Experiment(output)
    for path in (
        HERE / "inspect.crs",
        HERE / "compare.py",
        Path(__file__),
        ROOT / "tests/union.py",
        ROOT / "tests/prepare.py",
    ):
        experiment.capture(path)
    dependencies, target, paths, exports = prepare(
        experiment, packages.sources(ROOT / "build", "union/package.crs"), raw_stage
    )
    driver = compile_driver(experiment)
    for mode in MODES:
        compile_mode(experiment, driver, mode)
    attempts = {}
    for name, selected, expected in (
        ("raw", "*", "persistent pointers require"),
        ("unannotated", "*", "persistent pointers require"),
        ("borrow", "probe_layout_record", "pointer argument requires a declared domain interface"),
        ("field", "probe_serial", "opaque fields are private to the trusted implementation"),
        ("foreign", "*", "unsafe functions can only be called directly"),
    ):
        result = probe(experiment, driver, name, selected, expected=1)
        assert expected in result.stderr, result.stderr
        attempts[name] = result.stderr
    functions = [d for d in target if d["function"]]
    rejected = {}
    for declaration in functions:
        result = probe(experiment, driver, "opaque", declaration["name"], expected=1)
        rejected[declaration["name"]] = result.stderr
    checked_source = (output / "arena-checked.crs").read_text()
    checked_rejections = {}
    for name, source, diagnostic in (
        (
            "reader-private-state",
            checked_source.replace(
                "var sum: SuSum = su_reader_union", "reader.reader;var sum: SuSum = su_reader_union"
            ),
            "opaque fields",
        ),
        (
            "reader-shared-builder",
            checked_source.replace("mut sum, read name", "read sum, read name"),
            "borrow mode",
        ),
        (
            "passes-shared-cursor",
            checked_source.replace("su_sums_advance(mut sums)", "su_sums_advance(read sums)"),
            "borrow mode",
        ),
        (
            "driver-private-state",
            checked_source.replace(
                "var index: usize = 0usize;", "driver.cli;var index: usize = 0usize;"
            ),
            "opaque fields",
        ),
        (
            "shared-branch-chain",
            checked_source.replace("mut chain,", "read chain,"),
            "borrow mode",
        ),
        (
            "coverage-private-representation",
            checked_source.replace(
                "var count: usize = 0usize;", "cursor.seen;var count: usize = 0usize;", 1
            ),
            "opaque fields",
        ),
        (
            "shared-arm-cursor",
            checked_source.replace(
                "su_match_name_next(mut cursor)", "su_match_name_next(read cursor)"
            ),
            "borrow mode",
        ),
        (
            "shared-statement-cursor",
            checked_source.replace(
                "su_statement_advance(mut cursor)", "su_statement_advance(read cursor)"
            ),
            "borrow mode",
        ),
        (
            "builder-private-representation",
            checked_source.replace(
                "var name: SuName =", "destination.pointer;var name: SuName =", 1
            ),
            "opaque fields",
        ),
        (
            "builder-borrowed-drop",
            checked_source.replace("var name: SuName =", "drop destination;var name: SuName =", 1),
            "borrowed value",
        ),
        (
            "inactive-layout",
            checked_source.replace(
                "if value.kind != SU_LAYOUT_VALUE", "if value.kind != SU_LAYOUT_ERROR", 1
            ),
            "conditional field requires proof of its active tag",
        ),
        (
            "private-representation",
            checked_source.replace(
                "var data: SuLayoutData = su_handle_load(read layout);",
                "layout.pointer;var data: SuLayoutData = su_handle_load(read layout);",
            ),
            "opaque fields",
        ),
        (
            "borrowed-drop",
            checked_source.replace(
                "var data: SuLayoutData = su_handle_load(read layout);",
                "drop layout;var data: SuLayoutData = su_handle_load(read layout);",
            ),
            "borrowed value",
        ),
        (
            "read-authority",
            checked_source.replace("access(edit, CompilerArena)", "access(read, CompilerArena)"),
            "stronger domain authority",
        ),
    ):
        assert source != checked_source, name
        path = f"arena-reject-{name}.crs"
        experiment.write(path, source)
        result = probe(experiment, driver, "arena", client=path, expected=1)
        assert diagnostic in result.stderr, (name, result.stderr)
        checked_rejections[name] = result.stderr
    validation = native_checks(experiment, paths, exports, corpus)
    validated = {
        path: path.read_bytes()
        for mode in MODES
        for path in (output / f"{mode}.c", output / f"{mode}.rsp")
    }
    rng = random.Random(0)
    samples = []
    for _ in range(args.rounds):
        modes = list(MODES)
        rng.shuffle(modes)
        samples.append({mode: compile_mode(experiment, driver, mode) for mode in modes})
        for path, data in validated.items():
            assert path.read_bytes() == data, f"timed output differs from validated output: {path}"
    union = output / "inputs/stages/union"
    report = {
        "status": "production union algorithms checked; arena, reader, AST, native driver and type adapters retain explicit trust",
        "scope": "union stage; raw reader and C backend dependencies behind native interfaces",
        "cpu": args.cpu,
        "attempts": attempts,
        "body_rejections": rejected,
        "checked_client_rejections": checked_rejections,
        "raw_interface_probe_burden": {
            "functions": len(functions),
            "trusted_functions": len(rejected),
            "function_lines": sum(d["body_lines"] for d in functions),
            "trusted_function_lines": sum(
                d["body_lines"] for d in functions if d["name"] in rejected
            ),
            "opaque_records": sum(d["opaque"] for d in target),
            "opaque_dependency_records": sum(d["opaque"] for d in dependencies),
            "borrow_parameters": 2,
            "generic_parameters": 1,
            "generic_applications": 1,
            "restructuring": "one typed cache helper; borrow probe keeps layout control flow",
            "client_budget_comparison": "tutorial client budgets exclude providers; no compiler-stage budget exists",
        },
        "samples": samples,
        "checked_generic_frontend_ns": statistics.median(sum(s["arena"].values()) for s in samples),
        "production_port": {
            "checked_functions": sum(
                line.startswith("fn ") for line in checked_source.splitlines()
            ),
            "checked_source_lines": len(checked_source.splitlines()),
            "provider_source_lines": sum(
                len((union / name).read_text().splitlines()) for name in PROVIDER_FILES
            ),
            "raw_functions_outside_provider": sum(
                d["function"]
                for d in target
                if d["path"]
                not in {str((raw_stage / name).relative_to(ROOT)) for name in RAW_FILES}
            ),
            "dependency_source_lines": sum(len(path.read_text().splitlines()) for path in paths),
            "model_source_lines": len((union / "model.crs").read_text().splitlines()),
            "checked_borrow_parameters": len(re.findall(r":\s*(?:read|mut)\b", checked_source)),
            "checked_effect_annotations": checked_source.count("access("),
            "provider_functions": sum(
                line.startswith("fn ")
                for name in PROVIDER_FILES
                for line in (union / name).read_text().splitlines()
            ),
            "boundary": "arena and map storage, AST reads and writes, cursor representation, reader atoms, type adapters, native ABI and IO; model initialization remains raw",
            "restructuring": "retained variant-name map; checked grammar, pass ordering and lowering; nullable scoped handles and mutable cursors; publication requires an error-free context",
        },
        "phase_median_ns": {
            mode: {phase: statistics.median(s[mode][phase] for s in samples) for phase in PHASES}
            for mode in MODES
        },
        "checked_production_frontend_ratio": statistics.median(
            sum(s["arena"].values()) / sum(s["raw"].values()) for s in samples
        ),
        "cost_scope": "fresh native process; read/copy and root trust selection, checks, emission timed separately; initialization, naming, teardown, file IO, GCC and linking excluded; opaque is a trust-only control",
        "control_frontend_ratio": statistics.median(
            sum(s["opaque"].values()) / sum(s["raw"].values()) for s in samples
        ),
        "generic_trust_only_frontend_ratio": statistics.median(
            sum(s["generic"].values()) / sum(s["raw"].values()) for s in samples
        ),
        "standalone_generic_frontend_ratio": statistics.median(
            sum(s["generic-raw"].values()) / sum(s["raw"].values()) for s in samples
        ),
        "validation": validation,
        "commands": experiment.commands,
        "sha256": experiment.hashes,
    }
    ratios = [sum(s["opaque"].values()) / sum(s["raw"].values()) for s in samples]
    estimates = sorted(statistics.median(rng.choices(ratios, k=len(ratios))) for _ in range(2000))
    report["control_ratio_bootstrap_95"] = [estimates[50], estimates[1949]]
    report["toolchain"] = experiment.run(["gcc", "--version"]).stdout
    report["binary_sha256"] = {
        str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in (
            driver,
            ROOT / "build/crust",
            ROOT / "build/crust-c",
            ROOT / "build/libcrust0.a",
            ROOT / "build/libcrust0_host.a",
        )
    }
    experiment.write("report.json", json.dumps(report, indent=2) + "\n")
    print(report["status"])
    print(json.dumps(report["production_port"], indent=2))
    print(f"Report: {output / 'report.json'}")


if __name__ == "__main__":
    main()
