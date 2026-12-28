namespace ForeverBrain.Bitemporal

/-- Lifecycle status of a Forever Brain memory record. -/
inductive RecordStatus where
  | current
  | superseded
  deriving DecidableEq, Repr

/-- An immutable payload + bi-temporal metadata record in Forever Brain. -/
structure MemoryRecord where
  id         : Nat
  topic      : String
  value      : String
  recordedAt : Nat
  eventAt    : Nat
  status     : RecordStatus
  supersedes : Option Nat
  deriving DecidableEq, Repr

/-- Vault state: monotonically increasing nextId, monotonic clock, and append-only record log. -/
structure Vault where
  nextId  : Nat
  clock   : Nat
  records : List MemoryRecord
  deriving DecidableEq, Repr

/-- Well-formedness invariant for a bi-temporal Forever Brain vault:
    1. All stored record IDs are strictly below `nextId`.
    2. All stored `recordedAt` timestamps are `≤ clock`.
    3. Every `supersedes = some p` strictly decreases ID (`p < r.id`), guaranteeing acyclic lineage. -/
def Vault.WellFormed (v : Vault) : Prop :=
  (∀ r ∈ v.records, r.id < v.nextId) ∧
  (∀ r ∈ v.records, r.recordedAt ≤ v.clock) ∧
  (∀ r ∈ v.records, ∀ p, r.supersedes = some p → p < r.id)

/-- Helper: mark a target record ID as `.superseded` WITHOUT altering its payload or timestamps. -/
def markSuperseded (targetId : Nat) (rs : List MemoryRecord) : List MemoryRecord :=
  rs.map fun r => if r.id = targetId then { r with status := .superseded } else r

/-- Bi-temporal vault mutations: append a fresh fact or non-destructively supersede an existing one. -/
inductive VaultOp where
  | remember (topic value : String) (eventAt : Nat) (dt : Nat)
  | correct  (oldId : Nat) (topic value : String) (eventAt : Nat) (dt : Nat)
  deriving DecidableEq, Repr

/-- Execute one bi-temporal vault operation. -/
def applyOp (op : VaultOp) (v : Vault) : Vault :=
  match op with
  | .remember topic value eventAt dt =>
      let t := v.clock + dt
      let recNew : MemoryRecord :=
        { id := v.nextId
          topic := topic
          value := value
          recordedAt := t
          eventAt := eventAt
          status := .current
          supersedes := none }
      { nextId := v.nextId + 1
        clock := t
        records := recNew :: v.records }
  | .correct oldId topic value eventAt dt =>
      if oldId < v.nextId then
        let t := v.clock + dt
        let recNew : MemoryRecord :=
          { id := v.nextId
            topic := topic
            value := value
            recordedAt := t
            eventAt := eventAt
            status := .current
            supersedes := some oldId }
        { nextId := v.nextId + 1
          clock := t
          records := recNew :: markSuperseded oldId v.records }
      else v

/-- Execute a finite trace of vault operations. -/
def runVaultTrace : List VaultOp → Vault → Vault
  | [], v => v
  | op :: rest, v => runVaultTrace rest (applyOp op v)

/-- Payload equality (everything except mutable `status`). -/
def SameImmutablePayload (r1 r2 : MemoryRecord) : Prop :=
  r1.id = r2.id ∧
  r1.topic = r2.topic ∧
  r1.value = r2.value ∧
  r1.recordedAt = r2.recordedAt ∧
  r1.eventAt = r2.eventAt ∧
  r1.supersedes = r2.supersedes

/-- Point-in-time `known_by` projection: records recorded at or before `t`. -/
def knownBy (t : Nat) (v : Vault) : List MemoryRecord :=
  v.records.filter fun r => decide (r.recordedAt ≤ t)

theorem markSuperseded_preserves_payload (targetId : Nat) (rs : List MemoryRecord)
    (r : MemoryRecord) (hr : r ∈ rs) :
    ∃ r' ∈ markSuperseded targetId rs, SameImmutablePayload r r' := by
  refine ⟨if r.id = targetId then { r with status := .superseded } else r, ?_, ?_⟩
  · exact List.mem_map.mpr ⟨r, hr, rfl⟩
  · by_cases h : r.id = targetId
    · simp [h, SameImmutablePayload]
    · simp [h, SameImmutablePayload]

theorem markSuperseded_mem_orig (targetId : Nat) (rs : List MemoryRecord)
    (r' : MemoryRecord) (hr' : r' ∈ markSuperseded targetId rs) :
    ∃ r ∈ rs, SameImmutablePayload r r' := by
  rcases List.mem_map.mp hr' with ⟨r, hr, rfl⟩
  refine ⟨r, hr, ?_⟩
  by_cases h : r.id = targetId
  · simp [h, SameImmutablePayload]
  · simp [h, SameImmutablePayload]

theorem applyOp_preserves_wellFormed (op : VaultOp) (v : Vault) (hwf : v.WellFormed) :
    (applyOp op v).WellFormed := by
  rcases hwf with ⟨hid, hclk, hacyc⟩
  cases op with
  | remember topic value eventAt dt =>
    refine ⟨?_, ?_, ?_⟩
    · intro r hr
      simp [applyOp] at hr ⊢
      rcases hr with rfl | hr
      · simp
      · have := hid r hr; omega
    · intro r hr
      simp [applyOp] at hr ⊢
      rcases hr with rfl | hr
      · simp
      · have := hclk r hr; omega
    · intro r hr p hp
      simp [applyOp] at hr
      rcases hr with rfl | hr
      · simp at hp
      · exact hacyc r hr p hp
  | correct oldId topic value eventAt dt =>
    by_cases hlt : oldId < v.nextId
    · refine ⟨?_, ?_, ?_⟩
      · intro r hr
        simp [applyOp, hlt] at hr ⊢
        rcases hr with rfl | hr
        · simp
        · rcases markSuperseded_mem_orig oldId v.records r hr with ⟨r0, hr0, hsame⟩
          have := hid r0 hr0
          rw [← hsame.1]; omega
      · intro r hr
        simp [applyOp, hlt] at hr ⊢
        rcases hr with rfl | hr
        · simp
        · rcases markSuperseded_mem_orig oldId v.records r hr with ⟨r0, hr0, hsame⟩
          have := hclk r0 hr0
          rw [← hsame.2.2.2.1]; omega
      · intro r hr p hp
        simp [applyOp, hlt] at hr
        rcases hr with rfl | hr
        · simp at hp
          subst hp
          exact hlt
        · rcases markSuperseded_mem_orig oldId v.records r hr with ⟨r0, hr0, hsame⟩
          rw [← hsame.1]
          rw [← hsame.2.2.2.2.2] at hp
          exact hacyc r0 hr0 p hp
    · simp only [applyOp, hlt, ↓reduceIte]
      exact ⟨hid, hclk, hacyc⟩

theorem applyOp_non_destructive (op : VaultOp) (v : Vault)
    (r : MemoryRecord) (hr : r ∈ v.records) :
    ∃ r' ∈ (applyOp op v).records, SameImmutablePayload r r' := by
  cases op with
  | remember topic value eventAt dt =>
    exact ⟨r, List.mem_cons_of_mem _ hr, ⟨rfl, rfl, rfl, rfl, rfl, rfl⟩⟩
  | correct oldId topic value eventAt dt =>
    by_cases hlt : oldId < v.nextId
    · rcases markSuperseded_preserves_payload oldId v.records r hr with ⟨r', hr', hsame⟩
      exact ⟨r', by simp [applyOp, hlt, hr'], hsame⟩
    · exact ⟨r, by simp [applyOp, hlt, hr], ⟨rfl, rfl, rfl, rfl, rfl, rfl⟩⟩

/-- Main Theorem — Forever Brain Bi-Temporal Non-Destructive Supersession & Lineage Integrity:
    For any well-formed starting vault and any finite trace of `remember`/`correct` operations:
    1. Well-formedness and strict acyclic revision lineage (`supersedes = some p → p < r.id`) are preserved.
    2. Monotonicity: `nextId` and `clock` never decrease.
    3. Non-destructive immutability: every historical record's payload (`id`, `topic`, `value`,
       `recordedAt`, `eventAt`, `supersedes`) survives in the final vault untouched. -/
theorem bitemporal_non_destructive_supersession
    (trace : List VaultOp) (v : Vault) (hwf : v.WellFormed) :
    (runVaultTrace trace v).WellFormed ∧
    v.nextId ≤ (runVaultTrace trace v).nextId ∧
    v.clock ≤ (runVaultTrace trace v).clock ∧
    (∀ r ∈ v.records, ∃ r' ∈ (runVaultTrace trace v).records, SameImmutablePayload r r') := by
  induction trace generalizing v with
  | nil =>
    exact ⟨hwf, Nat.le_refl _, Nat.le_refl _,
      fun r hr => ⟨r, hr, ⟨rfl, rfl, rfl, rfl, rfl, rfl⟩⟩⟩
  | cons op rest ih =>
    have hwf1 : (applyOp op v).WellFormed := applyOp_preserves_wellFormed op v hwf
    have hmono : v.nextId ≤ (applyOp op v).nextId ∧ v.clock ≤ (applyOp op v).clock := by
      cases op with
      | remember _ _ _ dt => simp [applyOp]
      | correct oldId _ _ _ dt =>
        by_cases hlt : oldId < v.nextId <;> simp [applyOp, hlt]
    rcases ih (applyOp op v) hwf1 with ⟨hwf2, hid2, hclk2, hpres2⟩
    refine ⟨hwf2, Nat.le_trans hmono.1 hid2, Nat.le_trans hmono.2 hclk2, ?_⟩
    intro r hr
    rcases applyOp_non_destructive op v r hr with ⟨r1, hr1, hsame1⟩
    rcases hpres2 r1 hr1 with ⟨r2, hr2, hsame2⟩
    exact ⟨r2, hr2,
      ⟨hsame1.1.trans hsame2.1,
       hsame1.2.1.trans hsame2.2.1,
       hsame1.2.2.1.trans hsame2.2.2.1,
       hsame1.2.2.2.1.trans hsame2.2.2.2.1,
       hsame1.2.2.2.2.1.trans hsame2.2.2.2.2.1,
       hsame1.2.2.2.2.2.trans hsame2.2.2.2.2.2⟩⟩

/-! ### Non-Vacuity & Liveness Witnesses -/

def emptyVault : Vault := { nextId := 0, clock := 0, records := [] }

example : emptyVault.WellFormed := by
  refine ⟨?_, ?_, ?_⟩ <;> intro r hr <;> simp [emptyVault] at hr

example :
    let v1 := applyOp (.remember "pref.theme" "light" 100 5) emptyVault
    let v2 := applyOp (.correct 0 "pref.theme" "dark" 105 5) v1
    v2.records.length = 2 ∧
    (v2.records.head?.map (·.supersedes)) = some (some 0) ∧
    (v2.records.getLast?.map (·.status)) = some .superseded := by
  decide

end ForeverBrain.Bitemporal
