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
bootstrap uses the repository C seed. The editor and terminal host use Crust.
The linker uses the system assembly entry point in `Scrt1.o`.
[The startup code](start.crs) calls the program and exits through a Linux
system call. The executable has no libc dependency.

## Run in a browser

Use Linux x86-64 to build the site. Run the first command only if the LLVM
release pin is absent.

```sh
make fetch-llvm-release
make vim-web
python3 -m http.server 8000 --bind 127.0.0.1 --directory build/crvim-web
```

Open [the local site](http://127.0.0.1:8000/). The browser runs the same
Crust editor as the terminal. The [LLVM backend](../../stages/llvm/README.md#webassembly-libraries)
compiles it to WebAssembly. JavaScript connects the editor to the browser.
The six files in `build/crvim-web` use relative URLs. You can serve this
directory at any path on a static web server.

Use **Open** to select a local file smaller than 1 MiB. The file stays in
the tab. Use Ctrl-Shift-V or Command-V to paste. Ctrl-V starts a block
selection in Normal mode. Some browsers reserve keyboard shortcuts.

Use `:w`, Ctrl-S or **Download** to request a copy. The browser keeps the
original file intact. Check that the download finished before you close
the tab. Commands such as `:e` and `:r` use names in the current workspace.
**New**, **Open** and a page reload replace the workspace.

### Publish to GitHub Pages

1. Put the [publish workflow](../../.github/workflows/crvim-pages.yml) on
   the default branch.
2. In **Settings → Pages**, select **GitHub Actions** as the source.
3. In **Actions**, select **Publish CrVim to GitHub Pages**. Select
   **Run workflow** and the branch to publish.
4. Open the URL from the deployment job.

The workflow builds and tests the site before deployment. Each manual run
replaces the full Pages site for the repository. See the
[GitHub Pages workflow guide](https://docs.github.com/en/pages/getting-started-with-github-pages/using-custom-workflows-with-github-pages).

### Embed the web editor

Import `createEditor` from [editor.js](web/editor.js). Pass a compiled
`WebAssembly.Module`, a file name, a `Uint8Array` and a write callback.
The callback receives a name and a byte array. Return `true` to accept
the write or `false` to report a failure. You can supply a fifth argument
of type `Map<string, Uint8Array>` for additional files.

Call `frame(rows, columns)` before the first key and after each change.
Use its window rows, cursor and status to draw the view. Call `key(code)`
for each input byte or key event. Use `paste(text)` for literal text.
If a call returns zero, read the message in the next frame. Release all
references to the editor to release its WebAssembly instance.

## Edit text

| Task | Input |
| --- | --- |
| Move | Arrow keys, `h j k l`, `w b e`, `W B E`, `ge`, `0 ^ $`, `gg`, `G`, `12G`, `{ }`, `%` |
| Find a character | `f F t T` and a character. Repeat with `;` or reverse with `,`. |
| Set a mark and return | `ma` sets mark a. Use `'a` for the line or `` `a `` for the position. |
| Move by pages | Page Up, Page Down, Ctrl-B, Ctrl-F. Use Ctrl-U and Ctrl-D for half pages. |
| Insert | `i I a A o O`, Enter, Backspace, Delete, Escape |
| Edit in Insert mode | Ctrl-W to erase a word, Ctrl-U to erase text, Ctrl-R and a register to insert its contents |
| Change text | `d c y` with a motion, `dd cc yy`, `x X s S D C`, `r` with a character, `R`, `J` |
| Use text objects | `ciw` changes a word. Use `da(` to delete a pair of parentheses and its contents. Use `yi"` to copy quoted text. |
| Change case or indent | `gUw`, `guu`, `~`, `>>`, `<<`, `>j` |
| Change a number | Ctrl-A to add, Ctrl-X to subtract |
| Put text | `p P`, named registers such as `"ayy` and `"ap`, `"0p` for the last yank |
| Select | `v` for characters, `V` for lines, Ctrl-V for a block |
| Edit a block | Select a block. Use `I`, `A` or `c`, enter text and press Escape. Use `y` to copy and `d` to delete. |
| Repeat, undo and redo | `.` repeats a change. Use `u` to undo and Ctrl-R to redo. Counts apply. |
| Record a macro | Type `qa`, enter the keys and type `q`. Use `@a`, `3@a` or `@@` to play it. |
| Search | `/pattern`, `?pattern`, `n`, `N`, `*`, `#` |
| Replace text | `:%s/old/new/g`, `:%s/\(word\)/[\1]/gi`. Use `&` to repeat on the current line. |
| Edit lines | `:sort i`, `:1,2t$`, `:2m0`, `:%j`, `:g/^#/d`, `:v/^#/d`, `:%normal A!` |
| Use files | `:e file`, `:r file`, `:w`, `:w file`, `:q`, `:wq`, `ZZ`, `ZQ` |
| Use two documents | `:new` or `:split file`, Ctrl-W followed by `w`, `j` or `k` to switch, `:close` to close |
| Set options | `:set number relativenumber`, `:set ai et sw=2 ts=4`, `:set ignorecase` |

Use the arrow keys to edit a command or recall an entry from the 32-entry
history. The terminal enables bracketed paste. In Normal or Insert mode,
the editor inserts a bracketed paste as literal text.

The terminal host reserves 16 MiB per buffer. The input file must be smaller
than this limit. A change near the start can move the entire suffix.
Each document has a separate cursor, marks and undo history. Use different
files for the two windows. The terminal needs four rows to show both windows.

The undo history stores up to 256 changes per document. It stores the old
and new bytes of each changed range. The oldest changes expire when the
storage reaches twice the buffer capacity. A new change after undo removes
the redo entries. Named registers hold up to 4096 bytes each. A command can
contain 1023 bytes. Dot repeat accepts changes of up to 4096 key events.

The default mode preserves LF and CRLF files. Mixed line endings retain
the CR bytes. Terminal file replacement requires a writable regular file with one
link, matching ownership and no extended attributes. The host writes a
temporary file in the same directory and renames it after a successful
write, sync and close. Append commands write directly to the target.

The default tab width is eight cells. The view uses one cell per Unicode scalar. A terminal
can display wide or combining characters in a different number of cells.
Patterns operate on bytes. Case conversion and case folding use ASCII. The matcher supports character classes, anchors,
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
   from 4 through 2147483647. Check for null. A session reserves ten times
   this capacity plus the session record. The total must fit in `usize`.
   The second window needs three
   more buffers and a history record. The terminal and key scripts each
   request a buffer.
3. Call `vim_load(session, path, create)` to replace the active document.
   Check for unsaved changes before this call.
4. Call `vim_send(session, key)` for each UTF-8 byte or
   [key event](../../lib/vim/keys.crs). Call `vim_flush(session)` after a
   mapping timeout. On failure, read `session -> v.message`. Stop when
   `session -> quit` is true. Use `vim_paste(session, data, size)` for a
   separate array of literal bytes with LF line endings. Use
   `vim_page(session, rows, down, half)` for page motion.
5. For each [view](../../lib/vim/view.crs), set `top` and `left` to zero
   before first use. Call `vim_view` with positive dimensions. Start at
   `view.top`. Call `vim_selection` and `vim_row` for each row. Supply four
   bytes per column for the row. Use the returned byte count. The cursor
   row and column start at zero. Use `session -> v.text` for the active
   buffer. When `session -> split` is true, use `session -> other` for
   the second buffer. The active window is below the other window when
   `session -> lower` is true.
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
make check-vim-compare
make check-vim-web
make check-vim-web-upstream
make check-vim-browser
```

The local checks use an embedded host, key scripts and a pseudo-terminal.
The SSH check needs OpenSSH client and server tools. It connects a private
client and server through a pipe. It uses temporary keys.

The [comparison check](../../tests/vim_compare.py) needs `vim.tiny` on PATH.
It selects Vim's `builtin_xterm` profile so that Vim reads byte `0x7f`
as Backspace even when the host has no terminal.
It sends identical keys to Vim and CrVim and compares saved bytes for each
case. Use `python3 tests/vim_compare.py --vim vim` to select another executable.
These cases cover selected editing operations. The separate terminal tests
check screen output.

The web checks use Bun. `check-vim-web` runs the host tests and compares
WebAssembly edits with `vim.tiny`. `check-vim-web-upstream` runs the same
upstream tests as the terminal. `check-vim-browser` needs Firefox,
geckodriver and the Python Selenium package. It serves the site under a
project path and checks the downloaded bytes.

The upstream check fetches [Vim 9.1.0000](https://github.com/vim/vim/tree/b4ddc6c11e95cef4b372e239871fae1c8d4f72b6/src/testdir).
It runs the upstream `tinytests` target with `crvim -s dotest.in`. It supplies
the local `mbyte.vim` setting for UTF-8. It compares all nine output files
with the original expected bytes. The runner replaces the startup flags and
output filter in the upstream Makefile command line.

The editor implements a subset of Vim. The separate `newtests` target needs
`-S runtest.vim` and Vimscript expression evaluation. This editor reads
key scripts and a subset of Ex commands. It has no Vimscript evaluator,
plugin loader or persistent viminfo file.
