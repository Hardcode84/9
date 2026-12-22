-- SPDX-License-Identifier: Apache-2.0

import Emission

/-!
The byte model permits an arbitrary change to each written byte. It
overapproximates every temporary access as a write.
-/
namespace Script.Isolation

open Script.Memory Script.Blocks Script.Emission

abbrev Heap := Nat → UInt8

def Update (before after : Heap) (addr len : Nat) : Prop :=
  ∀ x, x < addr ∨ addr + len ≤ x → after x = before x

inductive Run (s : Slots) (i : Inputs) :
    Bytes → Heap → Heap → Prop where
  | done {code h} (exit : classify code = .done) : Run s i code h h
  | alu {code t h f} (step : classify code = .alu t)
      (rest : Run s i t h f) : Run s i code h f
  | slot {code d t h m f} (step : classify code = .slot d t)
      (write : Update h m (signedAddress s.rdi d) 8)
      (rest : Run s i t m f) : Run s i code h f
  | data {code w b r store size addr t h m f} (step : classify code = .memory b w)
      (access : run i 2 r code = .access store size addr t)
      (write : if store then Update h m addr size else h = m)
      (rest : Run s i t m f) : Run s i code h f

/-- Every checked block can finish for arbitrary input bytes.
    A choice of scratch registers supplies the effective address of each access. -/
theorem progress {s : Slots} {i : Inputs} {n fuel : Nat} {code : Bytes}
    (safe : Safe s i n fuel code) (before : Heap)
    (choose : Bytes → Heap → Scratch) (write : Heap → Nat → Nat → Heap)
    (valid : ∀ h a k, Update h (write h a k) a k) :
    ∃ after, Run s i code before after := by
  induction fuel generalizing code before with
  | zero => contradiction
  | succ k ih =>
    rw [Safe] at safe
    cases step : classify code <;> rw [step] at safe
    case invalid => contradiction
    case done => exact ⟨_, .done step⟩
    case alu =>
      obtain ⟨_, rest⟩ := ih safe before
      exact ⟨_, .alu step rest⟩
    case slot d t =>
      obtain ⟨_, _, tail⟩ := safe
      obtain ⟨_, rest⟩ := ih tail (write before (signedAddress s.rdi d) 8)
      exact ⟨_, .slot step (valid _ _ _) rest⟩
    case memory =>
      specialize safe (choose code before)
      cases access : run i 2 (choose code before) code <;> rw [access] at safe
      case invalid => contradiction
      case access store size addr t =>
        obtain ⟨_, _, tail⟩ := safe
        cases store
        · obtain ⟨_, rest⟩ := ih tail before
          exact ⟨_, .data step access (by simp) rest⟩
        · obtain ⟨_, rest⟩ := ih tail (write before addr size)
          exact ⟨_, .data step access (by simpa using valid before addr size) rest⟩

def Protected (s : Slots) (i : Inputs) (n x : Nat) : Prop :=
  (x < s.rdi ∨ s.rdi + 8 * s.count ≤ x) ∧
  (x < i.rsi ∨ i.rsi + n + padding ≤ x)

theorem frame {s : Slots} {i : Inputs} {n x : Nat} {code : Bytes}
    {before after : Heap} (exec : Run s i code before after)
    (out : Protected s i n x) {fuel : Nat} (safe : Safe s i n fuel code) :
    after x = before x := by
  induction exec generalizing fuel with
  | done => rfl
  | alu step _ ih =>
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
  | @data code w b r store size addr t h m f step access write _ ih =>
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
        exact write x (by have := out.2; omega)
      · rw [write]

/-- Every protected byte survives any complete native scalar span. -/
theorem preserved (s : Slots) {i : Inputs} {n : Nat} (layout : Layout i n)
    (ops : List (Op s.count)) {before after : Heap}
    (exec : Run s i (body ops) before after)
    (x : Nat) (out : Protected s i n x) :
    after x = before x := by
  exact frame exec out (emitted_safe s layout ops)

end Script.Isolation
