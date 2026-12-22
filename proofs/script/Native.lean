-- SPDX-License-Identifier: Apache-2.0

import Blocks
import Control
import Transfers

/-!
The native templates use signed four-byte relative displacements. Each
protected row starts with a continuation, the caller's arena cursor and
the result address. Only the guest call and return templates access this
header. The caller allocates the rows before it enters generated code.
-/
namespace Script.Native

open Script.Blocks

def rel32 (next target : Nat) := (target + 2^32 - next) % 2^32

def destination (next field : Nat) :=
  if field < 2^31 then next + field else next + field - 2^32

/-- A direct transfer lands at its bound label for both signs of displacement. -/
theorem patchedTarget {next target : Nat} (src : next < 2^31) (dst : target < 2^31)
    (tail : Memory.Bytes) :
    destination next (decode32 (le32 (rel32 next target) ++ tail)) = target := by
  rw [decoded (show rel32 next target < 2^32 from Nat.mod_lt _ (by decide))]
  unfold destination rel32
  split <;> omega

/-- Unbound labels receive their addresses after the jump instruction. -/
inductive Binding (pc next target : Nat) where
  | prior (bound : target ≤ pc)
  | pending (forward : next ≤ target)

def hasPoll {pc next target : Nat} : Binding pc next target → Bool
  | .prior _ => true
  | .pending _ => false

/-- Only the form with a poll can jump to the same or an earlier address. -/
theorem backwardPoll {pc next target : Nat} (src : next < 2^31) (dst : target < 2^31)
    (tail : Memory.Bytes) (label : Binding pc next target) (length : pc < next)
    (taken : destination next (decode32 (le32 (rel32 next target) ++ tail)) ≤ pc) :
    hasPoll label = true := by
  rw [patchedTarget src dst] at taken
  cases label with
  | prior => rfl
  | pending => omega

def header (base count depth : Nat) := base + depth * (count + 3) * 8

def row (base count depth : Nat) := header base count depth + 24

/-- A complete temporary write cannot change either adjacent header. -/
theorem protectedLinks {base count depth offset width : Nat}
    (span : offset + width ≤ count * 8) :
    header base count depth + 24 ≤ row base count depth + offset ∧
    row base count depth + offset + width ≤ header base count (depth + 1) := by
  simp only [row, header, Nat.succ_mul]
  omega

/-- A successful push has space for all three saved words and the next row. -/
theorem push {base count depth capacity : Nat}
    (region : base + capacity * (count + 3) * 8 ≤ 2^64)
    (space : row base count depth < row base count (capacity - 1)) :
    let next := row base count depth + (count + 3) * 8
    next = row base count (depth + 1) ∧
    next - 24 = row base count depth + count * 8 ∧
    next + count * 8 ≤ 2^64 := by
  unfold row header at *
  have live : depth + 1 < capacity := by
    apply Classical.byContradiction
    intro h
    have le := Nat.mul_le_mul_right (count + 3) (show capacity - 1 ≤ depth by omega)
    omega
  have cap := Nat.mul_le_mul_right (count + 3) live
  rw [Nat.succ_mul, Nat.succ_mul] at cap
  simp only [Nat.succ_mul]
  omega

/-- The guarded subtraction cannot wrap or move a parameter below host data. -/
theorem parameters {limit base size offset width : Nat}
    (arena : base ≤ 2^31) (fit : limit + size ≤ base)
    (layout : offset + width ≤ size) :
    limit ≤ base - size ∧ base - size + offset + width ≤ base ∧
    base - size + offset + width ≤ 2^31 := by omega

/-- The unsigned decrement and comparison select a complete table record. -/
theorem functionIndex {id count stride : Nat} (word : id < 2^64)
    (small : count < 2^31) (recordSize : stride < 2^31)
    (accepted : (id + 2^64 - 1) % 2^64 < count) :
    0 < id ∧ id ≤ count ∧ (id - 1) * stride + stride ≤ count * stride ∧
    count * stride < 2^64 := by
  have bound : id ≤ count := by omega
  have full := Nat.mul_le_mul (Nat.le_of_lt small) (Nat.le_of_lt recordSize)
  have elem := Nat.mul_le_mul_right stride (show id - 1 + 1 ≤ count by omega)
  rw [Nat.succ_mul] at elem
  exact ⟨by omega, bound, elem, by omega⟩

/-- A named call selects the declared binding. The result word and all
    arguments fit the protected row, including a call with no arguments. -/
theorem namedImport {id imports start arity slots : Nat}
    (declared : 0 < id ∧ id ≤ imports) (small : imports < 2^31)
    (issued : start + arity < slots) (disp : (start + arity) * 8 < 2^31)
    (tail : Memory.Bytes) :
    let index := decode32 (le32 (id - 1) ++ tail)
    let offset := decode32 (le32 (start * 8) ++ tail)
    let count := decode32 (le32 arity ++ tail)
    index + 1 = id ∧ index * 24 + 24 ≤ imports * 24 ∧ imports * 24 < 2^64 ∧
    offset = start * 8 ∧ offset < 2^31 ∧ count = arity ∧
    offset + 8 ≤ slots * 8 ∧ offset + 8 + count * 8 ≤ slots * 8 := by
  rw [decoded (by omega), decoded (by omega), decoded (by omega)]
  simp only [true_and]
  omega

/-- The low word of a yield preserves the source and its byte offset. -/
theorem yieldSite {guest api offset : Nat} (fits : guest + api < 2^32 - 1)
    (trusted : Bool) (valid : offset < if trusted then api else guest) :
    let site := if trusted then guest + offset else offset
    let status := 2^32 + site
    let low := status % 2^32
    status / 2^32 = 1 ∧ site + 1 < 2^32 ∧
      (low ≥ guest ↔ trusted = true) ∧ (if low ≥ guest then low - guest else low) = offset := by
  cases trusted <;> simp at * <;> split <;> omega

/-- Adding an aligned object keeps the next boundary inside a whole-word arena. -/
theorem reserveGlobal {cursor n alignment words : Nat}
    (align : alignment = 1 ∨ alignment = 2 ∨ alignment = 4 ∨ alignment = 8)
    (fits : ((cursor + alignment - 1) / alignment) * alignment + n ≤ words * 8) :
    let start := ((cursor + alignment - 1) / alignment) * alignment
    let next := ((start + n + 7) / 8) * 8
    cursor ≤ start ∧ start % alignment = 0 ∧ start + n ≤ next ∧ next ≤ words * 8 := by
  rcases align with rfl | rfl | rfl | rfl <;> dsimp <;> omega

end Script.Native
