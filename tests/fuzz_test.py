#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Exercise replay, reference arithmetic and reduction with the real JIT runner."""

import argparse
import shutil
import tempfile
from pathlib import Path

from fuzz import reduce_batch, reproduce, run_batch
from fuzz_batches import CAPTURES
from fuzz_corpus import Corpus, case, fingerprint, read_case, reduce_case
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
    seen = set()
    for seed in range(64):
        entry = corpus.draw(seed)
        assert case(seed, entry["choices"]) == entry
        assert {taken for trace in entry["outputs"] for _, taken in trace} == {False, True}
        assert fingerprint(entry) not in seen
        seen.add(fingerprint(entry))
        corpus.retain(entry, [])
    assert corpus.spliced
    assert fingerprint(corpus.draw(0)) not in seen
    reread = Corpus(corpus.path)
    assert reread.coverage == corpus.coverage
    saved = read_case(next(corpus.path.glob("input-*.json")))
    assert reproduce(targets, [saved]) is None

    # Invert the first comparison after generation. A correct JIT must report input one.
    def discrepancy(entry):
        source = entry["sources"]["base"][0]
        changed = source.replace("if !trial(", "if trial(", 1)
        result = reproduce(targets, [{"sources": {**entry["sources"], "base": (changed, "")}}])
        return result is not None and result.signature == ("jit.base.execute", "wrong result")

    original = case(236)
    assert discrepancy(original)
    reduced = reduce_case(original, discrepancy)
    assert len(reduced["choices"]) < len(original["choices"])
    assert len(reduced["sources"]["base"][0]) < len(original["sources"]["base"][0])
    assert discrepancy(reduced) and reproduce(targets, [reduced]) is None
    for key in ("reject", "trap"):
        invalid = original["sources"][key]
        failure = reproduce(targets, [{"sources": {**original["sources"], "base": invalid}}])
        phase, reason = failure.signature
        assert phase == "jit.base.execute" and invalid[1] in reason


class ChangedBatch(Targets):
    def validate(self, count):
        if count > 1:
            # Corrupt only the second capture group. Production validation and
            # all individual invocations use their ordinary code paths.
            path = self.work / "case-1-state.capture"
            header, *rest = path.read_text().splitlines()
            fields = header.split()
            fields[3] = str(int(fields[3]) + 1)
            path.write_text("\n".join([" ".join(fields), *rest]) + "\n")
        return super().validate(count)


def proof_replay(args, work):
    args.targets = ("proof",)
    targets = ChangedBatch(args, work)
    batch = [case(i) for i in (236, 238, 237)]
    try:
        run_batch((targets, batch))
    except SystemExit as error:
        path = Path(str(error).split("--replay ")[1])
    else:
        raise AssertionError("accepted changed continuation")
    record = read_case(path)
    assert record["signature"] == ["proof.validate", "wrong continuation"]
    assert [entry["seed"] for entry in record["batch"]] == [236, 238, 237]
    assert len(list(path.parent.glob("*.capture"))) == 3 * len(CAPTURES)
    assert len(record["commands"][-1]) == 1 + 3 * len(CAPTURES)
    for i in (0, 2, 1):
        assert reproduce(targets, [batch[i]]) is None
    assert (path.parent / "case-1-state.capture").read_bytes() != (
        work / "case-0-state.capture"
    ).read_bytes()
    signature = tuple(record["signature"])

    def same(entries):
        failure = reproduce(targets, entries)
        return failure is not None and failure.signature == signature

    assert same(record["batch"])
    assert (path.parent / "case-1-state.capture").read_bytes() == (
        work / "case-1-state.capture"
    ).read_bytes()
    small = reduce_batch(batch, same)
    assert len(small) == 2 and same(small)
    shutil.rmtree(path.parent)
    print("Proof batch retention, independent controls, replay and reduction passed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, required=True)
    parser.add_argument("--lean")
    args = parser.parse_args()
    args.targets = ("jit",)
    args.timeout = 10
    arithmetic()
    with tempfile.TemporaryDirectory(dir=args.build) as directory:
        work = Path(directory).resolve()
        if args.lean:
            (args.build / "fuzz").mkdir(exist_ok=True)
            proof_replay(args, work)
            return
        check(Targets(args, work), work)
    print("Fuzzer arithmetic, corpus reload, replay, result mismatch and reduction passed")


if __name__ == "__main__":
    main()
