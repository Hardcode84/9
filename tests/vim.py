# SPDX-License-Identifier: Apache-2.0

"""Exercise the Crust editor in isolation, on a PTY and with Vim's tiny suite."""

import argparse
import fcntl
import os
import pty
import resource
import select
import shlex
import shutil
import signal
import struct
import subprocess
import tempfile
import termios
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
EDITOR = BUILD / "crvim"
REVISION = "b4ddc6c11e95cef4b372e239871fae1c8d4f72b6"


def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def upstream(work, repo):
    if not repo.exists():
        run(
            "git",
            "clone",
            "--depth=1",
            "--branch=v9.1.0000",
            "https://github.com/vim/vim.git",
            repo,
        )
    # Use the pinned blobs, independent of checkouts and previous test output.
    cases = ["test10", *(f"test{i}" for i in range(20, 28))]
    files = ["Makefile", "Make_all.mak", "dotest.in"]
    files.extend(f"{case}.{ext}" for case in cases for ext in ("ok", "in"))
    for name in files:
        blob = run(
            "git", "-C", repo, "show", f"{REVISION}:src/testdir/{name}", stdout=subprocess.PIPE
        )
        (work / name).write_bytes(blob.stdout)
    # test27 sources this local multibyte configuration. Upstream excludes it from Git.
    (work / "mbyte.vim").write_text("set encoding=utf-8\n")
    (work / "editor").symlink_to(EDITOR)
    run(
        "make",
        "-j1",
        "tinytests",
        "VIMPROG=./editor",
        "RUN_VIM=./editor -s dotest.in",
        "REDIR_TEST_TO_NULL=",
        cwd=work,
        timeout=60,
    )
    # Upstream can report a failed diff in test.log while make returns success.
    log = work / "test.log"
    if log.exists():
        raise AssertionError(log.read_text())
    for case in cases:
        assert (work / f"{case}.out").read_bytes() == (work / f"{case}.ok").read_bytes(), case
    print(f"Vim {REVISION} tinytests: {len(cases)} passed")


def receive(fd, marker):
    data = b""
    deadline = time.monotonic() + 5
    while marker not in data:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([fd], [], [], remaining)[0]:
            raise TimeoutError((marker, data[-300:]))
        chunk = os.read(fd, 65536)
        if not chunk:
            raise EOFError((marker, data[-300:]))
        data += chunk
    return data


def terminal(work, interrupt):
    path = work / "terminal"
    path.write_bytes(b"one\ntwo\n\x1b[31m\n")
    master, slave = pty.openpty()
    old = termios.tcgetattr(slave)
    proc = subprocess.Popen([EDITOR, path], stdin=slave, stdout=slave, stderr=subprocess.PIPE)
    try:
        screen = receive(master, b"\x1b[?25h")
        assert b"?[31m" in screen and b"\x1b[31m" not in screen
        if interrupt:
            proc.send_signal(signal.SIGTERM)
            assert proc.wait(timeout=5) == 1
            assert b"Terminal closed" in proc.stderr.read()
        else:
            fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 4, 160, 0, 0))
            proc.send_signal(signal.SIGWINCH)
            receive(master, b"\x1b[?25h")
            os.write(master, b"vl")
            assert b"\x1b[7mon\x1b[27m" in receive(master, b"-- VISUAL --")
            os.write(master, b"\x1bGi")
            receive(master, b"-- INSERT --")
            os.write(master, b"\x1b")
            receive(master, b"/terminal")
            os.write(master, b"ggA!\x1b:q\r")
            receive(master, b"No write since last change")
            os.write(master, b"j0iA\x1b[")
            receive(master, b"-- INSERT --")
            os.write(master, "Cß\x7fB\x1b:wq\r".encode())
            assert proc.wait(timeout=5) == 0
            assert path.read_bytes() == b"one!\nAtBwo\n\x1b[31m\n"
        assert termios.tcgetattr(slave) == old
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        proc.stderr.close()
        os.close(slave)
        os.close(master)


def batch(work):
    path = work / "file"
    script = work / "keys"
    for initial, keys, expected in [
        (b"", b"", b""),
        (b"\n", b"", b"\n"),
        (b"one\n", b"dd", b""),
        (b"", b"iX\x1bx", b"\n"),
        (b"one\ntwo\nthree\n", b"3J", b"one two three\n"),
        (b"one\ntwo\nthree\n", b"Gdgginew\x1b", b"new\n"),
        (b"one\ntwo\n", b"2r0", b"00e\ntwo\n"),
        (b"one\r\ntwo\r\n", b"oand\x1b", b"one\r\nand\r\ntwo\r\n"),
        (b"one\r\ntwo\r\n", b":set ff=unix\n", b"one\ntwo\n"),
        (b"one two three\n", b"d2w", b"three\n"),
        (b"\xc3\xa9ab", b"x", b"ab"),
        (b"ab\n", b"iX\x1bu", b"ab\n"),
        (b"foo\nfoo\n", b":%s/foo/bar/g\n", b"bar\nbar\n"),
        (b"first\n", b":new\niother\x1b:q!\nA!\x1b", b"first!\n"),
        (b"a\tb\n", b":map QQ A!\nQQ\x1b", b"a\tb!\n"),
    ]:
        path.write_bytes(initial)
        script.write_bytes(keys + b":wq\n")
        run(EDITOR, "-s", script, path, cwd=work, timeout=5)
        assert path.read_bytes() == expected, (keys, path.read_bytes())
    for keys, error in [
        (b"iX\x1b:q\n", b"No write"),
        (b":map rr rr\nrr", b"nesting"),
        (b":wq missing/file\n", b"Cannot write"),
        (b":s/[a/b/\n", b"Invalid pattern"),
        (b":unknown\n", b"Unknown command"),
    ]:
        script.write_bytes(keys)
        result = subprocess.run(
            [EDITOR, "-s", script, path], cwd=work, timeout=5, capture_output=True
        )
        assert result.returncode == 1 and error in result.stderr, (keys, result)
        assert path.read_bytes() == expected


def file_safety(work):
    path = work / "original"
    script = work / "keys"
    path.write_bytes(b"keep\n")
    path.chmod(0o640)
    script.write_bytes(b"A-long-line\x1b:wq\n")

    def limit_file_size():
        signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
        resource.setrlimit(resource.RLIMIT_FSIZE, (6, 6))

    result = subprocess.run(
        [EDITOR, "-s", script, path], preexec_fn=limit_file_size, capture_output=True, timeout=5
    )
    assert result.returncode == 1 and b"Cannot write" in result.stderr, result
    assert path.read_bytes() == b"keep\n"
    assert not list(work.glob(".crvim-*"))
    link = work / "link"
    link.symlink_to(path)
    result = subprocess.run([EDITOR, "-s", script, link], capture_output=True, timeout=5)
    assert result.returncode == 1 and b"Cannot write" in result.stderr, result
    assert path.read_bytes() == b"keep\n" and link.is_symlink()
    run(EDITOR, "-s", script, path, timeout=5)
    assert path.read_bytes() == b"keep-long-line\n"
    assert path.stat().st_mode & 0o777 == 0o640


def ssh(work):
    server = shutil.which("sshd")
    if not server:
        raise RuntimeError("The SSH test requires sshd")
    for key in ("host", "client"):
        run("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", work / key)
    (work / "known").write_text("crvim-test " + (work / "host.pub").read_text())
    (work / "server").write_text(
        f"HostKey {work}/host\nAuthorizedKeysFile {work}/client.pub\nPasswordAuthentication no\nKbdInteractiveAuthentication no\nDisableForwarding yes\nPermitTTY yes\nUsePAM no\n"
    )
    # inetd mode connects the client directly to a private server without a listener.
    cmd = [
        "ssh",
        "-tt",
        "-F",
        "/dev/null",
        "-oIdentitiesOnly=yes",
        "-oStrictHostKeyChecking=yes",
        f"-oUserKnownHostsFile={work}/known",
        "-i",
        work / "client",
        f"-oProxyCommand={shlex.quote(server)} -i -e -f {shlex.quote(str(work / 'server'))}",
        "crvim-test",
        shlex.join([str(EDITOR), str(work / "saved")]),
    ]
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        try:
            receive(proc.stdout.fileno(), b"\x1b[?1049h")
            proc.stdin.write(b"iSSH Test\x1b[D!\x1b:wq\r")
            proc.stdin.flush()
            assert proc.wait(timeout=5) == 0
        finally:
            if proc.poll() is None:
                proc.kill()
    assert (work / "saved").read_bytes() == b"SSH Tes!t\n"
    print("OpenSSH PTY passed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--upstream", type=Path)
    parser.add_argument("--ssh", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(dir=BUILD) as tmp:
        work = Path(tmp)
        if args.upstream:
            upstream(work, args.upstream)
        elif args.ssh:
            ssh(work)
        else:
            for exe in (EDITOR, BUILD / "crvim-embedded"):
                assert not run("nm", "-u", exe, stdout=subprocess.PIPE).stdout
            run(BUILD / "crvim-embedded", timeout=5)
            batch(work)
            file_safety(work)
            terminal(work, False)
            terminal(work, True)
            print("Embedded host, batch edits, PTY and terminal restoration passed")


if __name__ == "__main__":
    main()
