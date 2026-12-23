// SPDX-License-Identifier: Apache-2.0

import { readFileSync, writeFileSync } from "fs";
import assert from "assert/strict";
import { createEditor, capacity } from "../build/crvim-web/editor.js";

const module = new WebAssembly.Module(readFileSync(new URL("../build/crvim-web/crvim.wasm", import.meta.url)));
const encode = value => new TextEncoder().encode(value);
const decode = bytes => new TextDecoder().decode(bytes);
const frame = editor => editor.frame(9, 40);

function keys(editor, input) {
  for (const byte of encode(input)) {
    if (!editor.key(byte)) throw Error(JSON.stringify(input) + ": " + frame(editor).message);
  }
}

function compare([initial, input]) {
  let saved;
  const editor = createEditor(module, "document", encode(initial), (name, data) => {
    assert.equal(name, "document");
    saved = data;
    return true;
  });
  keys(editor, input + ":wq\n");
  assert.ok(frame(editor).quit);
  editor.dispose();
  return Array.from(saved);
}

function check() {
  const writes = new Map();
  const editor = createEditor(module, "notes.txt", encode("é🙂a\r\nnext\r\n"), (name, data) => {
    writes.set(name, data);
    return true;
  });
  const a = frame(editor).active;
  assert.equal(a.name, "notes.txt");
  assert.equal(a.rows[0].text, "é🙂a");
  keys(editor, "vl");
  assert.equal(frame(editor).active.rows[0].hi, 2);
  assert.equal(editor.clipboard(), "é🙂");
  assert.ok(editor.place(false, 1, 0));
  keys(editor, "i");
  assert.ok(editor.paste(":q!\n"));
  assert.equal(frame(editor).mode, 105);
  assert.ok(editor.download());
  assert.deepEqual(writes.get("notes.txt"), encode("é🙂a\r\n:q!\r\nnext\r\n"));
  keys(editor, "u:new\ni4294967296\x1b0\x01");
  const panes = frame(editor).windows;
  assert.equal(panes.length, 2);
  assert.equal(panes[0].rows[0].text, "4294967297");
  assert.equal(panes[1].rows[1].text, "next");
  keys(editor, ":wq second.txt\n\x12");
  assert.equal(decode(writes.get("second.txt")), "4294967297\n");
  assert.equal(frame(editor).active.dirty, 0);
  assert.throws(() => editor.paste("a".repeat(capacity)), /exceeds/);
  const readonly = createEditor(module, "test", encode("abc"), () => false);
  keys(readonly, "x");
  assert.equal(readonly.download(), 0);
  assert.equal(frame(readonly).active.dirty, 1);
  assert.match(frame(readonly).message, /Cannot write/);
  assert.equal(frame(editor).active.name, "notes.txt");
  const binary = new Uint8Array([0xff, 0, 0xc3, 0xa9]);
  const raw = createEditor(module, "bytes", binary, (_, bytes) => {
    assert.deepEqual(bytes, binary);
    return true;
  });
  assert.ok(raw.download());
  raw.dispose();
  readonly.dispose();
  keys(editor, ":new\n");
  editor.dispose();
  assert.throws(() => editor.key(105), /closed/);
  assert.throws(() => editor.dispose(), /closed/);
  const guarded = createEditor(module, "file", encode("example"), () => {
    assert.throws(() => guarded.dispose(), /write callback/);
    assert.throws(() => guarded.key(105), /write callback/);
    return true;
  });
  assert.ok(guarded.download());
  guarded.dispose();

  const scrolling = createEditor(module, "long", encode("row\n".repeat(20)), () => true);
  scrolling.frame(4, 20);
  scrolling.scroll(10);
  assert.equal(scrolling.frame(4, 20).active.line, 11);
  assert.ok(scrolling.place(false, 2, 1));
  assert.equal(scrolling.frame(4, 20).active.line, 13);
  keys(scrolling, "ggdG");
  scrolling.scroll(1);
  assert.equal(scrolling.frame(4, 20).active.line, 1);
  scrolling.dispose();
  console.log("WebAssembly editing, rendering, paste, windows and file callbacks passed");
}

function upstream(script, name) {
  const files = new Map([["mbyte.vim", readFileSync("mbyte.vim")]]);
  const editor = createEditor(module, name, readFileSync(name), () => true, files);
  for (const byte of readFileSync(script)) {
    if (!editor.key(byte)) throw Error(frame(editor).message);
  }
  assert.ok(editor.flush());
  assert.ok(frame(editor).quit);
  editor.dispose();
  writeFileSync("test.out", files.get("test.out"));
}

if (process.argv[2] === "-s") {
  upstream(process.argv[3], process.argv[4]);
} else if (process.argv.includes("--compare")) {
  const cases = JSON.parse(readFileSync(0, "utf8"));
  console.log(JSON.stringify(cases.map(compare)));
} else {
  check();
}
