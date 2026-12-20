# SPDX-License-Identifier: Apache-2.0
"""Rebuild the ownership compiler from source and exercise the checked graph client."""

import shutil

from ir_graph import run_graph
from ownership_runtime import execute_allocations, instrument_allocator
from ownership_support import ROOT, command, execute

PROVIDER = """
fn initialize_graph(storage:mut IrStorage)->bool access(edit,IrGraph) {
    if storage.body==null(*IrBody){return false;}
    var root:*IrBlock=&storage.body -> entry;
    var x:*IrValue=ir_argument(root,"i32");
    if x==null(*IrValue) || ir_argument(root,x -> type)==null(*IrValue) {return false;}
    var op:*IrOp=ir_operation(root,"use");
    return op!=null(*IrOp) && ir_operand(op,x)!=null(*IrUse);
}
fn graph_input(storage:read IrStorage,last:bool)->IrDefinition access(read,IrGraph) {
    if storage.body==null(*IrBody){trap;}
    var value:*IrValue=storage.body -> entry.arguments.first;
    if last {value=storage.body -> entry.arguments.last;}
    if value==null(*IrValue){trap;}
    return make IrDefinition{value:value};
}
fn graph_used(input:read IrDefinition)->bool access(read,IrGraph) {
    return input.value -> uses!=null(*IrUse);
}
"""
CLIENT = """
fn main(argc:i32,argv:**u8)->i32 {
    domain IrGraph {
        var storage:IrStorage=uninit;
        if !ir_storage_init(&storage) {return 1i32;}
        edit IrGraph {
            if !initialize_graph(mut storage){return 1i32;}
        }
        edit IrGraph {
            var x:IrDefinition=graph_input(read storage,false);
            var y:IrDefinition=graph_input(read storage,true);
            if !ir_substitute(read x,read y){trap;}
            if graph_used(read x) || !graph_used(read y){trap;}
        }
    }
    return 0i32;
}
"""
CLEANUP = """
extern fn emit(code:i32)->i32 foreign(scalar)="putchar";
resource Token{value:i32;} drop release;
fn release(x:mut Token)->unit{emit(x.value);}
fn run(x:Token)->unit{defer emit_last();}
fn emit_last()->unit{emit(65i32);}
fn main(argc:i32,argv:**u8)->i32{
    var t:Token=make Token{value:66i32};
    run(move t);
    return 0i32;
}
"""
CONFLICT = """
fn main(argc:i32,argv:**u8)->i32{
    var x:i32=1i32;
    var r:read i32=read x;
    x=2i32;
    return r;
}
"""


def check_bootstrap(build, directory, sanitize):
    work = directory / "bootstrap"
    work.mkdir()
    for name in ("stages", "lib", "api"):
        shutil.copytree(ROOT / name, work / name)
    bootstrap = work / "stages/conditional/bootstrap"
    package = work / "package.crs"
    client = work / "client.crs"

    def emit(name, manifest=package, diagnostic=None):
        output = work / f"{name}.c"
        symbols = work / f"{name}.rsp"
        result = command(
            [build / "crust", work / "stages/build/emit.crs", manifest, output, symbols],
            expected=int(diagnostic is not None),
        )
        if diagnostic is not None:
            assert diagnostic in result.stderr, result.stderr
            assert not output.exists() and not symbols.exists()
        return output, symbols

    def snapshot(outputs):
        return tuple(path.read_bytes() for path in outputs)

    def compare(expected, name, manifest=package):
        if snapshot(emit(name, manifest)) != expected:
            raise AssertionError(f"{name} changed the generated C or symbol map")

    cache = work / "build/stage-cache"
    cache.mkdir(parents=True)
    first = snapshot(emit("first", bootstrap / "first.crs"))
    for name in ("checked", "rebuilt"):
        shutil.rmtree(cache)
        cache.mkdir()
        compare(first, name, bootstrap / f"{name}.crs")

    raw = 'stage_compiler(stage,"stages/conditional/bootstrap/raw.crs","cf_bootstrap_compile");'
    checked = 'stage_compiler(stage,"stages/conditional/bootstrap/rebuilt.crs","cf_stage_compile");'
    program = 'stage_source(stage,"client.crs");stage_export(stage,"main");'
    package.write_text(raw + program)
    client.write_text(CONFLICT)
    emit("unchecked")
    client.write_text(CLEANUP)
    control = emit("translate")
    execute(*control, work, "translate", sanitize, b"AB")
    package.write_text(checked + program)
    compare(snapshot(control), "cleanup")
    client.write_text(CONFLICT)
    emit("conflict", diagnostic=b"active payload loan")
    client.write_text((ROOT / "examples/ownership-basics/last-use.crs").read_text())
    execute(*emit("last-use"), work, "last-use", sanitize, b"AB\n")

    (work / "result.crs").write_text(
        (ROOT / "lib/result.crs").read_text().replace("union Storage", "record Storage")
    )
    client.write_text(instrument_allocator((ROOT / "examples/owned-result/heap.crs").read_text()))
    package.write_text(checked + 'stage_source(stage,"result.crs");' + program)
    heap = emit("heap")
    execute_allocations(
        *heap, ROOT, sanitize, (b"AB\n", b"", b"", b"A"), cell_order=("CAB", "", "A", "CA")
    )
    package.write_text(raw + 'stage_source(stage,"result.crs");' + program)
    compare(snapshot(heap), "early-heap")

    (work / "provider.crs").write_text(PROVIDER)
    package.write_text(
        checked
        + """
stage_include(stage,"lib/ir/checked-sources.crs");
stage_source(stage,"provider.crs");
stage_source_option(stage,stage -> sources.items[stage -> sources.count - 1usize],"trusted");
"""
        + program
    )
    client.write_text(CLIENT)
    run_graph(build, *emit("substitute"), sanitize)
    client.write_text(
        CLIENT.replace("edit IrGraph {\n            var x", "read IrGraph {\n            var x")
    )
    emit("edit", diagnostic=b"authority")
    client.write_text(CLIENT.replace("if !ir_substitute", "drop storage;if !ir_substitute"))
    emit("reclaim", diagnostic=b"authority")
    client.write_text(
        CLIENT
        + """
fn escape(storage:read IrStorage)->IrDefinition access(reclaim,IrGraph){
    edit IrGraph {var x:IrDefinition=graph_input(read storage,false);return move x;}
}
"""
    )
    emit("escape", diagnostic=b"scoped")

    # A proof failure in a checked compiler source must stop the rebuild.
    traversal = work / "stages/ownership/live_checked.crs"
    traversal.write_text(traversal.read_text() + CONFLICT.replace("fn main(", "fn bad_loan("))
    emit("broken", bootstrap / "checked.crs", b"active payload loan")
