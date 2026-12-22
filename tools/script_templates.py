# SPDX-License-Identifier: Apache-2.0
"""Build the closed set of native script forms from the assembly reference."""

import subprocess


def forms(work):
    obj = work / "native.o"
    data = work / "native.bin"
    subprocess.run(["as", "--64", "-o", obj, "proofs/script/native.s"], check=True)
    subprocess.run(["objcopy", "-O", "binary", "--only-section=.text", obj, data], check=True)
    code = data.read_bytes()
    symbols = subprocess.check_output(["nm", "-n", obj], text=True)
    labels = [
        (int(addr, 16), name)
        for addr, kind, name in (s.split() for s in symbols.splitlines() if " t native_" in s)
    ]
    reloc = subprocess.check_output(["readelf", "-rW", obj], text=True)
    fields = {}
    for line in reloc.splitlines():
        if "R_X86_64_" not in line:
            continue
        off, _, kind, _, name, sign, add = line.split()
        if name == "destination":
            if (kind, sign, add) != ("R_X86_64_PLT32", "-", "4"):
                raise ValueError(line)
        elif kind not in ("R_X86_64_32", "R_X86_64_32S") or add != "0":
            raise ValueError(line)
        fields[int(off, 16)] = name
    labels.append((len(code), ""))
    for (start, name), (end, _) in zip(labels, labels[1:], strict=False):
        yield name, code[start:end], {
            i - start: fields[i] for i in sorted(fields) if start <= i < end
        }


def generate(work):
    lines = [
        "// SPDX-License-Identifier: Apache-2.0",
        "",
        "// Generated from proofs/script/native.s.",
    ]
    for name, code, fields in forms(work):
        args = ["p: *ScriptBuilder"]
        for field in dict.fromkeys(fields.values()):
            if not field.startswith(("inst_", "func_")):
                ty = "*ScriptLabel" if field == "destination" else "u32"
                args.append(f"{field}: {ty}")
        lines.append("")
        head = f"fn {name}({', '.join(args)}) -> unit {{"
        if len(head) > 100:
            head = f"fn {name}(\n    " + ",\n    ".join(args) + "\n) -> unit {"
        lines.append(head)
        if fields:
            lines.append("    var start: usize = p -> used;")
        raw = "".join(f"\\x{x:02x}" for x in code)
        call = f'    script_append(p, "{raw}", {len(code)}usize);'
        if len(call) > 100:
            call = f'    script_append(\n        p,\n        "{raw}",\n        {len(code)}usize\n    );'
        lines.append(call)
        for offset, field in fields.items():
            fn = "sj_patch"
            if field.startswith("inst_"):
                field = f"offsetof(ScriptInstance, {field[5:]}) as u32"
            if field == "func_size":
                field = "sizeof(ScriptFunction) as u32"
            elif field.startswith("func_"):
                field = f"offsetof(ScriptFunction, {field[5:]}) as u32"
            if field == "destination":
                fn = "sj_link"
            lines.append(f"    {fn}(p, start + {offset}usize, {field});")
        lines.append("}")
    return ("\n".join(lines) + "\n").encode()
