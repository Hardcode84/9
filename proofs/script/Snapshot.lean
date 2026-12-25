-- SPDX-License-Identifier: Apache-2.0

import Control

/-!
The model starts with decoded page offsets, continuation indices and slot
values. A page includes each byte in the padded arena with that page index.
The module supplies the frame size for each continuation.
-/
namespace Script.Snapshot

open Script.Control

abbrev Memory := Nat → UInt8

def changed (baseline current : Memory) (endPos page : Nat) : Prop :=
  ∃ i, i < endPos ∧ i / 4096 = page ∧ baseline i ≠ current i

/-- An exact comparison of a conservative selection gives the full set of changed pages. -/
theorem selectedPages (baseline current : Memory) (endPos : Nat) (candidate : Nat → Prop)
    (covers : ∀ p, changed baseline current endPos p → candidate p) :
    (fun p => candidate p ∧ changed baseline current endPos p) =
      changed baseline current endPos := by
  funext p
  exact propext ⟨And.right, fun h => ⟨covers p h, h⟩⟩

/-- Selecting the entire padded range includes the last partial page. -/
theorem allPages (baseline current : Memory) (endPos : Nat) :
    (fun p => p * 4096 < endPos ∧ changed baseline current endPos p) =
      changed baseline current endPos := by
  apply selectedPages
  rintro p ⟨i, hi, rfl, _⟩
  omega

noncomputable def load (baseline current : Memory) (endPos i : Nat) : UInt8 := by
  classical
  exact if changed baseline current endPos (i / 4096) then current i else baseline i

theorem readBack (baseline current : Memory) {endPos i : Nat} (valid : i < endPos) :
    load baseline current endPos i = current i := by
  unfold load
  split
  · rfl
  · rename_i same
    exact Classical.byContradiction fun diff => same ⟨i, valid, rfl, diff⟩

variable {n : Nat}

abbrev Saved (n : Nat) := Fin n × Slots

def save (frames : List (Frame n)) : List (Saved n) :=
  frames.map fun f => (f.pc, f.slots)

def cursor (size : Nat) : List (Frame n) → Nat
  | [] => size
  | f :: _ => f.cursor

/-- Each frame fits above the host transfers and follows its caller. -/
inductive Fits (bytes : Fin n → Nat) (size limit : Nat) : List (Frame n) → Prop where
  | empty (ok : limit ≤ size) : Fits bytes size limit []
  | push {f : Frame n} {fs} (older : Fits bytes size limit fs)
      (space : limit + bytes f.pc ≤ cursor size fs)
      (base : f.cursor = cursor size fs - bytes f.pc) : Fits bytes size limit (f :: fs)

/-- The control model lists the deepest frame first. Rebuild the callers first. -/
def restore (bytes : Fin n → Nat) (size limit : Nat) :
    List (Saved n) → Option (List (Frame n))
  | [] => if limit ≤ size then some [] else none
  | (pc, slots) :: tail => do
    let older ← restore bytes size limit tail
    let parent := cursor size older
    if limit + bytes pc ≤ parent then
      some (⟨pc, parent - bytes pc, slots⟩ :: older)
    else none

theorem roundTrip {bytes : Fin n → Nat} {size limit frames}
    (valid : Fits bytes size limit frames) :
    restore bytes size limit (save frames) = some frames := by
  induction valid with
  | empty ok => simp [save, restore, ok]
  | @push f fs _ space base ih =>
    cases f
    simp only [save, List.map_cons, restore]
    unfold save at ih
    rw [ih]
    simp_all

theorem bounded {bytes : Fin n → Nat} {size limit frames} (input : List (Saved n))
    (ok : restore bytes size limit input = some frames) :
    Fits bytes size limit frames := by
  induction input generalizing frames with
  | nil =>
    simp [restore] at ok
    obtain ⟨le, rfl⟩ := ok
    exact .empty le
  | cons pair tail ih =>
    obtain ⟨pc, slots⟩ := pair
    cases prev : restore bytes size limit tail with
    | none => simp [restore, prev] at ok
    | some older =>
      simp [restore, prev] at ok
      obtain ⟨space, rfl⟩ := ok
      exact .push (ih prev) space rfl

end Script.Snapshot
