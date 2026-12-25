-- SPDX-License-Identifier: Apache-2.0

import Isolation
import Native
import Patterns

namespace Script.Validator

open Memory Blocks

abbrev Fields := List (String × Nat)

structure Instruction where
  pc : Nat
  stop : Nat
  name : String
  fields : Fields := []
  resume : Nat := 0
  scalar : Bytes := []
  deriving Inhabited

def Instruction.get (op : Instruction) (key : String) : Nat :=
  (op.fields.lookup key).get!

-- The reference assembly fixes every non-relocation byte, including the
-- registers and protected ABI offsets. A repeated patch must agree.
def matchForm (code : Array Nat) (base pc : Nat)
    (form : String × Nat × Bytes × List (Nat × String)) : Option Instruction := do
  let (name, resume, bytes, patches) := form
  guard (code[pc]? == bytes.head?)
  let stop := pc + bytes.length
  guard (stop ≤ code.size)
  let mut atByte := pc
  let mut fields : Fields := []
  for (pos, key) in patches do
    guard (atByte ≤ pc + pos && pc + pos + 4 ≤ stop)
    guard ((code.extract atByte (pc + pos)).toList ==
      (bytes.drop (atByte - pc)).take (pc + pos - atByte))
    atByte := pc + pos + 4
    let word := decode32 (code.extract (pc + pos) atByte).toList
    let mut value := word
    if key == "destination" then
      guard (word < 2^31 || base + atByte + word ≥ 2^32)
      value := Native.destination (base + atByte) word
    guard ((fields.lookup key).getD value == value)
    fields := (key, value) :: fields
  guard ((code.extract atByte stop).toList == bytes.drop (atByte - pc))
  return { pc, stop, name, fields, resume }

def decodeOne (code : Array Nat) (base pc : Nat) : Option Instruction := do
  -- Check native forms first. A conditional branch starts with a scalar test.
  if let some op := nativeForms.findSome? (matchForm code base pc) then return op
  let bytes := (code.extract pc (pc + 10)).toList
  if Emission.landing.isPrefixOf bytes then
    return { pc, stop := pc + Emission.landing.length, name := "landing" }
  let size ← match classify bytes with
    | .alu tail | .slot _ tail => some (bytes.length - tail.length)
    | .memory store w => some (template store w).length
    | _ => none
  return { pc, stop := pc + size, name := "scalar", scalar := bytes.take size }

structure Function where
  entry : Nat
  invoke : Nat
  signature : Nat
  frame : Nat
  params : Array (Nat × Nat)
  ops : Array Instruction
  deriving Inhabited

structure Module where
  arena : Nat
  slots : Nat
  imports : Array (Nat × Nat)
  functions : Array Function
  points : List Nat

def decodeFunction (code : Array Nat) (base : Nat) : Except String (Array Instruction) := do
  let mut ops := #[]
  let stop := code.size
  let mut pc := 0
  for _ in [0:stop] do
    if pc == stop then break
    let some op := decodeOne code base pc | throw s!"unknown instruction at {base+pc}"
    unless pc < op.stop && op.stop ≤ stop do throw s!"split instruction at {base+pc}"
    ops := ops.push { op with pc := base + pc, stop := base + op.stop }
    pc := op.stop
  unless pc == stop do throw "incomplete function"
  return ops

def pairs (xs : List Nat) : Array (Nat × Nat) := Id.run do
  let a := xs.toArray
  let mut out := #[]
  for i in [0:a.size / 2] do out := out.push (a[2*i]!, a[2*i+1]!)
  return out

/-- Decode a complete capture. Function boundaries must partition all code bytes. -/
def decode (lines : List (List Nat)) : Except String Module := do
  let (size :: init :: n :: points) :: (count :: bindings) :: rows := lines
    | throw "missing module header"
  let (slots :: _ :: _ :: _ :: _ :: arena :: _) :: _ := rows | throw "missing function"
  unless size < 2^31 && init ≤ 1 && points.length == 5*n &&
      bindings.length == 2*count && count + rows.length - init < 2^31 &&
      0 < slots && slots*8 ≤ 2^31 && 16 ≤ arena && arena ≤ 2^31 &&
      arena &&& (arena-1) == 0 do throw "invalid module header"
  let mut functions := #[]
  let mut base := 0
  for row in rows, i in [0:rows.length] do
    let s :: sig :: arity :: frame :: invoke :: a :: entry :: rest := row
      | throw "missing function header"
    let initializer := i + init == rows.length
    unless s == slots && a == arena && entry == base + 8 &&
        (sig == 0) == initializer && sig < 2^31 && frame ≤ arena && frame % 8 == 0 &&
        arity * 2 ≤ rest.length && (!initializer || arity == 0) do
      throw s!"invalid header at {base}"
    let params := pairs (rest.take (2*arity))
    let body := (rest.drop (2*arity)).toArray
    let stop := base + body.size
    unless body.all (· < 256) && stop ≤ size && invoke ≤ body.size &&
        (invoke == body.size) == initializer do throw s!"invalid body at {base}"
    let ops ← decodeFunction body base
    functions := functions.push { entry, invoke := base + invoke, signature := sig, frame, params, ops }
    base := stop
  unless base == size do throw "uncaptured code"
  return { arena, slots, imports := pairs bindings, functions, points }

def readCapture (path : String) : IO (List (List Nat)) := do
  let lines ← IO.FS.lines path
  let some rows := lines.toList.mapM fun l => (l.trim.splitOn " ").mapM String.toNat?
    | throw (IO.userError s!"malformed capture {path}")
  return rows

end Script.Validator
