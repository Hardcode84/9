<!-- SPDX-License-Identifier: Apache-2.0 -->

# Resource-stage SQLite reader

This application uses owned database and statement values, automatic cleanup,
and synchronous borrowed callbacks. It matches the
[C baseline](../../../benchmarks/resources/README.md) on success and error paths.

Use Linux x86-64 with GCC, GNU Make, GNU binutils, Python 3, and the libffi
development headers and library. Source preparation also uses `curl`, `unzip`,
and `sha256sum`. Run from the repository root:

```sh
mkdir -p .profile-cache/sources
curl -fL https://sqlite.org/2025/sqlite-amalgamation-3500400.zip -o .profile-cache/sqlite.download
printf '%s  %s\n' 1d3049dd0f830a025a53105fc79fd2ab9431aea99e137809d064d8ee8356b032 .profile-cache/sqlite.download | sha256sum -c -
unzip -jo .profile-cache/sqlite.download 'sqlite-amalgamation-3500400/sqlite3.[ch]' -d .profile-cache/sources
python3 benchmarks/resources/verify.py
make all
build/crust examples/resources/sqlite/main.crs
build/sqlite-resource .profile-cache/resources-baseline/normal.db
python3 examples/resources/sqlite/verify.py --sanitizers
```

The baseline verifier checks the extracted source hashes, builds SQLite 3.50.4
and the C comparison programs, and creates the test databases. If the extracted
sources already exist, start with `python3 benchmarks/resources/verify.py`.
The Crust root uses the resulting `.profile-cache/resources-baseline/sqlite3.o`.

`main.crs` loads the ordinary resource API and shared library. It selects the
target files, the host [write provider](../hello/README.md#follow-the-descriptor)
and the SQLite object.
The root accepts compiler arguments after its path. For example, append
`--check` to check the target or `-o OUTPUT` to change the executable path.

The application accepts one database path. It opens the database read-only and
runs `SELECT value FROM input ORDER BY seq`. Result lines contain the original
SQL type and hexadecimal bytes. Type markers are `N`, `B`, `T`, `I`, and `R`
for NULL, BLOB, text, integer, and real. Non-NULL bytes use lowercase hex.
A successful run ends with `rows N`. The database needs an `input` table with
`seq` and `value` columns.
Errors on standard error use `error OPERATION FINALIZE CLOSE` and status 1.
The three fields retain separate error codes. Invalid arguments use status 2.

The library uses these contracts:

- `db_acquire` returns an owned `Db`, including a handle from failed open.
- `db_close(mut Db)` empties the owner on success and retains it on failure.
- `with_statement` holds the database loan while its callback uses the statement.
- Finalization consumes the statement even when it reports an evaluation error.
- `with_blob` holds the statement loan while its callback uses the bytes.
- `Statement` and `Bytes` are noncopyable nominal types. Clients receive loans.
- `QueryContext` retains separate operation, finalization, and close results.

A null raw handle is an explicit library state. It is not a compiler drop flag.
An empty owner has no handle to release. A failed implicit cleanup terminates
with status 2. Checked close and finalization return their errors explicitly.

Unsafe functions require valid raw string input. Unsafe blocks contain handle
construction, raw fields, C calls, and byte access. These blocks still obey
ownership and loan rules. The C interface remains an audited library boundary.
It does not let the compiler prove SQLite's internal behavior.

The decimal formatter takes a raw address of an uninitialized 20-byte array
inside an unsafe block. A `u64` needs one to twenty decimal digits. Each loop
iteration writes one digit before it divides the value by ten. The formatter
passes only the written suffix to the synchronous output function. The array
stays alive through that call. Raw writes do not mark the array initialized for
safe source access.

This storage contract avoids mandatory initialization of unused bytes. The
verifier saves optimized formatter assembly with its local report for inspection.
The raw pointer path also needs no array bounds check; the digit-count argument
establishes the bound. This is an audited unsafe operation, not inferred
partial initialization.

The verifier writes `build/benchmarks/resources/sqlite-validation.json`. It
checks the compiler CLI, the source-order root, and an ASan/UBSan target. It
also checks rejected ownership violations and decimal-format boundaries.
The formatter tests zero, nine, ten, and the maximum `u64` against the actual C
baseline helper. The SQLite object uses its baseline build; only the resource
target is instrumented. The verifier sets `detect_leaks=0`, so this profile
checks address errors, stack-use-after-return, and undefined behavior. It
provides no leak-check result.

The rejected programs copy or move borrowed bytes, store a loan in a record,
step a borrowed statement, close a borrowed database, or change callback access
modes. The successful application tests NULL, empty values, embedded zero bytes,
UTF-8, integers, reals, empty tables, failed open, failed preparation, failed
step and finalization, failed output, and invalid arguments. Separate C contract
checks establish busy-close and allocation-failure behavior in the pinned SQLite
library.

For compilation and runtime measurements, use the
[resource benchmark commands](../../../benchmarks/resources/README.md#matched-check-and-handoff-gate).
The commands above check behavior and cleanup.
