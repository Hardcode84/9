# SPDX-License-Identifier: Apache-2.0
"""Combine independent test programs and construct deliberate semantic discrepancies."""

import re

from fuzz_model import HEADER, MAIN

POSITIVE = ("base", "alternate", "numeric")
CAPTURES = (*POSITIVE, "state", "trap")


def combine(entries, target, controls):
    # All generated declarations are private functions and records. Keep each
    # guest's original main and give only the dispatcher external linkage.
    parts = [HEADER]
    calls = []
    traps = []
    for i, entry in enumerate(entries):
        sources = entry["sources"]
        variants = {key: sources[key][0] for key in (*POSITIVE, "trap")}
        if target == "asm":
            del variants["numeric"]
        if controls:
            variants["mutant"] = first_write(sources)
        for key, text in variants.items():
            prefix = f"guest{i}_{key}_"
            names = re.findall(r"\b(?:fn|record) (\w+)", text)
            parts.append(re.sub(r"\b(" + "|".join(names) + r")\b", prefix + r"\1", text))
            if key == "trap":
                traps.append(f"if argc=={i+2}i32{{return {prefix}main(argc,argv);}}")
            else:
                expected = int(key == "mutant")
                calls.append(f"if {prefix}probe()!={expected}i32{{return {len(calls)+1}i32;}}")
    if target == "wasm":
        parts.append("fn probe(argc:i32)->i32{var argv:**u8=null(**u8);")
    else:
        parts.append(MAIN + "{")
    parts.extend(traps)
    parts.extend(calls)
    parts.append("return 0i32;}")
    return "\n".join(parts) + "\n"


def mutate(source, old, new):
    if source.count(old) != 1:
        raise ValueError(f"expected one occurrence of {old!r}")
    return source.replace(old, new)


def first_write(sources):
    base = sources["base"][0]
    t = re.search(r"fn trial\(a:(\w+),", base)[1]
    field = "arr[0usize]." + ("cell." if "record Box " in base else "")
    step = "round=round+1usize;"
    return mutate(base, step, f"if i==1usize{{{field}v={field}v ^ 1{t};}}" + step)


def discrepancies(sources):
    yield "first-write", first_write(sources), 1
    base = sources["base"][0]
    field = "arr[0usize]." + ("cell." if "record Box " in base else "")
    step = "round=round+1usize;"
    for name, change in (
        ("wrong-field", f"{field}tag=1u8;"),
        ("branch", "seen=!seen;"),
    ):
        yield name, mutate(base, step, "if i==1usize{" + change + "}" + step), 1
    numeric = sources["numeric"][0]
    for name, old, new in (
        ("sign", "signed as i32", "(signed as u8) as i32"),
        ("width", "(byte+1u8) as u16", "(byte as u16)+1u16"),
        (
            "order",
            "dest[advance_index(&cursor)]=cursor;",
            "var rhs:usize=cursor;dest[advance_index(&cursor)]=rhs;",
        ),
        ("destination", "dest[advance_index(&cursor)]", "dest[1usize-advance_index(&cursor)]"),
    ):
        yield name, mutate(numeric, old, new), 3


def state_faults(sources):
    host = sources["state"][0]
    yield "live", mutate(host, "total^prior", "total"), b"lost live value\n"
    yield "poll", mutate(host, " tick();", ""), b"incorrect poll count\n"
