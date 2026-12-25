# SPDX-License-Identifier: Apache-2.0
"""Retain novel cases, splice compatible expressions and shrink replayable generation choices."""

import hashlib
import json
import random
import re
from collections import Counter

from fuzz_model import Choices, generate, variants
from fuzz_profiles import profiles

VERSION = 2


def case(seed, replay=None):
    choices = Choices(seed, replay)
    program = generate(choices)
    expected = program.observe(choices)
    sources = variants(program, choices, expected)
    sources.update(profiles(choices, program.kind))
    visited = set()
    for pair in program.inputs:
        program.trace(*pair, visited)
    choices.features.update("guest:" + key for key in visited)
    return {
        "version": VERSION,
        "seed": seed,
        "choices": choices.values,
        "sources": sources,
        "outputs": expected,
        "nodes": choices.nodes,
        "features": sorted(choices.features),
    }


def read_case(path):
    saved = json.loads(path.read_text())
    for item in saved.get("batch", [saved]):
        if item["version"] != VERSION:
            raise ValueError(f"{path}: unsupported generator version")
        generated = case(item["seed"], item["choices"])
        if {k: list(v) for k, v in generated["sources"].items()} != item["sources"]:
            raise ValueError(f"{path}: generated sources changed, use the recorded revision")
    return saved


def inside(key, root):
    return key == root or key.startswith(root + ".")


def transplant(entry, dst, donor, src):
    values = {k: v for k, v in entry["choices"].items() if not inside(k, dst)}
    for k, v in donor["choices"].items():
        if inside(k, src):
            values[dst + k[len(src) :]] = v
    return values


def remove_item(values, key, index):
    # Rebuild lexical scopes and retype later references on regeneration.
    if key == "inputs":
        pattern = r"([ab])(\d+)"
    elif key == "locals":
        pattern = r"(v)(\d+)"
    else:
        pattern = "(" + key.removesuffix(".length") + r"_)(\d+)"
    result = {key: values[key] - 1}
    for path, value in values.items():
        if path == key:
            continue
        match = re.match(pattern, path)
        if match:
            old = int(match[2])
            if old == index:
                continue
            if old > index:
                path = match[1] + str(old - 1) + path[match.end() :]
        result[path] = value
    return result


def changes(entry):
    values = entry["choices"]
    for key in ("flow", "arity", "nested", "locals", "inputs", "steps", "short"):
        if key in values:
            yield {**values, key: 0}
    for key, count in values.items():
        if key in ("inputs", "locals") or key.endswith(".length"):
            for i in range(count + int(key == "inputs")):
                yield remove_item(values, key, i)
    nodes = entry["nodes"]
    for dst, kind in nodes.items():
        for suffix in (".l", ".r"):
            src = dst + suffix
            if src in nodes and nodes[src][:-1] == kind[:-1]:
                yield transplant(entry, dst, entry, src)
    for key in sorted(values, key=lambda k: (k.count("."), k)):
        yield {k: v for k, v in values.items() if not inside(k, key)}
    for key, value in values.items():
        for smaller in (1, value // 2):
            if 0 < smaller < value:
                yield {**values, key: smaller}


def cost(entry):
    values = entry["choices"]
    return sum(len(src) for src, _ in entry["sources"].values()), len(values), sum(values.values())


def reduce_case(current, matches):
    while True:
        for candidate in changes(current):
            trial = case(current["seed"], candidate)
            if cost(trial) < cost(current) and matches(trial):
                current = trial
                break
        else:
            return current


def fingerprint(entry):
    return hashlib.sha256(entry["sources"]["base"][0].encode()).digest()


class Corpus:
    def __init__(self, path, layout=None):
        self.path = path
        self.layout = layout
        self.parents = {}
        self.coverage = set()
        self.frequency = Counter()
        self.seen = set()
        self.skipped = 0
        self.spliced = 0
        if path:
            path.mkdir(parents=True, exist_ok=True)
            for name in sorted(path.glob("input-*.json")):
                entry = read_case(name)
                if entry.get("layout") != layout:
                    raise ValueError(
                        f"{name}: coverage build changed, choose another corpus directory"
                    )
                self.seen.add(fingerprint(entry))
                self.keep(entry, entry["feedback"])

    def keep(self, entry, feedback):
        self.coverage.update(feedback)
        self.frequency.update(feedback)
        if self.path:
            self.parents.setdefault(entry["choices"].get("type", 0), []).append(
                {"choices": entry["choices"], "nodes": entry["nodes"], "feedback": feedback}
            )

    def splice(self, rng, fresh, parents):
        # A small tournament favors parents with a rare coverage feature.
        group = rng.choices(parents, k=4)
        parent = min(group, key=lambda e: min(self.frequency[k] for k in e["feedback"]))
        donors = list(parent["nodes"].items())
        rng.shuffle(donors)
        for src, kind in donors:
            matches = [dst for dst, node in fresh["nodes"].items() if node == kind]
            if matches:
                values = transplant(fresh, rng.choice(matches), parent, src)
                if values != fresh["choices"]:
                    return case(fresh["seed"], values)
        return None

    def draw(self, seed):
        rng = random.Random(seed)
        fresh = case(seed)
        parents = self.parents.get(fresh["choices"].get("type", 0))
        if parents and seed % 2:
            for _ in range(4):
                child = self.splice(rng, fresh, parents)
                if (
                    child
                    and fingerprint(child) != fingerprint(fresh)
                    and fingerprint(child) not in self.seen
                    and set(fresh["features"]) <= self.coverage.union(child["features"])
                ):
                    self.spliced += 1
                    self.seen.add(fingerprint(child))
                    return child
                self.skipped += 1
        while fingerprint(fresh) in self.seen:
            self.skipped += 1
            fresh = case(rng.getrandbits(64))
        self.seen.add(fingerprint(fresh))
        return fresh

    def retain(self, entry, templates):
        features = set(entry["features"]) | {"template:" + op for op in templates}
        features.update("bucket:" + hit for hit in entry.get("hits", ()))
        if features <= self.coverage:
            return
        feedback = sorted(features)
        self.keep(entry, feedback)
        if self.path:
            saved = {k: v for k, v in entry.items() if k != "hits"}
            record = json.dumps({**saved, "layout": self.layout, "feedback": feedback}) + "\n"
            name = fingerprint(entry).hex()
            (self.path / f"input-{name}.json").write_text(record)
