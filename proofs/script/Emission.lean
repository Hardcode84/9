-- SPDX-License-Identifier: Apache-2.0

import Blocks

/-!
Each instruction in a scalar span comes from the fixed vocabulary. Every displacement
denotes an allocated temporary slot. Guest values are arbitrary.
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

abbrev RegisterOp := { b : Bytes // b ∈ pureOps }

inductive Op (count : Nat) where
  | reg (op : RegisterOp)
  | slot (mode : Mode) (s : Slot count)
  | literal (v : UInt64)
  | load (width : Width)
  | store (width : Width) (rhs : Option (Slot count))

def slotBytes (m : Mode) (s : Slot count) := m.op ++ le32 (8 * s.index.val)

def literal (v : UInt64) := [0x48, 0xb8] ++ le32 v.toNat ++ le32 (v.toNat / 2^32)

def encode : Op count → Bytes
  | .reg b => b.val
  | .slot m s => slotBytes m s
  | .literal v => literal v
  | .load w => template false w
  | .store w none => template true w
  | .store w (some s) => slotBytes .rhs s ++ template true w

def body : List (Op count) → Bytes
  | [] => []
  | op :: ops => encode op ++ body ops

def landing : Bytes := [0xf3, 0x0f, 0x1e, 0xfa]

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
  | load w => simp [encode, fits]
  | store w rhs => cases rhs <;> simp [encode, slotFits, fits]

private def Ready (count : Nat) (code : Bytes) :=
  ∀ k, code.length < k → accept count k code = true

private theorem next {b t : Bytes} {k : Nat}
    (size : (b ++ t).length < k + 1) (pos : 0 < b.length) : t.length < k := by
  rw [List.length_append] at size
  omega

private theorem regReady {b t : Bytes} (positive : 0 < b.length)
    (decode : classify (b ++ t) = .alu t) (tail : Ready count t) :
    Ready count (b ++ t) := by
  intro k len
  cases k with
  | zero => rw [List.length_append] at len; omega
  | succ k =>
    rw [accept, decode]
    exact tail k (next len positive)

private theorem slotReady (m : Mode) (s : Slot count) {t : Bytes}
    (tail : Ready count t) : Ready count (slotBytes m s ++ t) := by
  have pos : 0 < (slotBytes m s).length := by cases m <;> simp [slotBytes, Mode.op]
  intro k len
  cases k with
  | zero => rw [List.length_append] at len; omega
  | succ k =>
    rw [accept, slotDecode]
    simp only [Bool.and_eq_true, decide_eq_true_eq, beq_iff_eq]
    have index := s.index.isLt
    exact ⟨⟨⟨s.signed, by omega⟩, by omega⟩, tail k (next len pos)⟩

private theorem memReady (write : Bool) (w : Width) {t : Bytes}
    (tail : Ready count t) :
    Ready count (template write w ++ t) := by
  have pos : 0 < (template write w).length := by cases write <;> cases w <;> decide
  intro k len
  cases k with
  | zero => rw [List.length_append] at len; omega
  | succ k =>
    rw [accept, memDecode]
    simp only [Bool.and_eq_true, decide_eq_true_eq, beq_iff_eq, List.take_left, List.drop_left]
    exact ⟨trivial, tail k (next len pos)⟩

private theorem ready (ops : List (Op count)) : Ready count (body ops) := by
  induction ops with
  | nil =>
    intro k len
    cases k with
    | zero => contradiction
    | succ k => rfl
  | cons op ops ih =>
    rw [body]
    cases op with
    | reg b => exact regReady (regBounds b).1 (regDecode _ b.val b.property) ih
    | literal v => exact regReady (b := literal v) (by simp [literal]) (by rfl) ih
    | slot m s => exact slotReady m s ih
    | load w => exact memReady false w ih
    | store w rhs =>
      cases rhs with
      | none => exact memReady true w ih
      | some s =>
        rw [encode, List.append_assoc]
        exact slotReady .rhs s (memReady true w ih)

theorem emitted_audits (ops : List (Op count)) : audit count (body ops) = true := by
  have bounded : (body ops).all (· < 256) = true := by
    induction ops with
    | nil => rfl
    | cons op ops ih => simp only [body, List.all_append, bytesFit, ih, Bool.and_self]
  exact Bool.and_eq_true_iff.mpr ⟨bounded, ready ops _ (Nat.lt_succ_self _)⟩

theorem emitted_safe (s : Slots) {i : Inputs} {n : Nat} (valid : Layout i n)
    (ops : List (Op s.count)) :
    Safe s i n ((body ops).length + 1) (body ops) :=
  audit_safe s valid (emitted_audits ops)

end Script.Emission
