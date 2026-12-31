# SPDX-License-Identifier: Apache-2.0
"""Time the embedded exchange example on Linux in a private stage tree."""

import argparse
import hashlib
import json
import os
import shutil
import statistics
import subprocess
from pathlib import Path

CLOCK = r"""
record StampTime { sec: u64; ns: u64; }
extern fn profile_clock_now(id: i32, time: *StampTime) -> i32 = "clock_gettime";
fn profile_stamp_ns(name: *u8) -> unit {
    var t: StampTime = uninit;
    if profile_clock_now(1i32, &t) != 0i32 { trap; }
    c_driver_stderr(name);
    c_driver_stderr(" ");
    c_driver_print_number(t.sec * 1000000000u64 + t.ns);
    c_driver_stderr("\n");
}
"""


def stamp(name):
    return f'profile_stamp_ns("{name}");\n'


def instrument(root):
    (root / "build").mkdir(parents=True)
    for name in ("api", "stages", "lib", "examples/shader/embedded", "tests/vulkan"):
        shutil.copytree(name, root / name)

    def replace(file, anchor, code):
        path = root / "stages" / file
        source = path.read_text()
        if source.count(anchor) != 1:
            raise ValueError(f"{path}: expected a single occurrence of {anchor!r}")
        path.write_text(source.replace(anchor, code))

    build = "shader/embed/build.crs"
    provider = "shader/embed/provider.crs"
    for file, anchor, marker in [
        (build, "fn embed_prepare(", CLOCK),
        (build, "var host: CrustContext", stamp("start")),
        (build, "var selected: bool = false", stamp("host-select")),
        (
            build,
            "crust_context_destroy(&device);",
            r"""
            c_driver_stderr("arena-bytes ");
            c_driver_print_number((ctx -> arena.bytes_reserved + device.arena.bytes_reserved
                + driver -> stage -> status.context -> arena.bytes_reserved) as u64);
            c_driver_stderr("\n");
        """,
        ),
        (build, "ll_destroy(&stage.llvm);", stamp("device-tools")),
        (provider, "var set: *RootSet", stamp("provider-prepare")),
        (provider, "return root_build(p -> backend, set,", stamp("provider-select")),
        (
            build,
            "c_stage_destroy(&stage);",
            r"""
            c_driver_stderr("arena-bytes ");
            c_driver_print_number((host.arena.bytes_reserved
                + support.arena.bytes_reserved) as u64);
            c_driver_stderr("\n");
        """,
        ),
    ]:
        replace(file, anchor, marker + anchor)
    replace(
        build,
        "return os_lower(&p -> ownership) && os_verify(&p -> ownership) && embed_host_roots(p);",
        "if !os_lower(&p -> ownership) || !os_verify(&p -> ownership) {return false;}"
        + stamp("host-prepare")
        + "return embed_host_roots(p);",
    )
    replace(
        build,
        "&& sp_check(&stage) && sp_emit(",
        "&& sp_check(&stage);" + stamp("device-select-check") + "ok = ok && sp_emit(",
    )
    replace(
        build,
        "&& sp_emit(&stage) && sp_tools(",
        "&& sp_emit(&stage);" + stamp("device-emit") + "ok = ok && sp_tools(",
    )
    native = "selection/native.crs"

    def c_stamp(phase):
        return (
            "if entry == null(*CrustDecl) {"
            + stamp("provider-" + phase)
            + "} else {"
            + stamp("host-" + phase)
            + "}"
        )

    for file, finish in [
        ("selection/c.crs", "var status: i32 = c_finish_emission(&driver, ok);"),
        (native, "var status: i32 = llvm_finish(&llvm, &driver.driver, valid, root_clang);"),
    ]:
        replace(file, finish, c_stamp("emit") + finish + c_stamp("tools"))
    marker = "var args: **u8 = driver -> command;"
    replace(
        native,
        marker,
        "var entry:*CrustDecl=(driver as *RootDriver) -> assembly -> entry;"
        + c_stamp("emit")
        + marker,
    )
    marker = "c_stage_destroy(&stage);"
    replace(native, marker, c_stamp("tools") + marker)


def sample(command, output, module, mixed):
    proc = subprocess.run(command, capture_output=True)
    if proc.returncode:
        raise RuntimeError(proc.stderr.decode())
    row = {}
    last = None
    for line in proc.stderr.decode().splitlines():
        key, value = line.split()
        if key == "arena-bytes":
            row[key] = max(row.get(key, 0), int(value))
        else:
            if key != "start":
                row[key] = row.get(key, 0) + (int(value) - last) / 1e6
            last = int(value)
    expected = b"Vulkan result and status match\n" * (2 if mixed else 0) + b"\n"
    if subprocess.check_output([output]) != expected or output.read_bytes().count(module) != int(
        mixed
    ):
        raise RuntimeError("incorrect dispatch, cleanup or embedded module")
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--rounds", type=int, default=11)
    args = parser.parse_args()
    work = args.output.resolve()
    if Path("build").resolve() not in work.parents or args.rounds < 1:
        parser.error("use a new directory under build/ and at least one round")
    work.mkdir()
    root = work / "source"
    instrument(root)
    example = root / "examples/shader/embedded"
    source = example / "program.crs"
    control = work / "host-only.crs"
    before, _ = source.read_text().split("if multiply(")
    control.write_text(before + "return 0i32;}\n")
    llvm = Path(os.environ["LLVM_DIRECTORY"]).resolve()
    validator = Path(os.environ["SPIRV_TOOLS"]).resolve() / "spirv-val"
    crust = Path("build/crust").resolve()
    binary = work / "exchange"
    standalone = [crust, "examples/shader/main.crs", llvm, validator, work / "exchange.spv"]
    subprocess.run(standalone, check=True)
    module = (work / "exchange.spv").read_bytes()
    base = [crust, example / "main.crs", llvm, validator, "-Wl,-l:libvulkan.so.1", binary]
    host_llvm = Path(os.environ["CRUST_LLVM_DIRECTORY"]).resolve()
    commands = {
        f"{backend}-{kind}": base
        + [backend]
        + ([host_llvm] if backend == "llvm" else [])
        + [program]
        for backend in ("c", "llvm", "asm")
        for kind, program in (("host", control), ("mixed", source))
    }
    files = [
        crust,
        llvm / "bin/llc",
        llvm / "bin/opt",
        validator,
        host_llvm / "bin/clang",
        Path(shutil.which("gcc")),
        Path(shutil.which("as")),
        Path(shutil.which("objcopy")),
        Path(shutil.which("ld")),
        control,
        work / "exchange.spv",
        Path(__file__),
        *sorted(root.rglob("*.crs")),
    ]
    metadata = {
        "commands": {**commands, "standalone": standalone},
        "cpu": sorted(os.sched_getaffinity(0)),
        "sha256": {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in files},
    }
    (work / "inputs.json").write_text(json.dumps(metadata, default=str, indent=2))
    rows = {k: [] for k in commands}
    for i in range(args.rounds + 2):
        for kind in reversed(commands) if i % 2 else commands:
            row = sample(commands[kind], binary, module, kind.endswith("-mixed"))
            if i >= 2:
                rows[kind].append(row)
    (work / "samples.json").write_text(json.dumps(rows, indent=2))
    for kind, samples in rows.items():
        print(kind, {k: round(statistics.median(r[k] for r in samples), 4) for k in samples[0]})


if __name__ == "__main__":
    main()
