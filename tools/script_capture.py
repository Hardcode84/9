# SPDX-License-Identifier: Apache-2.0
"""Check native function captures against the assembly and scalar vocabularies."""

import os

from script_templates import continuation, forms

NAMED_IMPORT = "native_import_windows" if os.name == "nt" else "native_import_linux"

# Independent x86-64 layout for the protected fields used by native.s.
LAYOUT = {
    "func_size": 64,
    "func_invoke": 0,
    "func_signature": 8,
    "bind_size": 24,
    "bind_call": 8,
    "bind_user": 16,
    "inst_view": 0,
    "view_site": 16,
    "inst_functions": 24,
    "inst_row": 40,
    "inst_last": 48,
    "inst_stride": 56,
    "inst_pc": 64,
    "inst_base": 72,
    "inst_limit": 80,
    "inst_bindings": 88,
    "inst_service": 96,
    "inst_check": 104,
    "inst_callback": 112,
    "inst_interrupt": 128,
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def scalar_forms(data):
    code = data.read_bytes()
    # The first six forms have fixed positions in Check.lean.
    args = [{}, {2: "lo", 6: "hi"}, *[{3: "disp"}] * 4]
    i = 0
    while code:
        n = code[0]
        require(0 < n < len(code), "invalid reference length")
        yield "landing" if i == 0 else "scalar", code[1 : n + 1], args[i] if i < len(args) else {}
        code = code[n + 1 :]
        i += 1


def decode(code, pc, vocabulary):
    for name, template, fields in vocabulary:
        actual = bytearray(code[pc : pc + len(template)])
        if len(actual) != len(template):
            continue
        values = {}
        for i, key in fields.items():
            value = int.from_bytes(actual[i : i + 4], "little", signed=key == "destination")
            if key in values and values[key] != value:
                break
            values[key] = value
            actual[i : i + 4] = template[i : i + 4]
        else:
            if actual == template:
                if "destination" in values:
                    offset = next(i for i, key in fields.items() if key == "destination")
                    values["destination"] += pc + offset + 4
                return name, values, pc + len(template)
    raise ValueError(f"unrecognized instruction at {pc}: {code[pc:pc+16].hex()}")


def check_fields(name, fields, slots, signatures, count, arena):
    for key, value in fields.items():
        if key.startswith(("inst_", "func_", "bind_", "view_")):
            require(value == LAYOUT[key], f"wrong offset for {key}")
    if "bits" in fields:
        require(fields["bits"] in (8, 16, 32, 64), "bad arithmetic width")
    if name == "native_invoke":
        require(fields["count"] == count, "incorrect function count")
        arity = signatures.get(fields["signature"])
        require(arity is not None, "missing signature in capture")
        offset = fields["slot"]
        require(offset % 8 == 0 and offset + (1 + arity) * 8 <= slots * 8, "call row overflow")
    if "width" in fields:
        width = fields["width"]
        offset = fields["slot"]
        require(0 < width <= 2**31 and offset + width <= slots * 8, "copy row overflow")
        if name.startswith(("native_read", "native_write")):
            require(width <= arena, "copy exceeds arena")
            if name.endswith("_large"):
                require(fields["limit"] == arena + 4096 - width, "wrong copy limit")
            else:
                require(width <= 4097, "copy exceeds padding at final byte")
        if name == "native_copy":
            require(offset <= fields["source"] <= slots * 8 - width, "invalid forward copy")
        if name == "native_element":
            require(
                fields["source"] + 8 <= slots * 8
                and 0 < fields["count"]
                and offset + fields["count"] * width <= fields["source"],
                "invalid element range",
            )


def check_function(record, vocabulary, signatures, imports, entries, base, spans):
    slots, signature, arity, frame, invoke, arena, *raw = record
    code = bytes(raw)
    pc, names, targets = 0, {}, []
    pending_poll = None
    while pc < len(code):
        name, fields, end = decode(code, pc, vocabulary)
        names[pc] = name
        check_fields(name, fields, slots, signatures, len(entries) + len(imports), arena)
        if pending_poll is not None and name != "scalar":
            require(name == "native_poll" and fields["loc"] == pending_poll, "wrong import poll")
            pending_poll = None
        if name == NAMED_IMPORT:
            index = fields["binding"]
            require(index < len(imports), "binding outside import table")
            require(fields["arity"] == imports[index], "wrong import arity")
            offset = fields["slot"]
            require(
                offset < 2**31
                and offset % 8 == 0
                and offset + (1 + imports[index]) * 8 <= slots * 8,
                "import row overflow",
            )
            pending_poll = fields["loc"]
        if name == "native_direct":
            callee = entries.get(base + fields["destination"])
            require(callee is not None, "direct call outside entry table")
            require(
                fields["slot"] % 8 == 0 and fields["slot"] + (callee + 1) * 8 <= slots * 8,
                "direct call overflow",
            )
        elif "destination" in fields:
            targets.append((pc, fields["destination"]))
        if name == "native_enter":
            require(pc == invoke and fields["frame"] == frame, "incorrect callee entry")
        if name.startswith("native_param"):
            require(
                pc > invoke and fields["field"] + int(name[-1]) <= frame, "parameter outside frame"
            )
            require(
                fields["source"] == 8 * (len(names) - list(names).index(invoke) - 1),
                "parameter order",
            )
        pc = end
    pcs = list(names)
    sequence = list(names.values())
    require(sequence[:3] == ["native_prefix", "landing", "native_poll"], "missing entry poll")
    require(sequence.count("native_prefix") == sequence.count("landing") == 1, "extra entry")
    if signature == 0:
        require(arity == 0 and invoke == len(code), "initializer has a call entry")
        require(sequence[-1] == "native_return", "initializer can fall through")
    else:
        require(
            names.get(invoke) == "native_enter" and sequence[-1] == "native_jump", "bad call entry"
        )
        require(
            sequence[-arity - 3 : -arity - 1] == ["native_return", "native_enter"],
            "fallthrough into call entry",
        )
        require(
            all(op.startswith("native_param") for op in sequence[-arity - 1 : -1]), "bad prologue"
        )
    boundaries = set()
    for src, dst in targets:
        i = pcs.index(src)
        require(dst in names and pcs[2] <= dst < invoke, "transfer outside function body")
        if src > invoke:
            require(dst == pcs[2], "callee skipped entry poll")
        elif names[src] == "native_invoke":
            require(sequence[i + 1] == "native_poll" and dst == pcs[i + 2], "bad continuation")
        elif dst <= src:
            require(
                names[src] == "native_jump" and sequence[i - 1] == "native_poll" and dst < src,
                "missing poll",
            )
        boundaries.add(dst)
    for src, dst in targets:
        if dst < src < invoke:
            require(src not in boundaries, "branch skips poll")
    start = None
    for pc, name in names.items():
        if start is not None and (name != "scalar" or pc in boundaries):
            print(slots, *code[start:pc], file=spans)
            start = None
        if start is None and name == "scalar":
            start = pc
    return set(sequence)


def check_capture(work, capture, data, span_file):
    native = [
        form
        for form in forms(work)
        if form[0] not in ("native_import_linux", "native_import_windows")
        or form[0] == NAMED_IMPORT
    ]
    vocabulary = sorted(native + list(scalar_forms(data)), key=lambda form: -len(form[1]))
    records = [list(map(int, line.split())) for line in capture.read_text().splitlines()]
    records.pop(0)  # Lean checks the continuation table.
    for record in records[1:]:
        del record[6 : 7 + 2 * record[2]]
    require(len(records) >= 2 and records[-1][1] == 0, "missing initializer")
    count, *header = records.pop(0)
    require(len(header) == 2 * count, "malformed import table")
    imports = header[1::2]
    signatures = {record[1]: record[2] for record in records[:-1]}
    for signature, arity in zip(header[::2], imports, strict=True):
        require(signatures.setdefault(signature, arity) == arity, "import signature mismatch")
    require(0 not in signatures, "initializer in function table")
    entries = {}
    bases = []
    base = 0
    for record in records:
        bases.append(base)
        if record[1]:
            entries[base + record[4]] = record[2]
        base += len(record) - 6
    covered = set()
    with span_file.open("w") as spans:
        for i, record in enumerate(records):
            try:
                if record[1]:
                    require(signatures[record[1]] == record[2], "signature arity mismatch")
                covered.update(
                    check_function(
                        record, vocabulary, signatures, imports, entries, bases[i], spans
                    )
                )
            except ValueError as error:
                raise SystemExit(f"function {i}: {error}") from error
    missing = {name for name, _, _ in native} - covered
    require(not missing, f"uncovered native templates: {sorted(missing)}")
    print(f"Checked {len(entries)} functions, one initializer and {len(native)} native templates")


def write_patterns(work):
    """Supply the target ABI assembly vocabulary independently of the capture."""
    patterns = []
    for name, code, fields in forms(work):
        if name.startswith("native_import_") and name != NAMED_IMPORT:
            continue
        resume = (
            continuation(name, code)
            if name in ("native_poll", "native_direct", "native_invoke")
            else 0
        )
        template = bytearray(code)
        patches = []
        for offset, field in fields.items():
            if field.startswith(("inst_", "func_", "bind_", "view_")):
                template[offset : offset + 4] = LAYOUT[field].to_bytes(4, "little")
            else:
                patches.append(f'({offset}, "{field}")')
        patterns.append(f'  ("{name}", {resume}, {list(template)}, [{", ".join(patches)}])')
    (work / "Patterns.lean").write_text(
        "-- SPDX-License-Identifier: Apache-2.0\n"
        "def Script.nativeForms : List (String × Nat × List Nat × List (Nat × String)) := [\n"
        + ",\n".join(patterns)
        + "]\n",
        encoding="utf-8",
    )


def corrupt_captures(work, capture, data):
    """Exercise the Lean validator directly on modified final code and metadata."""
    rows = [list(map(int, line.split())) for line in capture.read_text().splitlines()]
    native = list(forms(work))
    vocabulary = sorted(native + list(scalar_forms(data)), key=lambda form: -len(form[1]))
    fields = {name: {key: pos for pos, key in patches.items()} for name, _, patches in native}
    positions = {}
    for i, row in enumerate(rows[2:], 2):
        start = 7 + row[2] * 2
        code = bytes(row[start:])
        pc = 0
        while pc < len(code):
            name, _, end = decode(code, pc, vocabulary)
            if name == "scalar":
                if code[pc:end].startswith(b"\x48\x21\xc8"):
                    positions.setdefault("mask", (i, start + pc))
                if code[pc:end].startswith(b"\x48\x89\x87"):
                    positions.setdefault("slot", (i, start + pc + 3))
            else:
                positions.setdefault(name, (i, start + pc))
            pc = end

    def patch(name, field, value):
        row, start = positions[name]
        offset = start + (fields[name][field] if field else 0)
        return row, offset, list(value.to_bytes(4, "little"))

    cases = {
        "entry": (2, 6, [9]),
        "host-parameter": (2, 7, [rows[2][3]]),
        "continuation": (0, 3, [rows[0][3] + 1]),
        "owner": (0, 4, [0]),
        "poll-slot": (0, 6, [0]),
        "mask": (*positions["mask"], [0x90] * 3),
        "slot": patch("slot", None, 0xFFFFFFF8),
        "register": patch("native_poll", "inst_callback", 0),
        "branch-middle": patch("native_false", "destination", 1),
        "unpolled-backedge": patch("native_false", "destination", 0xFFFFFFF7),
        "direct": patch("native_direct", "destination", 0),
        "indirect": patch("native_invoke", "count", 0),
        "signature": patch("native_invoke", "signature", 0x7FFFFFFF),
        "binding": patch(NAMED_IMPORT, "binding", rows[1][0]),
        "argument": patch(NAMED_IMPORT, "slot", rows[2][0] * 8),
        "copy": patch("native_copy", "source", 0xFFFFFFFF),
        "limit": patch("native_write_large", "limit", 0),
        "frame": patch("native_enter", "frame", 0xFFFFFFFF),
        "parameter": patch("native_param8", "field", 0xFFFFFFFF),
    }
    for name, (row, offset, replacement) in cases.items():
        old = rows[row][offset : offset + len(replacement)]
        require(len(old) == len(replacement) and old != replacement, f"invalid mutation {name}")
        rows[row][offset : offset + len(replacement)] = replacement
        path = work / f"reject-{name}.txt"
        path.write_text("".join(" ".join(map(str, r)) + "\n" for r in rows))
        rows[row][offset : offset + len(replacement)] = old
        yield f"reject:{path}"
