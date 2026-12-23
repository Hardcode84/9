// SPDX-License-Identifier: Apache-2.0

import {capacity, createEditor, modes} from "./editor.js";

const $ = id => document.getElementById(id);
const input = $("input");
const screen = $("screen");
const encoder = new TextEncoder();
const narrow = matchMedia("(max-width: 860px)");
const actions = ["download", "back", "forward", "clipboard"];
const example = `// Fibonacci numbers in Crust

fn fibonacci(n: usize) -> usize {
    if n < 2usize {
        return n;
    }

    var a: usize = 0usize;
    var b: usize = 1usize;
    var i: usize = 2usize;

    while i <= n {
        var next: usize = a + b;
        a = b;
        b = next;
        i = i + 1usize;
    }
    return b;
}

fn main(argc: i32, argv: **u8) -> i32 {
    // The tenth Fibonacci number is 55.
    return fibonacci(10usize) as i32;
}
`;

const guide = {
  Movement: [
    ["Move cursor", "h", "j", "k", "l"], ["Next / previous word", "w", "b"],
    ["Line start / end", "0", "$"], ["File start / end", "gg", "G"]
  ],
  Editing: [
    ["Insert / append", "i", "a"], ["Open line below", "o"], ["Delete line", "dd"],
    ["Copy / paste line", "yy", "p"], ["Undo / redo", "u", "Ctrl R"], ["Repeat change", "."]
  ],
  Modes: [
    ["Visual / line", "v", "V"], ["Normal mode", "Esc"]
  ],
  Commands: [
    ["Search", "/"], ["Next / previous match", "n", "N"], ["Download file", ":w"], ["Quit", ":q"]
  ]
};

function element(tag, cls, text) {
  const node = document.createElement(tag);
  node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
}

for (const [heading, shortcuts] of Object.entries(guide)) {
  const section = element("section", "");
  section.append(element("h3", "", heading));
  for (const [action, ...keys] of shortcuts) {
    const row = element("div", "shortcut");
    row.append(element("span", "", action), ...keys.map(k => element("kbd", "", k)));
    section.append(row);
  }
  $("reference").append(section);
}

function showGuide(show) {
  $("toggle").setAttribute("aria-expanded", String(show));
  $("guide").hidden = !show;
}
showGuide(!narrow.matches);
narrow.addEventListener("change", () => showGuide(!narrow.matches));

let wasm, editor, state, timer, error = "", cell, height;
const encodings = ["UTF-8", "UTF-8", "UTF-16", "UTF-16LE", "UCS-4", "UCS-4LE", "Latin-1"];

function download(name, bytes) {
  const link = document.createElement("a");
  link.download = name.split(/[\\/]/).at(-1) || "untitled.txt";
  link.href = URL.createObjectURL(new Blob([bytes], {type: "application/octet-stream"}));
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 60000);
  return true;
}

function unsaved() {
  return state && !state.quit && state.windows.some(w => w.dirty);
}

function load(name, data) {
  if (unsaved() && !confirm("Discard unsaved changes in this workspace?")) return;
  const next = createEditor(wasm, name, data, download);
  editor?.dispose();
  editor = next;
  error = "";
  draw();
  focusEditor();
}

function focusEditor() {
  if (!state?.quit) input.focus({preventScroll: true});
}

function message(value, failed = false) {
  $("message").textContent = value;
  $("message").classList.toggle("error", failed);
}

function report(reason) {
  message(reason.message || String(reason), true);
  console.error(reason);
}

function paint(line, text, crust) {
  if (!crust) {
    line.textContent = text;
    return;
  }
  const tokens = /\/\/.*|"(?:[^"\\]|\\.)*"|\b(?:fn|while|if|else|return|var|const|record|as|break|continue)\b|\b(?:[iu](?:size|8|16|32|64)|f32|f64|bool|unit)\b|\b\d+\w*|\b\w+(?=\()/g;
  let pos = 0;
  for (const match of text.matchAll(tokens)) {
    const word = match[0];
    const kind = word.startsWith("//") ? "comment" : word.startsWith('"') ? "string"
      : /^\d/.test(word) ? "literal" : text[match.index + word.length] === "(" ? "function"
      : /^(?:[iu](?:size|\d+)|f\d+|bool|unit)$/.test(word) ? "type" : "keyword";
    line.append(text.slice(pos, match.index), element("span", kind, word));
    pos = match.index + word.length;
  }
  line.append(text.slice(pos));
}

function renderRow(win, row, index) {
  const current = win.active && index === win.y;
  const root = element("div", "row" + (current ? " current" : "") + (row.number === -1 ? " blank" : ""));
  const number = row.number === -1 ? "~" : row.number === -2 ? "" : row.number;
  const line = element("div", "line");
  root.append(element("span", "gutter", number), line);
  if (row.number === -1) return root;
  if (row.hi > Math.max(0, row.lo)) {
    const chars = Array.from(row.text);
    const lo = Math.max(0, row.lo);
    line.append(chars.slice(0, lo).join(""), element("mark", "", chars.slice(lo, row.hi).join("") || " "), chars.slice(row.hi).join(""));
  } else {
    paint(line, row.text, win.name.endsWith(".crs"));
  }
  if (current && ![47, 58, 63].includes(state.mode)) {
    const thin = state.mode === 105;
    const cursor = element("span", thin ? "cursor thin" : "cursor", thin ? "" : Array.from(row.text)[win.x] || " ");
    cursor.style.left = win.x + "ch";
    cursor.setAttribute("aria-hidden", "true");
    line.append(cursor);
  }
  return root;
}

function status() {
  const {active, mode, command, pos} = state;
  const name = active.name || "[No Name]";
  $("filename").textContent = name;
  $("filename").title = name;
  $("modified").hidden = !active.dirty;
  document.title = (active.dirty ? "• " : "") + name + " — CrVim";
  $("mode").textContent = state.quit ? "Closed" : modes[mode];
  $("mode").className = [105,82].includes(mode) ? "insert" : [118,86,22].includes(mode) ? "visual" : mode ? "command-mode" : "";
  $("position").textContent = "Ln " + active.line + ", Col " + active.column;
  $("format").textContent = state.dos ? "CRLF" : "LF";
  $("encoding").textContent = encodings[state.encoding];
  $("language").textContent = name.endsWith(".crs") ? "Crust" : "Plain text";
  const prompt = $("prompt");
  prompt.replaceChildren();
  if ([47,58,63].includes(mode)) {
    prompt.append(String.fromCharCode(mode) + command.slice(0, pos),
      element("b", "", command[pos] || " "), command.slice(pos + 1));
    prompt.scrollLeft = Math.max(0, prompt.querySelector("b").offsetLeft - prompt.clientWidth + 40);
    message(error, !!error);
  } else {
    const hint = mode ? "Esc to return to Normal mode" : "Press i to insert, : for commands";
    const info = state.message === "Written" ? "Download requested" : state.message;
    message(error || (state.recording ? "Recording macro" : info || (state.quit ? "" : hint)), !!error);
  }
}

function draw() {
  if (!editor) return;
  const measure = $("measure").getBoundingClientRect();
  cell = measure.width / 10;
  height = measure.height;
  const cols = Math.max(1, Math.floor(screen.clientWidth / cell) - (innerWidth <= 600 ? 5 : 8) - 1);
  const rows = Math.max(3, Math.floor(($("viewport").clientHeight - 16) / height));
  state = editor.frame(rows, cols);
  const nodes = [];
  for (const [i, win] of state.windows.entries()) {
    if (i) nodes.push(element("div", "split", state.windows.map(w => (w.name || "[No Name]") + (w.dirty ? " [+]" : "")).join("  /  ")));
    const pane = element("div", "pane");
    pane.dataset.index = i;
    pane.append(...win.rows.map((row, index) => renderRow(win, row, index)));
    nodes.push(pane);
  }
  screen.replaceChildren(...nodes);
  $("empty").hidden = !state.quit;
  input.disabled = !!state.quit;
  for (const id of actions) $(id).disabled = !!state.quit;
  status();
  clearTimeout(timer);
  if (state.quit) {
    editor.dispose();
    editor = undefined;
    return;
  }
  if (state.queued) timer = setTimeout(() => run(() => editor.flush()), 1000);
}

function run(action) {
  if (!editor || state.quit) return;
  try {
    error = "";
    const success = action();
    draw();
    if (success === 0) {
      error = state.message || "Command failed";
      status();
    }
  } catch (reason) { report(reason); }
}

function send(text) {
  run(() => {
    for (const byte of encoder.encode(text)) if (!editor.key(byte)) return 0;
    return 1;
  });
}
function key(code) { run(() => editor.key(code)); }

const special = {ArrowLeft:256, ArrowRight:257, ArrowUp:258, ArrowDown:259, Home:260, End:261,
  Delete:262, PageUp:263, PageDown:264, Enter:13, Backspace:127, Escape:27, Tab:9};

input.addEventListener("keydown", event => {
  if (event.isComposing || event.key === "Process" || event.key === "Dead") return;
  const k = event.key, mod = event.ctrlKey || event.metaKey;
  if (mod && k.toLowerCase() === "v" && (event.metaKey || event.shiftKey || state.mode === 105)) return;
  if (event.altKey && !event.getModifierState("AltGraph")) return;
  let code = special[k];
  if (mod && !event.altKey) {
    if (k.toLowerCase() === "s") {
      event.preventDefault();
      run(() => editor.download());
      return;
    }
    if (k.toLowerCase() === "c" && [22,86,118].includes(state.mode)) {
      event.preventDefault();
      copyText();
      return;
    }
    if (event.metaKey || k.length !== 1) return;
    code = k.toUpperCase().charCodeAt(0) & 31;
  }
  if (code === undefined && Array.from(k).length !== 1) return;
  event.preventDefault();
  if (code !== undefined) key(code);
  else send(k);
});

input.addEventListener("paste", event => {
  event.preventDefault();
  run(() => editor.paste(event.clipboardData.getData("text/plain")));
});
input.addEventListener("input", event => {
  if (event.isComposing) return;
  if (event.inputType === "insertFromPaste" || event.inputType === "insertFromDrop") {
    run(() => editor.paste(input.value));
  } else if (input.value) send(input.value);
  input.value = "";
});
input.addEventListener("compositionend", event => {
  input.value = "";
  if (event.data) send(event.data);
});
$("viewport").addEventListener("click", event => {
  if (!editor || state.quit) return;
  focusEditor();
  const row = event.target.closest(".row");
  if (!row) return;
  const pane = row.parentNode;
  const x = event.clientX - row.querySelector(".line").getBoundingClientRect().left;
  run(() => editor.place(Number(pane.dataset.index), Array.from(pane.children).indexOf(row), Math.max(0, Math.floor(x / cell))));
});
$("viewport").addEventListener("wheel", event => {
  if (event.ctrlKey || !event.deltaY) return;
  event.preventDefault();
  const units = event.deltaMode ? 1 : height;
  run(() => editor.scroll(Math.sign(event.deltaY) * Math.ceil(Math.abs(event.deltaY) / units)));
}, {passive:false});

async function copyText() {
  try {
    const text = editor.clipboard();
    draw();
    await navigator.clipboard.writeText(text);
    message("Copied to clipboard");
  } catch (reason) { report(reason); }
}

function button(id, fn) {
  $(id).onclick = async () => {
    try { await fn(); }
    catch (reason) { report(reason); }
    focusEditor();
  };
}
button("open", () => $("file").click());
$("file").onchange = async () => {
  const file = $("file").files[0];
  if (!file) return;
  $("file").value = "";
  try {
    if (file.size >= capacity) throw Error("Open a file smaller than 1 MiB.");
    load(file.name, new Uint8Array(await file.arrayBuffer()));
  } catch (reason) { report(reason); }
};
for (const id of ["create", "restart"]) button(id, () => load("untitled.txt", new Uint8Array()));
button("download", () => run(() => editor.download()));
button("clipboard", copyText);
button("back", () => send("\x1bu"));
button("forward", () => send("\x1b\x12"));
button("theme", () => {
  const light = document.documentElement.classList.toggle("light");
  $("theme").querySelector("use").setAttribute("href", light ? "#moon" : "#sun");
  $("theme").title = "Switch to " + (light ? "dark" : "light") + " theme";
  $("theme").setAttribute("aria-label", $("theme").title);
});
button("toggle", () => showGuide($("guide").hidden));
button("hide", () => showGuide(false));
for (const btn of $("mobile").children) btn.onclick = () => {focusEditor(); key(Number(btn.dataset.key));};
window.addEventListener("beforeunload", event => {
  if (unsaved()) {event.preventDefault(); event.returnValue = true;}
});
new ResizeObserver(draw).observe($("viewport"));

try {
  const response = await fetch(new URL("./crvim.wasm", import.meta.url));
  if (!response.ok) throw Error("Cannot load crvim.wasm (HTTP " + response.status + ")");
  wasm = await WebAssembly.compile(await response.arrayBuffer());
  load("fibonacci.crs", encoder.encode(example));
  for (const section of document.querySelectorAll("[inert]")) section.inert = false;
  focusEditor();
} catch (reason) {report(reason);}
