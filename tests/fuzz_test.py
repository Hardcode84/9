#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Exercise replay, reference arithmetic and reduction with the real JIT runner."""

import argparse
import tempfile
from pathlib import Path

from fuzz import Corpus, case, read_case, reduce_case, reproduce
from fuzz_model import Expr
from fuzz_targets import Targets


def arithmetic():
    def literal(n):
        return Expr("i8", "literal", (n,))

    for op, a, b, value in (
        ("+", 127, 1, -128),
        ("*", -128, 2, 0),
        ("%", -7, 3, -1),
        ("/", -7, 3, -2),
        (">>", -128, 7, -1),
        ("<<", 3, 7, -128),
    ):
        expr = Expr("i8", op, (literal(a), literal(b)))
        assert expr.evaluate({}) == value
    assert Expr("u16", "as", (literal(-1),)).evaluate({}) == 65535


def check(targets, work):
    corpus = Corpus(work / "corpus")
    for seed in range(32):
        entry = corpus.draw(seed)
        assert case(seed, entry["choices"]) == entry
        corpus.retain(entry, [])
    reread = Corpus(corpus.path)
    assert reread.coverage == corpus.coverage
    saved = read_case(next(corpus.path.glob("input-*.json")))
    assert reproduce(targets, saved) is None

    # Invert the first comparison after generation. A correct JIT must report input one.
    def discrepancy(entry):
        source = entry["sources"]["base"][0]
        changed = source.replace("if !trial(", "if trial(", 1)
        result = reproduce(targets, {"sources": {**entry["sources"], "base": (changed, "")}})
        return result is not None and result.signature == ("jit.base.execute", "wrong result")

    original = case(236)
    assert discrepancy(original)
    reduced = reduce_case(original, discrepancy)
    assert len(reduced["choices"]) < len(original["choices"])
    assert len(reduced["sources"]["base"][0]) < len(original["sources"]["base"][0])
    assert discrepancy(reduced) and reproduce(targets, reduced) is None
    for key in ("reject", "trap"):
        invalid = original["sources"][key]
        failure = reproduce(targets, {"sources": {**original["sources"], "base": invalid}})
        phase, reason = failure.signature
        assert phase == "jit.base.execute" and invalid[1] in reason


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, required=True)
    args = parser.parse_args()
    args.targets = ("jit",)
    args.timeout = 10
    arithmetic()
    with tempfile.TemporaryDirectory(dir=args.build) as directory:
        work = Path(directory).resolve()
        check(Targets(args, work), work)
    print("Fuzzer arithmetic, corpus reload, replay, result mismatch and reduction passed")


if __name__ == "__main__":
    main()
