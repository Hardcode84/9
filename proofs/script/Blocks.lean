-- SPDX-License-Identifier: Apache-2.0

import Memory

namespace Script.Blocks

open Script.Memory

def le32 (v : Nat) : Bytes :=
  [v % 256, (v / 256) % 256, (v / 65536) % 256, (v / 16777216) % 256]

def decode32 : Bytes → Nat
  | a :: b :: c :: d :: _ => a + 256 * b + 65536 * c + 16777216 * d
  | _ => 0

theorem decoded {v : Nat} (valid : v < 2^32) (suffix : Bytes) :
    decode32 (le32 v ++ suffix) = v := by
  simp [decode32, le32]
  omega

structure Slots where
  rdi : Nat
  count : Nat
  capacity : rdi + 8 * count ≤ 2^64

theorem slot_span (s : Slots) {j : Nat} (valid : j < s.count)
    (bound : 8 * j < 2^31) (suffix : Bytes) :
    let disp := decode32 (le32 (8 * j) ++ suffix)
    let addr := (s.rdi + disp) % 2^64
    disp < 2^31 ∧ addr = s.rdi + 8 * j ∧ addr + 8 ≤ s.rdi + 8 * s.count ∧
    addr + 8 ≤ 2^64 := by
  have cap := s.capacity
  rw [decoded (by omega)]
  simp only
  rw [Nat.mod_eq_of_lt (by omega : s.rdi + 8 * j < 2^64)]
  omega

/-!
These instructions only change scratch registers and arithmetic flags.
The numerical result of each instruction is unconstrained. This lets
an arbitrary bit pattern become the next address or stored value.
-/

def pureOps : List Bytes :=
  [[0x48, 0x01, 0xd0], [0x4c, 0x0f, 0xaf, 0xd0],
   [0x0f, 0xb6, 0xc0], [0x0f, 0xb7, 0xc0], [0x89, 0xc0],
   [0x48, 0x85, 0xc0],
   [0x48, 0x0f, 0xbe, 0xc0], [0x48, 0x0f, 0xbf, 0xc0], [0x48, 0x63, 0xc0],
   [0x48, 0x0f, 0xba, 0xf8, 63], [0x0f, 0xba, 0xf8, 31],
   [0x48, 0xf7, 0xd8], [0x83, 0xf0, 1], [0x48, 0xf7, 0xd0],
   [0x0f, 0x9c, 0xc0], [0x0f, 0x9f, 0xc0], [0x0f, 0x9e, 0xc0], [0x0f, 0x9d, 0xc0],
   [0x0f, 0x94, 0xc0], [0x0f, 0x95, 0xc0], [0x0f, 0x92, 0xc0], [0x0f, 0x97, 0xc0],
   [0x0f, 0x96, 0xc0], [0x0f, 0x93, 0xc0],
   [0x4c, 0x01, 0xd0], [0x4c, 0x29, 0xd0], [0x49, 0x0f, 0xaf, 0xc2],
   [0x4c, 0x21, 0xd0], [0x4c, 0x09, 0xd0], [0x4c, 0x31, 0xd0],
   [0x44, 0x38, 0xd0], [0x66, 0x44, 0x39, 0xd0], [0x44, 0x39, 0xd0], [0x4c, 0x39, 0xd0],
   [0x66, 0x0f, 0x2e, 0xc8], [0x66, 0x0f, 0x2e, 0xc1],
   [0x0f, 0x2e, 0xc8], [0x0f, 0x2e, 0xc1],
   [0x41, 0x0f, 0x9b, 0xc3], [0x44, 0x20, 0xd8],
   [0x41, 0x0f, 0x9a, 0xc3], [0x44, 0x08, 0xd8],
   [0x66, 0x48, 0x0f, 0x6e, 0xc0], [0x66, 0x49, 0x0f, 0x6e, 0xca],
   [0xf2, 0x0f, 0x58, 0xc1], [0xf2, 0x0f, 0x5c, 0xc1],
   [0xf2, 0x0f, 0x59, 0xc1], [0xf2, 0x0f, 0x5e, 0xc1],
   [0xf3, 0x0f, 0x58, 0xc1], [0xf3, 0x0f, 0x5c, 0xc1],
   [0xf3, 0x0f, 0x59, 0xc1], [0xf3, 0x0f, 0x5e, 0xc1],
   [0x66, 0x48, 0x0f, 0x7e, 0xc0]]

inductive Kind where
  | invalid
  | done
  | alu (tail : Bytes)
  | slot (disp : Nat) (tail : Bytes)
  | memory (store : Bool) (w : Width)

def slotKind (code : Bytes) : Kind :=
  if (code.take 4).length == 4 then .slot (decode32 code) (code.drop 4) else .invalid

def memoryKind (store : Bool) (code : Bytes) : Kind :=
  match [Width.byte, .word, .dword, .qword].find? (fun w => (template store w).isPrefixOf code) with
  | some w => .memory store w
  | none => .invalid

def classify (code : Bytes) : Kind :=
  match code with
  | [] => .done
  | 0x48 :: 0x8b :: 0x87 :: t
  | 0x48 :: 0x89 :: 0x87 :: t
  | 0x4c :: 0x8b :: 0x97 :: t
  | 0x48 :: 0x03 :: 0x87 :: t => slotKind t
  | 0x48 :: 0xb8 :: _ :: _ :: _ :: _ :: _ :: _ :: _ :: _ :: t => .alu t
  | 0x48 :: 0x21 :: 0xc8 :: _ =>
    match memoryKind false code with
    | .invalid => memoryKind true code
    | other => other
  | _ =>
    match pureOps.find? (fun op => op.isPrefixOf code) with
    | some op => .alu (code.drop op.length)
    | none => .invalid

def accept (count : Nat) : Nat → Bytes → Bool
  | 0, _ => false
  | k+1, code =>
    match classify code with
    | .invalid => false
    | .done => true
    | .alu t => accept count k t
    | .slot d t =>
      d < 2^31 && d % 8 == 0 && d + 8 ≤ 8 * count && accept count k t
    | .memory store w =>
      let op := template store w
      code.take op.length == op &&
        accept count k (code.drop op.length)

def audit (count : Nat) (bytes : Bytes) : Bool :=
  bytes.all (· < 256) && accept count (bytes.length + 1) bytes

def signedAddress (base disp : Nat) : Nat :=
  (base + (if disp < 2^31 then disp else disp + 2^64 - 2^32)) % 2^64

/-- A scalar span ends at the next native control or transfer template. -/
def Safe (s : Slots) (i : Inputs) (n : Nat) : Nat → Bytes → Prop
  | 0, _ => False
  | k+1, code =>
    match classify code with
    | .invalid => False
    | .done => True
    | .alu t => Safe s i n k t
    | .slot d t =>
      let addr := signedAddress s.rdi d
      s.rdi ≤ addr ∧ addr + 8 ≤ s.rdi + 8 * s.count ∧ Safe s i n k t
    | .memory _ _ =>
      ∀ r : Scratch,
        match run i 2 r code with
        | .invalid => False
        | .access _ size addr t =>
          i.rsi ≤ addr ∧ addr + size ≤ i.rsi + n + padding ∧ Safe s i n k t

theorem accepted_safe (s : Slots) {i : Inputs} {n : Nat} (valid : Layout i n)
    (k : Nat) (code : Bytes) (ok : accept s.count k code = true) :
    Safe s i n k code := by
  induction k generalizing code with
  | zero => contradiction
  | succ k ih =>
    rw [accept] at ok
    rw [Safe]
    cases h : classify code <;> rw [h] at ok
    case invalid => contradiction
    case done => trivial
    case alu => exact ih _ ok
    case slot d t =>
      simp only [Bool.and_eq_true, decide_eq_true_eq, beq_iff_eq] at ok
      obtain ⟨⟨⟨small, _⟩, cap⟩, tail⟩ := ok
      have fits := s.capacity
      have eq : signedAddress s.rdi d = s.rdi + d := by
        unfold signedAddress
        rw [if_pos small, Nat.mod_eq_of_lt (by omega : s.rdi + d < 2^64)]
      simp only [eq]
      exact ⟨by omega, by omega, ih _ tail⟩
    case memory store w =>
      simp only [Bool.and_eq_true, decide_eq_true_eq, beq_iff_eq] at ok
      obtain ⟨bytes, tail⟩ := ok
      have parts : template store w ++ code.drop (template store w).length = code := by
        simpa only [bytes] using List.take_append_drop (template store w).length code
      intro r
      have step := confinement valid r store w (code.drop (template store w).length)
      rw [parts] at step
      rw [step]
      obtain ⟨lo, _, hi, _⟩ := access_span valid r w
      exact ⟨lo, hi, ih _ tail⟩

theorem audit_safe (s : Slots) {i : Inputs} {n : Nat} (valid : Layout i n)
    {bytes : Bytes} (ok : audit s.count bytes = true) :
    Safe s i n (bytes.length + 1) bytes :=
  accepted_safe s valid _ _ (Bool.and_eq_true_iff.mp ok).2

/-- Check each scalar span. Each line gives the slot count followed by unsigned decimal bytes. -/
def checkFile (path : String) : IO Unit := do
  let lines ← IO.FS.lines path
  if lines.isEmpty then throw (IO.userError "empty block capture")
  for index in [:lines.size] do
    let fields := (lines[index]!.trim.splitOn " ").mapM String.toNat?
    let some (count :: bytes) := fields | throw (IO.userError "invalid block capture")
    unless audit count bytes do
      throw (IO.userError s!"unrecognized or unsafe block at line {index + 1}")
  IO.println s!"Checked {lines.size} native scalar spans"

end Script.Blocks
