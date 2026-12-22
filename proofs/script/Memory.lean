-- SPDX-License-Identifier: Apache-2.0

import Std

/-!
The model observes the first data access or a decoding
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
  [0x48, 0x21, 0xc8] ++ transfer write w

def padding : Nat := 4096

theorem fits (write : Bool) (w : Width) :
    (template write w).all (· < 256) = true := by
  cases write <;> cases w <;> decide

structure Inputs where
  rsi : Nat
  rcx : Nat

structure Scratch where
  rax : Nat

inductive Exit where
  | access (write : Bool) (width : Nat) (address : Nat) (tail : Bytes)
  | invalid
  deriving Repr

def observe (i : Inputs) (r : Scratch) (store : Bool) (n : Nat) (tail : Bytes) : Exit :=
  .access store n ((i.rsi + r.rax) % 2^64) tail

def run (i : Inputs) : Nat → Scratch → Bytes → Exit
  | 0, _, _ => .invalid
  | k+1, r, bytes =>
    match bytes with
    | 0x48 :: 0x21 :: 0xc8 :: t =>
      run i k ⟨r.rax &&& i.rcx⟩ t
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
  .access write w.size ((i.rsi + (r.rax &&& i.rcx)) % 2^64) tail

theorem executes (i : Inputs) (r : Scratch) (write : Bool) (w : Width) (tail : Bytes) :
    run i 2 r (template write w ++ tail) = machineResult i r write w tail := by
  cases write <;> cases w <;> rfl

structure Layout (i : Inputs) (n : Nat) : Prop where
  power : ∃ k, n = 2^k
  size : n ≤ 2^31
  mask : i.rcx = n - 1
  region : i.rsi + n + padding ≤ 2^64

theorem Layout.positive {i : Inputs} {n : Nat} (valid : Layout i n) : 0 < n := by
  obtain ⟨k, rfl⟩ := valid.power
  exact Nat.pow_pos (by decide)

theorem confinement {i : Inputs} {n : Nat} (valid : Layout i n)
    (r : Scratch) (write : Bool) (w : Width) (tail : Bytes) :
    run i 2 r (template write w ++ tail) =
      .access write w.size (i.rsi + r.rax % n) tail := by
  have reduce : r.rax &&& i.rcx = r.rax % n := by
    obtain ⟨k, hk⟩ := valid.power
    rw [valid.mask, hk, Nat.and_two_pow_sub_one_eq_mod]
  have lt := Nat.mod_lt r.rax valid.positive
  have region := valid.region
  have safeBase : i.rsi + r.rax % n < 2^64 := by omega
  rw [executes, machineResult, reduce, Nat.mod_eq_of_lt safeBase]

theorem access_span {i : Inputs} {n : Nat} (valid : Layout i n)
    (r : Scratch) (w : Width) :
    let addr := i.rsi + r.rax % n
    i.rsi ≤ addr ∧ addr < i.rsi + n ∧ addr + w.size ≤ i.rsi + n + padding ∧
    addr + w.size ≤ 2^64 := by
  have lt := Nat.mod_lt r.rax valid.positive
  have region := valid.region
  have width : w.size ≤ 8 := by cases w <;> decide
  unfold padding at *
  simp only
  omega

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
