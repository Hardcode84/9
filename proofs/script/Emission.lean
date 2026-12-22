-- SPDX-License-Identifier: Apache-2.0

import Blocks

/-!
A generated leaf has one entry and one terminal return. Each instruction
before that return comes from the fixed vocabulary. Every displacement
denotes an allocated temporary slot. A source location fits after the
addition of one for the trap status. Neither a bound on the number of
operations nor a restriction on guest values is required.
-/

namespace Script.Emission

open Script.Memory Script.Blocks

variable {count : Nat}

inductive Mode where
  | get | rhs | put | add

def Mode.op : Mode → Bytes
  | .get => [0x48, 0x8b, 0x87]
  | .rhs => [0x4c, 0x8b, 0x97]
  | .put => [0x48, 0x89, 0x87]
  | .add => [0x48, 0x03, 0x87]

structure Slot (count : Nat) where
  index : Fin count
  signed : 8 * index.val < 2^31

abbrev Offset := Fin (2^32 - 1)
abbrev RegisterOp := { b : Bytes // b ∈ pureOps }

inductive Op (count : Nat) where
  | reg (op : RegisterOp)
  | slot (mode : Mode) (s : Slot count)
  | literal (v : UInt64)
  | load (offset : Offset) (width : Width)
  | store (offset : Offset) (width : Width) (rhs : Option (Slot count))

def slotBytes (m : Mode) (s : Slot count) := m.op ++ le32 (8 * s.index.val)

def literal (v : UInt64) := [0x48, 0xb8] ++ le32 v.toNat ++ le32 (v.toNat / 2^32)

def location (off : Offset) := [0x41, 0xb9] ++ le32 (off.val + 1)

def encode : Op count → Bytes
  | .reg b => b.val
  | .slot m s => slotBytes m s
  | .literal v => literal v
  | .load off w => location off ++ template false w
  | .store off w none => location off ++ template true w
  | .store off w (some s) => location off ++ slotBytes .rhs s ++ template true w

def body : List (Op count) → Bytes
  | [] => [0x31, 0xc0, 0xc3]
  | op :: ops => encode op ++ body ops

def emit (ops : List (Op count)) := [0xf3, 0x0f, 0x1e, 0xfa] ++ body ops

private theorem regDecode (t : Bytes) :
    ∀ b ∈ pureOps, classify (b ++ t) = .alu t := by
  simp only [pureOps, List.forall_mem_cons, List.not_mem_nil, false_implies, implies_true, and_true]
  repeat' constructor
  all_goals cases t <;> rfl

private theorem memDecode (store : Bool) (w : Width) (t : Bytes) :
    classify (template store w ++ t) = .memory store w := by
  cases store <;> cases w <;> cases t <;> rfl

private theorem slotDecode (m : Mode) (s : Slot count) (t : Bytes) :
    classify (slotBytes m s ++ t) = .slot (8 * s.index.val) t := by
  have bound : 8 * s.index.val < 2^32 := Nat.lt_trans s.signed (by decide)
  have read := decoded bound t
  exact (show classify (slotBytes m s ++ t) =
      .slot (decode32 (le32 (8 * s.index.val) ++ t)) t by cases m <;> rfl).trans
    (congrArg (fun d => Kind.slot d t) read)

private theorem locFits (off : Offset) : off.val + 1 < 2^32 := by
  have := off.isLt
  omega

private theorem locDecode (off : Offset) (t : Bytes) :
    classify (location off ++ t) = .location (off.val + 1) t := by
  exact congrArg (fun n => Kind.location n t) (decoded (locFits off) t)

private theorem regBounds (b : RegisterOp) :
    0 < b.val.length ∧ b.val.all (· < 256) = true := by
  have h : pureOps.all (fun op => !op.isEmpty && op.all (· < 256)) = true := by decide
  simpa only [Bool.and_eq_true, Bool.not_eq_true', List.isEmpty_eq_false_iff, List.length_pos_iff]
    using List.all_eq_true.mp h b.val b.property

private theorem le32Fits (n : Nat) : (le32 n).all (· < 256) = true := by
  simp [le32]
  omega

private theorem slotFits (m : Mode) (s : Slot count) :
    (slotBytes m s).all (· < 256) = true := by
  cases m <;> simp [slotBytes, Mode.op, le32Fits]

theorem bytesFit (op : Op count) : (encode op).all (· < 256) = true := by
  cases op with
  | reg b => exact (regBounds b).2
  | slot m s => exact slotFits m s
  | literal v => simp [encode, literal, le32Fits]
  | load off w => simp [encode, location, le32Fits, fits]
  | store off w rhs => cases rhs <;> simp [encode, location, le32Fits, slotFits, fits]

private def Ready (count loc : Nat) (code : Bytes) :=
  ∀ k, code.length ≤ k → accept count k loc code = true

private theorem next {b t : Bytes} {k : Nat}
    (size : (b ++ t).length ≤ k + 1) (pos : 0 < b.length) : t.length ≤ k := by
  rw [List.length_append] at size
  omega

private theorem regReady {b t : Bytes} {loc : Nat} (positive : 0 < b.length)
    (decode : classify (b ++ t) = .alu t) (tail : Ready count loc t) :
    Ready count loc (b ++ t) := by
  intro k len
  cases k with
  | zero => rw [List.length_append] at len; omega
  | succ k =>
    rw [accept, decode]
    exact tail k (next len positive)

private theorem slotReady (m : Mode) (s : Slot count) {t : Bytes} {loc : Nat}
    (tail : Ready count loc t) : Ready count loc (slotBytes m s ++ t) := by
  have pos : 0 < (slotBytes m s).length := by cases m <;> simp [slotBytes, Mode.op]
  intro k len
  cases k with
  | zero => rw [List.length_append] at len; omega
  | succ k =>
    rw [accept, slotDecode]
    simp only [Bool.and_eq_true, decide_eq_true_eq, beq_iff_eq]
    have index := s.index.isLt
    exact ⟨⟨⟨s.signed, by omega⟩, by omega⟩, tail k (next len pos)⟩

private theorem memReady (off : Offset) (write : Bool) (w : Width) {t : Bytes}
    (tail : Ready count (off.val + 1) t) :
    Ready count (off.val + 1) (template write w ++ t) := by
  have pos : 0 < (template write w).length := by cases write <;> cases w <;> decide
  intro k len
  cases k with
  | zero => rw [List.length_append] at len; omega
  | succ k =>
    rw [accept, memDecode]
    simp only [Bool.and_eq_true, decide_eq_true_eq, beq_iff_eq, List.take_left, List.drop_left]
    exact ⟨⟨⟨by omega, locFits off⟩, trivial⟩, tail k (next len pos)⟩

private theorem locReady (off : Offset) (loc : Nat) {t : Bytes}
    (tail : Ready count (off.val + 1) t) : Ready count loc (location off ++ t) := by
  have pos : 0 < (location off).length := by simp [location]
  intro k len
  cases k with
  | zero => rw [List.length_append] at len; omega
  | succ k =>
    rw [accept, locDecode]
    exact tail k (next len pos)

private theorem ready (ops : List (Op count)) (loc : Nat) : Ready count loc (body ops) := by
  induction ops generalizing loc with
  | nil =>
    intro k len
    cases k with
    | zero => contradiction
    | succ k => rfl
  | cons op ops ih =>
    rw [body]
    cases op with
    | reg b => exact regReady (regBounds b).1 (regDecode _ b.val b.property) (ih loc)
    | literal v => exact regReady (b := literal v) (by simp [literal]) (by rfl) (ih loc)
    | slot m s => exact slotReady m s (ih loc)
    | load off w =>
      rw [encode, List.append_assoc]
      exact locReady off loc (memReady off false w (ih _))
    | store off w rhs =>
      cases rhs with
      | none =>
        rw [encode, List.append_assoc]
        exact locReady off loc (memReady off true w (ih _))
      | some s =>
        rw [encode, List.append_assoc, List.append_assoc]
        exact locReady off loc (slotReady .rhs s (memReady off true w (ih _)))

theorem emitted_audits (ops : List (Op count)) : audit count (emit ops) = true := by
  have bounded : (body ops).all (· < 256) = true := by
    induction ops with
    | nil => rfl
    | cons op ops ih => simp only [body, List.all_append, bytesFit, ih, Bool.and_self]
  change ((emit ops).all (· < 256) && accept count (body ops).length 0 (body ops)) = true
  rw [ready ops 0 _ (Nat.le_refl _)]
  simp [emit, bounded]

theorem emitted_safe (s : Slots) {i : Inputs} {n : Nat} (valid : Layout i n)
    (ops : List (Op s.count)) :
    ∃ t, emit ops = [0xf3, 0x0f, 0x1e, 0xfa] ++ t ∧ Safe s i n t.length 0 t :=
  audit_safe s valid (emitted_audits ops)

end Script.Emission
