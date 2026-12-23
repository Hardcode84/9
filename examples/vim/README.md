<!-- SPDX-License-Identifier: Apache-2.0 -->

# Crust Vim editor

## Run the terminal example

Use Linux x86-64 and an ANSI terminal. Run these commands from the repository root.
Run the first command only if the LLVM release pin is absent.

```sh
make fetch-llvm-release
make vim
build/crvim notes.txt
```

Press `i` to insert text. Press Escape to return to Normal mode. Type `:wq` and
press Enter to save and close the file. Use `:q!` to discard changes.

For SSH, install the executable on the remote Linux x86-64 host. Request a
pseudo-terminal. For example, run this command if the remote PATH includes the
directory that contains `crvim`.

```sh
ssh -t host crvim notes.txt
```

[The build root](main.crs) selects the pinned LLVM backend. The compiler
bootstrap uses the repository C seed. All editor sources are Crust.
The linker uses the system assembly entry point in `Scrt1.o`.
[The startup code](start.crs) calls the program and exits through a Linux
system call. The executable has no libc dependency.

## Edit text

| Task | Input |
| --- | --- |
| Move | Arrow keys, `h j k l`, `w b e`, `0 ^ $`, `gg`, `G`, `12G` |
| Insert | `i I a A o O`, Enter, Backspace, Delete, Escape |
| Change text | `d c y` with a motion, `dd cc yy`, `x`, `r` with an ASCII character, `J` |
| Put text | `p P`, named registers such as `"ayy` and `"ap` |
| Select | `v` for characters, `V` for lines, Ctrl-V for block delete or put |
| Toggle the last change | `u` or Ctrl-R |
| Search | `/pattern`, `?pattern`, `n`, `N` |
| Replace text | `:%s/old/new/g` |
| Use files | `:e file`, `:r file`, `:w`, `:w file`, `:q`, `:wq`, `ZZ`, `ZQ` |

The terminal host reserves 16 MiB per buffer. The input file must be smaller
than this limit. The editor uses a contiguous byte array and one undo copy.
A change near the start of a large file can move the entire suffix.
Named registers hold up to 4096 bytes each. A command can contain 1023 bytes.

The default mode preserves LF and CRLF files. Mixed line endings retain
the CR bytes. File replacement requires a writable regular file with one
link, matching ownership and no extended attributes. The host writes a
temporary file in the same directory and renames it after a successful
write, sync and close. Append commands write directly to the target.

The view uses eight-column tabs and one cell per Unicode scalar. A terminal
can display wide or combining characters in a different number of cells.
Patterns operate on bytes. The matcher supports character classes, anchors,
groups, alternatives, repetition and lookbehind. It has a limit of 128 atoms.
All three Vim engine selectors use this matcher.

## Embed the editor

[The document example](embedded.crs) edits a title in memory. It supplies
the file and allocation callbacks, sends keys, reads a clipped row, and
checks the result of a failed save and a successful retry. Its build excludes
the terminal, input decoder and Linux file adapter.

```sh
build/crust examples/vim/main.crs --embedded
build/crvim-embedded
```

Compile the Crust files in [lib/vim](../../lib/vim) with the host program.
Use a separate [VimSession](../../lib/vim/session.crs) for each editor.

1. Supply a `VimHost` with a user pointer and four callbacks. Keep the host
   and its data live until `vim_destroy` returns.
2. Call `vim_create(&host, capacity)`. The capacity is in bytes. Use a value
   from 4 through 2147483647. Check for null. A session reserves five times
   this capacity plus the session record. Scripts and extra windows can
   request more storage.
3. Call `vim_load(session, path, create)` to replace the active document.
   Check for unsaved changes before this call.
4. Call `vim_send(session, key)` for each UTF-8 byte or
   [key event](../../lib/vim/keys.crs). Call `vim_flush(session)` after a
   mapping timeout. On failure, read `session -> v.message`. Stop when
   `session -> quit` is true.
5. For each [view](../../lib/vim/view.crs), set `top` and `left` to zero
   before first use. Call `vim_view` with positive dimensions. Start at
   `view.top`. Call `vim_selection` and `vim_row` for each row. Supply four
   bytes per column for the row. Use the returned byte count. The cursor
   row and column start at zero.
6. Call `vim_destroy(session)` and check its result.

| Callback | Contract |
| --- | --- |
| `alloc(user, n)` | Return zeroed storage with eight-byte alignment or null. |
| `free(user, ptr, n)` | Release the allocation. Return true on success. |
| `read(user, path, dst, capacity)` | Read the entire document. Return a byte count below capacity, -2 for a missing document, or another negative value on failure. |
| `write(user, path, data, n, replace, append)` | Write all n bytes. Append if requested. Otherwise, require a new path unless replace is true. Return true on success. |

The host controls access to documents and scripts. Treat scripts as trusted
input. A script can issue write commands. Keep callback data private to each
session. Callbacks must finish before the host sends the next key.

## Run the checks

```sh
make check-vim
make check-vim-ssh
make check-vim-upstream
```

The local checks use an embedded host, key scripts and a pseudo-terminal.
The SSH check needs OpenSSH client and server tools. It connects a private
client and server through a pipe. It uses temporary keys.

The upstream check fetches [Vim 9.1.0000](https://github.com/vim/vim/tree/b4ddc6c11e95cef4b372e239871fae1c8d4f72b6/src/testdir).
It runs the upstream `tinytests` target with `crvim -s dotest.in`. It supplies
the local `mbyte.vim` setting for UTF-8. It compares all nine output files
with the original expected bytes. The runner replaces the startup flags and
output filter in the upstream Makefile command line.

The editor implements a subset of Vim. The separate `newtests` target needs
`-S runtest.vim` and Vimscript expression evaluation. This editor reads
key scripts and a subset of Ex commands. It has no Vimscript evaluator,
plugin loader or persistent viminfo file.
