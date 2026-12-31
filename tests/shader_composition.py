# SPDX-License-Identifier: Apache-2.0
"""Compose device parsing, an AST edit, emission and publication."""

import json
import struct
from pathlib import Path

from shader_wgsl import translate_wgsl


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
var provider:CrustContext=uninit;
crust_context_init(&provider,null(*CrustAllocator));
var bytes:*u8="const external_value:f32=42f32;";
var supplied:CrustSource=make CrustSource{path:"provider",bytes:bytes,size:native_strlen(bytes),identity:101u64};
var provider_unit:*CrustUnit=null(*CrustUnit);
var ok:bool=crust_read(&provider,&supplied,&provider_unit) && crust_collect(&provider) &&
    crust_resolve(&provider) && crust_check(&provider);
if ok {
    var constant:*CrustDecl=provider_unit -> declarations;
    constant -> link_name="external_value";
    ok=crust_bind(&context,constant -> name,constant);
};
ok=ok && builtins!=null(*CrustUnit) && crust_read(&context,&helper,&helper_unit) &&
    cache_read(&context,source_path,&source) && crust_read(&context,&source,&unit_value);
if ok {
    var entry:*CrustDecl=unit_value -> declarations;
    var helper_fn:*CrustDecl=helper_unit -> declarations;
    helper_fn -> name=crust_try_intern(&context,"offset",6usize);
    // A producer can supply a single statement as the entire function body.
    entry -> body=entry -> body -> body;
    helper_fn -> body=helper_fn -> body -> body;
    if entry -> next!=null(*CrustDecl) {
        if entry -> next -> kind==CRUST_D_FUNCTION {
            entry -> next -> name=crust_try_intern(&context,"compute\\0alt",11usize);
            ok=entry -> next -> name!=null(*CrustName);
        } else {
            // A generated foreign declaration can share a builtin's source location.
            entry -> next -> loc=builtins -> declarations -> loc;
        }
    }
    ok=ok && helper_fn -> name!=null(*CrustName) && crust_collect(&context) &&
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
        + text[end:].replace(
            "crust_context_destroy(&context);",
            "crust_context_destroy(&context);crust_context_destroy(&provider);",
        )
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
            "fn decoy()->unit{values_store(shader_global_x(),9f32);}"
        )
        run(command, env=environment)
        previous = output.read_bytes()
        if suffix == "spv":
            run([native, output, expected], env=environment)
        else:
            assert b"fn s_offset(" in previous
            if wgsl_validator:
                translated = work / "composition-wgsl.spv"
                translate_wgsl(run, wgsl_validator, output, translated, environment)
                run([native, translated, expected], env=environment)
        for program, diagnostic in (
            ("fn compute()->unit{trap;}", b"shader trap is unsupported"),
            (
                "fn other()->unit{return;}fn decoy()->unit{return;}",
                b"shader entry function was not found",
            ),
            (
                "fn compute()->unit{values_store(0u32,external_value);}",
                b"definition in a device unit",
            ),
            ('fn compute()->unit{other();}extern fn other()->unit="other";', b"shader foreign"),
        ):
            source.write_text(program)
            result = run(command, expected=1, env=environment)
            assert diagnostic in result.stdout, result
            assert output.read_bytes() == previous


def check_shader_calls(host, compiler, root, llvm, tools, work, native, environment, validator):
    run = host.run
    source = work / "calls.crs"
    wgsl = work / "calls.wgsl"
    spv = work / "calls.spv"

    def compile_both(driver, expected=None):
        run([compiler, driver, llvm, tools / "spirv-val", spv, source], env=environment)
        run([compiler, driver, "wgsl", "unused", wgsl, source], env=environment)
        if expected is not None:
            run([native, spv, expected], env=environment)
            if validator:
                translated = work / "calls-wgsl.spv"
                translate_wgsl(run, validator, wgsl, translated, environment)
                # The Windows validator loses non-ASCII directory names in argv.
                run(
                    [tools / "spirv-val", "--target-env", "vulkan1.2", translated.name],
                    cwd=translated.parent,
                )
                run([native, translated, expected], env=environment)
        elif validator:
            run([validator.resolve(), wgsl])

    # The same acyclic graph must fit the syntax budget in either call order.
    chain = "".join(f"fn step{i}()->unit{{step{i + 1}();}}\n" for i in range(1, 170))
    for calls in ("step1();step100();", "step100();step1();"):
        source.write_text(
            "fn compute()->unit{"
            + calls
            + "}\n"
            + chain
            + "fn step170()->unit{shader_require(true);}"
        )
        compile_both(root)
        assert wgsl.read_text().count("fn s_step") == 170
    source.write_text("fn compute()->unit{step1();}\n" + chain + "fn step170()->unit{step1();}")
    for mode, output in (("wgsl", wgsl), (llvm, spv)):
        result = run([compiler, root, mode, tools / "spirv-val", output, source], expected=1)
        assert b"shader functions cannot recurse" in result.stdout, result

    # A left-associated expression must fit the target parser as well as the seed.
    for op in ("+", "-", "*"):
        expression = "shader_global_x()" + (op + "1u32") * 240
        source.write_text(f"fn compute()->unit{{var i:u32={expression};}}")
        compile_both(root)

    raw = work / "raw-shift.crs"
    raw.write_text(
        root.read_text(encoding="utf-8").replace(
            "execution: SHADER_CHECKED", "execution: SHADER_RAW"
        ),
        encoding="utf-8",
    )
    source.write_text(
        "const high:u32=2147483648u32;"
        "fn compute()->unit{values_store(shader_global_x(),"
        "((high << 1u32) as f32) + ((-2147483648i32 << 1i32) as f32));}"
    )
    expected = work / "calls.expected"
    expected.write_bytes(struct.pack("<4f4I", 0, 0, 0, 0, 0, 0, 0, 0))
    for mode in (root, raw):
        compile_both(mode, expected)

    def dispatch(program, values, drivers=(root, raw)):
        source.write_text(program)
        expected.write_bytes(struct.pack("<4f4I", *values, 0, 0, 0, 0))
        for mode in drivers:
            compile_both(mode, expected)

    write = "fn write(i:u32)->bool{values_store(i,9f32);return true;}"
    start = "fn compute()->unit{var i:u32=shader_global_x();"
    dispatch(write + start + "if i!=0u32 && write(i){values_store(i,5f32);}}", [1, 5, 5, 5])
    dispatch(start + "if i==0u32 || 1u32/i==1u32{values_store(i,7f32);}}", [7, 7, 3, 4])
    # The first argument must read the old value before a later argument writes.
    dispatch(
        write
        + "fn keep(x:f32,b:bool)->f32{return x+((b as u32) as f32);}"
        + start
        + "values_store(i,keep(values_load(i),i==0u32 || (i==1u32 && write(i))));}",
        [2, 3, 3, 4],
    )
    dispatch(
        "fn step(n:u32)->bool{return n<2u32 && 1u32/(2u32-n)>0u32;}"
        + start
        + "var n:u32=0u32;var go:bool=i!=0u32 && i<4u32;"
        + "while go && (n==0u32 || step(n)){n=n+1u32;go=go && n<=2u32;continue;}"
        + "values_store(i,n as f32);}",
        [0, 2, 2, 2],
    )
    dispatch(
        start
        + "if i==0u32{values_store(i,(4294967295u32-(1e20f32 as u32)) as f32);}"
        + "if i==1u32{values_store(i,(2147483647i32-(1e20f32 as i32)) as f32);}"
        + "if i==2u32{values_store(i,((-1e20f32 as i32)-(-2147483648i32)) as f32);}"
        + "if i==3u32{values_store(i,(-1e20f32 as u32) as f32);}}",
        [0] * 4,
    )
    dispatch(
        start
        + "if i==0u32{values_store(i,(4294967295u32-(4294967040f32 as u32)) as f32);}"
        + "if i==1u32{values_store(i,(2147483647i32-(2147483520f32 as i32)) as f32);}"
        + "if i==2u32{values_store(i,(-42.75f32 as i32) as f32);}"
        + "if i==3u32{values_store(i,(42.75f32 as u32) as f32);}}",
        [255, 127, -42, 42],
    )
    dispatch(
        start
        + "var y:f32=values_load(i);var x:f32=(y-y)/(y-y);"
        + "if i==0u32{values_store(i,((x!=0f32) as u32) as f32);}"
        + "if i==1u32{values_store(i,((0f32!=x) as u32) as f32);}"
        + "if i==2u32{values_store(i,(x as u32) as f32);}"
        + "if i==3u32{values_store(i,(x as i32) as f32);}}",
        [1, 1, 0, 0],
    )

    # Install the device interface in the concrete generic output before checking.
    driver = work / "generic-shader.crs"
    text = root.read_text(encoding="utf-8").split("var context: CrustContext", 1)[0]
    stages = Path(__file__).resolve().parents[1] / "stages"
    for dependency in (
        "reader/model",
        "generics/model",
        "generics/source_model",
        "generics/source_api",
        "generics/source_extension",
        "annotations/model",
        "annotations/api",
        "annotations/generics",
    ):
        path = host.path(stages / f"{dependency}.crs")
        text += f"host_source(run, {json.dumps(path, ensure_ascii=False)});\n"
    driver.write_text(
        text
        + """
if !stage_import(stages, "stages/annotations/package.crs") ||
    !stage_import(stages, "stages/generics/package.crs") { return 1i32; };
var program: GsProgram = uninit;
gp_init(&program, null(*CrustAllocator), 40u64);
var source: CrustSource = uninit;
var ctx: *CrustContext = &program.context;
var tags: AnGenerics = uninit;
var ok: bool = an_generic_init(&program, &tags) &&
    an_register(tags.source, "shader.compute", AN_FUNCTION, false) &&
    cache_read(&program.syntax, run -> argv[3usize], &source) &&
    an_generic_read(&program, &source) && gp_lower(&program);
var out: CrustSource = uninit;
if ok {
    var builtins: *CrustUnit = shader_prepare(ctx, &config, 100u64);
    ok = builtins != null(*CrustUnit) && gp_check(&program);
    if ok {
        var entry: *CrustDecl = gp_find(&program, config.entry);
        var tag: *AnAnnotation = an_find(an_declarations(tags.output, entry), "shader.compute");
        if tag == null(*AnAnnotation) || an_named(tag, "local_size") == null(*AnArgument) {
            trap;
        }
    }
    if ok {
        if cache_strcmp(run -> argv[0usize], "wgsl") == 0i32 {
            ok = shader_wgsl(ctx, &config, builtins, &out) &&
                crust0_host_write_file(run -> argv[2usize], out.bytes, out.size) == 0i32;
        } else {
            ok = shader_emit(ctx, &config, builtins, &out) &&
                shader_publish(ctx, &config, &out, run -> argv[2usize]);
        }
    }
};
if !ok { puts(&ctx -> error[0usize]); puts(&program.syntax.error[0usize]); };
gp_destroy(&program);
return (!ok) as i32;
""",
        encoding="utf-8",
    )
    source.write_text(
        """
fn twice!(T)(x:T)->T { return x+x; }
fn _generic_40_1(x:u32)->u32 { return x+1u32; }
@shader.compute(local_size = 4)
fn compute()->unit {
    var i:u32=shader_global_x();
    shader_require(4294967295u32 + 1u32 == 0u32);
    shader_require(0u32 - 1u32 == 4294967295u32);
    shader_require(4294967295u32 * 2u32 == 4294967294u32);
    shader_require(-1u32 == 4294967295u32);
    values_store(i, _generic_40_1(twice!(u32)(i)) as f32);
}
"""
    )
    expected.write_bytes(struct.pack("<4f4I", 1, 3, 5, 7, 0, 0, 0, 0))
    compile_both(driver, expected)
    code = wgsl.read_text()
    assert "$" not in code and "fn s__generic_40_1(" in code
