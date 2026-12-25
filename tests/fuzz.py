#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Generate and cross-check bounded Crust programs. Run from the repository root."""

import argparse
import json
import platform
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fuzz_batches import CAPTURES
from fuzz_corpus import Corpus, fingerprint, read_case, reduce_case
from fuzz_targets import ALL, BACKENDS, FAST, ROOT, Failure, Targets
from host import disable_core_dumps


def report(targets, entries, error):
    directory = Path(tempfile.mkdtemp(prefix="failure-", dir=targets.build / "fuzz"))
    revision = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True)
    metadata = {
        **(entries[0] if len(entries) == 1 else {"batch": entries}),
        "revision": revision.stdout.strip() if revision.returncode == 0 else "unversioned",
        "platform": platform.platform(),
        "targets": targets.targets,
        "timeout": targets.timeout,
        "signature": error.signature,
        "error": str(error),
        "commands": targets.commands,
    }
    for i, entry in enumerate(entries):
        for key, (source, _) in entry["sources"].items():
            (directory / f"{i}-{key}.crs").write_text(source)
    for path in targets.work.glob("*.capture"):
        shutil.copyfile(path, directory / path.name)
    for target in BACKENDS:
        path = targets.work / f"{target}.crs"
        if path.exists():
            shutil.copyfile(path, directory / path.name)
    path = directory / ("batch.json" if len(entries) > 1 else "failure.json")
    path.write_text(json.dumps(metadata, indent=2) + "\n")
    return path


def reproduce(targets, entries):
    try:
        targets.batch(entries)
    except Failure as error:
        return error
    return None


def reduce_batch(entries, matches):
    size = len(entries) // 2
    while size:
        for i in range(0, len(entries), size):
            trial = entries[:i] + entries[i + size :]
            if trial and matches(trial):
                entries = trial
                break
        else:
            size //= 2
    return entries


def replay(targets, record, reduce):
    entries = list(record.get("batch", [record]))
    recorded = tuple(record.get("signature", ()))
    observed = reproduce(targets, entries)
    if not observed:
        if reduce:
            raise SystemExit("Cannot reduce a passing case")
        print(f"{len(entries)} replayed cases passed")
        return
    if recorded and observed.signature != recorded:
        raise SystemExit(f"Failure changed from {recorded} to {observed}")
    if not reduce:
        raise SystemExit(f"Reproduced {len(entries)} cases\n{observed}")

    def matches(trial):
        error = reproduce(targets, trial)
        return error is not None and error.signature == observed.signature

    minimal = reduce_batch(entries.copy(), matches)
    for i, entry in enumerate(minimal):

        def replace(trial, i=i):
            return matches(minimal[:i] + [trial] + minimal[i + 1 :])

        minimal[i] = reduce_case(entry, replace)
    final = reproduce(targets, minimal)
    if final is None or final.signature != observed.signature:
        raise SystemExit("Reduced case did not reproduce consistently")
    path = report(targets, minimal, final)
    print(f"Reduced {len(entries)} cases to {len(minimal)}. Saved {path}")


def run_batch(task):
    worker, batch = task
    try:
        return worker.batch(batch)
    except Failure as error:
        # Keep the original artifacts before any single-case run can replace them.
        path = report(worker, batch, error)
        message = f"{error}\nReplay with python3 tests/fuzz.py --replay {path}"
        if len(batch) > 1:
            for entry in batch:
                failure = reproduce(worker, [entry])
                if failure:
                    single = report(worker, [entry], failure)
                    message += f"\nSeed {entry['seed']} also failed individually. Saved {single}"
                    break
        raise SystemExit(message) from error


def campaign(args, targets):
    corpus = Corpus(args.corpus, getattr(targets, "layout", None))
    promoted = sorted(args.promote.glob("input-*.json")) if args.promote else []
    if args.promote and not promoted:
        raise SystemExit("No saved inputs to promote")
    count = args.count or (len(promoted) if promoted else 32)
    if promoted and count > len(promoted):
        raise SystemExit("Requested more cases than the corpus contains")
    samples = rejected = detected = 0
    templates = set()
    arcs = set()
    buckets = set()
    guest = set()
    syntax = set()
    unique = set()
    # Feedback becomes visible only between fixed epochs. Worker count and
    # completion order cannot affect the generated inputs or corpus order.
    size = args.batch_size
    workers = [
        targets.worker(i) for i in range(min(args.jobs, (min(32, count) + size - 1) // size))
    ]
    with ThreadPoolExecutor(max_workers=len(workers)) as pool:
        for start in range(0, count, 32):
            entries = [
                read_case(promoted[i]) if promoted else corpus.draw(args.seed + i)
                for i in range(start, min(count, start + 32))
            ]
            groups = [entries[i : i + size] for i in range(0, len(entries), size)]
            for index in range(0, len(groups), len(workers)):
                wave = groups[index : index + len(workers)]
                results = pool.map(run_batch, zip(workers, wave, strict=False))
                for batch, rows in zip(wave, results, strict=True):
                    for entry, (names, changes) in zip(batch, rows, strict=True):
                        unique.add(fingerprint(entry))
                        rejected += changes
                        detected += len(entry.get("mutations", ()))
                        templates.update(names)
                        for hit in entry.get("hits", ()):
                            arcs.add(hit.split("/")[0])
                            buckets.add(hit)
                        for key in entry["features"]:
                            (guest if key.startswith("guest:") else syntax).add(key)
                        corpus.retain(entry, names)
                        samples += len(entry["outputs"])
    origin = f"corpus {args.promote}" if promoted else f"seed {args.seed}"
    print(
        f"{origin}, {count} programs, {len(unique)} unique, {samples} input pairs, "
        f"{len(syntax)} generator features, {len(guest)} modeled guest outcomes, "
        f"{corpus.spliced} splices, {corpus.skipped} discarded candidates, "
        f"checks {','.join(targets.targets)}"
    )
    if "coverage" in targets.targets:
        print(f"{len(arcs)} compiler arcs, {len(buckets)} hit buckets")
    if "proof" in targets.targets:
        native = {op for op in templates if op.startswith("native_")}
        print(
            f"{count*len(CAPTURES)} captures accepted, {rejected} changes rejected, {len(native)} native templates"
        )
    if "mutation" in targets.targets:
        print(f"{detected} deliberate discrepancies detected")


def positive(value):
    n = int(value)
    if n < 1:
        raise argparse.ArgumentTypeError("expected a positive integer")
    return n


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path("build"))
    parser.add_argument("--seed", type=int, default=236)
    parser.add_argument("--count", type=positive)
    parser.add_argument("--jobs", type=positive, default=1)
    parser.add_argument("--batch-size", type=positive, default=8)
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
    mode.add_argument("--promote", type=Path)
    args = parser.parse_args()
    if args.batch_size > 32:
        parser.error("--batch-size must be at most 32")
    if args.promote and args.corpus:
        parser.error("--promote reads a saved corpus, omit --corpus")
    if Path.cwd() != ROOT or not sys.platform.startswith("linux") or platform.machine() != "x86_64":
        parser.error("run from the repository root on Linux x86-64")
    entry = read_case(args.replay or args.reduce) if args.replay or args.reduce else {}
    groups = {"fast": FAST, "backends": BACKENDS, "all": ALL}
    if args.targets:
        args.targets = list(
            dict.fromkeys(t for name in args.targets.split(",") for t in groups.get(name, (name,)))
        )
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
