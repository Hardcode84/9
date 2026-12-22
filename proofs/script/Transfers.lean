-- SPDX-License-Identifier: Apache-2.0

import Std

/-!
The dispatcher takes byte counts and field layouts from the checker. A
nonempty aggregate occupies consecutive 64-bit slots. A transfer starts at
the selected slot of the active row. Guest addresses and element indices
are arbitrary. The arena, temporary rows and frame links are disjoint.
-/

namespace Script.Transfers

inductive Op where
  | load | store | pack | field | element

structure Copy where
  op : Op
  size : Nat
  width : Nat
  pos : Nat

def words (bytes : Nat) := (bytes + 7) / 8

def reserve (c : Copy) : Nat :=
  words c.size + match c.op with
    | .pack => words c.width
    | .store | .element => 1
    | _ => 0

/-- The selected row has room for the original object and all scratch slots. -/
structure Plan (c : Copy) (start count : Nat) : Prop where
  positive : 0 < c.width
  layout : c.pos + c.width ≤ c.size
  size : c.size ≤ 2^31
  issued : start + reserve c - 1 < count
  displacement : start ≤ (2^31 - 1) / 8

def fits (start count offset width : Nat) := start * 8 + offset + width ≤ count * 8

variable {c : Copy} {start count : Nat}

/-- The multiply in calloc and each row offset fit in size_t. -/
theorem capacity {rows row : Nat} (positive : 0 < count)
    (accepted : rows ≤ (2^64 - 1) / 8 / count) (live : row < rows) :
    (row + 1) * count * 8 ≤ rows * count * 8 ∧ rows * count * 8 < 2^64 := by
  have cap := (Nat.le_div_iff_mul_le positive).mp accepted
  exact ⟨Nat.mul_le_mul_right 8 (Nat.mul_le_mul_right count live), by omega⟩

theorem physicalSpan {row rows offset width base : Nat}
    (mapping : base + rows * count * 8 ≤ 2^64) (live : row < rows)
    (h : fits start count offset width) :
    let addr := base + (row * count + start) * 8 + offset
    base + row * count * 8 ≤ addr ∧ addr + width ≤ base + (row + 1) * count * 8 ∧
    addr + width ≤ 2^64 := by
  have bound := Nat.mul_le_mul_right count live
  rw [Nat.succ_mul] at bound
  unfold fits at h
  simp only [Nat.succ_mul]
  omega

theorem reserved (p : Plan c start count) :
    start + reserve c ≤ count ∧ start + reserve c < 2^64 ∧
    c.size + 7 < 2^64 ∧ c.width + 7 < 2^64 ∧
    fits start count 0 8 ∧ fits start count 0 c.size ∧
    start + words c.size ≤ count := by
  obtain ⟨pos, layout, size, issued, disp⟩ := p
  unfold fits reserve words at *
  split at issued <;> simp_all <;> omega

/-- The bounds cover the checked access and every rejected candidate. -/
theorem maskedSpan {n raw floor size off : Nat}
    (pow : ∃ k, n = 2^k)
    (masked : off = raw &&& (n - 1)) :
    (floor ≤ off ∧ off ≤ n ∧ size ≤ n - off) ↔
      (floor ≤ raw % n ∧ raw % n + size ≤ n) := by
  obtain ⟨k, rfl⟩ := pow
  rw [masked, Nat.and_two_pow_sub_one_eq_mod]
  omega

theorem arenaSpan {base n raw floor size : Nat}
    (pool : base + n ≤ 2^64) (pow : ∃ k, n = 2^k)
    (accepted : let off := raw &&& (n - 1)
                floor ≤ off ∧ off ≤ n ∧ size ≤ n - off) :
    let addr := base + (raw &&& (n - 1))
    addr = base + raw % n ∧ base + floor ≤ addr ∧ addr + size ≤ base + n ∧
    addr + size ≤ 2^64 := by
  have ok := (maskedSpan (raw := raw) (floor := floor) (size := size) pow rfl).mp accepted
  have exactOffset : raw &&& (n - 1) = raw % n := by
    obtain ⟨k, rfl⟩ := pow
    exact Nat.and_two_pow_sub_one_eq_mod raw k
  clear accepted
  simp only [exactOffset]
  exact ⟨trivial, Nat.add_le_add_left ok.1 base, by omega, by omega⟩

theorem snapshot (p : Plan c start count) (_op : c.op = .load) :
    fits start count 0 8 ∧ fits start count 0 c.size := by
  obtain ⟨_, _, _, _, a, b, _⟩ := reserved p
  exact ⟨a, b⟩

theorem commit (p : Plan c start count) (op : c.op = .store) :
    fits start count 0 8 ∧ fits start count 8 c.size := by
  obtain ⟨room, _, _, _, a, _, _⟩ := reserved p
  refine ⟨a, ?_⟩
  simp only [reserve, op, words] at room
  unfold fits
  omega

/-- A field write fits the object. Its entire source starts after the object. -/
theorem pack (p : Plan c start count) (op : c.op = .pack) :
    fits start count (words c.size * 8) c.width ∧ fits start count c.pos c.width ∧
    c.pos + c.width ≤ words c.size * 8 := by
  have room := (reserved p).1
  have layout := p.layout
  simp only [reserve, op, words] at room
  unfold fits words
  omega

theorem field (p : Plan c start count) :
    fits start count c.pos c.width ∧ fits start count 0 c.width ∧ fits start count 0 8 := by
  obtain ⟨_, _, _, _, a, b, _⟩ := reserved p
  have layout := p.layout
  unfold fits at *
  omega

/-- The index load is safe even if the index later fails the bounds check. -/
theorem element (p : Plan c start count) (op : c.op = .element) :
    fits start count (words c.size * 8) 8 ∧
    ∀ index, index < c.size / c.width →
      index * c.width + c.width ≤ c.size ∧ index * c.width < 2^64 ∧
      fits start count (index * c.width) c.width ∧ fits start count 0 c.width := by
  obtain ⟨room, _, _, _, _, b, _⟩ := reserved p
  simp only [reserve, op] at room
  constructor
  · unfold fits
    omega
  intro index accepted
  have upper := (Nat.le_div_iff_mul_le p.positive).mp accepted
  rw [Nat.succ_mul] at upper
  have small := p.size
  unfold fits at *
  omega

abbrev Bytes := Nat → UInt8

def move (src dst : Bytes) (fromOffset toOffset len : Nat) : Bytes :=
  fun i => if toOffset ≤ i ∧ i < toOffset + len then src (fromOffset + (i - toOffset)) else dst i

private theorem moved (src dst : Bytes) (a b len j : Nat) (inside : j < len) :
    move src dst a b len (b + j) = src (a + j) := by
  simp [move, inside, Nat.add_sub_cancel_left]

/-- A load at slot k+1 followed by a store at slot k copies the original
source, even when the arena spans overlap. Other destination bytes retain
their previous values. The saved row belongs to the suspended instance. -/
theorem valueCopy (before after row : Bytes) (a b k len : Nat) :
    let saved := move before row a ((k + 1) * 8) len
    let final := move saved after (k * 8 + 8) b len
    (∀ j, j < len → final (b + j) = before (a + j)) ∧
    (∀ i, i < b ∨ b + len ≤ i → final i = after i) := by
  simp only [Nat.succ_mul]
  constructor
  · intro j h
    rw [moved _ _ _ _ _ _ h, moved _ _ _ _ _ _ h]
  · intro i outside
    unfold move
    split <;> first | omega | rfl

structure Function where
  signature : Nat
  arity : Nat

/-- The extra slot for the function ID keeps the final argument at start + arity. -/
theorem callLayout {start arity : Nat}
    (slot : start ≤ (2^31 - 1) / 8) (source : arity < 2^32) :
    start + arity < 2^64 ∧ start + arity + 1 < 2^64 := by omega

def resolve (table : List Function) (id signature : Nat) : Option Function :=
  if id = 0 ∨ id > table.length then none
  else do
    let fn ← table[id - 1]?
    if fn.signature = signature then some fn else none

/-- A valid script or import ID with the expected signature indexes the
function table. All argument slots then fit the active row. A zero-sized
argument list can start at the end of the row. -/
theorem invocation {table : List Function} {fn : Function}
    {id signature arity : Nat}
    (exact : ∀ f ∈ table, f.signature = signature → f.arity = arity)
    (issued : start + arity < count) (accepted : resolve table id signature = some fn) :
    0 < id ∧ id - 1 < table.length ∧ table[id - 1]? = some fn ∧
    fn.signature = signature ∧ fn.arity = arity ∧
    fits start count 0 8 ∧ fits start count 8 (fn.arity * 8) ∧
    (∀ i, i < fn.arity → fits start count (8 + i * 8) 8) := by
  unfold resolve at accepted
  split at accepted
  · contradiction
  · cases h : table[id - 1]? with
    | none => simp [h] at accepted
    | some f =>
      simp [h] at accepted
      obtain ⟨eq, rfl⟩ := accepted
      have countArgs := exact f (List.mem_of_getElem? h) eq
      refine ⟨by omega, by omega, rfl, eq, countArgs, ?_, ?_, ?_⟩
      · unfold fits
        omega
      · unfold fits
        omega
      · intro i hi
        unfold fits
        omega

end Script.Transfers
