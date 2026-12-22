-- SPDX-License-Identifier: Apache-2.0

import Std

/-!
The control model observes native control transfers. Each scalar span can change its entire temporary area
and the entire guest arena, but cannot change the frame links, block, cursor,
or call descriptor. The module supplies the finite graph and call sites.
Guest data is abstract. The host can edit the arena during suspension.
Block IDs are ranks in order of increasing native code address.
The model linearizes an interrupt at its store and a poll at its load or
consuming exchange. A host poll can also request suspension. A thread that owns the instance serializes other actions.
Assume successful platform operations to save and restore the host numeric
environment. The trace omits rejected API operations that preserve state.
-/

namespace Script.Control

variable {n : Nat}

abbrev Slots := Nat → UInt64

structure Site (n : Nat) where
  next : Fin n
  dest : Nat

structure Graph (n : Nat) where
  owner : Fin n → Nat
  edge : Fin n → Fin n → Prop
  entry : Fin n → Prop
  site : Fin n → Option (Site n)

structure Frame (n : Nat) where
  pc : Fin n
  cursor : Nat
  slots : Slots

structure Image (n : Nat) where
  top : Frame n
  older : List (Frame n)

inductive Phase (n : Nat) where
  | ready
  | running (s : Image n)
  | suspended (s : Image n)
  | failed
  | discarded

structure Instance (n : Nat) where
  phase : Phase n
  pending : Bool

def running (s : Image n) (bit : Bool) : Instance n :=
  ⟨.running s, bit⟩

def poll (s : Image n) (bit : Bool) : Instance n :=
  ⟨if bit then .suspended s else .running s, false⟩

def resumeCaller (f : Frame n) (site : Site n) (v : UInt64) : Frame n :=
  { f with pc := site.next,
           slots := fun i => if i = site.dest then v else f.slots i }

/-- An observation records the call before the push and the actual frame after the pop. -/
inductive Action (n : Nat) where
  | request
  | start
  | advance
  | invoke (caller : Frame n) (dest : Nat)
  | returned (v : UInt64) (restored : Frame n)
  | complete
  | trap
  | resume (s : Image n)
  | discard

structure Event (n : Nat) where
  action : Action n
  polled : Bool
  yielded : Option (Image n)

def plain (a : Action n) : Event n := ⟨a, false, none⟩

def checked (a : Action n) (s : Image n) (bit : Bool) : Event n :=
  ⟨a, true, if bit then some s else none⟩

def advance (s : Image n) (next : Fin n) (t : Slots) : Image n :=
  ⟨{ s.top with pc := next, slots := t }, s.older⟩

def enter (s : Image n) (entry : Fin n) (sp : Nat)
    (t args : Slots) : Image n :=
  ⟨⟨entry, sp, args⟩, { s.top with slots := t } :: s.older⟩

/-- All data results of scalar spans and successful imports can be arbitrary. -/
inductive Step (g : Graph n) : Instance n → Event n → Instance n → Prop where
  | request {p b} (alive : p ≠ .discarded) :
      Step g ⟨p, b⟩ (plain .request) ⟨p, true⟩
  | start {b pc sp t} {stop : Bool} (entry : g.entry pc) :
      Step g ⟨.ready, b⟩
        (checked .start ⟨⟨pc, sp, t⟩, []⟩ (b || stop))
        (poll ⟨⟨pc, sp, t⟩, []⟩ (b || stop))
  | startFailure {b} : Step g ⟨.ready, b⟩ (plain .trap) ⟨.failed, b⟩
  | branch {s b pc t} {stop : Bool}
      (allowed : g.edge s.top.pc pc) (same : g.owner pc = g.owner s.top.pc) :
      Step g (running s b)
        (if pc ≤ s.top.pc then checked .advance (advance s pc t) (b || stop) else plain .advance)
        (if pc ≤ s.top.pc then poll (advance s pc t) (b || stop) else running (advance s pc t) b)
  | invoke {s b site pc sp t args} {stop : Bool}
      (issued : g.site s.top.pc = some site)
      (next : site.next.val = s.top.pc.val + 1)
      (same : g.owner site.next = g.owner s.top.pc)
      (entry : g.entry pc) :
      Step g (running s b)
        (checked (.invoke { s.top with slots := t } site.dest)
          (enter s pc sp t args) (b || stop))
        (poll (enter s pc sp t args) (b || stop))
  | callback {s b site t} {stop : Bool}
      (issued : g.site s.top.pc = some site)
      (next : site.next.val = s.top.pc.val + 1)
      (same : g.owner site.next = g.owner s.top.pc) :
      Step g (running s b)
        (checked .advance (advance s site.next t) (b || stop))
        (poll (advance s site.next t) (b || stop))
  | ret {top caller older b site v} (link : g.site caller.pc = some site) :
      Step g (running ⟨top, caller :: older⟩ b)
        (plain (.returned v (resumeCaller caller site v)))
        (running ⟨resumeCaller caller site v, older⟩ b)
  | complete {top b} :
      Step g (running ⟨top, []⟩ b) (plain .complete) ⟨.ready, b⟩
  | trap {s b} :
      Step g (running s b) (plain .trap) ⟨.failed, b⟩
  | resume {s b} :
      Step g ⟨.suspended s, b⟩ (plain (.resume s)) (running s b)
  | discard {p b} (idle : p = .ready ∨ p = .failed ∨ ∃ s, p = .suspended s) :
      Step g ⟨p, b⟩ (plain .discard) ⟨.discarded, false⟩

/-!
Audit uses only the observation trace. The descriptor in the runtime never
supplies the expected return target. The observer computes it from the block
that made the call. A ticket authorizes exactly one resume of the full image.
-/

abbrev Calls (n : Nat) := List (Frame n × Nat)

def CorrectReturn (f : Frame n) (dest : Nat) (v : UInt64) (r : Frame n) : Prop :=
  r.pc.val = f.pc.val + 1 ∧ r.cursor = f.cursor ∧
  r.slots dest = v ∧ ∀ i, i ≠ dest → r.slots i = f.slots i

structure Log (n : Nat) where
  calls : Calls n
  ticket : Option (Image n)

inductive Audit : Log n → Event n → Log n → Prop where
  | request {l} : Audit l (plain .request) l
  | start {ticket} : Audit ⟨[], none⟩ ⟨.start, true, ticket⟩ ⟨[], ticket⟩
  | advance {cs p ticket} : Audit ⟨cs, none⟩ ⟨.advance, p, ticket⟩ ⟨cs, ticket⟩
  | invoke {cs f d ticket} :
      Audit ⟨cs, none⟩ ⟨.invoke f d, true, ticket⟩ ⟨(f, d) :: cs, ticket⟩
  | returned {cs f d v r} (exact : CorrectReturn f d v r) :
      Audit ⟨(f, d) :: cs, none⟩ (plain (.returned v r)) ⟨cs, none⟩
  | complete : Audit ⟨[], none⟩ (plain .complete) ⟨[], none⟩
  | trap {cs} : Audit ⟨cs, none⟩ (plain .trap) ⟨[], none⟩
  | resume {cs s} : Audit ⟨cs, some s⟩ (plain (.resume s)) ⟨cs, none⟩
  | discard {l} : Audit l (plain .discard) ⟨[], none⟩

inductive Linked (g : Graph n) : List (Frame n) → Calls n → Prop where
  | root : Linked g [] []
  | push {site : Site n} {f fs cs}
      (issued : g.site f.pc = some site)
      (next : site.next.val = f.pc.val + 1) (tail : Linked g fs cs) :
      Linked g (f :: fs) ((f, site.dest) :: cs)

def Matches (g : Graph n) (v : Instance n) (l : Log n) : Prop :=
  match v.phase with
  | .running s => l.ticket = none ∧ Linked g s.older l.calls
  | .suspended s => l.ticket = some s ∧ Linked g s.older l.calls
  | _ => l = ⟨[], none⟩

private theorem afterPoll {g : Graph n} {s : Image n} {cs : Calls n} (b : Bool)
    (link : Linked g s.older cs) :
    Matches g (poll s b) ⟨cs, if b then some s else none⟩ := by
  cases b <;> exact ⟨rfl, link⟩

theorem auditStep {g : Graph n} {v e w} {l : Log n}
    (h : Step g v e w) (ok : Matches g v l) :
    ∃ k, Audit l e k ∧ Matches g w k := by
  rcases l with ⟨cs, ticket⟩
  cases h with
  | request => exact ⟨_, .request, ok⟩
  | start =>
    simp [Matches] at ok
    rcases ok with ⟨rfl, rfl⟩
    exact ⟨_, .start, afterPoll _ .root⟩
  | startFailure =>
    simp [Matches] at ok
    rcases ok with ⟨rfl, rfl⟩
    exact ⟨_, .trap, rfl⟩
  | branch =>
    obtain ⟨rfl, link⟩ := ok
    split
    · exact ⟨_, .advance, afterPoll _ link⟩
    · exact ⟨_, .advance, rfl, link⟩
  | invoke issued next =>
    obtain ⟨rfl, link⟩ := ok
    exact ⟨_, .invoke, afterPoll _ (.push issued next link)⟩
  | callback =>
    obtain ⟨rfl, link⟩ := ok
    exact ⟨_, .advance, afterPoll _ link⟩
  | ret via =>
    obtain ⟨rfl, link⟩ := ok
    simp only at link
    cases link with
    | push issued next tail =>
      rw [via] at issued
      cases issued
      refine ⟨_, .returned ?_, rfl, tail⟩
      exact ⟨next, rfl, by simp [resumeCaller],
        fun i ne => by simp [resumeCaller, ne]⟩
  | complete =>
    obtain ⟨rfl, link⟩ := ok
    simp only at link
    cases link
    exact ⟨_, .complete, rfl⟩
  | trap =>
    obtain ⟨rfl, _⟩ := ok
    exact ⟨_, .trap, rfl⟩
  | resume =>
    obtain ⟨rfl, link⟩ := ok
    exact ⟨_, .resume, rfl, link⟩
  | discard => exact ⟨_, .discard, rfl⟩

inductive Trace {α : Type} (R : α → Event n → α → Prop) :
    α → List (Event n) → α → Prop where
  | empty {v} : Trace R v [] v
  | cons {v e w es u} : R v e w → Trace R w es u → Trace R v (e :: es) u

private theorem auditTraceAux {g : Graph n} {v es w}
    (h : Trace (Step g) v es w) {l} (ok : Matches g v l) :
    ∃ k, Trace Audit l es k ∧ Matches g w k := by
  induction h generalizing l with
  | empty => exact ⟨_, .empty, ok⟩
  | cons step _ ih =>
    obtain ⟨_, action, ok'⟩ := auditStep step ok
    obtain ⟨_, rest, final⟩ := ih ok'
    exact ⟨_, .cons action rest, final⟩

/-- All finite executions have matching returns and single-use suspension tickets. -/
theorem auditTrace {g : Graph n} {events final}
    (h : Trace (Step g) ⟨.ready, false⟩ events final) :
    ∃ k, Trace Audit ⟨[], none⟩ events k ∧ Matches g final k :=
  auditTraceAux h rfl

/-!
Between two polls native execution must advance in the same function or pop
a frame. The rank may increase on a call, which always polls. The bound
counts control transfers. It gives no time limit for the host or a block.
-/

def rank (v : Instance n) : Nat :=
  match v.phase with
  | .running s => s.older.length * n + (n - s.top.pc.val)
  | _ => 0

def dispatched (e : Event n) : Nat :=
  match e.action with
  | .request | .resume _ | .discard | .trap => 0
  | _ => 1

private theorem noPollStep {g : Graph n} {v e w}
    (st : Step g v e w) (skip : e.polled = false)
    (internal : ∀ s, e.action ≠ .resume s) :
    rank w + dispatched e ≤ rank v := by
  cases st with
  | request => exact Nat.le_refl _
  | start | callback | invoke => contradiction
  | branch =>
    split at skip
    · contradiction
    · split
      · contradiction
      · simp only [rank, running, advance, dispatched, plain]
        omega
  | ret =>
    simp only [rank, running, dispatched, plain, List.length_cons, Nat.succ_mul]
    omega
  | startFailure => exact Nat.zero_le _
  | complete | trap =>
    simp only [rank, running, dispatched, plain]
    omega
  | resume => exact False.elim (internal _ rfl)
  | discard => exact Nat.zero_le _

/-- Any segment without a poll or host resume has a bound on nonterminal transfers. -/
theorem pollCoverage {g : Graph n} {v events w}
    (steps : Trace (Step g) v events w)
    (skip : ∀ e ∈ events, e.polled = false ∧ ∀ s, e.action ≠ .resume s) :
    rank w + (events.map dispatched).sum ≤ rank v := by
  induction steps with
  | empty => simp
  | cons st _ ih =>
    simp only [List.forall_mem_cons] at skip
    have := noPollStep st skip.1.1 skip.1.2
    have := ih skip.2
    simp only [List.map_cons, List.sum_cons]
    omega

/-!
Fix one module graph per instance over a common upper bound on block count.
A scheduling step selects one instance and a legal dispatch or host action.
The graph remains pinned while the scheduler holds an instance reference.
-/

abbrev Pool (n : Nat) := Nat → Instance n

inductive Schedule (modules : Nat → Graph n) :
    Pool n → List (Nat × Event n) → Pool n → Prop where
  | empty {v} : Schedule modules v [] v
  | cons {v : Pool n} {i e w es u} :
      Step (modules i) (v i) e w →
      Schedule modules (fun j => if j = i then w else v j) es u →
      Schedule modules v ((i, e) :: es) u

def observations (j : Nat) (events : List (Nat × Event n)) : List (Event n) :=
  events.filterMap (fun x => if j = x.1 then some x.2 else none)

theorem projection {modules : Nat → Graph n} {v es u}
    (steps : Schedule modules v es u) (j : Nat) :
    Trace (Step (modules j)) (v j) (observations j es) (u j) := by
  induction steps with
  | empty => exact .empty
  | @cons v i e w es u st _ ih =>
    by_cases h : j = i
    · subst j
      simp only [observations, List.filterMap_cons, if_pos rfl] at ih ⊢
      exact .cons st ih
    · simp only [observations, List.filterMap_cons, if_neg h] at ih ⊢
      exact ih

private theorem unchanged {g : Graph n} {a b} (h : Trace (Step g) a [] b) :
    a = b := by
  cases h
  rfl

/-- An instance that receives no events retains its entire protected state. -/
theorem isolation {modules : Nat → Graph n} {v es u} {j}
    (steps : Schedule modules v es u) (silent : observations j es = []) :
    v j = u j := by
  have t := projection steps j
  rw [silent] at t
  exact unchanged t

/-- The same call and resume guarantees hold for each interleaved invocation. -/
theorem multiplexing {modules : Nat → Graph n} {es u}
    (steps : Schedule modules (fun _ => ⟨.ready, false⟩) es u) (j : Nat) :
    ∃ k, Trace Audit ⟨[], none⟩ (observations j es) k ∧ Matches (modules j) (u j) k :=
  auditTrace (projection steps j)

/-- A request can only be cleared by a poll that returns the saved image. -/
theorem consumed {g : Graph n} {v e w} (st : Step g v e w)
    (pending : v.pending = true) (cleared : w.pending = false)
    (alive : w.phase ≠ .discarded) :
    ∃ s, e.polled = true ∧ e.yielded = some s ∧ w.phase = .suspended s := by
  cases st with
  | request | startFailure | complete | trap | ret | resume => simp_all [running]
  | discard => contradiction
  | branch =>
    split
    · simp [running] at pending
      simp [checked, poll, pending]
    · simp_all [running]
  | start | callback | invoke =>
    simp [running] at pending
    simp [checked, poll, pending]

/-!
These are the layout assumptions at the native boundary. Frame numbers
start at zero. Each row has the module's maximum temporary count. The
displacement limit is the largest positive signed dword divided by eight.
-/

def slot (base row count index : Nat) := base + (row * count + index) * 8

/-- An eight-byte transfer cannot wrap or leave the active row. -/
theorem slotSpan {base row count index capacity : Nat}
    (mapping : base + capacity * count * 8 ≤ 2^64)
    (live : row < capacity) (allocated : index < count)
    (issued : index ≤ (2^31 - 1) / 8) :
    index * 8 < 2^31 ∧
    slot base row count 0 ≤ slot base row count index ∧
    slot base row count index + 8 ≤ slot base (row + 1) count 0 ∧
    slot base row count index + 8 ≤ 2^64 := by
  have bound := Nat.mul_le_mul_right count live
  rw [Nat.succ_mul] at bound
  unfold slot
  rw [Nat.succ_mul]
  omega

/-- Temporary writes cannot reach any earlier row in the same allocation. -/
theorem callerSeparation {base caller callee count saved target : Nat}
    (below : caller < callee) (held : saved < count) :
    slot base caller count saved + 8 ≤ slot base callee count target := by
  have bound := Nat.mul_le_mul_right count below
  rw [Nat.succ_mul] at bound
  unfold slot
  omega

/-- A successful push reserves every parameter inside the new guest frame. -/
theorem pushSpan {limit cursor size bytes offset width : Nat}
    (valid : limit ≤ cursor) (upper : cursor ≤ size)
    (fits : bytes ≤ cursor - limit) (param : offset + width ≤ bytes) :
    limit ≤ cursor - bytes ∧
    cursor - bytes + offset + width ≤ cursor ∧
    cursor - bytes + offset + width ≤ size := by
  omega

/-- A suspended image can only receive a request, resume intact, or be discarded. -/
theorem suspended {g : Graph n} {s b e w}
    (st : Step g ⟨.suspended s, b⟩ e w) :
    (e = plain .request ∧ w = ⟨.suspended s, true⟩) ∨
    (e = plain (.resume s) ∧ w = running s b) ∨
    (e = plain .discard ∧ w = ⟨.discarded, false⟩) := by
  cases st
  · exact .inl ⟨rfl, rfl⟩
  · exact .inr (.inl ⟨rfl, rfl⟩)
  · exact .inr (.inr ⟨rfl, rfl⟩)

end Script.Control
