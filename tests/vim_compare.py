# SPDX-License-Identifier: Apache-2.0

"""Compare saved bytes after identical keystrokes in Vim and CrVim."""

import argparse
import json
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEXT = "one two three\nfour five six\nseven eight nine\n"
CODE = '  foo(bar, "two words", inner(a, b));\nnext\n'
CASES = {
    "motions": (
        TEXT,
        [
            "2wdw",
            "2dd",
            "d2w",
            "Gdgg",
            "2d2w",
            "dw.",
            "ciwX\x1b",
            "wdiw",
            "wdaw",
            "wciWX\x1b",
            "2w2bX",
            "eegeX",
            "Ggex",
            "w~",
            "w3~",
            "gUw",
            "guu",
            "gUU",
            "g~w",
            "gUiw",
            "gU$",
            "2gUw",
            "3|x",
            "2$x",
            "2+x",
            "G-x",
            "2_ x",
            "G2k$x",
            "fwx",
            "2ftx",
            "dfw",
            "dft",
            "dtw",
            "$dFo",
            "$dTo",
            "ft;x",
            "ft;,x",
            "ft;X",
            "0cttHELLO\x1b",
            "fwlD",
            "fwhX",
            "w2sZ\x1b",
            "Snew\x1b",
            "wCnew\x1b",
            "Wdw",
            "2wde",
            "jmaG'ax",
            "wlmaG'ax",
            "wlmaG`ax",
            "jmdGd'd",
            "wma0d`a",
            "wma0i!\x1b`ax",
        ],
    ),
    "objects": (
        CODE,
        [
            "WdiW",
            "wciwname\x1b",
            "f(ci(new\x1b",
            "f(da(",
            "f(b",
            "f(d%",
            "%x",
            'f"di"',
            "f\"ca\"'x'\x1b",
            'f"vi"U',
            "fadi(",
            "fbya(p",
            "2f(2di(",
            "f(v%U",
            "f(i[\x1b",
        ],
    ),
    "punctuation": (
        "a.b_c  one-two  three!\n",
        [
            "Wx",
            "Ex",
            "$Bx",
            "dW",
            "cWabc\x1b",
            "2dW",
            "dE",
            "gUe",
            "wviwd",
            "2wdaw",
            "2wdiW",
            "$gEx",
        ],
    ),
    "insert": (
        TEXT,
        [
            "3ix\x1b",
            "3aXY\x1b",
            "2oabc\x1b",
            "2Oabc\x1b",
            "iabc def\x17!\x1b",
            "Aabc\x15!\x1b",
            "A!\x1b.u",
            "RAB\x1b",
            "lRXY\x1b",
            "Rabc\x7f\x1b",
            "r0",
            "2rX",
            "rß",
            'yyjA\x12"\x1b',
            'wyleA\x12"\x1b',
            'wxi\x12"\x1b',
            "iabc\x1bA\x01\x1b",
            "oabc\x1bO\x01\x1b",
        ],
    ),
    "history": (
        TEXT,
        [
            "xjxu",
            "xjxuu",
            "xjxuu\x12",
            "xjx2u",
            "ix\x1bjA!\x1buu",
            "ddpuu\x12",
            "A!\x1bj.",
            "cwfoo\x1bw.",
            "dww.",
            "2xj.",
            "xj3.",
            "iX\x1b.u",
            "iX\x1b.j.",
            "~j.",
            "rXj.",
            "dd.u",
            "ofoo\x1b.",
            "yyp",
            "qaA!\x1bjq@a",
            "qaA!\x1bjq2@a",
            "qaA!\x1bjq@a@@",
            "qaA!\x1bjq2@au",
        ],
    ),
    "visual": (
        TEXT,
        [
            "viwU",
            "VjU",
            "vl~",
            "vlcnew\x1b",
            "vllolx",
            "vllx",
            "vlllywvp",
            "yiwwviwp",
            "Vjd",
            "Vj>",
            "VJ",
            "VjJ",
            "Vj:y\nGp",
            "vll:r document\n",
            "\x16jjlI>\x1b",
            "\x16jjlA!\x1b",
            "\x16jjlcX\x1b",
            "\x16jjly$p",
            "\x16jjldP",
            "\x16jjlU",
        ],
    ),
    "syntax": (
        "  first\n    second\n  third\n",
        [
            ">>",
            ">j",
            "2>>",
            "gg>G",
            ">>j.",
            "<<",
            ">><<",
            ":set sw=2 et\n>>",
            ":set ai\nohello\x1b",
            ":set ai\nA\nnext\x1b",
            ":set ts=4 et\n0i\t\x1b",
            "I!\x1b",
            "gI!\x1b",
            "Gj0x",
        ],
    ),
    "blocks": (
        "one\n\ntwo\nthree\n\nfour\n",
        ["}x", "2}x", "G{x", "d}", "jwdap", "jjdip", "jjcapNEW\x1b", "jvapyGp"],
    ),
    "numbers": ("n = 123 -4 0xff\n", ["\x01", "10\x01", "\x18", "w2w\x01", "$\x01"]),
    "search": (
        "one tone ONE\none two one\n",
        [
            "*x",
            "2*x",
            "G#x",
            "d/two\n",
            "y/two\n$p",
            ":set ic\n/one\nx",
            ":%s/one/X/gi\n",
            ":%s/one/[&]/g\n",
            r":%s/\(one\)/\1!/g" + "\n",
            r":%s/\<one\>/X/g" + "\n",
            "/one\nnx",
            "/two\nNrx",
            ":s/one/X/\nj&",
            ":%s/o/O/g\nu",
            ":%s/one/1/g\nu\x12",
        ],
    ),
    "ex": (
        "bravo\nAlpha\nbeta\nalpha\n",
        [
            ":sort\n",
            ":sort i\n",
            ":1,2d\n",
            ":1,2y\nGp",
            ":1,2t$\n",
            ":2m0\n",
            ":2,3j\n",
            ":%j\n",
            ":%>\n",
            ":g/^a/d\n",
            ":v/^a/d\n",
            ":%normal A!\n",
            ":2,3normal I>\n",
        ],
    ),
    "registers": (
        TEXT,
        [
            '"ayyj"ap',
            '"ayiwj"ap',
            'yydd"0p',
            'yyj"_ddp',
            '"ayyj"Ayyp',
            '"ayyj"Ayy"ap',
            '"ayyj"add"ap',
            "yyp",
            "ddp",
            "Gddp",
        ],
    ),
    "unicode": (
        "aéø😃zé end\n",
        [
            "féx",
            "føx",
            "fé;x",
            "2féx",
            "df😃",
            "$Føx",
            "tøx",
            "Rß😃\x7f\x1b",
            "l2r😃",
            "liß\x7fZ\x1b",
        ],
    ),
    "sequences": (
        TEXT,
        [
            "xGVp",
            "xGVpp",
            "yyjvlp",
            "yyjVpp",
            "yyjVPP",
            "yiwjVpjp",
            "Vjvx",
            "VjVx",
            "2r\r",
            "2Rabc\x1b",
            ":%normal A!\nu",
            ":%normal A!\nu\x12",
            ":1,2copy $\n",
            ":1,2move $\n",
            ":1,2j\nu",
            ":%s/one/1/|undo\n",
        ],
    ),
}


def run_case(exe, directory, initial, keys):
    path = directory / "document"
    path.write_bytes(initial.encode())
    data = keys.encode() + b":wq\n"
    if len(exe) > 1:
        # Keep stdin open so Vim treats each normal command as one undo unit.
        with subprocess.Popen(
            [*exe, "document"],
            cwd=directory,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        ) as proc:
            try:
                proc.stdin.write(data)
                proc.stdin.flush()
                if proc.wait(timeout=4):
                    return None, proc.stderr.read()
                return path.read_bytes(), b""
            finally:
                if proc.poll() is None:
                    proc.kill()
    (directory / "input").write_bytes(data)
    result = subprocess.run(
        [*exe, "-s", "input", "document"], cwd=directory, capture_output=True, timeout=4
    )
    if result.returncode:
        return None, result.stderr[:120]
    return path.read_bytes(), b""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vim", default="vim.tiny")
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--web", metavar="JS_RUNTIME", help="run the WebAssembly build")
    target.add_argument("--editor", type=Path, default=ROOT / "build/crvim")
    args = parser.parse_args()
    # CrVim sends 0x7f for Backspace. With TERM unset Vim can decode it as Delete.
    vim = [args.vim, "-N", "-u", "NONE", "-i", "NONE", "-n", "--not-a-term", "-T", "builtin_xterm"]
    passed = failed = 0
    if args.web:
        cases = [(initial, keys) for initial, commands in CASES.values() for keys in commands]
        output = subprocess.check_output(
            [args.web, "tests/vim_web.js", "--compare"],
            input=json.dumps(cases).encode(),
            cwd=ROOT,
            timeout=60,
        )
        results = json.loads(output)
        assert len(results) == len(cases)
        web = iter(results)
    with tempfile.TemporaryDirectory(dir=ROOT / "build") as tmp:
        directory = Path(tmp)
        for group, (initial, commands) in CASES.items():
            for keys in commands:
                expected, error = run_case(vim, directory, initial, keys)
                assert expected is not None, (group, keys, error)
                if args.web:
                    actual = bytes(next(web))
                else:
                    actual, error = run_case([args.editor.resolve()], directory, initial, keys)
                if expected == actual:
                    passed += 1
                else:
                    failed += 1
                    print(
                        group,
                        repr(keys),
                        repr(expected),
                        repr(actual if actual is not None else error),
                    )
    print(f"{passed} matched, {failed} mismatched")
    raise SystemExit(bool(failed))


if __name__ == "__main__":
    main()
