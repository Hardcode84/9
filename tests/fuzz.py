#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Generate and cross-check bounded Crust programs. Run from the repository root."""

import argparse
import hashlib
import json
import platform
import random
import subprocess
import sys
import tempfile
from pathlib import Path

from fuzz_model import Choices, generate, variants
from fuzz_targets import ALL, BACKENDS, FAST, ROOT, Failure, Targets
from host import disable_core_dumps

VERSION = 1


def case(seed, replay=None):
    choices = Choices(seed, replay)
    program = generate(choices)
    expected = [program.expected(*pair) for pair in program.inputs]
    sources = variants(program, choices, expected)
    return {
        "version": VERSION,
        "seed": seed,
        "choices": choices.values,
        "sources": sources,
        "outputs": expected,
        "features": sorted(choices.features),
    }


def read_case(path):
    saved = json.loads(path.read_text())
    if saved["version"] != VERSION:
        raise ValueError(f"{path}: unsupported generator version")
    generated = case(saved["seed"], saved["choices"])
    if {k: list(v) for k, v in generated["sources"].items()} != saved["sources"]:
        raise ValueError(f"{path}: generated sources changed, use the recorded revision")
    return saved


def changes(values):
    # First remove whole expression trees. Then simplify individual choices.
    for key in sorted(values, key=lambda k: (k.count("."), k)):
        yield {k: v for k, v in values.items() if k != key and not k.startswith(key + ".")}
    for key, value in values.items():
        for smaller in (1, value // 2):
            if 0 < smaller < value:
                yield {**values, key: smaller}


def reduce_case(current, matches):
    while True:
        values = current["choices"]
        for candidate in changes(values):
            trial = case(current["seed"], candidate)
            smaller = trial["choices"]
            if (len(smaller), sum(smaller.values())) >= (len(values), sum(values.values())):
                continue
            if matches(trial):
                current = trial
                break
        else:
            return current


class Corpus:
    def __init__(self, path, layout=None):
        self.path = path
        self.layout = layout
        self.entries = []
        self.coverage = set()
        if path:
            path.mkdir(parents=True, exist_ok=True)
            for name in sorted(path.glob("input-*.json")):
                entry = read_case(name)
                if entry.get("layout") != layout:
                    raise ValueError(
                        f"{name}: coverage build changed, choose another corpus directory"
                    )
                self.entries.append(entry["choices"])
                self.coverage.update(entry["feedback"])

    def draw(self, seed):
        fresh = case(seed)
        if not self.path or not self.entries or seed % 2 == 0:
            return fresh
        rng = random.Random(seed)
        parent = rng.choice(self.entries)
        prefix = rng.choice(
            ("yes", "no", "cond", "more", "type", "locals", "steps", "place", "indirect", "nested")
        )

        def selected(key):
            return key == prefix or key.startswith(prefix + ".")

        values = {k: v for k, v in parent.items() if not selected(k)}
        values.update((k, v) for k, v in fresh["choices"].items() if selected(k))
        return case(seed, values)

    def retain(self, entry, templates):
        features = set(entry.get("hits", entry["features"])) | {
            f"template:{op}" for op in templates
        }
        if features <= self.coverage:
            return
        self.coverage.update(features)
        if self.path:
            self.entries.append(entry["choices"])
            saved = {k: v for k, v in entry.items() if k != "hits"}
            record = (
                json.dumps({**saved, "layout": self.layout, "feedback": sorted(features)}, indent=2)
                + "\n"
            )
            name = hashlib.sha256(record.encode()).hexdigest()
            (self.path / f"input-{name}.json").write_text(record)


def report(targets, entry, error):
    directory = Path(tempfile.mkdtemp(prefix="failure-", dir=targets.build / "fuzz"))
    revision = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True)
    metadata = {
        **entry,
        "revision": revision.stdout.strip() if revision.returncode == 0 else "unversioned",
        "platform": platform.platform(),
        "targets": targets.targets,
        "timeout": targets.timeout,
        "signature": error.signature,
        "error": str(error),
        "commands": targets.commands,
    }
    for key, (source, _) in entry["sources"].items():
        (directory / f"{key}.crs").write_text(source)
    if error.signature[0] == "proof.validate":
        (directory / "module.capture").write_bytes((targets.work / "case-0.capture").read_bytes())
    path = directory / "failure.json"
    path.write_text(json.dumps(metadata, indent=2) + "\n")
    return path


def reproduce(targets, entry):
    try:
        targets.check(entry["sources"])
        if "proof" in targets.targets:
            targets.validate(1)
    except Failure as error:
        return error
    return None


def replay(targets, entry, reduce):
    recorded = tuple(entry.get("signature", ()))
    observed = reproduce(targets, entry)
    if not observed:
        if reduce:
            raise SystemExit("Cannot reduce a passing case")
        print(f"Seed {entry['seed']} passed")
        return
    if recorded and observed.signature != recorded:
        raise SystemExit(f"Failure changed from {recorded} to {observed}")
    if not reduce:
        raise SystemExit(f"Reproduced seed {entry['seed']}\n{observed}")

    def matches(trial):
        error = reproduce(targets, trial)
        return error is not None and error.signature == observed.signature

    minimal = reduce_case(entry, matches)
    final = reproduce(targets, minimal)
    if final is None or final.signature != observed.signature:
        raise SystemExit("Reduced case did not reproduce consistently")
    path = report(targets, minimal, final)
    print(f"Reduced {len(entry['choices'])} choices to {len(minimal['choices'])}. Saved {path}")


def campaign(args, targets):
    corpus = Corpus(args.corpus, getattr(targets, "layout", None))
    samples = 0
    templates_seen = set()
    batch_size = 32 if "proof" in targets.targets else 1
    for start in range(0, args.count, batch_size):
        batch = []
        try:
            for i in range(min(batch_size, args.count - start)):
                entry = corpus.draw(args.seed + start + i)
                targets.check(entry["sources"], i)
                if "coverage" in targets.targets:
                    entry["hits"] = targets.hits
                batch.append(entry)
            if "proof" in targets.targets:
                try:
                    templates = targets.validate(len(batch))
                except Failure as batch_error:
                    for entry in batch:
                        failure = reproduce(targets, entry)
                        if failure:
                            raise failure from batch_error
                    raise SystemExit(
                        f"Only the complete proof batch failed\n{batch_error}"
                    ) from batch_error
            else:
                templates = [[]]
        except Failure as error:
            path = report(targets, entry, error)
            raise SystemExit(
                f"Seed {entry['seed']}\n{error}\nReplay with python3 tests/fuzz.py --replay {path}"
            ) from error
        for generated, names in zip(batch, templates, strict=True):
            templates_seen.update(names)
            corpus.retain(generated, names)
            samples += len(generated["outputs"])
    print(
        f"{args.count} programs, {samples} input pairs, {len(corpus.coverage)} features, "
        f"seed {args.seed}, checks {','.join(targets.targets)}"
    )
    if "proof" in targets.targets:
        print(
            f"{args.count} captures accepted, {args.count} changed continuations rejected, {len(templates_seen)} template kinds"
        )


def positive(value):
    n = int(value)
    if n < 1:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return n


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path("build"))
    parser.add_argument("--seed", type=int, default=236)
    parser.add_argument("--count", type=positive, default=32)
    parser.add_argument(
        "--targets",
        help="fast, backends, all, or a comma-separated selection from " + ", ".join(ALL),
    )
    parser.add_argument("--corpus", type=Path)
    parser.add_argument("--lean", default="lean")
    parser.add_argument("--llvm", type=Path)
    parser.add_argument("--timeout", type=positive)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--replay", type=Path)
    mode.add_argument("--reduce", type=Path)
    args = parser.parse_args()
    if Path.cwd() != ROOT or not sys.platform.startswith("linux") or platform.machine() != "x86_64":
        parser.error("run from the repository root on Linux x86-64")
    entry = read_case(args.replay or args.reduce) if args.replay or args.reduce else {}
    groups = {"fast": FAST, "backends": BACKENDS, "all": ALL}
    if args.targets:
        args.targets = groups.get(args.targets, args.targets.split(","))
    else:
        args.targets = entry.get("targets", FAST)
    if not args.targets or set(args.targets) - set(ALL):
        parser.error("unknown target")
    args.timeout = args.timeout or entry.get("timeout", 30)
    disable_core_dumps()
    root = args.build / "fuzz"
    root.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=root) as work:
        targets = Targets(args, Path(work).resolve())
        if entry:
            replay(targets, entry, args.reduce)
        else:
            campaign(args, targets)


if __name__ == "__main__":
    main()
