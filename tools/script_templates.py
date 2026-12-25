# SPDX-License-Identifier: Apache-2.0
"""Build the closed set of native script forms from the assembly reference."""

import re
import subprocess
from pathlib import Path


def assemble(work, source):
    stem = source.stem
    obj = work / f"{stem}.o"
    data = work / f"{stem}.bin"
    subprocess.run(["as", "--64", "-o", obj, source], check=True)
    subprocess.run(["objcopy", "-O", "binary", "--only-section=.text", obj, data], check=True)
    symbols = subprocess.check_output(["nm", "-n", obj], text=True)
    labels = {
        name: int(addr, 16)
        for addr, kind, name in (s.split() for s in symbols.splitlines() if " t " in s)
    }
    # COFF aligns the end of .text. Exclude only the assembler's final NOP padding.
    code = data.read_bytes()
    end = labels["script_text_end"]
    if end != len(code):
        if not (end < len(code) == (end + 15) & ~15 and code[end:] == b"\x90" * (len(code) - end)):
            raise ValueError(f"unexpected assembly suffix in {source}")
        data.write_bytes(code[:end])
    return obj, data, labels


def relocations(obj, code):
    reloc = subprocess.check_output(["objdump", "-r", "-j", ".text", obj], text=True)
    fields = {}
    for line in reloc.splitlines():
        if not re.match(r"^[0-9a-fA-F]+\s", line):
            continue
        off, kind, name = line.split()
        offset = int(off, 16)
        if code[offset : offset + 4] != bytes(4) or offset in fields:
            raise ValueError(line)
        if (kind, name) in (
            ("R_X86_64_PLT32", "destination-0x0000000000000004"),
            ("IMAGE_REL_AMD64_REL32", "destination"),
        ):
            name = "destination"
        elif (
            kind not in ("R_X86_64_32", "R_X86_64_32S", "IMAGE_REL_AMD64_ADDR32")
            or name == "destination"
            or not name.isidentifier()
        ):
            raise ValueError(line)
        fields[offset] = name
    return fields


def forms(work):
    obj, data, symbols = assemble(work, Path("proofs/script/native.s"))
    code = data.read_bytes()
    labels = [(addr, name) for name, addr in symbols.items() if name.startswith("native_")]
    fields = relocations(obj, code)
    labels.append((len(code), ""))
    for (start, name), (end, _) in zip(labels, labels[1:], strict=False):
        yield name, code[start:end], {
            i - start: fields[i] for i in sorted(fields) if start <= i < end
        }


def continuation(name, code):
    # Derive the continuation from the RIP-relative LEA in each template.
    lea = bytes.fromhex("4c8d15" if name == "native_poll" else "4c8d0d")
    after = code.index(lea) + 7
    target = after + int.from_bytes(code[after - 4 : after], "little", signed=True)
    if code[target : target + 4] != bytes.fromhex("f30f1efa"):
        raise ValueError(f"{name} continuation must start with endbr64")
    return target


def generate(work):
    lines = [
        "// SPDX-License-Identifier: Apache-2.0",
        "",
        "// Generated from proofs/script/native.s.",
    ]
    for name, code, fields in forms(work):
        if name in ("native_poll", "native_direct", "native_invoke"):
            target = continuation(name, code)
            lines.extend(["", f"const SJ_{name.upper()}_PC: usize = {target}usize;"])
        args = ["p: *ScriptBuilder"]
        for field in dict.fromkeys(fields.values()):
            if not field.startswith(("inst_", "func_", "bind_", "view_")):
                ty = "*ScriptLabel" if field == "destination" else "u32"
                args.append(f"{field}: {ty}")
        lines.append("")
        head = f"fn {name}({', '.join(args)}) -> unit {{"
        # The Crust formatter counts one space per token through the closing parenthesis.
        tokens = re.findall(r"\w+|[^\s\w]", ", ".join(args) + ")")
        if len(f"fn {name}(") + sum(len(t) + 1 for t in tokens) > 100:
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
            elif field.startswith("view_"):
                field = f"offsetof(ScriptView, {field[5:]}) as u32"
            elif field == "bind_size":
                field = "sizeof(CrustScriptBinding) as u32"
            elif field.startswith("bind_"):
                field = f"offsetof(CrustScriptBinding, {field[5:]}) as u32"
            elif field == "func_size":
                field = "sizeof(ScriptFunction) as u32"
            elif field.startswith("func_"):
                field = f"offsetof(ScriptFunction, {field[5:]}) as u32"
            if field == "destination":
                fn = "sj_link"
            lines.append(f"    {fn}(p, start + {offset}usize, {field});")
        lines.append("}")
    return ("\n".join(lines) + "\n").encode()
