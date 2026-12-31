#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Exercise artifact reuse through source programs and the native backend tutorial."""

import argparse
import concurrent.futures
import hashlib
import json
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def quoted(path):
    return json.dumps(str(path))


class Suite:
    def __init__(self, build):
        self.build = build.resolve()
        self.work = self.build / "cache-tests"
        if self.work.exists():
            shutil.rmtree(self.work)
        self.work.mkdir()
        self.checks = 0
        self.prefix = "".join(
            f"host_source(run,{quoted(ROOT / path)});\n"
            for path in (
                "stages/native/model.crs",
                "stages/ascii.crs",
                "stages/native/files_linux.crs",
                "stages/native/linux.crs",
                "stages/cache/model.crs",
                "stages/cache/inputs.crs",
                "stages/cache/linux.crs",
                "stages/cache/artifact_linux.crs",
                "stages/cache/inputs_linux.crs",
            )
        )

    def run(self, path, expected=0, arguments=(), **kwargs):
        result = subprocess.run(
            [str(self.build / "crust"), str(path), *map(str, arguments)],
            capture_output=True,
            timeout=60,
            **kwargs,
        )
        self.checks += 1
        assert result.returncode == expected, result
        return result

    def fixture(
        self, name, body="return cache_save(ctx, path, (*input).bytes, (*input).size);", before=""
    ):
        directory = self.work / name
        directory.mkdir()
        data = directory / "input"
        data.write_bytes(b"captured bytes\x00\xff\n")
        dependency = directory / "dependency"
        dependency.write_text("compiler and option identity\n")
        cache = directory / "cache"
        cache.mkdir()
        root = directory / "main.crs"
        root.write_text(
            self.prefix
            + f"""
extern fn report(text:*u8)->i32="puts";
fn produce(ctx:*CrustContext, request:*CacheBuild, path:*u8)->bool {{
    var file:*u8=native_fopen({quoted(directory / 'builds')},"ab");
    if file==null(*u8) {{return native_error(ctx,"cannot open effect log");}}
    var ok:bool=cache_write(ctx,file,"build\\n",6usize);
    if native_fclose(file)!=0i32 {{return native_error(ctx,"cannot close effect log");}}
    if !ok {{return false;}}
    var input:*CrustSource=(*request).inputs[0usize];
    {body}
}}
var input:*CrustSource=host_input(run,{quoted(data)},1u64);
var dependency:*CrustSource=host_input(run,{quoted(dependency)},2u64);
var inputs:[*CrustSource;_]={{input,dependency,(*run).source}};
var request:CacheBuild=make CacheBuild{{inputs:&inputs[0usize],count:countof(inputs),build:produce,user:null(*u8)}};
var result:CacheArtifact=uninit;
{before}
{{
    if !cache_artifact((*run).context,{quoted(cache)},&request,&result) {{return 1i32;}}
    var actual:CrustSource=uninit;
    if !cache_read((*run).context,result.path,&actual) {{return 2i32;}}
    if actual.size!=(*input).size || cache_memcmp(actual.bytes,(*input).bytes,actual.size)!=0i32 {{return 3i32;}}
    if result.hit {{report("hit");}} else {{report("miss");}}
    return 0i32;
}};
"""
        )
        return root, cache, data, dependency

    @staticmethod
    def clean(cache):
        assert not list(cache.glob(".build-*")), list(cache.iterdir())


def check_artifacts(suite):
    root, cache, data, dependency = suite.fixture("ordinary")
    assert suite.run(root).stdout == b"miss\n"
    assert suite.run(root).stdout == b"hit\n"
    assert (root.parent / "builds").read_bytes() == b"build\n"
    data.write_bytes(b"edited source\n")
    assert suite.run(root).stdout == b"miss\n"
    dependency.write_bytes(b"changed option or tool\n")
    assert suite.run(root).stdout == b"miss\n"
    assert suite.run(root).stdout == b"hit\n"
    assert len(list(cache.iterdir())) == 3
    suite.clean(cache)
    data.unlink()
    result = suite.run(root, expected=1)
    assert b"cannot read source input" in result.stderr
    suite.clean(cache)

    root, cache, _, _ = suite.fixture("corrupt")
    suite.run(root)
    artifact = next(cache.glob("*/artifact"))
    artifact.write_bytes(b"bad executable bytes\n")
    result = suite.run(root, expected=1)
    assert b"cache artifact checksum mismatch" in result.stderr
    assert (root.parent / "builds").read_bytes() == b"build\n"
    suite.clean(cache)
    artifact.unlink()
    assert b"cache tool failed" in suite.run(root, expected=1).stderr
    suite.clean(cache)

    for name, body, message in (
        ("silent", "return false;", b"cache build failed without a diagnostic"),
        ("diagnosed", 'return native_error(ctx,"producer rejected");', b"producer rejected"),
        (
            "partial",
            'cache_save(ctx,path,"partial",7usize); return false;',
            b"without a diagnostic",
        ),
        ("absent", "return true;", b"cache tool failed"),
    ):
        root, cache, _, _ = suite.fixture(name, body)
        assert message in suite.run(root, expected=1).stderr
        assert not list(cache.iterdir())

    root, cache, data, _ = suite.fixture("snapshot")
    # The producer must use the bytes captured before this write.
    source = root.read_text().replace(
        "var result:CacheArtifact=uninit;",
        "var result:CacheArtifact=uninit;\n"
        f'cache_save((*run).context,{quoted(data)},"new bytes",9usize);',
    )
    root.write_text(source)
    suite.run(root)
    assert next(cache.glob("*/artifact")).read_bytes() == b"captured bytes\x00\xff\n"
    assert data.read_bytes() == b"new bytes"
    suite.clean(cache)

    root, cache, _, _ = suite.fixture("parallel")
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda _: suite.run(root), range(6)))
    assert all(result.stdout in (b"hit\n", b"miss\n") for result in results)
    assert len(list(cache.iterdir())) == 1
    suite.clean(cache)
    assert suite.run(root).stdout == b"hit\n"


def check_producer_snapshot(suite):
    directory = suite.work / "producer-snapshot"
    directory.mkdir()
    cache = directory / "cache"
    cache.mkdir()
    helper = directory / "producer.crs"
    producer = """
fn version()->*u8{return "one";}
fn produce(ctx:*CrustContext, request:*CacheBuild, path:*u8)->bool {
    return cache_save(ctx,path,version(),3usize);
}
"""
    helper.write_text(producer)
    replacement = producer.replace('"one"', '"two"')
    root = directory / "main.crs"
    root.write_text(
        suite.prefix
        + f"""
extern fn report(text:*u8)->i32="puts";
host_source(run,{quoted(helper)});
cache_save((*run).context,{quoted(helper)},{json.dumps(replacement)},{len(replacement.encode())}usize);
var inputs:CacheInputs=make CacheInputs{{items:null(**CrustSource),count:0usize,capacity:0usize}};
cache_input((*run).context,&inputs,{quoted(helper)});
cache_add((*run).context,&inputs,(*run).source);
cache_loaded_sources(run,&inputs);
var request:CacheBuild=make CacheBuild{{inputs:inputs.items,count:inputs.count,build:produce,user:null(*u8)}};
var result:CacheArtifact=uninit;
{{
    if !cache_artifact((*run).context,{quoted(cache)},&request,&result) {{return 1i32;}}
    var actual:CrustSource=uninit;
    if !cache_read((*run).context,result.path,&actual) {{return 2i32;}}
    if actual.size!=3usize || cache_memcmp(actual.bytes,version(),3usize)!=0i32 {{return 3i32;}}
    if result.hit {{report("hit");}} else {{report("miss");}}
    return 0i32;
}};
"""
    )
    assert suite.run(root).stdout == b"miss\n"
    assert suite.run(root).stdout == b"miss\n"
    assert suite.run(root).stdout == b"hit\n"
    assert len(list(cache.iterdir())) == 2
    suite.clean(cache)


def check_declared_inputs(suite):
    root, cache, _, _ = suite.fixture("loaded-library")
    library = root.parent / "provider.so"
    source = root.read_text()
    source = f"host_open(run,{quoted(library)});\n" + source
    source = source.replace(
        "var result:CacheArtifact=uninit;",
        """
var loaded:CacheInputs=make CacheInputs{items:null(**CrustSource),count:0usize,capacity:0usize};
cache_add((*run).context,&loaded,input);
cache_add((*run).context,&loaded,dependency);
cache_add((*run).context,&loaded,(*run).source);
cache_input((*run).context,&loaded,LIBRARY);
request.inputs=loaded.items;
request.count=loaded.count;
var result:CacheArtifact=uninit;
""",
    )
    source = source.replace("LIBRARY", quoted(library))
    root.write_text(source)
    for version in (1, 2):
        subprocess.run(
            [
                "cc",
                "-std=c99",
                "-pedantic-errors",
                "-I" + str(ROOT / "include"),
                "-shared",
                "-fPIC",
                "-x",
                "c",
                "-",
                "-o",
                library,
            ],
            input=(
                '#include "crust0_abi.h"\nCRUST_ABI_EXPORT;\n'
                f"int provider(void){{return {version};}}\n"
            ).encode(),
            check=True,
        )
        assert suite.run(root).stdout == b"miss\n"
        assert suite.run(root).stdout == b"hit\n"
    assert len(list(cache.iterdir())) == 2
    suite.clean(cache)


def check_tool_inputs(suite):
    root, cache, _, _ = suite.fixture("tool-library")
    library = root.parent / "dependency.so"
    tool = root.parent / "tool"
    source = root.read_text().replace(
        "var result:CacheArtifact=uninit;",
        f"""
var tools:CacheInputs=make CacheInputs{{items:request.inputs,count:request.count,capacity:request.count}};
var path:*u8={quoted(tool)};
if !cache_input(run->context,&tools,{quoted(library)}) || !cache_tools(run->context,&tools,&path,1usize,{quoted(cache)}) {{return 1i32;}};
request.inputs=tools.items;
request.count=tools.count;
var result:CacheArtifact=uninit;
""",
    )
    root.write_text(source)
    for version in (1, 2):
        subprocess.run(
            ["cc", "-shared", "-fPIC", "-x", "c", "-", "-o", library],
            input=f"int dependency(void){{return {version};}}\n".encode(),
            check=True,
        )
        if version == 1:
            subprocess.run(
                [
                    "cc",
                    "-x",
                    "c",
                    "-",
                    "-x",
                    "none",
                    library,
                    f"-Wl,-rpath,{root.parent}",
                    "-o",
                    tool,
                ],
                input=b"extern int dependency(void); int main(void){return dependency();}\n",
                check=True,
            )
        assert suite.run(root).stdout == b"miss\n"
        assert suite.run(root).stdout == b"hit\n"
    with tool.open("ab") as output:
        output.write(b"tool revision\n")
    assert suite.run(root).stdout == b"miss\n"
    assert suite.run(root).stdout == b"hit\n"
    library.unlink()
    assert b"cannot read cache file" in suite.run(root, expected=1).stderr
    library.write_bytes(b"restored input")
    tool.unlink()
    assert b"cache tool failed" in suite.run(root, expected=1).stderr
    assert len(list(cache.iterdir())) == 3
    suite.clean(cache)


def check_tool_launch(suite):
    probe = suite.work / "spawn-layout"
    subprocess.run(
        ["cc", "-std=c99", "-pedantic-errors", "-x", "c", "-", "-o", probe],
        input=b"""#define _POSIX_C_SOURCE 200809L
#include <spawn.h>
#include <stddef.h>
#include <stdio.h>
struct layout { char prefix; posix_spawn_file_actions_t actions; };
int main(void) {
    printf("%zu %zu", sizeof(posix_spawn_file_actions_t), offsetof(struct layout, actions));
    return 0;
}
""",
        check=True,
    )
    size, alignment = subprocess.check_output([probe], text=True).split()
    root = suite.work / "launch.crs"
    root.write_text(
        suite.prefix
        + f"""
if sizeof(CacheActions)!={size}usize || alignof(CacheActions)!={alignment}usize {{return 2i32;}};
var args:[*u8;_]={{run->argv[0usize],null(*u8)}};
var output:*u8=null(*u8);
if run->argc>1i32 {{output=run->argv[1usize];}};
if !cache_tool(run->context,&args[0usize],output) {{return 1i32;}};
"""
    )
    assert suite.run(root, arguments=["/usr/bin/env"]).stdout == b"PATH=/usr/bin:/bin\nLANG=C\n"
    for args in ([suite.work / "absent"], ["/usr/bin/true", suite.work]):
        result = suite.run(root, arguments=args, expected=1)
        assert b"cannot start cache tool" in result.stderr
    result = suite.run(root, arguments=["/usr/bin/false"], expected=1)
    assert b"cache tool failed" in result.stderr


def check_tool_batches(suite):
    directory = suite.work / "batch"
    directory.mkdir()
    cache = directory / "cache"
    cache.mkdir()
    root = directory / "main.crs"
    root.write_text(
        suite.prefix
        + f"""
var inputs:CacheInputs=make CacheInputs{{items:null(**CrustSource), count:0usize, capacity:0usize}};
if !cache_tools(run->context,&inputs,run->argv,run->argc as usize,{quoted(cache)}){{return 1i32;}};
if inputs.count!=run->argc as usize{{return 2i32;}};
var i:usize=0usize;
while i<inputs.count {{
    var item:*CrustSource=inputs.items[i];
    if cache_strcmp(item->path,run->argv[i])!=0i32 || item->size!=64usize{{return 3i32;}}
    if crust0_host_write_stream(1u32,item->bytes,item->size)!=0i32{{return 4i32;}}
    i=i+1usize;
}};
"""
    )
    names = ["with spaces", "back\\slash", "line\nbreak", "--help"]
    names.extend(f"file-{i}" for i in range(32))
    for i, name in enumerate(names):
        (directory / name).write_bytes(bytes(range(i)))
    names.append(names[0])
    for count in (0, 1, 4, 16, 17, len(names)):
        paths = names[:count]
        result = suite.run(root, arguments=paths, cwd=directory)
        assert result.stdout == b"".join(
            hashlib.sha256((directory / path).read_bytes()).hexdigest().encode() for path in paths
        )
        suite.clean(cache)
    for index in (0, 1, 2, 3, 16, len(names) - 1):
        paths = names.copy()
        paths[index] = "absent"
        result = suite.run(root, arguments=paths, cwd=directory, expected=1)
        assert b"cache tool failed" in result.stderr and not result.stdout
        suite.clean(cache)
    result = suite.run(root, arguments=["-"], cwd=directory, expected=1, stdin=subprocess.DEVNULL)
    assert b"cache digest requires a file path" in result.stderr
    suite.clean(cache)


def check_digest_records(suite):
    root = suite.work / "records.crs"
    records = suite.work / "digest-output"
    root.write_text(
        suite.prefix
        + f"""
var data:*CrustSource=host_input(run,{quoted(records)},1u64);
var digests:[*u8;2]=uninit;
if !cache_parse_digests(run->context,data,run->argv,2usize,&digests[0usize]){{return 1i32;}};
"""
    )
    names = ["one", "two"]
    for name in names:
        (suite.work / name).write_text(name)
    output = subprocess.check_output(
        ["/usr/bin/sha256sum", "--zero", "--", *names],
        cwd=suite.work,
    )
    records.write_bytes(output)
    suite.run(root, arguments=names)
    for bad in (
        b"",
        output[:-1],
        output + b"x",
        b"g" + output[1:],
        output.replace(b"  ", b" *", 1),
        output.replace(b"one", b"two"),
        output.replace(b"\0", b"\n", 1),
    ):
        records.write_bytes(bad)
        result = suite.run(root, expected=1, arguments=names)
        assert b"SHA-256 output" in result.stderr


def check_allocations(suite):
    root, cache, _, _ = suite.fixture(
        "allocation",
        "if !cache_save(ctx,path,(*input).bytes,(*input).size) {return false;} "
        "return crust_try_alloc(ctx,1048576usize,8usize)!=null(*u8);",
    )
    source = root.read_text().split("var result:CacheArtifact=uninit;", 1)[0]
    source += f'host_source(run,{quoted(ROOT / "tests/cache_alloc.crs")});\n'
    for fail_at in range(1, 100):
        shutil.rmtree(cache)
        cache.mkdir()
        root.write_text(
            source + f"return cache_allocation(&request,{quoted(cache)},{fail_at}usize);\n"
        )
        result = subprocess.run(
            [str(suite.build / "crust"), str(root)], capture_output=True, timeout=60
        )
        suite.checks += 1
        assert result.returncode in (0, 42), result
        suite.clean(cache)
        if result.returncode == 42:
            return
    raise AssertionError("allocation sweep did not reach successful publication")


def check_backend(suite):
    package = suite.work / "package with spaces"
    for part in ("api", "stages", "lib/syscall", "examples/cached-backend"):
        shutil.copytree(ROOT / part, package / part)
    output = package / "build"
    output.mkdir()
    root = package / "examples/cached-backend/main.crs"
    # State and callback checks in the tutorial execute on both calls.
    suite.run(root, cwd="/")
    cache = output / "backend-cache"
    first = next(cache.glob("*/artifact"))
    stamp = first.stat().st_mtime_ns
    suite.run(root, cwd="/")
    assert list(cache.glob("*/artifact")) == [first]
    assert first.stat().st_mtime_ns == stamp
    result = subprocess.run([output / "cached-hello"], capture_output=True, check=True)
    assert result.stdout == b"Hello from a bootstrapped native stage!\n"
    dynamic = subprocess.run(["readelf", "-d", first], capture_output=True, check=True).stdout
    needed = [line for line in dynamic.splitlines() if b"(NEEDED)" in line]
    assert len(needed) == 1 and b"[libc.so.6]" in needed[0], dynamic
    suite.run(
        root,
        arguments=["--emit", "-o", output / "paired.c", "--symbols", output / "paired.rsp"],
        cwd="/",
    )
    assert (output / "paired.c").exists() and (output / "paired.rsp").exists()
    source = package / "stages/asm/emit.crs"
    source.write_text(source.read_text() + "\n// Source edit invalidates the prepared backend.\n")
    suite.run(root, arguments=["--check"], cwd="/")
    assert len(list(cache.glob("*/artifact"))) == 2
    suite.clean(cache)
    assert not [p for p in output.glob("crust-*") if p.is_dir()]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=ROOT / "build")
    args = parser.parse_args()
    suite = Suite(args.build)
    check_artifacts(suite)
    check_producer_snapshot(suite)
    check_declared_inputs(suite)
    check_tool_inputs(suite)
    check_tool_launch(suite)
    check_tool_batches(suite)
    check_digest_records(suite)
    check_allocations(suite)
    check_backend(suite)
    print(f"artifact cache: {suite.checks} process checks passed")


if __name__ == "__main__":
    main()
