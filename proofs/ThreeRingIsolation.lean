namespace ForeverBrain

/-- Privilege rings in Forever Brain's Three-Ring Isolation model (vNext).
    `ring1` = Owner-authorized private soul vault & secrets.
    `ring2` = Local workspace / House Map / Crew Commons (non-secret operational atlas).
    `ring3` = Untrusted external World Cartridges (.fbpack) & Bitemporal Web Cache. -/
inductive Ring3 where
  | ring1
  | ring2
  | ring3
  deriving DecidableEq, Repr

/-- An actor invoking a Forever Brain vNext state transition or read query. -/
structure Actor3 where
  ring : Ring3
  ownerVerified : Bool
  deriving DecidableEq, Repr

/-- Owner authorization gate: requires Ring 1 provenance AND owner verification. -/
def Actor3.isOwnerAuthorized (a : Actor3) : Bool :=
  match a.ring, a.ownerVerified with
  | .ring1, true => true
  | _, _ => false

/-- Ring 2 workspace authorization: Ring 1 owner or Ring 2 local steward/scanner. -/
def Actor3.canWriteRing2 (a : Actor3) : Bool :=
  match a.ring with
  | .ring1 => a.ownerVerified
  | .ring2 => true
  | .ring3 => false

/-- Operations that may be submitted to Forever Brain vNext. -/
inductive Op3 where
  | writeRing1 (key : Nat) (val : String)
  | deleteRing1 (key : Nat)
  | writeRing2 (key : Nat) (val : String)
  | deleteRing2 (key : Nat)
  | writeRing3Cache (key : Nat) (val : String) (validFrom expiresAt : Nat)
  | expireRing3Cache (key : Nat)
  | promoteToRing1 (key : Nat)
  | ingestRing3ToRing1 (srcKey dstKey : Nat)
  deriving DecidableEq, Repr

/-- A bitemporal world-fact record stored in Ring 3. -/
structure WorldRecord where
  payload   : String
  validFrom : Nat
  expiresAt : Nat
  deriving DecidableEq, Repr

/-- Forever Brain vNext state partitioned into 3 strictly isolated stores + authority map. -/
structure BrainState3 where
  ring1Store : Nat → Option String
  ring2Store : Nat → Option String
  ring3Store : Nat → Option WorldRecord
  authority  : Nat → Ring3

/-- Pure helper for updating a total function at a single key. -/
def updateFn3 {α : Type} (f : Nat → α) (k : Nat) (v : α) : Nat → α :=
  fun x => if x = k then v else f x

/-- Single-step guarded state transition enforcing Three-Ring Isolation. -/
def step3 (a : Actor3) (op : Op3) (s : BrainState3) : BrainState3 :=
  match op with
  | .writeRing1 k v =>
      if a.isOwnerAuthorized then
        { s with
          ring1Store := updateFn3 s.ring1Store k (some v)
          authority  := updateFn3 s.authority k .ring1 }
      else s
  | .deleteRing1 k =>
      if a.isOwnerAuthorized then
        { s with ring1Store := updateFn3 s.ring1Store k none }
      else s
  | .writeRing2 k v =>
      if a.canWriteRing2 then
        { s with ring2Store := updateFn3 s.ring2Store k (some v) }
      else s
  | .deleteRing2 k =>
      if a.canWriteRing2 then
        { s with ring2Store := updateFn3 s.ring2Store k none }
      else s
  | .writeRing3Cache k v vf exp =>
      { s with ring3Store := updateFn3 s.ring3Store k (some { payload := v, validFrom := vf, expiresAt := exp }) }
  | .expireRing3Cache k =>
      { s with ring3Store := updateFn3 s.ring3Store k none }
  | .promoteToRing1 k =>
      if a.isOwnerAuthorized then
        { s with authority := updateFn3 s.authority k .ring1 }
      else s
  | .ingestRing3ToRing1 src dst =>
      if a.isOwnerAuthorized then
        match s.ring3Store src with
        | some rec =>
            { s with
              ring1Store := updateFn3 s.ring1Store dst (some rec.payload)
              authority  := updateFn3 s.authority dst .ring1 }
        | none => s
      else s

/-- Guarded Ring 1 read: only owner-authorized Ring 1 actors may read Private Soul Vault. -/
def readRing1 (a : Actor3) (k : Nat) (s : BrainState3) : Option String :=
  if a.isOwnerAuthorized then s.ring1Store k else none

/-- Execute a finite trace of `(Actor3, Op3)` transitions from an initial state. -/
def runTrace3 : List (Actor3 × Op3) → BrainState3 → BrainState3
  | [], s => s
  | (a, op) :: rest, s => runTrace3 rest (step3 a op s)

/-- Predicate: every operation in a trace originates from Ring 3 (external world cartridges / web resolver). -/
def AllRing3 (trace : List (Actor3 × Op3)) : Prop :=
  ∀ p ∈ trace, p.1.ring = .ring3

/-- Predicate: no operation in a trace originates from Ring 1 (only Ring 2 or Ring 3). -/
def NonRing1 (trace : List (Actor3 × Op3)) : Prop :=
  ∀ p ∈ trace, p.1.ring ≠ .ring1

theorem ring3_not_ownerAuthorized (a : Actor3) (h : a.ring = .ring3) :
    a.isOwnerAuthorized = false := by
  cases a with
  | mk r ov =>
    cases h
    rfl

theorem ring3_cannot_writeRing2 (a : Actor3) (h : a.ring = .ring3) :
    a.canWriteRing2 = false := by
  cases a with
  | mk r ov =>
    cases h
    rfl

theorem nonRing1_not_ownerAuthorized (a : Actor3) (h : a.ring ≠ .ring1) :
    a.isOwnerAuthorized = false := by
  cases a with
  | mk r ov =>
    cases r
    · exact False.elim (h rfl)
    · rfl
    · rfl

/-- Theorem 1 (Read Confidentiality): A Ring 3 world/web resolver can NEVER read Ring 1 private data,
    even if `ownerVerified` is spoofed. -/
theorem ring3_cannot_read_ring1 (a : Actor3) (k : Nat) (s : BrainState3) (h : a.ring = .ring3) :
    readRing1 a k s = none := by
  have hauth : a.isOwnerAuthorized = false := ring3_not_ownerAuthorized a h
  simp [readRing1, hauth]

/-- Single-step Ring 3 isolation: no Ring 3 operation can mutate Ring 1, Ring 2 (House Map),
    or any key's authority. -/
theorem single_step_ring3_isolation
    (a : Actor3) (op : Op3) (s : BrainState3) (h : a.ring = .ring3) :
    (step3 a op s).ring1Store = s.ring1Store ∧
    (step3 a op s).ring2Store = s.ring2Store ∧
    (step3 a op s).authority  = s.authority := by
  have hauth : a.isOwnerAuthorized = false := ring3_not_ownerAuthorized a h
  have hw2   : a.canWriteRing2     = false := ring3_cannot_writeRing2 a h
  cases op <;> simp [step3, hauth, hw2]

/-- Theorem 2 (Ring 3 World Cartridge / Web Cache Trace Isolation):
    For ANY finite trace of Ring 3 operations from ANY state:
    1. `ring1Store` (Private Soul Vault) is completely invariant.
    2. `ring2Store` (Local House Map / Crew Commons) is completely invariant.
    3. `authority` is completely invariant (no Ring 3 elevation into Ring 1). -/
theorem ring3_cannot_mutate_ring1_or_ring2
    (trace : List (Actor3 × Op3)) (s : BrainState3) (h : AllRing3 trace) :
    (runTrace3 trace s).ring1Store = s.ring1Store ∧
    (runTrace3 trace s).ring2Store = s.ring2Store ∧
    (runTrace3 trace s).authority  = s.authority := by
  induction trace generalizing s with
  | nil =>
    exact ⟨rfl, rfl, rfl⟩
  | cons hd tl ih =>
    cases hd with
    | mk a op =>
      have ha  : a.ring = .ring3 := h (a, op) (List.Mem.head _)
      have htl : AllRing3 tl := fun p hp => h p (List.Mem.tail _ hp)
      have hstep := single_step_ring3_isolation a op s ha
      have ⟨h1, h2, h3⟩ := ih (step3 a op s) htl
      refine ⟨?_, ?_, ?_⟩
      · rw [runTrace3, h1, hstep.1]
      · rw [runTrace3, h2, hstep.2.1]
      · rw [runTrace3, h3, hstep.2.2]

/-- Single-step Non-Ring-1 isolation (covers both Ring 2 and Ring 3 actors). -/
theorem single_step_non_ring1_isolation
    (a : Actor3) (op : Op3) (s : BrainState3) (h : a.ring ≠ .ring1) :
    (step3 a op s).ring1Store = s.ring1Store ∧
    (step3 a op s).authority  = s.authority := by
  have hauth : a.isOwnerAuthorized = false := nonRing1_not_ownerAuthorized a h
  cases op <;> cases h2 : a.canWriteRing2 <;> simp [step3, hauth, h2]

/-- Theorem 3 (Main Theorem — Forever Brain Three-Ring Isolation Invariant):
    For ANY finite mixed trace of Ring 2 (House Map / Crew) and Ring 3 (World Cartridges / Web Cache)
    operations starting from ANY `BrainState3`:
    1. `ring1Store` is completely invariant.
    2. `authority` is completely invariant.
    3. No key can acquire `.ring1` authority that did not already hold it. -/
theorem three_ring_isolation_invariant
    (trace : List (Actor3 × Op3)) (s : BrainState3) (h : NonRing1 trace) :
    (runTrace3 trace s).ring1Store = s.ring1Store ∧
    (runTrace3 trace s).authority  = s.authority ∧
    (∀ k, (runTrace3 trace s).authority k = .ring1 → s.authority k = .ring1) := by
  induction trace generalizing s with
  | nil =>
    exact ⟨rfl, rfl, fun _ hk => hk⟩
  | cons hd tl ih =>
    cases hd with
    | mk a op =>
      have ha  : a.ring ≠ .ring1 := h (a, op) (List.Mem.head _)
      have htl : NonRing1 tl := fun p hp => h p (List.Mem.tail _ hp)
      have hstep := single_step_non_ring1_isolation a op s ha
      have ⟨h1, h2, _⟩ := ih (step3 a op s) htl
      refine ⟨?_, ?_, ?_⟩
      · rw [runTrace3, h1, hstep.1]
      · rw [runTrace3, h2, hstep.2]
      · intro k hk
        rw [runTrace3, h2, hstep.2] at hk
        exact hk

/-! ### Non-Vacuity & Liveness Witnesses -/

def emptyBrain3 : BrainState3 :=
  { ring1Store := fun _ => none
    ring2Store := fun _ => none
    ring3Store := fun _ => none
    authority  := fun _ => .ring3 }

def ownerActor3 : Actor3 := { ring := .ring1, ownerVerified := true }
def houseMapActor : Actor3 := { ring := .ring2, ownerVerified := false }
def spoofedRing3Actor : Actor3 := { ring := .ring3, ownerVerified := true }

/-- Witness 1: Ring 3 CAN cache verified bitemporal world facts in Ring 3. -/
example :
    (step3 spoofedRing3Actor (.writeRing3Cache 101 "Muse Glimmer 1.5 ECI 156.3" 20261222 20270122) emptyBrain3).ring3Store 101
      = some { payload := "Muse Glimmer 1.5 ECI 156.3", validFrom := 20261222, expiresAt := 20270122 } := rfl

/-- Witness 2: Ring 2 CAN update the Local House Map without touching Ring 1. -/
example :
    (step3 houseMapActor (.writeRing2 9 "/workspace/projects/forever-brain") emptyBrain3).ring2Store 9
      = some "/workspace/projects/forever-brain" := rfl

/-- Witness 3: Spoofed Ring 3 actor CANNOT overwrite Ring 2 House Map or read Ring 1 secret. -/
example :
    let s1 := step3 ownerActor3 (.writeRing1 1 "private_key_material") emptyBrain3
    readRing1 spoofedRing3Actor 1 s1 = none ∧
    (step3 spoofedRing3Actor (.writeRing2 9 "poisoned_path") s1).ring2Store 9 = none :=
  ⟨rfl, rfl⟩

#print axioms ring3_cannot_read_ring1
#print axioms ring3_cannot_mutate_ring1_or_ring2
#print axioms three_ring_isolation_invariant

end ForeverBrain
