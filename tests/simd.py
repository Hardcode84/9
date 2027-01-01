# SPDX-License-Identifier: Apache-2.0
"""Exercise the same checked SIMD library with and without LLVM substitutions."""

import argparse
import os
import random
import subprocess
import sys
import tempfile
from pathlib import Path

from host import disable_core_dumps, status_matches

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples/simd"


def run(*cmd, reject=None, cwd=ROOT):
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, timeout=240)
    if reject is None:
        assert p.returncode == 0, (cmd, p.returncode, p.stdout, p.stderr)
    else:
        assert p.returncode == 1 and reject.encode() in p.stderr, (cmd, p.returncode, p.stderr)
    return p.stdout


def relative(path):
    return Path(os.path.relpath(path, EXAMPLE)).as_posix()


def lines():
    vim = (ROOT / "lib/vim/encoding.crs").read_text()
    start = vim.index("fn dos_lines(")
    original = vim[start : vim.index("fn expand_crlf(", start)]
    return (
        original
        + "\n"
        + (EXAMPLE / "dos.crs").read_text()
        + """
fn main(argc:i32,argv:**u8)->i32{
 var data:[u8;68]=uninit;
 var n:usize=0usize;
 while n<=countof(data){
  var j:usize=0usize;
  while j<n{data[j]=32u8;j=j+1usize;}
  if simd_dos_lines!(32)(&data[0usize],n){return 1i32;}
  j=0usize;
  while j<n{
   data[j]=10u8;
   if simd_dos_lines!(32)(&data[0usize],n)!=dos_lines(&data[0usize],n){return 2i32;}
   if j!=0usize{
    data[j-1usize]=13u8;
    if simd_dos_lines!(32)(&data[0usize],n)!=dos_lines(&data[0usize],n){return 3i32;}
    var decoded:[u8;68]=data;
    if collapse_crlf(&decoded[0usize],n)!=n-1usize || decoded[j-1usize]!=10u8{return 5i32;}
    data[j-1usize]=32u8;
   }
   data[j]=32u8;
   j=j+1usize;
  }
  if n>3usize{
    data[0usize]=13u8;
    data[1usize]=10u8;
    data[n-1usize]=10u8;
    if simd_dos_lines!(32)(&data[0usize],n)!=dos_lines(&data[0usize],n){return 4i32;}
  }
  n=n+1usize;
 }
 return 0i32;
}
"""
    )


def arithmetic(seed):
    rng = random.Random(seed)
    yield """fn bump(p:*Simd!(u32,8),seq:*usize,expected:usize)->*Simd!(u32,8){
    if *seq!=expected{trap;} *seq=*seq+1usize; return p;
}
fn main(argc:i32,argv:**u8)->i32{
 var seq:usize=0usize;
 var x:Simd!(u32,8)=uninit;
 var y:Simd!(u32,8)=uninit;
 simd_splat!(u32,8)(&x,4294967295u32);
 simd_splat!(u32,8)(&y,3u32);
 simd_add!(u32,8)(bump(&x,&seq,0usize),bump(&x,&seq,1usize),bump(&y,&seq,2usize));
 if seq!=3usize || x.lanes[4usize]!=2u32{return 1i32;}
 var indirect:fn(*Simd!(u32,8),*Simd!(u32,8),*Simd!(u32,8))->unit=simd_add!(u32,8);
 indirect(&x,&x,&y);
 if x.lanes[0usize]!=5u32{return 2i32;}
 var a:[u32;9]={0u32,1u32,2u32,3u32,4u32,5u32,6u32,7u32,8u32};
 simd_load!(u32,8)(&a[1usize] as *Simd!(u32,8),&a[0usize]);
 if a[8usize]!=7u32{return 3i32;}
 simd_store!(u32,8)(&a[0usize],&a[1usize] as *Simd!(u32,8));
 simd_load_partial!(u32,8)(&x,&a[6usize],3usize);
 if x.lanes[0usize]!=6u32 || x.lanes[3usize]!=0u32{return 4i32;}
 simd_store_partial!(u32,8)(&a[8usize],&x,1usize);
 if a[8usize]!=6u32{return 5i32;}
 simd_load_partial!(u32,8)(&x,null(*u32),0usize);
 simd_store_partial!(u32,8)(null(*u32),&x,0usize);
 unroll outer in 1usize..(2usize+2usize){
   unroll inner in 0usize..outer {seq=seq+inner;}
 }
 unroll unused in 5usize..5usize{trap;}
 if seq!=7usize{return 6i32;}
"""
    for n in (1, 2, 4, 8, 16, 32):
        yield f"""{{
        var left:Simd!(i32,{n})=uninit;
        var right:Simd!(i32,{n})=uninit;
        var flags:Mask!({n})=uninit;
        var output:Simd!(i32,{n})=uninit;
        """
        for i in range(n):
            yield f"left.lanes[{i}usize]={rng.randrange(-999, 1000)}i32;right.lanes[{i}usize]={rng.randrange(1, 32)}i32;"
        for op, symbol in zip(
            "add sub mul div rem and or xor shl shr".split(),
            "+ - * / % & | ^ << >>".split(),
            strict=True,
        ):
            yield f"""
            simd_{op}!(i32,{n})(&output,&left,&right);
            unroll j in 0usize..{n}usize{{
            if output.lanes[j]!=(left.lanes[j]{symbol}right.lanes[j]){{return 7i32;}}
            }}"""
        yield f"""
        simd_lt!(i32,{n})(&flags,&left,&right);
        simd_select!(i32,{n})(&output,&flags,&left,&right);
        unroll j in 0usize..{n}usize{{
        if flags.lanes[j]!=(left.lanes[j]<right.lanes[j]){{return 8i32;}}
        if output.lanes[j]>left.lanes[j] || output.lanes[j]>right.lanes[j]{{return 9i32;}}
        }}
        simd_eq!(i32,{n})(&flags,&left,&left);
        if !simd_all!({n})(&flags){{return 10i32;}}
        }}"""
    yield "return 0i32;}"


def floating():
    return """
fn main(argc:i32,argv:**u8)->i32{
 var a:Simd!(f32,4)=uninit;
 var b:Simd!(f32,4)=uninit;
 var m:Mask!(4)=uninit;
 simd_splat!(f32,4)(&a,1f32);
 simd_splat!(f32,4)(&b,0f32);
 a.lanes[0usize]=0f32;
 b.lanes[1usize]=-0f32;
 b.lanes[2usize]=2f32;
 b.lanes[3usize]=-2f32;
 simd_div!(f32,4)(&a,&a,&b);
 simd_ne!(f32,4)(&m,&a,&a);
 if !m.lanes[0usize] || m.lanes[1usize] || m.lanes[2usize] || m.lanes[3usize]{return 1i32;}
 simd_ge!(f32,4)(&m,&a,&b);
 if simd_any!(4)(&m)==false || m.lanes[0usize] || m.lanes[1usize] || m.lanes[2usize] || !m.lanes[3usize]{return 2i32;}
 simd_gt!(f32,4)(&m,&b,&a);
 if m.lanes[0usize] || !m.lanes[1usize] || !m.lanes[2usize] || m.lanes[3usize]{return 3i32;}
 simd_le!(f32,4)(&m,&a,&b);
 if m.lanes[0usize] || !m.lanes[1usize] || !m.lanes[2usize] || m.lanes[3usize]{return 4i32;}
 return 0i32;
}
"""


def guard_page():
    return (
        (EXAMPLE / "dos.crs").read_text()
        + """
extern fn allocate(addr:*u8,length:usize,prot:i32,flags:i32,fd:i32,off:i64)->*u8="mmap";
extern fn protect(addr:*u8,length:usize,prot:i32)->i32="mprotect";
extern fn release(addr:*u8,length:usize)->i32="munmap";
extern fn page_size()->i32="getpagesize";
fn main(argc:i32,argv:**u8)->i32{
 var size:usize=page_size() as usize;
 var p:*u8=allocate(null(*u8),size*2usize,3i32,34i32,-1i32,0i64);
 if (p as usize)==~0usize || protect(&p[size],size,0i32)!=0i32{return 1i32;}
 var cr:Simd!(u8,32)=uninit;
 simd_splat!(u8,32)(&cr,13u8);
 var n:usize=2usize;
 while n<=66usize{
   var start:*u8=&p[size-n];
   var j:usize=0usize;
   while j+32usize<=n{
     simd_store!(u8,32)(&start[j],&cr);
     j=j+32usize;
   }
   if j<n{simd_store_partial!(u8,32)(&start[j],&cr,n-j);}
   start[n-1usize]=10u8;
   if !simd_dos_lines!(32)(start,n){return 2i32;}
   n=n+1usize;
 }
 return release(p,size*2usize);
}
"""
    )


def main():
    disable_core_dumps()
    parser = argparse.ArgumentParser()
    parser.add_argument("--build", type=Path, default=Path("build"))
    parser.add_argument("--llvm", type=Path)
    parser.add_argument("--bun", default="bun")
    parser.add_argument("--seed", type=int, default=173)
    args = parser.parse_args()
    build = args.build.resolve()
    crust = build / "crust"
    llvm = args.llvm
    if llvm is None:
        llvm = Path(
            run(
                sys.executable,
                "tools/fetch_llvm.py",
                "release",
                "--locked",
                *(["--profile", "windows_x64"] if os.name == "nt" else []),
            )
            .decode()
            .strip()
        )
    clang = llvm.resolve() / "bin/clang"
    if os.name == "nt":
        os.environ["CRUST_LLVM_DIRECTORY"] = str(llvm.resolve())
    api = [crust, "tests/simd_api.crs"]
    run(*api)
    for mode, reason in [
        ("shape", "registered array"),
        ("signature", "signature"),
        ("conflict", "conflicting"),
    ]:
        run(*api, mode, reject=reason)
    with tempfile.TemporaryDirectory(dir=build, prefix="simd-") as work:
        source = Path(work) / "input.crs"
        ir = source.with_suffix(".ll")
        exe = source.with_suffix(".exe")
        wasm = source.with_suffix(".wasm")

        def compile_source(mode, output, reject=None):
            run(
                crust,
                "examples/simd/main.crs",
                "--" + mode,
                relative(source),
                relative(output),
                reject=reject,
            )

        relative_ir = Path(os.path.relpath(ir, ROOT / "tests")).as_posix()
        for binding in ("independent", "alias"):
            run(*api, "import", binding, relative_ir)
            body = ir.read_text()
            assert body.count("add <8 x i32>") == (2 if binding == "independent" else 0), body
            assert body.count("call void @") == (2 if binding == "alias" else 0), body
        for binding in ("direct-first", "pointer-first"):
            run(*api, "import", binding, relative_ir)
            body = ir.read_text()
            assert body.count("add <8 x i32>") == 1, body
            assert body.count("call void %") == 1, body
            assert body.count("declare void @") == 1, body
        for binding in ("reserved-only", "reserved"):
            run(*api, "import", binding, relative_ir, reject="crust_linux_x64_syscall6")
        run(
            *api,
            "import",
            "wasm-invalid",
            relative_ir,
            reject="LLVM direct symbol requires an ASCII identifier",
        )
        run(*api, "import", "conflict", relative_ir, reject="conflicting native ABI")
        run(*api, "emit", relative_ir)
        assert ir.read_text().count("add <8 x i32>") == 1
        assert "ret i32 42" in ir.read_text()
        if os.name != "nt":
            run(clang, "--no-default-config", "-O2", ir, "-o", exe)
            run(exe)
        provider = source.with_name("provider.crs")
        paths = [
            Path(os.path.relpath(f, ROOT / "tests")).as_posix() for f in (provider, source, ir)
        ]
        library = (ROOT / "lib/simd/simd.crs").read_text()
        client = (EXAMPLE / "program.crs").read_text()
        for old, new in (("simd_add", "plus"), ("Simd", "Lanes")):
            library = library.replace(old, new)
            client = client.replace(old, new)
        source.write_text(client)
        provider.write_text(library)
        run(*api, "provider", *paths)
        assert "fadd <8 x double>" in ir.read_text()
        provider.write_text(library.replace("@simd.operation(add)", ""))
        run(*api, "provider", *paths)
        assert "fadd <8 x double>" not in ir.read_text()
        provider.write_text(library.replace("operation(sub)", "operation(typo)"))
        run(*api, "provider", *paths, reject="invalid SIMD annotation")
        source.write_text("@simd.operation(add) fn fake()->unit{}")
        compile_source("emit", ir, reject="expected a declaration")

        samples = [
            ("floating", floating(), "fcmp une <4 x float>"),
            ("integrate", (EXAMPLE / "program.crs").read_text(), "fmul <8 x double>"),
            ("integer", "\n".join(arithmetic(args.seed)), "add <8 x i32>"),
            ("dos", lines(), "icmp eq <32 x i8>"),
        ]
        for name, body, witness in samples:
            source.write_text(body)
            scalar = [crust, "tests/simd_scalar.crs", os.path.relpath(source, ROOT / "tests")]
            if name in ("integrate", "floating"):
                run(*scalar)
            else:
                # The assembler accepts narrow filenames on Windows.
                directory = source.parent / f"{name} 雪"
                directory.mkdir()
                assembly = directory / "scalar.s"
                run(*scalar, os.path.relpath(assembly, ROOT / "tests"))
                linker = ["gcc"] if os.name == "nt" else [clang, "--no-default-config", "-no-pie"]
                run(*linker, assembly.name, "-o", "scalar.exe", cwd=directory)
                run(directory / "scalar.exe")
            for mode in ("c", "llvm-scalar", "llvm"):
                compile_source(mode, exe)
                run(exe)
            for mode in ("emit-scalar", "emit"):
                compile_source(mode, ir)
                assert (witness in ir.read_text()) == (mode == "emit"), (name, mode)
                run(llvm / "bin/llvm-as", ir, "-o", source.with_suffix(".bc"))
                if os.name != "nt":
                    run(clang, "--no-default-config", "-O2", ir, "-o", exe)
                    run(exe)
            if os.name != "nt":
                for mode in ("wasm", "wasm-scalar"):
                    compile_source(mode, ir)
                    for flags in ("-msimd128", "-mno-simd128"):
                        run(
                            clang,
                            "--no-default-config",
                            "--target=wasm32-unknown-unknown",
                            "-O2",
                            flags,
                            "-nostdlib",
                            "-Wl,--no-entry",
                            "-Wl,--export=run",
                            ir,
                            "-o",
                            wasm,
                        )
                        run(
                            args.bun,
                            "-e",
                            "const m=await WebAssembly.instantiate(await Bun.file(Bun.argv.at(-1)).arrayBuffer());process.exit(m.instance.exports.run(0,0));",
                            wasm,
                        )
        if sys.platform == "linux":
            source.write_text(guard_page())
            for mode in ("c", "llvm-scalar", "llvm"):
                compile_source(mode, exe)
                run(exe)
        for statement in (
            "simd_div!(u32,4)(&a,&a,&b);",
            "simd_shl!(u32,4)(&a,&b,&a);",
            "simd_load_partial!(u32,4)(&a,&b.lanes[0usize],5usize);",
            "simd_store_partial!(u32,4)(&a.lanes[0usize],&b,5usize);",
        ):
            source.write_text(
                """fn main(argc:i32,argv:**u8)->i32{
            var a:Simd!(u32,4)=uninit;var b:Simd!(u32,4)=uninit;
            simd_splat!(u32,4)(&a,32u32);simd_splat!(u32,4)(&b,0u32);
            """
                + statement
                + "return 0i32;}"
            )
            for mode in ("c", "llvm-scalar", "llvm"):
                compile_source(mode, exe)
                status = subprocess.run([exe], timeout=5).returncode
                assert status_matches(status, -4), (statement, mode, status)
        source.write_text(
            "fn f!(N:usize)()->unit{unroll N in 0usize..N{}}fn main(argc:i32,argv:**u8)->i32{f!(1)();return 0i32;}"
        )
        compile_source("c", exe, "conflicts with a generic")
        source.write_text(
            "record Bits!(N:usize) where N==0usize || 8usize/N>0usize{x:u8;}record Valid{bits:Bits!(0); }fn main(argc:i32,argv:**u8)->i32{return 0i32;}"
        )
        compile_source("c", exe)
        source.write_text(
            "record Bits!(N:usize) where N==0usize || f()>0usize{x:u8;}record Invalid{bits:Bits!(0); }fn main(argc:i32,argv:**u8)->i32{return 0i32;}"
        )
        compile_source("c", exe, "compile-time")
        for snippet, error in [
            ("var bad:Simd!(u8,3)=uninit;", "requirement failed"),
            ("var bad:Mask!(0)=uninit;", "requirement failed"),
            ("var bad:Simd!(bool,4)=uninit;", "fixed-width numeric"),
            ("unroll i in 8usize..1usize{}", "reversed"),
            ("unroll i in 1usize..(2usize/0usize){}", "invalid usize"),
            ("unroll i in 0usize..(argc as usize){}", "compile-time"),
            ("unroll i in 0usize..2usize{break;}", "jump crosses"),
            ("unroll i in 0usize..2usize{var i:u8=0u8;}", "conflicts"),
            ("unroll i in 0usize..4000000usize{}", "budget"),
        ]:
            source.write_text("fn main(argc:i32,argv:**u8)->i32{" + snippet + "return 0i32;}")
            compile_source("c", exe, error)
        source.write_text(
            "fn size!(N:usize)()->usize{return N;}fn main(argc:i32,argv:**u8)->i32{return size!(4294967296)() as i32;}"
        )
        compile_source("wasm", ir, "outside parameter range")
    print(
        "SIMD generic library, checked unrolling, registration, arithmetic, masks, aliasing and diagnostics passed"
    )


if __name__ == "__main__":
    main()
