-- SPDX-License-Identifier: Apache-2.0

import Validator

open Script.Validator

def reject (path expected : String) (result : Except String α) : IO Unit := do
  match result with
  | .ok _ => throw (IO.userError s!"{path}: accepted mutation for {expected}")
  | .error msg =>
    unless msg == expected || msg.startsWith (expected ++ " at ") do
      throw (IO.userError s!"{path}: expected {expected}, got {msg}")

def mutations (op : Instruction) : List (String × Nat × String) :=
  match op.name with
  | "native_read" | "native_write" | "native_copy" =>
    [("width", 0, "invalid transfer")]
  | "native_read_large" | "native_write_large" =>
    [("limit", 2^31, "invalid arena range")]
  | "native_element" => [("count", 0, "invalid element range")]
  | "native_direct" =>
    [("destination", 0, "invalid direct call target"), ("slot", 1, "unaligned call")]
  | "native_invoke" =>
    [("count", 2^31, "wrong call table size"), ("signature", 2^31, "unknown indirect signature"),
     ("destination", 0, "invalid indirect continuation")]
  | "native_import_linux" | "native_import_windows" =>
    [("binding", 2^31, "invalid import binding"), ("arity", 2^31, "wrong import arity"),
     ("loc", op.get "loc" + 1, "missing import poll")]
  | "native_true" | "native_false" =>
    [("destination", 0, "invalid branch or missing poll")]
  | "native_shl" | "native_shr" | "native_sar" | "native_idiv_quot" | "native_idiv_rem" =>
    [("bits", 3, "invalid arithmetic width")]
  | _ => []

def checkGenerated (path : String) : IO Unit := do
  let rows ← readCapture path
  let (size :: init :: count :: points) :: imports :: first :: rest := rows
    | throw (IO.userError s!"{path}: missing header")
  let m ← match validateCapture rows with
    | .error msg => throw (IO.userError s!"{path}: {msg}")
    | .ok (m, _) => pure m
  if points.isEmpty then throw (IO.userError s!"{path}: no saved poll")
  let changed := points.modify (size % points.length) (· + 1)
  let capture := fun n p => (size :: init :: n :: p) :: imports :: first :: rest
  reject path "wrong continuation" (validateCapture (capture count changed))
  reject path "invalid module header" (decode (capture (count + 1) points))
  reject path "invalid header" (decode (rows.head! :: imports :: first.modify 6 (· + 1) :: rest))
  let start := 7 + 2 * first[2]!
  let damaged := first.modify start (fun _ => 0xcc)
  reject path "unknown instruction" (validateCapture (rows.head! :: imports :: damaged :: rest))
  reject path "extra continuations" (validate {m with points := points ++ points.take 5})
  let mut reasons : Std.HashSet String := {}
  let mut names : Std.HashSet String := {}
  for f in m.functions, i in [:m.functions.size] do
    let check := fun g => validate { m with functions := m.functions.set! i g }
    if i == 0 then
      reject path "missing entry poll" (check {f with ops := f.ops.eraseIdx! 2})
      reject path "invalid call entry" (check {f with frame := f.frame + 8})
      reject path "invalid return boundary" (check {f with invoke := f.invoke + 1})
    if f.params.size > 0 && !reasons.contains "parameter layout mismatch" then
      let params := f.params.modify 0 fun (offset, kind) => (offset + 1, kind)
      reject path "parameter layout mismatch" (check {f with params})
      reasons := reasons.insert "parameter layout mismatch"
    for op in f.ops, j in [:f.ops.size] do
      names := names.insert op.name
      for (key, value, reason) in mutations op do
        if reasons.contains reason then continue
        let bad := {op with fields := (key, value) :: op.fields}
        reject path reason (check {f with ops := f.ops.set! j bad})
        reasons := reasons.insert reason
  IO.println s!"Templates {8 + reasons.size} {String.intercalate " " names.toList}"

def main (args : List String) : IO Unit := do
  if args.isEmpty then throw (IO.userError "missing captures")
  for path in args do checkGenerated path
