namespace ForeverBrain.Steward

/-- A memory entry managed by the Forever Brain Memory Steward. -/
structure Entry where
  id     : Nat
  pinned : Bool
  aged   : Bool
  data   : String
  deriving DecidableEq, Repr

/-- Eligibility predicate for cold compaction: aged-out AND NOT pinned/protected. -/
def Entry.isCompactionEligible (e : Entry) : Bool :=
  e.aged && !e.pinned

/-- An encrypted cold compaction checkpoint produced by `steward_apply`. -/
structure ColdCheckpoint where
  runId     : Nat
  archived  : List Entry
  deriving DecidableEq, Repr

/-- Steward storage state: hot active records, stack of cold checkpoints, and next run ID. -/
structure StewardState where
  hot      : List Entry
  cold     : List ColdCheckpoint
  nextRun  : Nat
  deriving DecidableEq, Repr

/-- Atomic `steward_apply`: partitions `hot` into kept records and archived clutter,
    pushing a new checkpoint onto `cold`. -/
def stewardApply (s : StewardState) : StewardState :=
  let kept     := s.hot.filter fun e => !e.isCompactionEligible
  let archived := s.hot.filter fun e => e.isCompactionEligible
  { hot     := kept
    cold    := { runId := s.nextRun, archived := archived } :: s.cold
    nextRun := s.nextRun + 1 }

/-- Atomic `steward_undo`: pops the latest cold checkpoint and restores its archived records
    back into `hot`. -/
def stewardUndo (s : StewardState) : StewardState :=
  match s.cold with
  | [] => s
  | cp :: rest =>
      { hot     := s.hot ++ cp.archived
        cold    := rest
        nextRun := s.nextRun - 1 }

/-- Membership equivalence of two lists (same set of records, regardless of order). -/
def SameRecordSet (l1 l2 : List Entry) : Prop :=
  ∀ e, e ∈ l1 ↔ e ∈ l2

/-- Exact count conservation of every record (multiset equivalence). -/
def SameRecordCounts (l1 l2 : List Entry) : Prop :=
  ∀ e, l1.count e = l2.count e

theorem filter_count_split (p : Entry → Bool) (xs : List Entry) (e : Entry) :
    (xs.filter (fun x => !p x)).count e + (xs.filter p).count e = xs.count e := by
  induction xs with
  | nil => simp
  | cons x rest ih =>
    by_cases hpx : p x = true
    · simp only [List.filter_cons, hpx, Bool.not_true, Bool.false_eq_true, ↓reduceIte,
        List.count_cons]
      omega
    · have hpxf : p x = false := Bool.eq_false_iff.mpr hpx
      simp only [List.filter_cons, hpxf, Bool.not_false, Bool.false_eq_true, ↓reduceIte,
        List.count_cons]
      omega

/-- Main Theorem — Forever Brain Memory Steward Compaction Safety & Reversibility:
    For any `StewardState`:
    1. `stewardUndo (stewardApply s)` restores exact `cold`, exact `nextRun`, exact record set,
       and exact per-record multiplicity (`count`) of `s.hot` (zero data loss, zero duplication).
    2. Every pinned entry in `s.hot` remains in `(stewardApply s).hot` (never evicted). -/
theorem steward_compaction_roundtrip_and_preservation (s : StewardState) :
    (stewardUndo (stewardApply s)).cold = s.cold ∧
    (stewardUndo (stewardApply s)).nextRun = s.nextRun ∧
    SameRecordCounts (stewardUndo (stewardApply s)).hot s.hot ∧
    SameRecordSet (stewardUndo (stewardApply s)).hot s.hot ∧
    (∀ e ∈ s.hot, e.pinned = true → e ∈ (stewardApply s).hot) := by
  refine ⟨?_, ?_, ?_, ?_, ?_⟩
  · simp [stewardApply, stewardUndo]
  · simp [stewardApply, stewardUndo]
  · intro e
    simp only [stewardApply, stewardUndo, List.count_append]
    exact filter_count_split Entry.isCompactionEligible s.hot e
  · intro e
    simp only [stewardApply, stewardUndo, List.mem_append, List.mem_filter]
    constructor
    · rintro (⟨he, _⟩ | ⟨he, _⟩) <;> exact he
    · intro he
      cases e.isCompactionEligible
      · left; exact ⟨he, rfl⟩
      · right; exact ⟨he, rfl⟩
  · intro e he hpin
    simp [stewardApply, Entry.isCompactionEligible, he, hpin]

/-! ### Non-Vacuity & Liveness Witnesses -/

def sampleSteward : StewardState :=
  { hot :=
      [ { id := 1, pinned := true,  aged := true,  data := "founder rule" }
      , { id := 2, pinned := false, aged := true,  data := "old task log" }
      , { id := 3, pinned := false, aged := false, data := "active sprint" } ]
    cold := []
    nextRun := 1 }

example :
    (stewardApply sampleSteward).hot.length = 2 ∧
    ((stewardApply sampleSteward).cold.head?.map (fun cp => cp.archived.length)) = some 1 := by
  decide

example :
    (stewardUndo (stewardApply sampleSteward)).hot.length = 3 ∧
    (stewardUndo (stewardApply sampleSteward)).cold = [] := by
  decide

end ForeverBrain.Steward
