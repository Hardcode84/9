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

[The build root](main.crs) selects the ownership stage and the pinned LLVM backend.
The compiler bootstrap uses the repository C seed. The editor and terminal host use Crust.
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
If a call returns zero, read the message in the next frame. Finish the
write callback before you call the editor again. Call `dispose()` once
when you close the workspace. This releases the editor and its windows.
Calls after disposal raise an error.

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

[The checked client](embedded.crs) edits a title in memory. It sends keys,
reads a clipped row, and retries a failed save. [The document host](document.crs)
supplies the file and allocation callbacks. The example also checks allocation
failure and cleanup of a second window after a release error. Its build excludes
the terminal, input decoder and Linux file adapter.

```sh
build/crust examples/vim/main.crs --embedded
build/crvim-embedded
```

### Ownership checks

Use [the build root](main.crs) as a template. Import the ownership package
and the LLVM package for your target. Call [`vim_build`](../../lib/vim/build.crs)
with the library directory, target, trusted host sources, compiler arguments
and backend. Put application sources in the compiler arguments. Use the
trusted source list only for code that needs access to private storage or
the host ABI.

The ownership stage checks the application, input dispatch, mappings, repeat,
motions, text objects, changes, Insert and Replace modes, prompt editing,
undo and redo control, and view positioning. The root selects the terminal
[application](app.crs), the embedded client or the browser
[controller](web/controller.crs). The ownership stage also checks cursor
placement and scrolling in the browser controller.

The [trusted providers](../../lib/vim/build.crs) implement allocation,
byte access, splicing, history storage, registers, block operations, search,
Ex commands, file conversion, windows and row output. The host adapters
also use raw pointers. The ownership stage checks the interfaces of these
providers and trusts their bodies. See the [trust rules](../../docs/ownership-model.md#opaque-storage-and-explicit-trust).
Keep raw pointers inside the providers. File callbacks must release access
to the path and data buffers before they return.

To check a client that uses only the library interfaces, run these commands
from the repository root. Replace `client.crs` with the source path.

```sh
build/crust examples/vim/main.crs --check client.crs
build/crust examples/vim/main.crs --web --check client.crs
```

### Editor lifetime

1. In the host adapter, initialize one [`VimHost`](../../lib/vim/session.crs)
   per editor with `vim_host_init`. Supply a user pointer and four callbacks.
   Keep the user data live until the host goes out of scope.
2. Call [`editor_open(mut host, capacity)`](../../lib/vim/editor.crs).
   The returned `Editor` holds exclusive access to the host. Check
   `editor_ready(read editor)` before use. A failed open also requires
   cleanup. Use a capacity from 4 through 2147483647 bytes. A session
   reserves ten times this capacity plus the session record. The total must
   fit in `usize`. The second window needs three more buffers and a history
   record. Terminal paste and key scripts each request a temporary buffer.
3. Check `editor_dirty(read editor)` before you replace the document with
   `editor_load(mut editor, path, create)`. Set `create` to true to accept
   a missing file as an empty document.
4. Call `editor_send(mut editor, key)` for each UTF-8 byte or
   [key event](../../lib/vim/keys.crs). Call `editor_flush(mut editor)`
   after a mapping timeout. Use `editor_keys` for a key string and
   `editor_paste` for literal text with LF line endings. Both take
   zero-terminated strings. Use `editor_page` for page motion. On failure,
   use `editor_message_is` or read `v.storage.message` in the host adapter.
   Stop when `editor_quit(read editor)` is true.
5. Initialize each [`VimView`](../../lib/vim/view.crs) to zero. Call
   `editor_view(read editor, mut view, rows, columns)` with positive
   dimensions. Cursor rows and columns start at zero. Use `editor_byte`
   for offsets below `editor_size`. The reference from
   `editor_cursor(read editor)` gives the byte offset. Finish using that
   reference before an edit, move or drop.
6. Use `move` to transfer an editor. The owner releases its storage at
   scope exit, including early returns. To check for release errors,
   use `drop editor;` and then check `host_ok(read host)`. A release
   error remains on the host.

In a trusted renderer, start at `view.top`. Call `vim_selection` and
`vim_row` for each row. Supply four bytes per column and use the returned
byte count. Use `session -> v.text` for the active buffer. When
`session -> split` is true, use `session -> other` for the second buffer.
The active window is below the other window when `session -> lower` is true.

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
Both targets [check a valid move and reject invalid clients](../../tests/vim_ownership.py).
These tests cover copies, double drops, access after a move, conflicting
loans, private fields and raw pointer access.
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
