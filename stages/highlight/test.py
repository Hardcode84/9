# SPDX-License-Identifier: Apache-2.0

"""Check highlighting through the native tool, source runner, and user services."""

import argparse
import importlib
import json
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))
host = importlib.import_module("host")
failed_output = host.failed_output
host_run = host.run


class SourceText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.in_code = False
        self.text = []

    def handle_starttag(self, tag, attrs):
        if tag == "code":
            self.in_code = True

    def handle_endtag(self, tag):
        if tag == "code":
            self.in_code = False

    def handle_data(self, data):
        if self.in_code:
            self.text.append(data)


def run(*arguments, **kwargs):
    result = host_run([str(arg) for arg in arguments], cwd=ROOT, capture_output=True, **kwargs)
    if result.returncode:
        sys.stderr.buffer.write(result.stdout)
        sys.stderr.buffer.write(result.stderr)
        result.check_returncode()
    return result.stdout


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=ROOT / "build")
    parser.add_argument("--sanitize", action="store_true")
    args = parser.parse_args()
    build = args.build.resolve()
    work = build / "highlight-tests"
    work.mkdir(parents=True, exist_ok=True)
    tool = build / "crust-highlight"
    sources = [ROOT / "api/crust0.crs", ROOT / "api/crust0_host.crs", ROOT / "stages/ascii.crs"]
    sources += [ROOT / "stages/reader" / name for name in ("model.crs", "lex.crs")]
    sources += [
        ROOT / "stages/highlight" / name
        for name in ("model.crs", "scan.crs", "conditional.crs", "output.crs", "program.crs")
    ]
    flags = ["--cflag=-O1", "--cflag=-g"]
    if args.sanitize:
        flags += [
            "--cflag=-fsanitize=address,undefined",
            "--cflag=-fno-omit-frame-pointer",
            "--ldflag=-fsanitize=address,undefined",
        ]
        tool = work / "crust-highlight-sanitized"
        run(
            build / "crust-c",
            "-o",
            tool,
            *sources,
            ROOT / "stages/highlight/main.crs",
            *flags,
            "--ldflag",
            build / "libcrust0.a",
            "--ldflag",
            build / "libcrust0_host.a",
        )
    cases = {
        "empty": b"",
        "arrays": b"var _:[u8; // bound\n_ // inferred\n] = {1u8,}; var countof_items:usize=countof(_);_ = _;",
        "floats": b"f32 1f32 1.25e-3f32 1.2ef32 1ef32 f64 1f64 1.25e-300f64 1ef64 f64x",
        "comments": b"// fn fake() & <script>\r\nfn /* no block comments */ real()->unit{}\n",
        "strings": 'const text:*u8="a\\n<&>😀é";\r\n'.encode(),
        "names": b"var read:u32=0u32; fn move()->unit{} record R{x:u32;} // defer\n",
        "else-if": b"fn choose()->unit{if true{}else if false{}else{}}",
        "guards": (
            b"record R { ok:bool; data:Slots!(Box!(T) when ok, E when !ok);"
            b" tag:u32; extra:i32 when tag==PRESENT; }"
        ),
        "bindings": (
            b"let value(owner) = cell_new(65i64) else error(code) { return code; }\n"
            b"let // comment\n Result!(Box!(File), i32).ok(item) = move r "
            b"else bad(status) { trap; }"
        ),
        "arms": (
            b"match Outer!(T)(move x){Some(inner){match Inner(get(inner)){"
            b"Yes(y){emit(y);} No{trap;}}} Empty{}} call(v);"
        ),
        "unroll": b"record V!(T:number,N:usize) where N!=0usize {x:[T;N];} unroll i in 0usize..N { f(i); }",
        "annotations": b"@gpu.tag(n=1) fn tag()->unit{@watch var gpu:u32=0u32;}",
        "identifiers": (
            b"unroll(in); where(number); "
            b"fn let(when:i32)->i32{return when;} let(7i32); match(v); when(x);"
            b'var match:i32=0i32; obj.let(v); obj.when; "let value(owner)" // when tag'
        ),
        "editing": b"match Broken(move x; let item(a) = f() else problem(",
        "broken-string": b'"unfinished\nfn after()->unit{}\n',
        "broken-escape": b'"bad\\q" fn after()->unit{}\n',
        "numbers": b"0 42u32 0xffu8 18446744073709551615u64 0x 4oops 18446744073709551616u64\n",
        "bytes": b'// bad \xff\x00\x1b\n"\xf0\x80\x80\x80"\x00\n',
        "unicode": '😀 fn f()->unit{} // 😀\r\n"é😀"\rvar v:u32=0u32;'.encode(),
    }
    results = {}
    for name, raw in cases.items():
        source = work / (name + ".crs")
        source.write_bytes(raw)
        result = json.loads(run(tool, "--tokens", source))
        assert result["version"] == 1 and result["byteLength"] == len(raw)
        previous = 0
        classified = []
        for begin, end, kind, modifiers in result["spans"]:
            assert previous <= begin < end <= len(raw)
            assert 0 <= kind < len(result["tokenTypes"]) and 0 <= modifiers <= 3
            classified.append((raw[begin:end], result["tokenTypes"][kind], modifiers))
            previous = end
        results[name] = classified
        html = run(tool, "--html", source).decode()
        assert "<script>" not in html
        extracted = SourceText()
        extracted.feed(html)
        displayed = "".join(extracted.text)
        if name == "bytes":
            assert "\\xff\\x00\\x1b" in displayed and "\\xf0\\x80\\x80\\x80" in displayed
        else:
            assert displayed == raw.decode(), (name, displayed)
    assert [t[1:] for t in results["arrays"] if t[0] == b"_"] == [
        ("variable", 1),
        ("keyword", 0),
        ("variable", 0),
        ("variable", 0),
        ("variable", 0),
    ]
    assert (b"countof", "keyword", 0) in results["arrays"]
    assert (b"countof_items", "variable", 1) in results["arrays"]
    assert (b"read", "variable", 1) in results["names"]
    assert (b"move", "function", 1) in results["names"]
    assert [token for token in results["else-if"] if token[1] == "keyword"] == [
        (word, "keyword", 0) for word in (b"fn", b"if", b"true", b"else", b"if", b"false", b"else")
    ]
    for name in ("broken-string", "broken-escape"):
        assert results[name][0][1] == "invalid"
        assert (b"after", "function", 1) in results[name]
    assert [kind for _, kind, _ in results["numbers"]] == ["number"] * 4 + ["invalid"] * 3

    assert [kind for _, kind, _ in results["floats"]] == [
        "type",
        "number",
        "number",
        "invalid",
        "invalid",
        "type",
        "number",
        "number",
        "invalid",
        "variable",
    ]

    assert [t for t in results["guards"] if t[0] == b"when"] == [(b"when", "keyword", 0)] * 3
    for case, keywords, members, bindings in (
        (
            "bindings",
            [b"let", b"let"],
            [b"value", b"error", b"ok", b"bad"],
            [b"owner", b"code", b"item", b"status"],
        ),
        ("arms", [b"match", b"match"], [b"Some", b"Yes", b"No", b"Empty"], [b"inner", b"y"]),
        ("editing", [b"match", b"let"], [b"item", b"problem"], [b"a"]),
    ):
        spans = results[case]
        assert [s for s, k, _ in spans if k == "keyword" and s in (b"let", b"match")] == keywords
        assert [s for s, k, _ in spans if k == "property"] == members
        assert [s for s, k, m in spans if k == "variable" and m == 1] == bindings
    for name in (b"Result", b"Box", b"File", b"cell_new"):
        assert (name, "variable", 0) in results["bindings"]
    tags = results["annotations"]
    assert tags.count((b"@", "operator", 0)) == 2
    for name in (b"gpu", b"tag", b"watch"):
        assert (name, "property", 0) in tags
    assert (b"tag", "function", 1) in tags and (b"gpu", "variable", 1) in tags
    for word in (b"unroll", b"in", b"where"):
        assert (word, "keyword", 0) in results["unroll"]
    assert (b"number", "type", 0) in results["unroll"]
    for word in (b"let", b"match", b"when", b"unroll", b"in", b"where", b"number"):
        assert (word, "variable", 0) in results["identifiers"]
        assert (word, "keyword", 0) not in results["identifiers"]
    assert (b"let", "function", 1) in results["identifiers"]
    assert (b"let", "property", 0) in results["identifiers"]
    assert (b"match", "variable", 1) in results["identifiers"]
    assert (b"call", "variable", 0) in results["arms"]
    for case in ("arrays", "bindings", "guards", "arms"):
        path = work / (case + ".crs")
        assert run(tool, "--tokens", path) == run(
            build / "crust", "examples/highlight/main.crs", "--tokens", path
        )
    heap = ROOT / "examples/owned-result/heap.crs"
    html = run(tool, "--html", heap)
    assert html.count(b'<span class="hl-keyword">let</span>') == 3
    assert b'<span class="hl-variable">Result</span>' in html
    actual = ROOT / "examples/hello/main.crs"
    native = run(tool, "--tokens", actual)
    interpreted = run(build / "crust", "examples/highlight/main.crs", "--tokens", actual)
    assert native == interpreted
    custom = ROOT / "examples/reader-switch/main.crs"
    tokens = json.loads(
        run(build / "crust", "examples/highlight/reader-switch.crs", "--tokens", custom)
    )
    raw = custom.read_bytes()
    assert (b"Hello from a reader written in CRUST!", "string") in [
        (raw[begin:end], tokens["tokenTypes"][kind]) for begin, end, kind, _ in tokens["spans"]
    ]
    crlf = work / "reader-switch-crlf.crs"
    crlf.write_bytes(custom.read_text().replace("\n", "\r\n").encode())
    tokens = json.loads(
        run(build / "crust", "examples/highlight/reader-switch.crs", "--tokens", crlf)
    )
    raw = crlf.read_bytes()
    assert (b"Hello from a reader written in CRUST!", "string") in [
        (raw[begin:end], tokens["tokenTypes"][kind]) for begin, end, kind, _ in tokens["spans"]
    ]
    unresolved = json.loads(
        run(build / "crust", "examples/highlight/reader-switch.crs", "--tokens", actual)
    )
    assert unresolved["tokenTypes"][unresolved["spans"][0][2]] == "unresolved"
    effect = work / "must-not-exist"
    malicious = work / "effect.crs"
    malicious.write_text(f'crust0_host_write_file("{effect}","bad",3usize);\n')
    run(tool, "--tokens", malicious)
    assert not effect.exists(), "the highlighter executed its input"
    for operands in ([], ["--wrong", str(actual)], [str(work / "missing.crs")]):
        failure = host_run([str(tool), *operands], capture_output=True)
        assert failure.returncode != 0 and failure.stderr and not failure.stdout
    with failed_output() as stream:
        failure = host_run([str(tool), str(actual)], stdout=stream, stderr=subprocess.PIPE)
        assert failure.returncode != 0 and b"cannot write" in failure.stderr

    budget = work / "budget.crs"
    budget.write_bytes(b";" * 500000)
    assert len(json.loads(run(tool, "--tokens", budget))["spans"]) == 500000
    budget.write_bytes(b";" * 500001)
    failure = host_run([str(tool), "--tokens", str(budget)], capture_output=True)
    assert failure.returncode != 0 and not failure.stdout
    assert b"highlight span limit exceeded" in failure.stderr
    host_run([str(tool), "--html", str(budget)], stdout=subprocess.DEVNULL, check=True)

    run(
        build / "crust-c",
        "-o",
        work / "library-tests",
        *sources,
        ROOT / "stages/highlight/test.crs",
        *flags,
        "--ldflag",
        build / "libcrust0.a",
        "--ldflag",
        build / "libcrust0_host.a",
    )
    large = work / "large.crs"
    large.write_text(
        "// allocation and output growth\n"
        + "fn sample()->u32{match Choice(x){Left(v){return v;}Right{trap;}}}\n" * 1000
    )
    production = [*sorted((ROOT / "api").glob("*.crs")), *sorted((ROOT / "stages").rglob("*.crs"))]
    run(work / "library-tests", large, *production)
    print(
        f"Highlighting: {len(cases)} boundary inputs, {len(production)} strict lexer comparisons, "
        "all allocation failures, 11 rejected API contracts, token budget, native/root equivalence, custom grammar, "
        "effect isolation, and I/O errors passed"
    )


if __name__ == "__main__":
    main()
