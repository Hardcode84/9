-- SPDX-License-Identifier: Apache-2.0

import Lean
import Isolation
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

def main (args : List String) : IO Unit := do
  let [path, asmFile] := args | throw (IO.userError "expected a block capture and an assembly file")
  checkAssembly asmFile
  Script.Blocks.checkFile path
