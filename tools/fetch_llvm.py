#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Fetch official LLVM release tools or a main source snapshot into a local cache."""

import argparse
import hashlib
import http.client
import json
import os
import platform
import re
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

from fetch_lock import acquire

API = "https://api.github.com/repos/llvm/llvm-project"
DEFAULT_DIRECTORY = Path(__file__).resolve().parents[1] / "build/toolchains/llvm"


def open_url(url, *, token=None):
    request = urllib.request.Request(url, headers={"User-Agent": "crust-llvm-fetch"})
    if token:
        request.add_unredirected_header("Authorization", f"Bearer {token}")
    return urllib.request.urlopen(request, timeout=60)


def github_json(path):
    with open_url(f"{API}/{path}", token=os.environ.get("GITHUB_TOKEN")) as response:
        return json.load(response)


def release_asset(profile):
    """Select the first stable release with the requested host archive."""
    page_size = 10
    page = 1
    while True:
        releases = github_json(f"releases?per_page={page_size}&page={page}")
        for release in releases:
            tag = release["tag_name"]
            if release["draft"] or release["prerelease"]:
                continue
            if not re.fullmatch(r"llvmorg-\d+\.\d+\.\d+", tag):
                continue
            version = tag.removeprefix("llvmorg-")
            name = f"LLVM-{version}-Linux-X64.tar.xz"
            if profile == "windows_x64":
                name = f"clang+llvm-{version}-x86_64-pc-windows-msvc.tar.xz"
            assets = [asset for asset in release["assets"] if asset["name"] == name]
            if len(assets) > 1:
                raise ValueError(f"release has duplicate {name} assets")
            if assets:
                return tag, assets[0]
            print(f"Skipping {tag}: no {name} asset", file=sys.stderr)
        if len(releases) < page_size:
            raise ValueError(f"no stable LLVM release has an archive for {profile}")
        page += 1


def resolve(channel, profile="linux_x64"):
    if channel == "main":
        revision = github_json("commits/main")["sha"]
        if not re.fullmatch(r"[0-9a-f]{40}", revision):
            raise ValueError("upstream main response has no full commit ID")
        return {
            "channel": channel,
            "revision": revision,
            "url": f"https://codeload.github.com/llvm/llvm-project/tar.gz/{revision}",
            "sha256": None,
        }
    tag, asset = release_asset(profile)
    name = asset["name"]
    digest = asset.get("digest") or ""
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise ValueError(f"release asset {name} has no SHA-256 digest")
    return {
        "channel": channel,
        "revision": tag,
        "url": asset["browser_download_url"],
        "sha256": digest.removeprefix("sha256:"),
    }


def validate_pin(pin, channel):
    revision = r"[0-9a-f]{40}" if channel == "main" else r"llvmorg-\d+\.\d+\.\d+"
    if (
        set(pin) != {"channel", "revision", "url", "sha256"}
        or pin["channel"] != channel
        or not isinstance(pin["revision"], str)
        or not re.fullmatch(revision, pin["revision"])
        or not isinstance(pin["url"], str)
        or not pin["url"].startswith("https://")
        or not isinstance(pin["sha256"], str)
        or not re.fullmatch(r"[0-9a-f]{64}", pin["sha256"])
    ):
        raise ValueError("invalid LLVM pin; expected channel, revision, HTTPS URL and SHA-256")


def download(pin, destination):
    digest = hashlib.sha256()
    print(f"Downloading {pin['url']}", file=sys.stderr, flush=True)
    with open_url(pin["url"]) as response, destination.open("wb") as output:
        while block := response.read(1024 * 1024):
            output.write(block)
            digest.update(block)
    actual = digest.hexdigest()
    if pin["sha256"] is not None and actual != pin["sha256"]:
        raise ValueError(f"LLVM archive SHA-256 mismatch: expected {pin['sha256']}, got {actual}")
    return {**pin, "sha256": actual}


def unpack(archive, destination, channel, profile="linux_x64"):
    if not hasattr(tarfile, "data_filter"):
        raise ValueError("LLVM extraction requires Python with tarfile.data_filter")

    def checked(member, path):
        if profile == "windows_x64" and any(
            character in member.name + member.linkname for character in ("\\", ":")
        ):
            raise ValueError("Windows LLVM archive contains a nonportable path")
        return tarfile.data_filter(member, path)

    with tarfile.open(archive) as source:
        source.extractall(destination, filter=checked)
    children = list(destination.iterdir())
    if len(children) != 1 or not children[0].is_dir() or children[0].is_symlink():
        raise ValueError("LLVM archive must contain one top-level directory")
    tree = children[0]
    validate_tree(tree, channel, profile)
    return tree


def validate_tree(tree, channel, profile):
    suffix = ".exe" if profile == "windows_x64" else ""
    required = (
        ("llvm/CMakeLists.txt",)
        if channel == "main"
        else (f"bin/llc{suffix}", f"bin/opt{suffix}", f"bin/clang{suffix}")
    )
    for path in required:
        if not (tree / path).is_file():
            raise ValueError(f"LLVM archive is missing {path}")


def save_json(path, data):
    path.write_text(json.dumps(data, indent=2) + "\n")


def fetch(channel, directory, locked=False, profile="linux_x64"):
    """Return an immutable snapshot path; publish its pin only after a successful fetch."""
    directory.mkdir(parents=True, exist_ok=True)
    if channel == "release" and profile == "windows_x64":
        directory = directory / profile
        directory.mkdir(parents=True, exist_ok=True)
    with (directory / ".fetch.lock").open("a+b") as lock:
        acquire(lock)
        return fetch_locked(channel, directory, locked, profile)


def fetch_locked(channel, directory, locked, profile="linux_x64"):
    selection = directory / f"{channel}.json"
    if locked:
        pin = json.loads(selection.read_text())
        validate_pin(pin, channel)
    else:
        pin = resolve(channel, profile)
    destination = directory / f"{channel}-{pin['revision']}"
    if destination.exists():
        stored = json.loads((destination / ".crust-fetch.json").read_text())
        validate_pin(stored, channel)
        expected = {**pin, "sha256": pin["sha256"] or stored["sha256"]}
        if stored != expected:
            raise ValueError(f"LLVM snapshot identity mismatch at {destination}")
        validate_tree(destination, channel, profile)
        pin = stored
    else:
        with tempfile.TemporaryDirectory(prefix=".fetch-", dir=directory) as work:
            work = Path(work)
            archive = work / "archive"
            pin = download(pin, archive)
            print(f"Extracting {pin['revision']}", file=sys.stderr, flush=True)
            tree = unpack(archive, work / "unpacked", channel, profile)
            save_json(tree / ".crust-fetch.json", pin)
            tree.rename(destination)
    with tempfile.TemporaryDirectory(prefix=".pin-", dir=directory) as work:
        temporary = Path(work) / "pin.json"
        save_json(temporary, pin)
        temporary.replace(selection)
    return destination


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("channel", choices=("release", "main"))
    parser.add_argument("--directory", type=Path, default=DEFAULT_DIRECTORY)
    parser.add_argument("--profile", choices=("linux_x64", "windows_x64"))
    parser.add_argument(
        "--locked", action="store_true", help="reuse the recorded pin without resolving upstream"
    )
    parser.add_argument(
        "--crust", action="store_true", help="print a Crust LLVM_DIRECTORY constant"
    )
    args = parser.parse_args()
    profile = args.profile
    if profile is None:
        profile = {("Linux", "x86_64"): "linux_x64", ("Windows", "AMD64"): "windows_x64"}.get(
            (platform.system(), platform.machine())
        )
    if args.channel == "release" and profile is None:
        parser.error("release tools require Linux or Windows x86-64, or an explicit --profile")
    try:
        directory = fetch(
            args.channel, args.directory.resolve(), args.locked, profile or "linux_x64"
        )
        if args.crust:
            quoted = "".join(f"\\x{byte:02x}" for byte in str(directory).encode())
            print("// SPDX-License-Identifier: Apache-2.0\n")
            print(f'const LLVM_DIRECTORY:*u8="{quoted}";')
        else:
            print(directory)
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        tarfile.TarError,
        http.client.HTTPException,
    ) as error:
        print(f"fetch LLVM: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
