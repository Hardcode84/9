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
    if op==null(*IrOp) || ir_operand(op,x)==null(*IrUse) {return false;}
    var second:*IrRegion=ir_region(op);
    if second==null(*IrRegion)||ir_block(second)==null(*IrBlock){return false;}
    var first:*IrRegion=ir_region(op);
    if first==null(*IrRegion){return false;}
    var block:*IrBlock=ir_block(first);
    if block==null(*IrBlock)||ir_block(first)==null(*IrBlock){return false;}
    return ir_operation(block,"a")!=null(*IrOp) && ir_operation(block,"b")!=null(*IrOp);
}
fn graph_root(storage:read IrStorage)->IrNode access(read,IrGraph){
    if storage.body==null(*IrBody){trap;}
    return make IrNode{op:storage.body -> entry.first};
}
fn graph_index(node:read IrNode)->usize access(read,IrGraph){
    if node.op==null(*IrOp){trap;}
    return node.op -> index;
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
fn check_graph(root:read IrNode)->unit access(read,IrGraph){
    var cursor:IrCursor=ir_visit(read root);
    var n:usize=0usize;
    while ir_more(read cursor){
        var current:IrNode=ir_current(read cursor);
        if graph_index(read current)!=n {trap;}
        n=n+1usize;
        ir_advance(mut cursor);
    }
    var end:IrNode=ir_current(read cursor);
    if n!=3usize || ir_present(read end){trap;}
    var regions:IrRegions=ir_regions(read root);
    var count:usize=0usize;
    var total:usize=0usize;
    var next:usize=2usize;
    var forward:usize=1usize;
    while ir_has_region(read regions) {
        count=count+1usize;
        var blocks:IrBlocks=ir_blocks(read regions);
        while ir_has_block(read blocks) {
            total=total+1usize;
            var first:IrNode=ir_first(read blocks);
            while ir_present(read first) {
                if total!=1usize || graph_index(read first)!=forward {trap;}
                forward=forward+1usize;
                ir_next(mut first);
            }
            var node:IrNode=ir_last(read blocks);
            while ir_present(read node) {
                if total!=1usize || graph_index(read node)!=next {trap;}
                next=next-1usize;
                ir_previous(mut node);
            }
            ir_next_block(mut blocks);
        }
        ir_next_region(mut regions);
    }
    if count!=2usize || total!=3usize || forward!=3usize || next!=0usize {trap;}
}
fn main(argc:i32,argv:**u8)->i32 {
    domain IrGraph {
        var storage:IrStorage=uninit;
        if !ir_storage_init(&storage) {return 1i32;}
        edit IrGraph {
            if !initialize_graph(mut storage){return 1i32;}
        }
        read IrGraph {
            var root:IrNode=graph_root(read storage);
            check_graph(read root);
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
stage_source_with_option(stage,"provider.crs","trusted");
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

    client.write_text(
        CLIENT
        + """
fn escape_regions(storage:read IrStorage)->IrRegions access(reclaim,IrGraph){
    read IrGraph {
        var root:IrNode=graph_root(read storage);
        var regions:IrRegions=ir_regions(read root);
        return move regions;
    }
}
"""
    )
    emit("escape-regions", diagnostic=b"scoped")

    # A nested package must not change the policy of an earlier source.
    client.write_text(CONFLICT)
    package.write_text(
        'stage_source(stage,"client.crs");stage_include(stage,"stages/ownership/package.crs");stage_export(stage,"main");'
    )
    emit("caller", diagnostic=b"active payload loan")
    package.write_text(
        'stage_source_with_option(stage,"stages/ownership/live_end.crs","raw");stage_include(stage,"stages/ownership/package.crs");'
    )
    emit("downgrade", diagnostic=b"conflicting stage source options")

    # A proof failure in any checked analysis must stop the rebuild.
    # The seed also reads the transfer rules. Use syntax that the seed accepts.
    source = work / "stages/resources/transfers.crs"
    original = source.read_text()
    source.write_text(original + "fn bad_load(p:*i32)->i32{return *p;}\n")
    emit(
        "broken-transfers",
        bootstrap / "checked.crs",
        b"raw parameter has no checked storage contract",
    )
    source.write_text(original)

    for name in (
        "live_checked",
        "live_end",
        "branches",
        "conditions",
        "joins",
        "flow",
        "object_joins",
        "loop",
        "widen",
        "backedges",
        "invoke",
        "operands",
        "cleanup",
        "control",
        "storage",
        "expressions",
    ):
        source = work / f"stages/ownership/{name}.crs"
        original = source.read_text()
        source.write_text(original + CONFLICT.replace("fn main(", "fn bad_loan("))
        emit("broken-" + name, bootstrap / "checked.crs", b"active payload loan")
        source.write_text(original)

    source = work / "stages/ownership/flow.crs"
    original = source.read_text()
    source.write_text(
        original
        + """
fn publish_twice(check:mut OsCheck,target:mut OsState,slots:read OsSlots,draft:OsDraft)
    ->unit access(edit,OsLifetime) {
    os_publish_join(mut check,mut target,read slots,move draft,false,0u32,false);
    os_publish_join(mut check,mut target,read slots,move draft,false,0u32,false);
}
"""
    )
    emit("republish", bootstrap / "checked.crs", b"has been moved")
    source.write_text(original)

    source = work / "stages/ownership/invoke.crs"
    original = source.read_text()
    source.write_text(
        original
        + """
fn finish_twice(draft:OsCallDraft)->unit access(edit,OsLifetime){
    var first:OsInvocation=os_finish_call(move draft);
    var second:OsInvocation=os_finish_call(move draft);
}
"""
    )
    emit("reuse-arguments", bootstrap / "checked.crs", b"has been moved")
