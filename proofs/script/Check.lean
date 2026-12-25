-- SPDX-License-Identifier: Apache-2.0

import Lean
import Validated
import Native
import Snapshot
import Transfers

open Lean in
run_cmd do
  let mut total := 0
  for (name, info) in (← getEnv).constants do
    if (`Script).isPrefixOf name && info.isTheorem then
      for ax in ← collectAxioms name do
        unless [``propext, ``Classical.choice, ``Quot.sound].contains ax do
          throwError "{name} uses an unexpected axiom {ax}"
      total := total + 1
  if total == 0 then throwError "No script theorems found"

#check Script.Snapshot.readBack
#check Script.Snapshot.roundTrip
#check Script.Snapshot.bounded
#check Script.Native.patchedTarget
#check Script.Native.backwardPoll
#check Script.Native.protectedLinks
#check Script.Native.yieldSite
#check Script.Native.reserveGlobal
#check Script.Native.push
#check Script.Native.functionIndex
#check Script.Native.namedImport
#check Script.Memory.confinement
#check Script.Memory.access_span
#check Script.Transfers.arenaSpan
#check Script.Emission.emitted_safe
#check Script.Validator.isolation
#check Script.Isolation.progress
#check Script.Isolation.preserved
#check Script.Control.multiplexing
#check Script.Control.pollCoverage
#check Script.Transfers.invocation
#check Script.Transfers.valueCopy

open Script.Blocks Script.Memory Script.Emission in
def checkAssembly (file : String) : IO Unit := do
  let slot : Slot 10000 := ⟨⟨0x2469, by decide⟩, by decide⟩
  let memory := [false, true].flatMap fun store =>
    [Width.byte, .word, .dword, .qword].map (template store)
  let forms := [landing, literal 0x1122334455667788,
      slotBytes .get slot, slotBytes .rhs slot, slotBytes .put slot, slotBytes .add slot] ++ memory ++ pureOps
  let actual ← IO.FS.readBinFile file
  let mut offset := 0
  for form in forms, index in [:forms.length] do
    let expected := (form.length :: form).toArray
    let bytes := (actual.extract offset (offset + expected.size)).data.map UInt8.toNat
    unless bytes == expected do
      throw (IO.userError s!"assembly mismatch at form {index}: {bytes} != {expected}")
    offset := offset + expected.size
  unless offset == actual.size do throw (IO.userError "unexpected assembly suffix")
  IO.println s!"Checked {forms.length} encodings against GNU as"

def readCapture (path : String) : IO (List (List Nat)) := do
  let lines ← IO.FS.lines path
  let some rows := lines.toList.mapM fun l => (l.trim.splitOn " ").mapM String.toNat?
    | throw (IO.userError s!"malformed capture {path}")
  return rows

def checkModule (path : String) (reject : Bool) : IO Unit := do
  let rows ← readCapture path
  match Script.Validator.validateCapture rows with
  | .error msg =>
    unless reject do throw (IO.userError s!"{path}: {msg}")
  | .ok (m, es) =>
    if reject then throw (IO.userError s!"accepted invalid capture {path}")
    IO.println s!"Validated {m.functions.size} bodies, {es.size} operations and {m.points.length/5} continuations"

-- Change one field of a saved continuation. The header and code stay valid.
def checkGenerated (path : String) : IO Unit := do
  let rows ← readCapture path
  let (size :: init :: count :: points) :: rest := rows
    | throw (IO.userError s!"{path}: missing header")
  let m ← match Script.Validator.validateCapture rows with
    | .error msg => throw (IO.userError s!"{path}: {msg}")
    | .ok (m, _) => pure m
  if points.isEmpty then throw (IO.userError s!"{path}: no saved poll")
  let index := size % points.length
  let changed := points.modify index (· + 1)
  let bad := (size :: init :: count :: changed) :: rest
  match Script.Validator.validateCapture bad with
  | .ok _ => throw (IO.userError s!"{path}: accepted a wrong continuation")
  | .error msg =>
    unless msg.startsWith "wrong continuation at " do
      throw (IO.userError s!"{path}: unexpected rejection {msg}")
  let mut names : Std.HashSet String := {}
  for f in m.functions do
    for op in f.ops do names := names.insert op.name
  IO.println s!"Templates {String.intercalate " " names.toList}"

def main (args : List String) : IO Unit := do
  if let "fuzz" :: first :: rest := args then
    for path in first :: rest do checkGenerated path
    return
  let path :: asmFile :: captures := args | throw (IO.userError "missing captures")
  checkAssembly asmFile
  Script.Blocks.checkFile path
  if captures.isEmpty then throw (IO.userError "missing module")
  let mut rejected := 0
  for capture in captures do
    let reject := capture.startsWith "reject:"
    checkModule (if reject then capture.drop 7 else capture) reject
    if reject then rejected := rejected + 1
  IO.println s!"Rejected {rejected} corrupted captures"
