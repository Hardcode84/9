#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Check LLVM fetch pins, reuse, archive validation and failed publication."""

import hashlib
import importlib.util
import io
import json
import os
import sys
import tarfile
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
SPEC = importlib.util.spec_from_file_location("fetch_llvm", ROOT / "tools/fetch_llvm.py")
FETCH = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FETCH)
RELEASES = f"{FETCH.API}/releases?per_page=10&page=1"


def archive(channel, payload=b"test", extra=None, profile="linux_x64"):
    output = io.BytesIO()
    suffix = ".exe" if profile == "windows_x64" else ""
    files = (
        ("llvm/CMakeLists.txt",)
        if channel == "main"
        else tuple("bin/" + name + suffix for name in ("llc", "opt", "clang"))
    )
    with tarfile.open(fileobj=output, mode="w:gz") as stream:
        for name in files:
            member = tarfile.TarInfo(f"llvm/{name}")
            member.mode = 0o755
            member.size = len(payload)
            stream.addfile(member, io.BytesIO(payload))
        if extra is not None:
            stream.addfile(extra)
    return output.getvalue()


class FetchTests(unittest.TestCase):
    def test_windows_release_and_locked_reuse(self):
        self.upstream("release", "llvmorg-23.1.7", profile="windows_x64")
        windows = json.loads(self.routes[RELEASES])[0]
        self.upstream("release", "llvmorg-23.1.8")
        linux = json.loads(self.routes[RELEASES])[0]
        linux["assets"].append({"name": "clang+llvm-23.1.8-aarch64-pc-windows-msvc.tar.xz"})
        self.routes[RELEASES] = json.dumps([linux, windows]).encode()
        self.assertEqual(FETCH.resolve("release")["revision"], "llvmorg-23.1.8")
        tree = FETCH.fetch("release", self.directory, profile="windows_x64")
        self.assertEqual(tree.name, "release-llvmorg-23.1.7")
        self.assertTrue((tree / "bin/clang.exe").is_file())
        self.assertEqual(tree.parent, self.directory / "windows_x64")
        self.requests.clear()
        self.assertEqual(
            tree, FETCH.fetch("release", self.directory, locked=True, profile="windows_x64")
        )
        self.assertEqual(self.requests, [])
        (tree / "bin/clang.exe").unlink()
        with self.assertRaisesRegex(ValueError, "missing bin/clang.exe"):
            FETCH.fetch("release", self.directory, locked=True, profile="windows_x64")

    def test_release_pages_and_stability(self):
        self.upstream("release", "llvmorg-23.1.7")
        stable = json.loads(self.routes[RELEASES])[0]
        skipped = [dict(stable, draft=True), dict(stable, prerelease=True)] * 5
        self.routes[RELEASES] = json.dumps(skipped).encode()
        self.routes[f"{FETCH.API}/releases?per_page=10&page=2"] = json.dumps([stable]).encode()
        self.assertEqual(FETCH.resolve("release")["revision"], "llvmorg-23.1.7")
        self.assertEqual(len(self.requests), 2)
        with self.assertRaisesRegex(ValueError, "no stable LLVM release.*windows_x64"):
            FETCH.resolve("release", "windows_x64")

    def test_bad_release_asset_stops_selection(self):
        self.upstream("release", "llvmorg-23.1.7")
        older = json.loads(self.routes[RELEASES])[0]
        self.upstream("release", "llvmorg-23.1.8")
        newest = json.loads(self.routes[RELEASES])[0]
        asset = newest["assets"][0]
        for assets, error in (
            ([asset, asset], "duplicate"),
            ([dict(asset, digest=None)], "no SHA-256"),
        ):
            self.routes[RELEASES] = json.dumps([dict(newest, assets=assets), older]).encode()
            with self.assertRaisesRegex(ValueError, error):
                FETCH.fetch("release", self.directory)
        self.assertEqual([r.full_url for r in self.requests], [RELEASES, RELEASES])

    def test_windows_archive_paths(self):
        for name in ("llvm/bin/tool:stream", "llvm/..\\escape"):
            data = archive("release", extra=tarfile.TarInfo(name), profile="windows_x64")
            path = self.directory / "archive"
            path.write_bytes(data)
            with self.assertRaisesRegex(ValueError, "nonportable path"):
                FETCH.unpack(path, self.directory / "unpacked", "release", "windows_x64")

    def setUp(self):
        (ROOT / "build").mkdir(exist_ok=True)
        self.work = tempfile.TemporaryDirectory(dir=ROOT / "build", prefix="llvm-fetch-test-")
        self.addCleanup(self.work.cleanup)
        self.directory = Path(self.work.name)
        self.routes = {}
        self.requests = []
        self.network = patch("urllib.request.urlopen", self.open_url)
        self.network.start()
        self.addCleanup(self.network.stop)

    def open_url(self, request, timeout):
        self.requests.append(request)
        value = self.routes[request.full_url]
        if isinstance(value, Exception):
            raise value
        return io.BytesIO(value)

    def test_api_token_scope(self):
        for channel, revision in (("release", "llvmorg-23.1.3"), ("main", "a" * 40)):
            self.upstream(channel, revision)
            self.requests.clear()
            with patch.dict(os.environ, GITHUB_TOKEN="test-token"):
                FETCH.fetch(channel, self.directory)
            metadata, download = self.requests
            self.assertEqual(metadata.get_header("Authorization"), "Bearer test-token")
            self.assertFalse(download.has_header("Authorization"))
            redirect = urllib.request.HTTPRedirectHandler().redirect_request(
                metadata, None, 302, "Found", {}, "https://example.org/redirect"
            )
            self.assertFalse(redirect.has_header("Authorization"))

    def test_anonymous_fetch(self):
        self.upstream("release", "llvmorg-23.1.3")
        with patch.dict(os.environ):
            os.environ.pop("GITHUB_TOKEN", None)
            FETCH.fetch("release", self.directory)
        self.assertFalse(any(r.has_header("Authorization") for r in self.requests))

    def upstream(self, channel, revision, payload=None, profile="linux_x64"):
        data = archive(channel, profile=profile) if payload is None else payload
        if channel == "release":
            version = revision.removeprefix("llvmorg-")
            name = f"LLVM-{version}-Linux-X64.tar.xz"
            if profile == "windows_x64":
                name = f"clang+llvm-{version}-x86_64-pc-windows-msvc.tar.xz"
            url = f"https://github.com/llvm/llvm-project/releases/download/{revision}/{name}"
            metadata = {
                "tag_name": revision,
                "draft": False,
                "prerelease": False,
                "assets": [
                    {
                        "name": name,
                        "browser_download_url": url,
                        "digest": "sha256:" + hashlib.sha256(data).hexdigest(),
                    }
                ],
            }
            self.routes[RELEASES] = json.dumps([metadata]).encode()
        else:
            self.routes[f"{FETCH.API}/commits/main"] = json.dumps({"sha": revision}).encode()
            url = f"https://codeload.github.com/llvm/llvm-project/tar.gz/{revision}"
        self.routes[url] = data
        return url

    def test_refresh_and_locked_reuse(self):
        for channel, revisions in (
            ("release", ("llvmorg-23.1.3", "llvmorg-23.1.4")),
            ("main", ("a" * 40, "b" * 40)),
        ):
            with self.subTest(channel=channel):
                self.upstream(channel, revisions[0])
                first = FETCH.fetch(channel, self.directory)
                pin = json.loads((self.directory / f"{channel}.json").read_text())
                self.assertEqual(pin["revision"], revisions[0])
                self.assertEqual(pin["sha256"], hashlib.sha256(archive(channel)).hexdigest())
                self.requests.clear()
                self.assertEqual(FETCH.fetch(channel, self.directory, locked=True), first)
                self.assertEqual(self.requests, [])
                self.assertEqual(FETCH.fetch(channel, self.directory), first)
                self.assertEqual(len(self.requests), 1)
                self.upstream(channel, revisions[1])
                second = FETCH.fetch(channel, self.directory)
                self.assertNotEqual(first, second)
                self.assertTrue(first.is_dir())
                self.assertTrue(second.is_dir())

    def test_failed_refresh_preserves_selection(self):
        self.upstream("release", "llvmorg-23.1.3")
        FETCH.fetch("release", self.directory)
        selection = self.directory / "release.json"
        old = selection.read_bytes()
        url = self.upstream("release", "llvmorg-23.1.4")
        self.routes[url] = b"corrupted"
        with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
            FETCH.fetch("release", self.directory)
        self.assertEqual(selection.read_bytes(), old)
        self.assertFalse((self.directory / "release-llvmorg-23.1.4").exists())
        self.assertFalse(list(self.directory.glob(".fetch-*")))
        self.routes[url] = OSError("connection lost")
        with self.assertRaisesRegex(OSError, "connection lost"):
            FETCH.fetch("release", self.directory)
        self.assertEqual(selection.read_bytes(), old)

    def test_locked_redownload_verifies_main_digest(self):
        url = self.upstream("main", "a" * 40)
        tree = FETCH.fetch("main", self.directory)
        tree.rename(self.directory / "retained")
        del self.routes[f"{FETCH.API}/commits/main"]
        self.assertEqual(FETCH.fetch("main", self.directory, locked=True), tree)
        tree.rename(self.directory / "retained-again")
        self.routes[url] = archive("main", b"changed bytes")
        with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
            FETCH.fetch("main", self.directory, locked=True)

    def test_reject_unsafe_archive(self):
        for name, target in (("../escape", ""), ("llvm/escape", "../../escape")):
            member = tarfile.TarInfo(name)
            if target:
                member.type = tarfile.SYMTYPE
                member.linkname = target
            self.upstream("main", "a" * 40, archive("main", extra=member))
            with self.assertRaises(tarfile.FilterError):
                FETCH.fetch("main", self.directory)
            self.assertFalse((self.directory / "main.json").exists())
            self.assertFalse((self.directory / "escape").exists())

    def test_reject_missing_tools_and_pin(self):
        self.upstream("release", "llvmorg-23.1.3", archive("main"))
        with self.assertRaisesRegex(ValueError, "missing bin/llc"):
            FETCH.fetch("release", self.directory)
        with self.assertRaises(FileNotFoundError):
            FETCH.fetch("main", self.directory, locked=True)

    def test_crust_configuration(self):
        selected = self.directory / 'quote" space \u00e9'
        with (
            patch.object(FETCH, "fetch", return_value=selected),
            patch.object(sys, "argv", ["fetch_llvm.py", "release", "--locked", "--crust"]),
            patch("sys.stdout", new_callable=io.StringIO) as output,
        ):
            self.assertEqual(FETCH.main(), 0)
        encoded = "".join(f"\\x{byte:02x}" for byte in str(selected).encode())
        self.assertIn(f'const LLVM_DIRECTORY:*u8="{encoded}";', output.getvalue())

    def test_cli_reports_failure(self):
        arguments = ["fetch_llvm.py", "main", "--locked", "--directory", str(self.directory)]
        with (
            patch.object(sys, "argv", arguments),
            patch("sys.stderr", new_callable=io.StringIO) as error,
        ):
            self.assertEqual(FETCH.main(), 1)
            self.assertIn("fetch LLVM:", error.getvalue())

    def test_reject_invalid_pin_and_snapshot_identity(self):
        selection = self.directory / "main.json"
        selection.write_text('{"revision":"../../escape"}')
        with self.assertRaisesRegex(ValueError, "invalid LLVM pin"):
            FETCH.fetch("main", self.directory, locked=True)
        self.assertEqual(self.requests, [])
        self.upstream("main", "a" * 40)
        tree = FETCH.fetch("main", self.directory)
        pin = json.loads(selection.read_text())
        pin["sha256"] = "0" * 64
        (tree / ".crust-fetch.json").write_text(json.dumps(pin))
        with self.assertRaisesRegex(ValueError, "identity mismatch"):
            FETCH.fetch("main", self.directory, locked=True)


if __name__ == "__main__":
    unittest.main()
