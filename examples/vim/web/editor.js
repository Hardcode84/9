// SPDX-License-Identifier: Apache-2.0

const encoder = new TextEncoder();
const decoder = new TextDecoder("utf-8", {ignoreBOM: true});
export const capacity = 1024 * 1024;
export const modes = {
  0: "Normal", 105: "Insert", 82: "Replace", 118: "Visual", 86: "Visual line",
  22: "Visual block", 58: "Command", 47: "Search", 63: "Search"
};

// A workspace owns a module instance. Call dispose() when the workspace closes.
export function createEditor(module, filename, content, write, files = new Map()) {
  const name = encoder.encode(filename);
  if (!name.length || name.length >= 4096 || name.includes(0)) throw Error("Invalid file name");
  if (content.length >= capacity) throw Error("Open a file smaller than 1 MiB.");
  files.set(filename, content);
  const blocks = new Map();
  let end, windows, status, copied;
  const bytes = () => new Uint8Array(api.memory.buffer);
  const text = (ptr, n) => decoder.decode(bytes().subarray(ptr, ptr + n));
  const string = ptr => text(ptr, bytes().indexOf(0, ptr) - ptr);

  function allocate(_, size) {
    for (const [ptr, block] of blocks) {
      if (block.free && block.size === size) {
        bytes().fill(0, ptr, ptr + size);
        block.free = false;
        return ptr;
      }
    }
    const ptr = end;
    const next = Math.ceil((ptr + size) / 8) * 8;
    const pages = Math.ceil((next - api.memory.buffer.byteLength) / 65536);
    if (pages > 0) {
      try { api.memory.grow(pages); }
      catch (error) {
        if (error instanceof RangeError) return 0;
        throw error;
      }
    }
    end = next;
    blocks.set(ptr, {size, free: false});
    return ptr;
  }
  let writing = false;
  let api = new WebAssembly.Instance(module, {env: {
    web_alloc: allocate,
    web_free(_, ptr, n) {
      const block = blocks.get(ptr);
      if (!block || block.free || block.size !== n) return false;
      block.free = true;
      return true;
    },
    web_read(_, path, ptr, cap) {
      const data = files.get(string(path));
      if (!data) return -2;
      if (data.length >= cap) return -1;
      bytes().set(data, ptr);
      return data.length;
    },
    web_write(_, path, ptr, n, replace, append) {
      const key = string(path);
      if (!replace && !append && files.has(key)) return false;
      const prev = append ? files.get(key) : null;
      const data = new Uint8Array((prev?.length ?? 0) + n);
      if (prev) data.set(prev);
      data.set(bytes().subarray(ptr, ptr + n), data.length - n);
      writing = true;
      try {
        if (!write(key, data)) return false;
      } finally {
        writing = false;
      }
      files.set(key, data);
      return true;
    },
    web_window(path, active, dirty, line, column, y, x, left) {
      windows.push({name: string(path), active, dirty, line, column, y, x, left, rows: []});
    },
    web_row(number, ptr, n, lo, hi) {
      const win = windows.at(-1);
      win.rows.push({number, text: text(ptr, n), lo: lo - win.left, hi: hi - win.left});
    },
    web_status(mode, message, ptr, n, pos, dos, encoding, quit, queued, recording) {
      status = {mode, message: string(message), command: text(ptr, n),
        pos: text(ptr, pos).length, dos, encoding, quit, queued, recording};
    },
    web_copy(ptr, n) { copied = text(ptr, n); }
  }}).exports;
  end = api.__heap_base.value;
  const staging = allocate(0, capacity);
  if (!staging) throw Error("Cannot allocate the input buffer.");
  bytes().set(name, staging);
  const host = api.web_create(staging, capacity);
  if (!host) throw Error("Cannot open this document.");
  function live() {
    if (!api) throw Error("The editor is closed.");
    if (writing) throw Error("Cannot access the editor from a write callback.");
    return api;
  }
  return {
    dispose() {
      const ok = live().web_destroy(host);
      api = null;
      blocks.delete(staging);
      if (!ok || Array.from(blocks.values()).some(block => !block.free)) {
        throw Error("Cannot release editor storage.");
      }
    },
    key: code => live().web_key(host, code),
    flush: () => live().web_flush(host),
    frame(rows, cols) {
      windows = [];
      live().web_frame(host, rows, cols);
      return {...status, windows, active: windows.find(w => w.active)};
    },
    place: (lower, row, column) => live().web_place(host, lower, row, column),
    scroll: lines => live().web_scroll(host, lines > 0, Math.abs(lines)),
    download: () => live().web_download(host),
    clipboard() {
      if (!live().web_clipboard(host)) throw Error("Cannot copy this selection.");
      return copied;
    },
    paste(value) {
      const data = encoder.encode(value.replace(/\r\n?/g, "\n"));
      if (data.length >= capacity) throw Error("Paste exceeds the 1 MiB buffer.");
      live();
      bytes().set(data, staging);
      return live().web_paste(host, staging, data.length);
    }
  };
}
