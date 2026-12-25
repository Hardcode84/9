-- SPDX-License-Identifier: Apache-2.0

import Decode

namespace Script.Validator

open Memory Blocks

-- Guest data effects. Native stack, frame links, interrupt state and host
-- calls use the trusted control-template contracts, outside this heap.
inductive Effect where
  | scalar (bytes : Bytes)
  | row (offset width : Nat)
  | arena (width : Nat)
  | parameter (frame offset width : Nat)
  | control

def allowed (slots arena : Nat) : Effect → Bool
  | .scalar bytes => audit slots bytes
  | .row offset width => offset < 2^31 && (0 < width && offset + width ≤ slots * 8)
  | .arena width => width ≤ arena
  | .parameter frame offset width => offset < 2^31 && offset + width ≤ frame && frame ≤ arena
  | .control => true

structure Tables where
  signatures : Std.HashMap Nat Nat := {}
  entries : Std.HashMap Nat Function := {}

def signature (t : Tables) (id arity : Nat) : Except String Tables := do
  unless 0 < id && id < 2^31 && (t.signatures.getD id arity == arity) do
    throw "invalid signature or conflicting arity"
  return { t with signatures := t.signatures.insert id arity }

def tables (m : Module) : Except String Tables := do
  let mut t : Tables := {}
  for (id, arity) in m.imports do t ← signature t id arity
  for f in m.functions do
    if f.signature != 0 then
      t ← signature t f.signature f.params.size
      t := { t with entries := t.entries.insert f.invoke f }
  return t

def paramWidth (kind : Nat) : Option Nat :=
  match kind with
  | 0 | 1 | 12 => some 1
  | 2 | 3 => some 2
  | 4 | 5 | 10 => some 4
  | 6 | 7 | 8 | 9 | 11 | 14 | 16 => some 8
  | _ => none

def checkEntry (f : Function) : Except String Nat := do
  let ops := f.ops
  unless ops.size ≥ 4 && ops[0]!.name == "native_prefix" &&
      ops[1]!.name == "landing" && ops[2]!.name == "native_poll" do
    throw s!"missing entry poll at {f.entry}"
  let tail := if f.signature == 0 then 0 else f.params.size + 2
  let endBody := ops.size - tail
  unless endBody ≥ 4 && ops[endBody-1]!.name == "native_return" &&
      ops[endBody-1]!.stop == f.invoke do throw s!"invalid return boundary at {f.invoke}"
  if f.signature == 0 then return endBody
  let enter := ops[endBody]!
  let jump := ops.back!
  unless enter.name == "native_enter" && enter.get "frame" == f.frame &&
      jump.name == "native_jump" && jump.get "destination" == ops[2]!.pc do
    throw s!"invalid call entry at {f.invoke}"
  for (offset, kind) in f.params, i in [0:f.params.size] do
    let op := ops[endBody + i + 1]!
    let some width := paramWidth kind | throw "invalid parameter kind"
    unless op.name == s!"native_param{width}" && op.get "field" == offset &&
        op.get "source" == 8*(i+1) && 8*(i+1) < 2^31 do
      throw s!"parameter layout mismatch at {op.pc}"
  return endBody

def callRow (op : Instruction) (arity : Nat) : Except String Effect := do
  let slot := op.get "slot"
  unless slot % 8 == 0 do throw s!"unaligned call at {op.pc}"
  return .row slot ((arity + 1) * 8)

def transfer (m : Module) (op : Instruction) : Except String Effect := do
  let dst := op.get "slot"
  let width := op.get "width"
  unless 0 < width && width ≤ 2^31 && dst < 2^31 && dst + width ≤ m.slots*8 do
    throw s!"invalid transfer at {op.pc}"
  match op.name with
  | "native_copy" =>
    let src := op.get "source"
    unless dst ≤ src && src < 2^31 && src + width ≤ m.slots*8 do throw "invalid row copy"
  | "native_element" =>
    let src := op.get "source"
    let count := op.get "count"
    unless src % 8 == 0 && src + 8 ≤ m.slots*8 && 0 < count && count < 2^31 &&
        width < 2^31 && dst + count*width ≤ src do throw "invalid element range"
  | _ =>
    let large := op.name.endsWith "_large"
    unless width ≤ m.arena && (if large then op.get "limit" + width == m.arena + padding
        else width ≤ padding + 1) do throw "invalid arena range"
    if op.name.startsWith "native_write" then return .arena width
  return .row dst width

def effect (m : Module) (t : Tables) (f : Function) (op : Instruction) : Except String Effect := do
  match op.name with
  | "scalar" => return .scalar op.scalar
  | "native_param1" | "native_param2" | "native_param4" | "native_param8" =>
    let some width := (op.name.drop 12).toNat? | throw "missing parameter width"
    return .parameter f.frame (op.get "field") width
  | "native_direct" =>
    let some callee := t.entries[op.get "destination"]? | throw "invalid direct call target"
    callRow op callee.params.size
  | "native_import_linux" | "native_import_windows" =>
    let some (_, arity) := m.imports[op.get "binding"]? | throw "invalid import binding"
    unless op.get "arity" == arity do throw "wrong import arity"
    callRow op arity
  | "native_invoke" =>
    unless op.get "count" == m.imports.size + t.entries.size do throw "wrong call table size"
    -- Signature zero has no possible callee. The template traps after reading the ID.
    let id := op.get "signature"
    if id == 0 then callRow op 0 else
      let some arity := t.signatures[id]? | throw "unknown indirect signature"
      callRow op arity
  | "native_read" | "native_write" | "native_read_large" | "native_write_large" |
    "native_copy" | "native_element" => transfer m op
  | "native_shl" | "native_shr" | "native_sar" | "native_idiv_quot" | "native_idiv_rem" =>
    unless [8,16,32,64].contains (op.get "bits") do throw "invalid arithmetic width"
    return .control
  | "native_prefix" | "landing" | "native_poll" | "native_enter" | "native_jump" |
    "native_true" | "native_false" | "native_trap" | "native_return" |
    "native_rhs8" | "native_rhs16" | "native_rhs32" | "native_div_quot" | "native_div_rem" |
    "native_widen" | "native_narrow" | "native_truth" | "native_signedss" | "native_unsignedss" |
    "native_signedsd" | "native_unsignedsd" | "native_to_signed" | "native_to_unsigned" =>
    return .control
  | _ => throw s!"unmodeled template {op.name}"

def checkBody (f : Function) (endBody : Nat) : Except String Unit := do
  let ops := f.ops
  let mut targets : Std.HashSet Nat := {}
  for i in [2:endBody] do
    let op := ops[i]!
    if op.name == "native_enter" || op.name.startsWith "native_param" ||
        op.name == "landing" || op.name == "native_prefix" then
      throw s!"unexpected entry operation at {op.pc}"
    -- No edge may enter the second half of a poll/backedge pair.
    if op.name != "native_jump" || op.pc < op.get "destination" then
      targets := targets.insert op.pc
  let mut pending : Option Nat := none
  for i in [2:endBody] do
    let op := ops[i]!
    if let some site := pending then
      if op.name != "scalar" then
        unless op.name == "native_poll" && op.get "loc" == site do throw "missing import poll"
        pending := none
    match op.name with
    | "native_import_linux" | "native_import_windows" => pending := some (op.get "loc")
    | "native_invoke" =>
      unless i + 2 < endBody && ops[i+1]!.name == "native_poll" &&
          ops[i+1]!.get "loc" == op.get "loc" &&
          ops[i+2]!.pc == op.get "destination" && targets.contains ops[i+2]!.pc do
        throw "invalid indirect continuation"
    | "native_jump" | "native_true" | "native_false" =>
      let dst := op.get "destination"
      unless targets.contains dst && (op.pc < dst ||
          (op.name == "native_jump" && ops[i-1]!.name == "native_poll")) do
        throw s!"invalid branch or missing poll at {op.pc}"
    | _ => pure ()

def checkPoint (t : Tables) (f : Function) (op : Instruction)
    (points : List Nat) : Except String (List Nat) := do
  if op.resume == 0 then return points
  let poll := op.name == "native_poll"
  let slot := if poll then 2^32-1 else op.get "slot"
  let sig := if op.name == "native_invoke" then op.get "signature" else 0
  let callee := if op.name == "native_direct" then
      t.entries[op.get "destination"]!.entry else 0
  let expected := [op.pc + op.resume, f.entry, callee, slot, sig]
  unless points.take 5 == expected do throw s!"wrong continuation at {op.pc}"
  return points.drop 5

def inspect (m : Module) : Except String (Array Effect) := do
  let t ← tables m
  let mut points := m.points
  let mut effects := #[]
  for f in m.functions do
    let endBody ← checkEntry f
    checkBody f endBody
    for op in f.ops do
      let e ← effect m t f op
      points ← checkPoint t f op points
      effects := effects.push e
  unless points.isEmpty do throw "extra continuations"
  return effects

def validate (m : Module) : Except String (Array Effect) :=
  match inspect m with
  | .error msg => .error msg
  | .ok effects =>
    if effects.all (allowed m.slots m.arena) then .ok effects
    else .error "unconfined data access"

def validateCapture (rows : List (List Nat)) : Except String (Module × Array Effect) :=
  match decode rows with
  | .error msg => .error msg
  | .ok m =>
    match validate m with
    | .error msg => .error msg
    | .ok effects => .ok (m, effects)

end Script.Validator
