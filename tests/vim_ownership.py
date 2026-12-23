# SPDX-License-Identifier: Apache-2.0

"""Check client code against the editor's production ownership interfaces."""

import argparse
import subprocess
import tempfile
from pathlib import Path

COPY = "copy of a resource requires an explicit move"
MOVED = "value is uninitialized or has been moved"
CONFLICT = "access conflicts with an active payload loan"
CURSOR = "var cursor:read usize=editor_cursor(read a);"


def client(body):
    return (
        """
fn probe(host:mut VimHost)->bool{
    var a:Editor=editor_open(mut host,256usize);
    if !editor_ready(read a){return false;}
"""
        + body
        + "\n}\n"
    )


def cases():
    yield client(
        CURSOR
        + """var start:bool=cursor==0usize;
        var b:Editor=move a;
        if !editor_send(mut b,105usize){return false;}
        drop b;
        return start && host_ok(read host);"""
    ), None
    for code, error in (
        ("var b:Editor=a;return true;", COPY),
        ("var b:VimHost=host;return true;", COPY),
        ("var b:Editor=move a;return editor_ready(read a);", MOVED),
        ("drop a;drop a;return true;", MOVED),
        ("editor_drop(mut a);return true;", "destructor calls require drop of an owned value"),
        (
            "return a.session!=null(*VimSession);",
            "opaque fields are private to the trusted implementation",
        ),
        (
            "var p:*VimSession=active_session(mut a);return true;",
            "pointer results require a declared cursor lifetime",
        ),
        ("var b:Editor=editor_open(mut host,42usize);return true;", CONFLICT),
        ("var b:Editor=move a;return host_ok(read host);", CONFLICT),
        (CURSOR + "drop a;return cursor==0usize;", CONFLICT),
        (CURSOR + "editor_send(mut a,1usize);return cursor==0usize;", CONFLICT),
        (
            "var v:read Editor=read a;return editor_send(mut v,1usize);",
            "shared loan cannot grant mutable access",
        ),
    ):
        yield client(code), error
    yield """
fn probe(s:mut VimSession)->bool{
    var q:mut KeyInput=key_input(mut s);
    vim_send(mut s,105usize);
    return q.queue_size==0usize;
}
""", CONFLICT
    yield """
fn probe(s:mut VimSession)->bool{
    var t:VimScratch=scratch_open(mut s);
    vim_send(mut s,105usize);
    return scratch_ready(read t);
}
""", CONFLICT


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--crust", default="build/crust")
    parser.add_argument("--web", action="store_true")
    args = parser.parse_args()
    command = [args.crust, "examples/vim/main.crs"]
    if args.web:
        command.append("--web")
    with tempfile.TemporaryDirectory(dir="build") as directory:
        path = Path(directory) / "client.crs"
        for code, error in cases():
            path.write_text(code)
            result = subprocess.run([*command, "--check", path], capture_output=True, text=True)
            if error is None and result.returncode == 0:
                continue
            if (
                error
                and result.returncode == 1
                and any(
                    f"{path}:" in line and f"error: {error}" in line
                    for line in result.stderr.splitlines()
                )
            ):
                continue
            raise SystemExit(
                f"{code}\nExpected {error or 'success'}, got {result.returncode}\n"
                f"{result.stdout}{result.stderr}"
            )
    print("Editor ownership checks passed")


if __name__ == "__main__":
    main()
