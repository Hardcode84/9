<!-- SPDX-License-Identifier: Apache-2.0 -->

# Portable snapshot page selection

The [script package](../stages/script/package.crs) selects
[Linux page maps](../stages/script/pages_linux.crs) or
[Windows write tracking](../stages/script/pages_windows.crs) at build time.
Both providers use the [same writer](../stages/script/snapshot.crs) and
[version 1 format](script-jit-design.md#sparse-instance-snapshots).
The runtime uses an OS mapping for logical arenas of at least 1 MiB
on hosts with 4096-byte pages. It scans smaller arenas directly.

## Hosts without page queries

Use [pages_all.crs](../stages/script/pages_all.crs) in place of
`pages_mapped.crs` and the OS page provider when the host cannot
identify unchanged pages.
This provider needs only the padded byte length and access to the arena.
It submits one range from offset zero to the padded end. It needs no
OS calls, page map, write history or extra allocation. A future web
host can select it independently of the host memory page size.

An empty list would tell the writer that every page matches the initial
image. Instead, the portable provider selects every logical page. The
writer compares the bytes and saves only changed pages. The
[`allPages` theorem](../proofs/script/Snapshot.lean) covers the last
partial page. Use this provider as the reference for other providers.

## Shared contract

A candidate is a page that needs a byte comparison. The platform must
include **every changed page**. It can include extra pages. The writer
uses `sj_changed` to decide which candidates to save. The
[`selectedPages` theorem](../proofs/script/Snapshot.lean) proves that this
rule gives the same page set as a full scan if the platform supplies
complete coverage. The OS calls and the order of records need separate
tests.

Use the same path for the exact size query and the copy. Hold the instance
lock for one pass. Each pass starts with a new cursor. Keep all write
history across size queries, successful copies and short buffers. Each
image must restore from the original module alone. In particular, a page
written before the previous save can still differ from the module.

The provider supplies three functions. `script_allocate_data` returns
zeroed storage or null. `script_release_data` returns false if the host
must retry destruction. `script_scan_pages(scan, end)` returns
`SJ_PAGES_OK`, `SJ_PAGES_SHORT` or `SJ_PAGES_ERROR`. It calls
`sj_save_range(scan, first, end)` for each candidate range. That function
returns false for short output. The [benchmark provider](../benchmarks/script/pages.crs)
uses this interface to test several candidate sets with the same writer.

Keep the view, output cursor and zero page in a local scan context.
Pass arena-relative offsets to `sj_save_range`. Start each range on a
4096-byte boundary. End it on a boundary or at the padded length. Emit
each page at most once. Use `sj_page_bytes` for the final partial page.
The full scan calls this function once for the entire allocation.

For example, a store of eight bytes at offset 4095 can change pages
0 and 1. A write to page 7 followed by a reset to its initial value
can also put page 7 in the OS result. If only pages 0 and 1 differ,
all providers must produce records for offsets 0 and 4096 in that
order. A second save with no writes must produce the same records.

## Mapped arenas

The [mapped provider](../stages/script/pages_mapped.crs) delegates the
page size check, mapping, release and OS query to the target. It keeps
the heap path for other host page sizes. All storage includes
`SJ_PADDING`. No guest store instructions or software write flags are
necessary.

Compare the initial data prefix through `input_start`, rounded up to
a logical page, when the module has initial bytes. Start OS queries
after that range. A script can replace a nonzero constant with zero.
The rest of the baseline is zero. Include the low eight bytes, the
guest stack and the padding page in the coverage rule. Save temporary
rows and continuation IDs as before.

### Linux x86-64

Use a private anonymous read/write mapping for large arenas. This gives
the runtime a page-aligned base and a known zero source for absent pages.
The [Linux benchmark](../benchmarks/script/README.md#snapshot-experiment)
compares the dedicated mapping with a heap allocation and a full scan.
The [ABI adapter](../stages/script/abi_linux.s) sets the vector argument
count for the variadic libc calls.

1. Open `/proc/self/pagemap` with `O_RDONLY | O_CLOEXEC` once per pass.
2. Use [PAGEMAP_SCAN](https://man7.org/linux/man-pages/man2/PAGEMAP_SCAN.2const.html)
   with flags zero. Select present or swapped pages. Exclude the shared
   zero page. Include swapped data even when it has no resident copy.
3. Request up to 128 ranges per call. Check bounds, alignment, order and
   forward progress before use. Convert each range to logical byte
   offsets. Continue from `walk_end`, including after an empty batch.
   Stop when it reaches the requested end.
4. Close the descriptor on every exit. A missing or restricted procfs
   interface or an unsupported ioctl selects the full comparison for
   the unexamined suffix. Retry interrupted queries. Report other I/O
   errors, invalid replies and close failures.

Keep the query read-only. This path requires no page protection changes,
process-wide resets or per-instance descriptor. A page written and then
cleared can stay in the candidate set.

### Windows x64

For large arenas, use [VirtualAlloc](https://learn.microsoft.com/en-us/windows/win32/api/memoryapi/nf-memoryapi-virtualalloc)
with `MEM_RESERVE | MEM_COMMIT | MEM_WRITE_WATCH` and `PAGE_READWRITE`.
Select this allocation at creation and restore, before any data copy.
Use the normal release call with the original base, zero size and
`MEM_RELEASE`. Keep executable mappings and unwind tables separate.

1. Divide the query range into windows of at most 256 pages. For each
   window, supply one address slot per page, including in the last window.
2. Call [GetWriteWatch](https://learn.microsoft.com/en-us/windows/win32/api/memoryapi/nf-memoryapi-getwritewatch)
   with flags zero. Check the return code, count, 4096-byte granularity
   and each address against the window. Report an error if the call
   fails or the reply is invalid. Keep tracking active for the life
   of the allocation.
3. Set one bit per returned address in four local 64-bit words. Visit
   consecutive set bits as a range. Advance by the full window length
   even when the OS returns zero addresses. This works with any address
   order and a completely full result array.

The address array requires 2048 bytes. The 32-byte mask exists only
during the query. A 64 MiB arena plus padding needs at most 65 calls
per pass with this window size. The threshold and batch size are initial
settings. Use the [snapshot benchmark](../benchmarks/script/README.md#snapshot-experiment)
on native Windows to compare first writes and complete saves. Measure
stack use when you change the window size. Linux and Wine timings cannot
establish the native Windows threshold.

### Ownership and errors

Select the heap path for small arenas and systems with a page size
other than 4096 bytes. Keep `calloc` and `free` for that path. Record
`mapping_bytes: u32` after `state` in
[`ScriptInstance`](../stages/script/model.crs). Zero selects heap storage.
A positive value is the padded mapping length, at most `0x80001000`.
It fits the x64 tail padding. The field lets the instance release its
mapping after the module is gone.

- Allocate slots and bindings and check the bindings first. For restore,
  check the stack, rows and page records before mapping the data. Keep
  the input stable through the copy. Allocate the mapping last. Then
  copy the initial prefix and apply the checked page records.
- Keep the [module release](../stages/script/instance.crs) first in
  `sj_destroy`. If it fails, keep the current retry and execution rules.
  On success clear `view.module`. If data release fails, return false
  and retain the handle for destruction only. Separate lock acquisition
  for destruction from normal acquisition. Reject normal operations on
  a handle with no module. A retry skips module release.
- Report allocation errors at creation or restore. On a scan error
  return zero. Give the copy caller a page query diagnostic distinct
  from a short buffer. Discard partial output. Keep the instance usable.

## Acceptance checks

Compare exact sizes and bytes with the full scan on the same target.
Run [snapshot tests](../tests/script/snapshot.crs) on both targets.
Include repeated saves, a second change after save, a reverted page,
a short buffer followed by a retry, an import write, a suspended call,
a split store into padding and a save after restore.

Exercise empty, full and fragmented batches. Force partial Linux walks,
a denied query, a swapped page and a transparent huge page. On Windows,
check a full window followed by one padding page and inject unordered
addresses. The [release tests](../tests/script/failure.c) separate code
and arena failures. They check two failed data releases and a successful
retry after the last module reference is gone.

Measure creation, first writes, execution without saves, first and repeated
saves, restore and destruction on each native OS. Compare sparse, read-only,
reverted and dense arenas. Check the exact image bytes.
Use the complete workload to select the threshold on each native OS.
