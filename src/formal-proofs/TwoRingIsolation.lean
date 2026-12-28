namespace ForeverBrain

/-- Privilege rings in Forever Brain's Two-Ring Isolation model.
    `ring1` = Owner-authorized authority & durable vault.
    `ring2` = Untrusted shared / external data (crew notes, dreams, web/tool output). -/
inductive Ring where
  | ring1
  | ring2
  deriving DecidableEq, Repr

/-- An actor invoking a Forever Brain state transition. -/
structure Actor where
  ring : Ring
  ownerVerified : Bool
  deriving DecidableEq, Repr

/-- Owner authorization gate: requires Ring 1 provenance AND owner verification. -/
def Actor.isOwnerAuthorized (a : Actor) : Bool :=
  match a.ring, a.ownerVerified with
  | .ring1, true => true
  | _, _ => false

/-- Operations that may be submitted to Forever Brain. -/
inductive Op where
  | writeRing1 (key : Nat) (val : String)
  | deleteRing1 (key : Nat)
  | writeRing2 (key : Nat) (val : String)
  | deleteRing2 (key : Nat)
  | promoteToRing1 (key : Nat)
  | ingestRing2ToRing1 (srcKey dstKey : Nat)
  deriving DecidableEq, Repr

/-- Forever Brain state partitioned into Ring 1 store, Ring 2 store, and per-key authority map. -/
structure BrainState where
  ring1Store : Nat → Option String
  ring2Store : Nat → Option String
  authority  : Nat → Ring

/-- Pure helper for updating a total function at a single key. -/
def updateFn {α : Type} (f : Nat → α) (k : Nat) (v : α) : Nat → α :=
  fun x => if x = k then v else f x

/-- Single-step guarded state transition enforcing Two-Ring Isolation. -/
def step (a : Actor) (op : Op) (s : BrainState) : BrainState :=
  match op with
  | .writeRing1 k v =>
      if a.isOwnerAuthorized then
        { s with
          ring1Store := updateFn s.ring1Store k (some v)
          authority  := updateFn s.authority k .ring1 }
      else s
  | .deleteRing1 k =>
      if a.isOwnerAuthorized then
        { s with ring1Store := updateFn s.ring1Store k none }
      else s
  | .writeRing2 k v =>
      { s with ring2Store := updateFn s.ring2Store k (some v) }
  | .deleteRing2 k =>
      { s with ring2Store := updateFn s.ring2Store k none }
  | .promoteToRing1 k =>
      if a.isOwnerAuthorized then
        { s with authority := updateFn s.authority k .ring1 }
      else s
  | .ingestRing2ToRing1 src dst =>
      if a.isOwnerAuthorized then
        match s.ring2Store src with
        | some v =>
            { s with
              ring1Store := updateFn s.ring1Store dst (some v)
              authority  := updateFn s.authority dst .ring1 }
        | none => s
      else s

/-- Execute a finite trace of `(Actor, Op)` transitions from an initial state. -/
def runTrace : List (Actor × Op) → BrainState → BrainState
  | [], s => s
  | (a, op) :: rest, s => runTrace rest (step a op s)

/-- Predicate stating that every operation in a trace originates from Ring 2 (untrusted). -/
def AllRing2 (trace : List (Actor × Op)) : Prop :=
  ∀ p ∈ trace, p.1.ring = .ring2

/-- Helper: a Ring 2 actor is never owner-authorized, even if `ownerVerified` is spoofed. -/
theorem ring2_not_ownerAuthorized (a : Actor) (h : a.ring = .ring2) :
    a.isOwnerAuthorized = false := by
  cases a with
  | mk r ov =>
    cases h
    rfl

/-- Single-step Two-Ring Isolation: no Ring 2 operation can mutate `ring1Store`
    or modify any key's `authority`. -/
theorem single_step_two_ring_isolation
    (a : Actor) (op : Op) (s : BrainState) (h : a.ring = .ring2) :
    (step a op s).ring1Store = s.ring1Store ∧
    (step a op s).authority = s.authority := by
  have hauth : a.isOwnerAuthorized = false := ring2_not_ownerAuthorized a h
  cases op <;> simp [step, hauth]

/-- Main Theorem — Forever Brain Two-Ring Isolation Invariant:
    For ANY finite sequence of Ring 2 operations starting from ANY `BrainState`:
    1. `ring1Store` is completely invariant (no Ring 2 mutation of Ring 1 data).
    2. `authority` is completely invariant (no Ring 2 elevation into Ring 1 authority).
    3. No key can acquire `.ring1` authority that did not already hold it. -/
theorem two_ring_isolation_invariant
    (trace : List (Actor × Op)) (s : BrainState) (h : AllRing2 trace) :
    (runTrace trace s).ring1Store = s.ring1Store ∧
    (runTrace trace s).authority = s.authority ∧
    (∀ k, (runTrace trace s).authority k = .ring1 → s.authority k = .ring1) := by
  induction trace generalizing s with
  | nil =>
    exact ⟨rfl, rfl, fun _ hk => hk⟩
  | cons hd tl ih =>
    cases hd with
    | mk a op =>
      have ha : a.ring = .ring2 := h (a, op) (List.Mem.head _)
      have htl : AllRing2 tl := fun p hp => h p (List.Mem.tail _ hp)
      have hstep := single_step_two_ring_isolation a op s ha
      have ⟨h1, h2, _⟩ := ih (step a op s) htl
      refine ⟨?_, ?_, ?_⟩
      · rw [runTrace, h1, hstep.1]
      · rw [runTrace, h2, hstep.2]
      · intro k hk
        rw [runTrace, h2, hstep.2] at hk
        exact hk

/-! ### Non-Vacuity & Liveness Witnesses -/

def emptyBrain : BrainState :=
  { ring1Store := fun _ => none
    ring2Store := fun _ => none
    authority  := fun _ => .ring2 }

def ownerActor : Actor := { ring := .ring1, ownerVerified := true }
def spoofedRing2Actor : Actor := { ring := .ring2, ownerVerified := true }

/-- Witness 1: Ring 2 CAN mutate Ring 2 (system is not a trivial no-op). -/
example :
    (step spoofedRing2Actor (.writeRing2 42 "shared note") emptyBrain).ring2Store 42
      = some "shared note" := rfl

/-- Witness 2: An owner-authorized Ring 1 actor CAN mutate Ring 1 and elevate authority. -/
example :
    (step ownerActor (.writeRing1 7 "owner rule") emptyBrain).ring1Store 7 = some "owner rule" ∧
    (step ownerActor (.writeRing1 7 "owner rule") emptyBrain).authority 7 = .ring1 :=
  ⟨rfl, rfl⟩

/-- Witness 3: Even a Ring 2 actor spoofing `ownerVerified := true` cannot promote key 7. -/
example :
    (step spoofedRing2Actor (.promoteToRing1 7) emptyBrain).authority 7 = .ring2 := rfl

#print axioms two_ring_isolation_invariant

end ForeverBrain
