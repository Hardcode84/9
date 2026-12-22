-- SPDX-License-Identifier: Apache-2.0

import Emission

/-!
The byte model permits an arbitrary change to each written byte. It
overapproximates every temporary access as a write. Hardware reads the
native return address on exit. The entry and exit stubs own that address.
-/
namespace Script.Isolation

open Script.Memory Script.Blocks Script.Emission

abbrev Heap := Nat → UInt8

def Update (before after : Heap) (addr len : Nat) : Prop :=
  ∀ x, x < addr ∨ addr + len ≤ x → after x = before x

inductive Run (s : Slots) (i : Inputs) :
    Nat → Bytes → Heap → Heap → Prop where
  | done {loc code h} (exit : classify code = .done) : Run s i loc code h h
  | alu {loc code t h f} (step : classify code = .alu t)
      (rest : Run s i loc t h f) : Run s i loc code h f
  | location {loc code t v h f} (step : classify code = .location v t)
      (rest : Run s i v t h f) : Run s i loc code h f
  | slot {loc code d t h m f} (step : classify code = .slot d t)
      (write : Update h m (signedAddress s.rdi d) 8)
      (rest : Run s i loc t m f) : Run s i loc code h f
  | trap {loc code h w b r reason} (step : classify code = .memory b w)
      (exit : run { i with r9d := loc } 8 r code = .trap reason) :
      Run s i loc code h h
  | data {loc code w b r store size addr t h m f} (step : classify code = .memory b w)
      (access : run { i with r9d := loc } 8 r code = .access store size addr t)
      (write : if store then Update h m addr size else h = m)
      (rest : Run s i loc t m f) : Run s i loc code h f

/-- Every checked block can finish or trap for arbitrary input bytes.
    A choice of scratch registers supplies the effective address of each access. -/
theorem progress {s : Slots} {i : Inputs} {n fuel loc : Nat} {code : Bytes}
    (safe : Safe s i n fuel loc code) (before : Heap)
    (choose : Bytes → Heap → Scratch) (write : Heap → Nat → Nat → Heap)
    (valid : ∀ h a k, Update h (write h a k) a k) :
    ∃ after, Run s i loc code before after := by
  induction fuel generalizing loc code before with
  | zero => contradiction
  | succ k ih =>
    rw [Safe] at safe
    cases step : classify code <;> rw [step] at safe
    case invalid => contradiction
    case done => exact ⟨_, .done step⟩
    case alu =>
      obtain ⟨_, rest⟩ := ih safe before
      exact ⟨_, .alu step rest⟩
    case location =>
      obtain ⟨_, rest⟩ := ih safe before
      exact ⟨_, .location step rest⟩
    case slot d t =>
      obtain ⟨_, _, tail⟩ := safe
      obtain ⟨_, rest⟩ := ih tail (write before (signedAddress s.rdi d) 8)
      exact ⟨_, .slot step (valid _ _ _) rest⟩
    case memory =>
      specialize safe (choose code before)
      cases access : run { i with r9d := loc } 8 (choose code before) code <;> rw [access] at safe
      case invalid => contradiction
      case trap => exact ⟨_, .trap step access⟩
      case access store size addr t =>
        obtain ⟨_, _, tail⟩ := safe
        cases store
        · obtain ⟨_, rest⟩ := ih tail before
          exact ⟨_, .data step access (by simp) rest⟩
        · obtain ⟨_, rest⟩ := ih tail (write before addr size)
          exact ⟨_, .data step access (by simpa using valid before addr size) rest⟩

def Protected (s : Slots) (i : Inputs) (n x : Nat) : Prop :=
  (x < s.rdi ∨ s.rdi + 8 * s.count ≤ x) ∧
  (x < i.rsi + i.r8 ∨ i.rsi + n ≤ x)

theorem frame {s : Slots} {i : Inputs} {n x loc : Nat} {code : Bytes}
    {before after : Heap} (exec : Run s i loc code before after)
    (out : Protected s i n x) {fuel : Nat} (safe : Safe s i n fuel loc code) :
    after x = before x := by
  induction exec generalizing fuel with
  | done | trap => rfl
  | alu step _ ih | location step _ ih =>
    cases fuel with
    | zero => contradiction
    | succ k =>
      rw [Safe, step] at safe
      exact ih safe
  | slot step write _ ih =>
    cases fuel with
    | zero => contradiction
    | succ k =>
      rw [Safe, step] at safe
      obtain ⟨lo, hi, tail⟩ := safe
      exact (ih tail).trans (write x (by have := out.1; omega))
  | @data loc code w b r store size addr t h m f step access write _ ih =>
    cases fuel with
    | zero => contradiction
    | succ k =>
      rw [Safe, step] at safe
      specialize safe r
      rw [access] at safe
      obtain ⟨lo, hi, tail⟩ := safe
      refine (ih tail).trans ?_
      split at write
      · subst store
        simp [first] at lo
        exact write x (by have := out.2; omega)
      · rw [write]

/-- Every protected byte survives any complete or trapped native block. -/
theorem preserved (s : Slots) {i : Inputs} {n : Nat} (layout : Layout i n)
    (ops : List (Op s.count)) {before after : Heap}
    (exec : Run s i 0 ((emit ops).drop 4) before after)
    (x : Nat) (out : Protected s i n x) :
    after x = before x := by
  obtain ⟨t, start, safe⟩ := emitted_safe s layout ops
  rw [start] at exec
  exact frame exec out safe

end Script.Isolation
