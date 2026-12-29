namespace ForeverBrain.WalkingIP

/-- Data origin rings in NextArk's Walking IP Privacy Protocol.
    `sanctuary`       = Family Sanctuary (strictly non-exportable).
    `privateVault`    = Private owner vault (strictly non-exportable).
    `consentedExport` = Explicitly curated claims eligible for .fbpack export screening. -/
inductive OriginRing where
  | sanctuary
  | privateVault
  | consentedExport
  deriving DecidableEq, Repr

/-- A candidate claim attempting to cross the Walking IP .fbpack Airlock. -/
structure Claim where
  claimId        : Nat
  ring           : OriginRing
  hasSecret      : Bool
  hasPII         : Bool
  hasTaxData     : Bool
  humanConsented : Bool
  deriving DecidableEq, Repr

/-- Fail-closed Privacy Airlock gate for .fbpack Walking IP exports. -/
def airlockPermits (c : Claim) : Bool :=
  match c.ring with
  | .consentedExport =>
      (!c.hasSecret) && (!c.hasPII) && (!c.hasTaxData) && c.humanConsented
  | .sanctuary => false
  | .privateVault => false

/-- Export a batch of candidate claims strictly through the Privacy Airlock. -/
def exportBundle (candidates : List Claim) : List Claim :=
  candidates.filter airlockPermits

/-- Multi-batch export trace appending airlock-filtered batches onto an existing bundle. -/
def runExportTrace (bundle : List Claim) : List (List Claim) → List Claim
  | [] => bundle
  | batch :: rest => runExportTrace (bundle ++ exportBundle batch) rest

/-- Safety property required of every claim inside an exported .fbpack bundle. -/
def SafeExportClaim (c : Claim) : Prop :=
  c.ring = .consentedExport ∧
  c.hasSecret = false ∧
  c.hasPII = false ∧
  c.hasTaxData = false ∧
  c.humanConsented = true

theorem airlockPermits_implies_safe (c : Claim) (h : airlockPermits c = true) :
    SafeExportClaim c := by
  unfold airlockPermits at h
  cases hr : c.ring with
  | sanctuary =>
    rw [hr] at h
    cases h
  | privateVault =>
    rw [hr] at h
    cases h
  | consentedExport =>
    rw [hr] at h
    simp only [Bool.and_eq_true, Bool.not_eq_true'] at h
    obtain ⟨⟨⟨hs, hp⟩, ht⟩, hc⟩ := h
    exact ⟨hr, hs, hp, ht, hc⟩

theorem exportBundle_all_safe (candidates : List Claim) :
    ∀ c, c ∈ exportBundle candidates → SafeExportClaim c := by
  intro c hc
  unfold exportBundle at hc
  rw [List.mem_filter] at hc
  exact airlockPermits_implies_safe c hc.2

/-- Main theorem: Across any finite sequence of export batches, every claim in the
    resulting .fbpack bundle originates from `consentedExport`, carries zero secrets,
    zero PII, zero tax data, and has explicit human consent. -/
theorem walking_ip_airlock_safety_invariant (bundle : List Claim) (batches : List (List Claim))
    (hinit : ∀ c, c ∈ bundle → SafeExportClaim c) :
    ∀ c, c ∈ runExportTrace bundle batches → SafeExportClaim c := by
  induction batches generalizing bundle with
  | nil => exact hinit
  | cons batch rest ih =>
    apply ih (bundle ++ exportBundle batch)
    intro c hc
    rw [List.mem_append] at hc
    cases hc with
    | inl h1 => exact hinit c h1
    | inr h2 => exact exportBundle_all_safe batch c h2

/-- Corollary: No Family Sanctuary claim can ever appear in any exported .fbpack bundle,
    even if every consent flag is set to true. -/
theorem sanctuary_never_exported (candidates : List Claim) (c : Claim)
    (hsanc : c.ring = .sanctuary) :
    c ∉ exportBundle candidates := by
  intro hmem
  have hsafe := exportBundle_all_safe candidates c hmem
  have hring := hsafe.1
  rw [hsanc] at hring
  cases hring

-- Non-vacuity witnesses proving clean consented claims pass while Sanctuary & secrets are blocked.
def cleanClaim : Claim :=
  { claimId := 1, ring := .consentedExport, hasSecret := false, hasPII := false, hasTaxData := false, humanConsented := true }

def sanctuaryClaim : Claim :=
  { claimId := 2, ring := .sanctuary, hasSecret := false, hasPII := false, hasTaxData := false, humanConsented := true }

def secretClaim : Claim :=
  { claimId := 3, ring := .consentedExport, hasSecret := true, hasPII := false, hasTaxData := false, humanConsented := true }

example : exportBundle [cleanClaim, sanctuaryClaim, secretClaim] = [cleanClaim] := by
  rfl

example : airlockPermits sanctuaryClaim = false := by
  rfl

example : airlockPermits secretClaim = false := by
  rfl

end ForeverBrain.WalkingIP
