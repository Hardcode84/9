-- SPDX-License-Identifier: Apache-2.0

import Validator

/-!
The assembly vocabulary and the ABI are trusted. A scalar operation uses
the byte semantics in Isolation. A transfer can write arbitrary bytes to
its destination. A call can replace its result and arguments. Any live
row may become active at each step. This includes nested calls and
returns. Trusted control operations use separate runtime storage.
-/
namespace Script.Validator

open Memory Blocks Isolation

theorem accepted {rows m effects}
    (ok : validateCapture rows = .ok (m, effects)) :
    decode rows = .ok m ∧ inspect m = .ok effects ∧
      ∀ e ∈ effects, allowed m.slots m.arena e = true := by
  unfold validateCapture at ok
  cases h : decode rows with
  | error msg => simp [h] at ok
  | ok mod =>
    cases hl : inspect mod with
    | error msg => simp [h, validate, hl] at ok
    | ok es =>
      by_cases good : es.all (allowed mod.slots mod.arena) = true
      · simp [h, validate, hl, good] at ok
        obtain ⟨rfl, rfl⟩ := ok
        exact ⟨rfl, hl, Array.all_eq_true_iff_forall_mem.mp good⟩
      · simp [h, validate, hl, good] at ok

inductive Step (s : Slots) (i : Inputs) (n : Nat) : Effect → Heap → Heap → Prop
  | scalar {bytes h h'} (exec : Run s i bytes h h') : Step s i n (.scalar bytes) h h'
  | row {d w h h'} (write : Update h h' (signedAddress s.rdi d) w) :
      Step s i n (.row d w) h h'
  | arena {raw w h h'} (write : Update h h' (i.rsi + Transfers.spanStart n raw w) w) :
      Step s i n (.arena w) h h'
  | parameter {base frame d w h h'} (top : base ≤ n) (room : frame ≤ base)
      (write : Update h h' (i.rsi + (base - frame) + d) w) :
      Step s i n (.parameter frame d w) h h'
  | control {h} : Step s i n .control h h

theorem stepFrame {s i n e before after x}
    (valid : Layout i n) (ok : allowed s.count n e = true)
    (step : Step s i n e before after) (out : Protected s i n x) :
    after x = before x := by
  cases step with
  | scalar exec => exact frame exec out (audit_safe s valid ok)
  | @row d w h h' write =>
    simp [allowed] at ok
    have cap := s.capacity
    have hi : s.rdi + d < 2^64 := by
      omega
    rw [signedAddress, if_pos ok.1, Nat.mod_eq_of_lt hi] at write
    exact write x (by have := out.1; omega)
  | @arena raw w h h' write =>
    simp [allowed] at ok
    obtain ⟨_, lo, _, hi, _⟩ := Transfers.arenaSpan (raw := raw)
      valid.region valid.power valid.size ok
    exact write x (by have := out.2; omega)
  | parameter top room write =>
    simp [allowed] at ok
    exact write x (by have := out.2; omega)
  | control => rfl

/-- A trace can select any validated operation, even out of program order. -/
inductive Trace (m : Module) (effects : Array Effect) (live : Slots → Prop)
    (i : Inputs) : Heap → Heap → Prop
  | done {h} : Trace m effects live i h h
  | next {h h' final s e} (row : live s) (size : s.count = m.slots)
      (member : e ∈ effects) (step : Step s i m.arena e h h')
      (rest : Trace m effects live i h' final) : Trace m effects live i h final

/-- All guest data operations in an accepted capture preserve each byte
    outside the padded arena and all live temporary rows. -/
theorem isolation {rows m effects live i before after x}
    (ok : validateCapture rows = .ok (m, effects)) (valid : Layout i m.arena)
    (outside : ∀ s, live s → Protected s i m.arena x)
    (run : Trace m effects live i before after) : after x = before x := by
  induction run with
  | done => rfl
  | next row size member step _ ih =>
    have safe := (accepted ok).2.2 _ member
    rw [← size] at safe
    exact ih.trans (stepFrame valid safe step (outside _ row))

end Script.Validator
