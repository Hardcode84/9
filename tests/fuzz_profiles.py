# SPDX-License-Identifier: Apache-2.0
"""Generate numeric, memory, host and checked-stage cases with specified observations."""

import struct


def single(n):
    return struct.unpack("f", struct.pack("f", n))[0]


def numbers(c):
    # Round the narrow operands and each binary32 intermediate independently.
    a = c.pick("fp.a", (-1, -16777217, 16777217, -32769, -123456789))
    b = c.pick("fp.b", (1, 16777219, 2147483655, 4294967295, 65539))
    divisor = c.pick("fp.divisor", (2, 4, 8, 16))
    total = single(single(a) + single(b))
    shifted = single(total / divisor)
    answer = int(shifted)
    diff = b - a
    return f"""
fn numeric(x:i32,y:u32,z:f32)->bool{{
 var n:f32=((x as f32)+(y as f32)) / {divisor}f32;
 var d:f64=(y as f64)-(x as f64);
 var q:f64=n as f64;
 var big:u64=9223372036854775808u64+(y as u64);
 if (big as f64)!={float((1<<63)+b):.0f}f64 || (big as f32)!=9223372036854775808f32 {{return false;}}
 var nan:f32=z/z;
 var inf:f64=1f64/(z as f64);
 if (n as i64)!={answer}i64 || (d as u64)!={max(0,diff)}u64 {{return false;}}
 if (q as f32)!=n || (q as i8)!={max(-128,min(127,answer))}i8 {{return false;}}
 if (d as f32)!={int(single(diff))}f32 || (nan as u32)!=0u32 || nan==nan {{return false;}}
 return (nan as bool) && !(z as bool) && (inf as i32)==2147483647i32 && ((-inf) as u16)==0u16;
}}
fn floats()->bool{{return numeric({a}i32,{b}u32,0f32);}}
"""


def memory(c):
    width = c.pick("grid.rows", (2, 3, 7, 64, 65, 66))
    c.features.add(f"grid:{width}")
    start = c.draw("grid.offset", 5)
    stamp = 8 + c.draw("grid.stamp", 248)
    lane = c.draw("grid.lane", 8)
    row = ",".join(f"(i as u64)+{j}u64" for j in range(8))
    # Every byte copied has an initialized source, including for large copies.
    return f"""
record Layout {{ tag:u8; data:*u64; bits:u64; }}
fn element(k:usize)->u64{{return (make [u64;3]{{3u64,5u64,7u64}})[k];}}
fn memory()->bool{{
 if offsetof(Layout,data)!=sizeof(*u64) || offsetof(Layout,bits)!=2usize*sizeof(*u64) {{return false;}}
 if sizeof(Layout)!=2usize*sizeof(*u64)+8usize || alignof(Layout)!=8usize {{return false;}}
 var grid:[[u64;8];{width}]=uninit;
 var i:usize=0usize;
 while i<countof(grid){{grid[i]=make [u64;8]{{{row}}};i=i+1usize;}}
 var saved:[[u64;8];{width}]=grid;
 var p:*u64=&grid[0usize][0usize];
 var q:*u64=p+{start}isize;
 q[1usize]={stamp}u64;
 if p[{start+1}usize]!={stamp}u64 || saved[0usize][{start+1}usize]!={start+1}u64 {{return false;}}
 return saved[{width-1}usize][{lane}usize]=={width-1+lane}u64 && element({lane%3}usize)=={3+2*(lane%3)}u64;
}}
"""


def generic(c, t):
    depth = 1 + c.draw("generic.depth", 3)
    mark = 65 + c.draw("generic.mark", 24)
    value = f"make Token{{tag:{mark}i32,payload:1{t}}}"
    name = "Token"
    for _ in range(depth):
        name = f"Box!({name})"
        value = f"make {name}{{item:{value}}}"
    access = ".item" * depth
    source = f"""
extern fn emit(code:i32)->i32 foreign(scalar)="putchar";
resource Token {{tag:i32;payload:{t};}} drop release;
fn release(x:mut Token)->unit{{emit(x.tag);}}
record Box!(T){{item:T;}}
fn pass_value!(T)(x:T)->T{{return move x;}}
fn watch!(T)(x:read T)->read T from x{{return read x;}}
fn discard!(T)(x:T)->unit{{drop x;}}
fn later!(T)(x:T)->unit{{defer discard!(T)(move x);}}
fn main(argc:i32,argv:**u8)->i32{{
 var a:{name}={value};
 var b:{name}=pass_value!({name})(move a);
 {{var v:read {name}=watch!({name})(read b);if v{access}.payload!=1{t}{{trap;}}}}
 var other:Token=make Token{{tag:{mark+1}i32,payload:0{t}}};
 later!({name})(move b);
 drop other;
 return 0i32;
}}
"""
    return source, chr(mark) + chr(mark + 1), source.replace("drop other;", "drop b;drop other;")


def orders(c):
    start = 1 + c.draw("order", 60)
    return f"""
fn advance_index(cursor:*usize)->usize{{
 var k:usize=*cursor;
 *cursor=k+1usize;
 return k;
}}
fn order()->bool{{
 var cursor:usize=0usize;
 var dest:[usize;2]={{{start}usize,0usize}};
 dest[advance_index(&cursor)]=cursor;
 if dest[0usize]!=1usize || dest[1usize]!=0usize || cursor!=1usize {{return false;}}
 var signed:i8=-{start}i8;
 var byte:u8=255u8;
 return (signed as i32)==-{start}i32 && ((byte+1u8) as u16)==0u16;
}}
"""


def profiles(c, t):
    from fuzz_model import HEADER, MAIN

    calc = (
        HEADER
        + numbers(c)
        + memory(c)
        + orders(c)
        + """
fn probe()->i32{
 if !floats(){return 1i32;}
 if !memory(){return 2i32;}
 if !order(){return 3i32;}
 return 0i32;
}
"""
        + MAIN
        + "{return probe();}\n"
    )
    owned, out, bad = generic(c, t)
    borrowed = owned.replace("drop other;", "var loan:read Token=read other;drop other;drop loan;")
    start = c.draw("start", 90) + 33
    count = 3 + c.draw("actions", 7)
    events = [33 + c.draw(f"event{i}", 90) for i in range(count)]
    # Visit both instances. The rest of the schedule can select either one.
    events[0] &= ~1
    events[1] |= 1
    host = (
        HEADER
        + f"""
var total:u64=notify({start}u64,0u64);
var serial:u64=1u64;
fn tick()->unit{{}}
fn apply(amount:u64)->u64{{
 var prior:u64=total;
 total=notify(total+amount,serial);
 tick();
 serial=serial+1u64;
 return total^prior;
}}
fn peek()->u64{{return total;}}
fn fail()->unit{{trap;}}
"""
    )
    return {
        "numeric": (calc, ""),
        "generic": (HEADER + owned, out),
        "retired": (HEADER + bad, "value is uninitialized or has been moved"),
        "loan": (HEADER + borrowed, "active payload loan"),
        "state": (host, ""),
        "interface": ('extern fn notify(value:u64,serial:u64)->u64="notify";\0', ""),
        "schedule": ("".join(map(chr, [start, *events])), ""),
    }
