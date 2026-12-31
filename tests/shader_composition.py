# SPDX-License-Identifier: Apache-2.0
"""Compose device parsing, an AST edit, emission and publication."""

import struct


def check_composition(run, compiler, root, llvm, tools, work, native, environment, wgsl_validator):
    text = root.read_text(encoding="utf-8")
    begin = text.index("var ok: bool =")
    end = text.index("if !ok {", begin)
    text = (
        text[:begin]
        + """
var helper_bytes:*u8="fn amount()->f32{return 2f32;}";
var helper:CrustSource=make CrustSource{path:"helper",bytes:helper_bytes,size:30usize,identity:99u64};
var helper_unit:*CrustUnit=null(*CrustUnit);
config.llvm_directory=null(*u8);
config.validator=null(*u8);
var builtins:*CrustUnit=shader_prepare(&context,&config,100u64);
var unit_value:*CrustUnit=null(*CrustUnit);
var ir:CrustSource=uninit;
var ok:bool=builtins!=null(*CrustUnit) && crust_read(&context,&helper,&helper_unit) &&
    cache_read(&context,source_path,&source) && crust_read(&context,&source,&unit_value);
if ok {
    var entry:*CrustDecl=unit_value -> declarations;
    var helper_fn:*CrustDecl=helper_unit -> declarations;
    helper_fn -> name=crust_try_intern(&context,"offset",6usize);
    // A producer can supply a single statement as the entire function body.
    entry -> body=entry -> body -> body;
    helper_fn -> body=helper_fn -> body -> body;
    if entry -> next!=null(*CrustDecl) {
        // A generated foreign declaration can share a builtin's source location.
        entry -> next -> loc=builtins -> declarations -> loc;
    }
    ok=helper_fn -> name!=null(*CrustName) && crust_collect(&context) &&
       crust_resolve(&context) && crust_check(&context);
};
var wgsl:bool=cache_strcmp(run -> argv[0usize],"wgsl")==0i32;
if ok {
    var host_name:*u8="host_compute";
    unit_value -> declarations -> link_name=host_name;
    var helper_name:*u8=helper_unit -> declarations -> link_name;
    var builtin_name:*u8=builtins -> declarations -> link_name;
    var other:CrustSource=uninit;
    if wgsl {
        ok=shader_wgsl(&context,&config,builtins,&ir) && shader_emit(&context,&config,builtins,&other);
    } else {
        ok=shader_emit(&context,&config,builtins,&ir) && shader_wgsl(&context,&config,builtins,&other);
    }
    if unit_value -> declarations -> link_name!=host_name ||
        helper_unit -> declarations -> link_name!=helper_name ||
        builtins -> declarations -> link_name!=builtin_name {
        trap;
    }
};
if ok {
    if wgsl {
        ok=crust0_host_write_file(run -> argv[2usize],ir.bytes,ir.size)==0i32;
    } else {
        config.llvm_directory=run -> argv[0usize];
        config.validator=run -> argv[1usize];
        ok=shader_publish(&context,&config,&ir,run -> argv[2usize]);
    }
};
"""
        + text[end:]
    )
    build_root = work / "composition.crs"
    build_root.write_text(text, encoding="utf-8")
    source = work / "composition-device.crs"
    expected = work / "composition.expected"
    expected.write_bytes(struct.pack("<4f4I", 3, 4, 5, 6, 0, 0, 0, 0))
    for mode, suffix in ((llvm, "spv"), ("wgsl", "wgsl")):
        output = work / f"composition.{suffix}"
        command = [compiler, build_root, mode, tools / "spirv-val", output, source]
        source.write_text(
            "fn compute()->unit{values_store(shader_global_x(),values_load(shader_global_x())+offset());}"
        )
        run(command, env=environment)
        previous = output.read_bytes()
        if suffix == "spv":
            run([native, output, expected], env=environment)
        else:
            assert b"fn s_offset(" in previous
            if wgsl_validator:
                run([wgsl_validator.resolve(), output])
        for program, diagnostic in (
            ("fn compute()->unit{trap;}", b"shader trap is unsupported"),
            ('fn compute()->unit{other();}extern fn other()->unit="other";', b"shader foreign"),
        ):
            source.write_text(program)
            result = run(command, expected=1, env=environment)
            assert diagnostic in result.stdout, result
            assert output.read_bytes() == previous
