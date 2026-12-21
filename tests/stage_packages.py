#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Exercise source-owned stage preparation from a seed-only source package."""

import argparse
import hashlib
import os
import shutil
from pathlib import Path

import package_toolchains
import stage_compilers
from host import WINDOWS, executable
from host import run as host_run

ROOT = Path(__file__).resolve().parents[1]


def run(command, expected=0, **kwargs):
    result = host_run(command, capture_output=True, text_output=True, **kwargs)
    assert result.returncode == expected, (command, result.returncode, result.stdout, result.stderr)
    return result


def symbol_export(work, seed):
    package = work / "symbol package"
    package.mkdir(exist_ok=True)
    (package / "provider.crs").write_text("fn answer()->i32{return 31i32;}\n")
    (package / "package.crs").write_text(
        'stage_api_from(stage,"..","crust0.crs");\n'
        'stage_source(stage,"provider.crs");\n'
        'stage_export_as(stage,"answer","native\\x1aanswer");\n'
    )
    root = package / "main.crs"
    root.write_text(
        'host_source(run,"../stages/build/load.crs");\n'
        'if !stage_setup(run,".."){return 1i32;};\n'
        'var stages:*StageSession=stage_open(run,"..","../build/stage-cache");\n'
        "if stages==null(*StageSession){return 1i32;};\n"
        'var artifact:*u8=stage_library(stages,"symbol package/package.crs");\n'
        "if artifact==null(*u8){return 1i32;};\n"
        'extern fn answer()->i32="native\\x1aanswer";\n'
        'if !host_bind(run,crust_run_open(run,artifact),"answer"){return 1i32;};\n'
        "return answer();\n"
    )
    run([seed, root], expected=31)


def package_helpers(work, seed):
    for name, value in (("left", 17), ("right", 23)):
        package = work / name
        package.mkdir()
        (package / "provider.crs").write_text(f"fn answer()->i32{{return {value}i32;}}")
        (package / "helpers.crs").write_text(
            "record Choice {value:i32;}"
            f"fn package_helper()->i32{{var choice:Choice=make Choice{{value:{value}i32}};return choice.value;}}"
        )
        (package / "package.crs").write_text(
            'stage_include(stage,"helpers.crs");'
            f"if package_helper()!={value}i32{{return 1i32;}};"
            'stage_api_from(stage,"..","crust0.crs");'
            'stage_source(stage,"provider.crs");stage_export(stage,"answer");'
        )
    root = work / "helpers-main.crs"
    prefix = (
        'host_source(run,"stages/build/load.crs");'
        'if !stage_setup(run,"."){return 1i32;};'
        'var stages:*StageSession=stage_open(run,".","build/stage-cache");'
        "if stages==null(*StageSession){return 1i32;};"
    )
    root.write_text(
        prefix + 'var left:*u8=stage_library(stages,"left/package.crs");'
        'var right:*u8=stage_library(stages,"right/package.crs");'
        'var again:*u8=stage_library(stages,"left/package.crs");'
        "if left==null(*u8)||right==null(*u8)||again==null(*u8){return 1i32;};"
        "if cache_strcmp(left,again)!=0i32{return 2i32;};"
        'extern fn left_answer()->i32="answer";'
        'extern fn right_answer()->i32="answer";'
        'if !host_bind(run,crust_run_open(run,left),"left_answer"){return 3i32;};'
        'if !host_bind(run,crust_run_open(run,right),"right_answer"){return 4i32;};'
        "fn package_helper()->i32{return 5i32;}"
        "return left_answer()+right_answer()+package_helper();"
    )
    run([seed, root], expected=45)
    run([seed, root], expected=45)
    root.write_text(
        prefix + 'var package:StagePackage=uninit;stage_init(&package,run,".");'
        'if !stage_include(&package,"left/helpers.crs"){return 1i32;};'
        'if !stage_include(&package,"left/package.crs"){return 2i32;};'
        "var library:*u8=stage_package_library(stages,&package);"
        "if library==null(*u8){return 3i32;};"
        'extern fn answer()->i32="answer";'
        'if !host_bind(run,crust_run_open(run,library),"answer"){return 4i32;};'
        "return answer();"
    )
    run([seed, root], expected=17)
    root.write_text(prefix + 'stage_library(stages,"left/package.crs");package_helper();')
    assert b"unknown name 'package_helper'" in run([seed, root], expected=1).stderr


def bootstrap_tools(work, seed):
    root = work / "tool-inputs.crs"
    root.write_text(
        """
host_source(run,"stages/build/load.crs");
if !stage_setup(run,"."){return 1i32;};
var session:*StageSession=stage_open(run,".","build/stage-cache");
if session==null(*StageSession){return 1i32;};
fn emit_tools(inputs:*CacheInputs, first:usize)->unit {
    var i:usize=first;
    while i<inputs->count {
        var tool:*CrustSource=inputs->items[i];
        if crust0_host_write_stream(1u32,tool->path,native_strlen(tool->path))!=0i32 ||
           crust0_host_write_stream(1u32,tool->bytes,tool->size)!=0i32 {trap;}
        i=i+1usize;
    }
}
if session->inputs.count<2usize || session->toolchain.inputs.count!=2usize {return 2i32;};
emit_tools(&session->inputs,session->inputs.count-2usize);
emit_tools(&session->toolchain.inputs,0usize);
"""
    )
    tools = [Path("/usr/bin") / name for name in ("objcopy", "ld", "gcc", "as")]
    expected = b"".join(
        os.fsencode(tool) + hashlib.sha256(tool.read_bytes()).hexdigest().encode() for tool in tools
    )
    assert run([seed, root], cwd="/").stdout == expected


def ownership_reuse(work, seed):
    examples = work / "examples"
    cache = work / "build/stage-cache"
    basics = examples / "ownership-basics/main.crs"
    index = examples / "ownership-index/main.crs"
    run([seed, basics], cwd="/")
    assert run([work / "build/ownership-basics"]).stdout == b"BC\n"
    entries = set(cache.iterdir())
    run([seed, index], cwd="/")
    assert run([work / "build/ownership-index"]).stdout == b"OK\n"
    assert set(cache.iterdir()) == entries

    # A changed preparation helper must run even when all package sources match.
    helper = work / "stages/build/c.crs"
    original = helper.read_bytes()
    stat = helper.stat()
    marker = b'"c_backend_build"'
    assert original.count(marker) == 1
    try:
        helper.write_bytes(original.replace(marker, b'"x_backend_build"'))
        os.utime(helper, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        rejected = run([seed, index], expected=1, cwd="/")
        assert b"bootstrap package lacks c_backend_build" in rejected.stderr, rejected.stderr
        assert set(cache.iterdir()) == entries
    finally:
        helper.write_bytes(original)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path("build"))
    args = parser.parse_args()
    build = args.build.resolve()
    work = build / "stage-package-tests"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir()
    for part in ("api", "stages", "examples", "lib"):
        shutil.copytree(ROOT / part, work / part)
    (work / "build").mkdir()
    seed = work / ("build/crust.exe" if WINDOWS else "build/crust")
    shutil.copyfile(executable(build / "crust"), seed)
    if WINDOWS:
        shutil.copyfile(build / "crust.exe.a", work / "build/crust.exe.a")
        shutil.copytree(build / "profile", work / "build/profile")
    seed.chmod(0o755)
    run([seed, work / "examples/hello/main.crs"], cwd="/")
    assert run([work / "build/hello"]).stdout == b"Hello, world!\n"
    assert not list((work / "build").glob("*.so"))
    assert not [path for path in (work / "build").glob("*.a") if path.name != "crust.exe.a"]
    if not WINDOWS:
        bootstrap_tools(work, seed)
    ownership_reuse(work, seed)

    package = work / "custom package"
    package.mkdir()
    provider = package / "provider.crs"
    provider.write_text("fn answer()->i32{return 7i32;}\n")
    (package / "sources.crs").write_text(
        'stage_api_from(stage, "..", "crust0.crs");\nstage_source(stage, "provider.crs");\n'
    )
    manifest = package / "package.crs"
    manifest.write_text('stage_include(stage, "sources.crs");\nstage_export(stage, "answer");\n')
    root = work / "main.crs"
    root.write_text(
        """host_source(run, "stages/build/load.crs");
if !stage_setup(run, ".") {return 1i32;};
var stages:*StageSession=stage_open(run, ".", "build/stage-cache");
if stages==null(*StageSession) {return 1i32;};
var artifact:*u8=stage_library(stages, "custom package/package.crs");
if artifact==null(*u8) {return 1i32;};
if crust0_host_write_stream(1u32,artifact,native_strlen(artifact))!=0i32 {return 1i32;};
if crust_run_open(run,artifact)==null(*u8) {return 1i32;};
extern fn answer()->i32="answer";
if !host_bind(run,crust_run_open(run,artifact),"answer"){return 1i32;};
return answer();
"""
    )
    first = run([seed, root], expected=7, cwd="/").stdout
    assert run([seed, root], expected=7, cwd="/").stdout == first
    times = provider.stat()
    provider.write_text("fn answer()->i32{return 9i32;}\n")
    os.utime(provider, ns=(times.st_atime_ns, times.st_mtime_ns))
    changed = run([seed, root], expected=9, cwd="/").stdout
    assert changed != first
    provider.write_text("fn answer()->i32{return missing;}\n")
    rejected = run([seed, root], expected=1, cwd="/")
    assert b"unknown name 'missing'" in rejected.stderr
    assert not rejected.stdout
    provider.write_text("fn answer()->i32{return 9i32;}\n")
    assert run([seed, root], expected=9, cwd="/").stdout == changed

    # A package selection retains the exact source bytes through compilation.
    captured = root.read_text().replace(
        'var artifact:*u8=stage_library(stages, "custom package/package.crs");',
        """var package:StagePackage=uninit;
stage_init(&package,run,".");
if !stage_include(&package,"custom package/package.crs") {return 1i32;};
var replacement:*u8="fn answer()->i32{return 13i32;}\\n";
if !cache_save(run->context,host_path(run,"custom package/provider.crs"),replacement,native_strlen(replacement)) {return 1i32;};
var result:CacheArtifact=uninit;
if !stage_artifact(stages,&package,false,&result) {return 1i32;};
var artifact:*u8=result.path;""",
    )
    root.write_text(captured)
    assert run([seed, root], expected=9, cwd="/").stdout == changed
    stage_compilers.check(work, seed, run)
    package_toolchains.check(work, seed, run)
    # A damaged hit is an error, never an implicit use of an old stage.
    Path(os.fsdecode(changed)).write_bytes(b"damaged")
    provider.write_text("fn answer()->i32{return 9i32;}\n")
    rejected = run([seed, root], expected=1, cwd="/")
    assert b"cache artifact checksum mismatch" in rejected.stderr
    symbol_export(work, seed)
    package_helpers(work, seed)
    print(
        "stage packages: seed-only hello, reuse, transitive source edits, rejection, snapshots, and corruption passed"
    )


if __name__ == "__main__":
    main()
