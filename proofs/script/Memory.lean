-- SPDX-License-Identifier: Apache-2.0

import Std

/-!
The model observes the first data access, a trap return, or a decoding
failure. It covers the x86-64 instruction forms in the arena templates.
An access records the exact address, direction, width and remaining bytes.
Assume entry at the first byte, a valid native return stack, stable mapping
permissions, and normal user mode with alignment checks disabled.
-/

namespace Script.Memory

inductive Width where
  | byte | word | dword | qword
  deriving DecidableEq, Repr

def Width.size : Width → Nat
  | .byte => 1
  | .word => 2
  | .dword => 4
  | .qword => 8

abbrev Bytes := List Nat

def transfer : Bool → Width → Bytes
  | false, .byte => [0x0f, 0xb6, 4, 6]
  | false, .word => [0x0f, 0xb7, 4, 6]
  | false, .dword => [0x8b, 4, 6]
  | false, .qword => [0x48, 0x8b, 4, 6]
  | true, .byte => [0x44, 0x88, 0x14, 6]
  | true, .word => [0x66, 0x44, 0x89, 0x14, 6]
  | true, .dword => [0x44, 0x89, 0x14, 6]
  | true, .qword => [0x4c, 0x89, 0x14, 6]

def template (write : Bool) (w : Width) : Bytes :=
  [0x48, 0x21, 0xc8] ++
  (if write then [0x4c, 0x39, 0xc0] else [0x48, 0x83, 0xf8, 8]) ++
  [0x72, 9, 0x4c, 0x8d, 0x58, w.size - 1, 0x49, 0x39, 0xcb,
   0x76, 4, 0x44, 0x89, 0xc8, 0xc3] ++ transfer write w

theorem fits (write : Bool) (w : Width) :
    (template write w).all (· < 256) = true := by
  cases write <;> cases w <;> decide

structure Inputs where
  rsi : Nat
  rcx : Nat
  r8 : Nat
  r9d : Nat

structure Scratch where
  rax : Nat
  r11 : Nat
  cf : Bool
  zf : Bool

inductive Exit where
  | trap (code : Nat)
  | access (write : Bool) (width : Nat) (address : Nat) (tail : Bytes)
  | invalid
  deriving Repr

def cmp (r : Scratch) (a b : Nat) : Scratch :=
  { r with cf := decide (a < b), zf := decide (a = b) }

def relative (d : Nat) (code : Bytes) : Bytes :=
  if d < 128 then code.drop d else []

def observe (i : Inputs) (r : Scratch) (store : Bool) (n : Nat) (tail : Bytes) : Exit :=
  .access store n ((i.rsi + r.rax) % 2^64) tail

def run (i : Inputs) : Nat → Scratch → Bytes → Exit
  | 0, _, _ => .invalid
  | k+1, r, bytes =>
    match bytes with
    | 0x48 :: 0x21 :: 0xc8 :: t =>
      let a := r.rax &&& i.rcx
      run i k { r with rax := a, cf := false, zf := decide (a = 0) } t
    | 0x48 :: 0x83 :: 0xf8 :: 8 :: t => run i k (cmp r r.rax 8) t
    | 0x4c :: 0x39 :: 0xc0 :: t => run i k (cmp r r.rax i.r8) t
    | 0x72 :: d :: t => if r.cf then run i k r (relative d t) else run i k r t
    | 0x4c :: 0x8d :: 0x58 :: d :: t =>
      if d < 128 then run i k { r with r11 := (r.rax + d) % 2^64 } t
      else .invalid
    | 0x49 :: 0x39 :: 0xcb :: t => run i k (cmp r r.r11 i.rcx) t
    | 0x76 :: d :: t => if r.cf || r.zf then run i k r (relative d t) else run i k r t
    | 0x44 :: 0x89 :: 0xc8 :: t => run i k { r with rax := i.r9d } t
    | 0xc3 :: _ => .trap (r.rax % 2^32)
    | 0x0f :: 0xb6 :: 4 :: 6 :: t => observe i r false 1 t
    | 0x0f :: 0xb7 :: 4 :: 6 :: t => observe i r false 2 t
    | 0x8b :: 4 :: 6 :: t => observe i r false 4 t
    | 0x48 :: 0x8b :: 4 :: 6 :: t => observe i r false 8 t
    | 0x44 :: 0x88 :: 0x14 :: 6 :: t => observe i r true 1 t
    | 0x66 :: 0x44 :: 0x89 :: 0x14 :: 6 :: t => observe i r true 2 t
    | 0x44 :: 0x89 :: 0x14 :: 6 :: t => observe i r true 4 t
    | 0x4c :: 0x89 :: 0x14 :: 6 :: t => observe i r true 8 t
    | _ => .invalid

def machineResult (i : Inputs) (r : Scratch) (write : Bool) (w : Width) (tail : Bytes) : Exit :=
  let off := r.rax &&& i.rcx
  let last := (off + (w.size - 1)) % 2^64
  if decide (off < (if write then i.r8 else 8)) then .trap (i.r9d % 2^32)
  else if decide (last < i.rcx) || decide (last = i.rcx) then
    .access write w.size ((i.rsi + off) % 2^64) tail
  else .trap (i.r9d % 2^32)

theorem executes (i : Inputs) (r : Scratch) (write : Bool) (w : Width) (tail : Bytes) :
    run i 8 r (template write w ++ tail) = machineResult i r write w tail := by
  cases write <;> cases w <;> rfl

structure Layout (i : Inputs) (n : Nat) : Prop where
  power : ∃ k, n = 2^k
  size : n ≤ 2^31
  mask : i.rcx = n - 1
  region : i.rsi + n ≤ 2^64
  writable : 8 ≤ i.r8 ∧ i.r8 ≤ n
structure Valid (i : Inputs) (n : Nat) : Prop extends Layout i n where
  location : 0 < i.r9d ∧ i.r9d < 2^32

def first (i : Inputs) (write : Bool) : Nat := if write then i.r8 else 8

theorem confinement {i : Inputs} {n : Nat} (valid : Valid i n)
    (r : Scratch) (write : Bool) (w : Width) (tail : Bytes) :
    run i 8 r (template write w ++ tail) =
      if first i write ≤ r.rax % n ∧ r.rax % n + w.size ≤ n then
        .access write w.size (i.rsi + r.rax % n) tail
      else .trap i.r9d := by
  have pos : 0 < n := by have h := valid.writable; omega
  have reduce : r.rax &&& i.rcx = r.rax % n := by
    obtain ⟨k, hk⟩ := valid.power
    rw [valid.mask, hk, Nat.and_two_pow_sub_one_eq_mod]
  have lt := Nat.mod_lt r.rax pos
  have bounds : 1 ≤ w.size ∧ w.size ≤ 8 := by cases w <;> decide
  have cap := valid.size
  have region := valid.region
  have safeAdd : r.rax % n + (w.size - 1) < 2^64 := by omega
  have safeBase : i.rsi + r.rax % n < 2^64 := by omega
  rw [executes]
  simp only [machineResult, first, reduce, Nat.mod_eq_of_lt safeAdd,
    Nat.mod_eq_of_lt safeBase, Nat.mod_eq_of_lt valid.location.2,
    Bool.or_eq_true, decide_eq_true_eq]
  rw [valid.mask]
  repeat' first | rfl | omega | split

theorem access_span {i : Inputs} {n : Nat} (valid : Valid i n)
    (r : Scratch) (write : Bool) (w : Width) (tail : Bytes)
    {store : Bool} {width addr : Nat} {rest : Bytes}
    (h : run i 8 r (template write w ++ tail) = .access store width addr rest) :
    store = write ∧ width = w.size ∧ rest = tail ∧
    i.rsi + first i write ≤ addr ∧ addr + width ≤ i.rsi + n ∧
    addr + width ≤ 2^64 := by
  rw [confinement valid] at h
  split at h
  · cases h
    have region := valid.region
    exact ⟨rfl, rfl, rfl, by omega, by omega, by omega⟩
  · contradiction

def digit (n : Nat) : Char := Char.ofNat (if n < 10 then 48 + n else 87 + n)

def hexByte (n : Nat) : String := String.mk ['\\', 'x', digit (n / 16), digit (n % 16)]

def render (write : Bool) (w : Width) : String :=
  String.join ((template write w).map hexByte)

def nibble (c : Char) : Option Nat :=
  if '0' ≤ c ∧ c ≤ '9' then some (c.toNat - 48)
  else if 'a' ≤ c ∧ c ≤ 'f' then some (c.toNat - 87)
  else none

def parseEscapes : List Char → Option Bytes
  | [] => some []
  | '\\' :: 'x' :: hi :: lo :: tail => do
    let x ← nibble hi
    let y ← nibble lo
    return (16 * x + y) :: (← parseEscapes tail)
  | _ => none

theorem emitted_bytes (write : Bool) (w : Width) :
    parseEscapes (render write w).toList = some (template write w) := by
  cases write <;> cases w <;> decide

end Script.Memory
