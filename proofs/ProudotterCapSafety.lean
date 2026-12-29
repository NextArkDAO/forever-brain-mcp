namespace ForeverBrain.Proudotter

/-- Out-of-LLM spending policy for NextArk's Proudotter capped wallet gateway.
    Canonical defaults: perCallCap = 500 ($5.00), sessionCap = 1000 ($10.00). -/
structure SpendPolicy where
  perCallCap : Nat
  sessionCap : Nat
  allowlist  : List Nat
  deriving DecidableEq, Repr

/-- A single payment settlement request proposed by an agent. -/
structure SpendReq where
  payee    : Nat
  amount   : Nat
  humanTap : Bool
  deriving DecidableEq, Repr

/-- Ledger state of the out-of-LLM wallet gateway. -/
structure WalletState where
  spent    : Nat
  receipts : List SpendReq
  deriving DecidableEq, Repr

/-- Decidable policy gate enforced completely outside the LLM before any signature. -/
def isPermitted (p : SpendPolicy) (s : WalletState) (req : SpendReq) : Bool :=
  (0 < req.amount) &&
  (req.amount ≤ p.perCallCap) &&
  (s.spent + req.amount ≤ p.sessionCap) &&
  (req.payee ∈ p.allowlist) &&
  req.humanTap

/-- Single-step fail-closed wallet transition. Refused requests leave state untouched. -/
def step (p : SpendPolicy) (s : WalletState) (req : SpendReq) : WalletState :=
  if isPermitted p s req then
    { spent := s.spent + req.amount, receipts := req :: s.receipts }
  else
    s

/-- Execute a finite trace of arbitrary payment requests. -/
def runTrace (p : SpendPolicy) (s : WalletState) : List SpendReq → WalletState
  | [] => s
  | req :: rest => runTrace p (step p s req) rest

/-- Receipt validity predicate: strictly positive, within per-call cap, allowlisted, human-tapped. -/
def ValidReceipt (p : SpendPolicy) (r : SpendReq) : Prop :=
  0 < r.amount ∧ r.amount ≤ p.perCallCap ∧ r.payee ∈ p.allowlist ∧ r.humanTap = true

/-- Wallet safety invariant preserved across every transition. -/
def WalletSafe (p : SpendPolicy) (s : WalletState) : Prop :=
  s.spent ≤ p.sessionCap ∧ ∀ r, r ∈ s.receipts → ValidReceipt p r

theorem isPermitted_implies_props (p : SpendPolicy) (s : WalletState) (req : SpendReq)
    (h : isPermitted p s req = true) :
    0 < req.amount ∧
    req.amount ≤ p.perCallCap ∧
    s.spent + req.amount ≤ p.sessionCap ∧
    req.payee ∈ p.allowlist ∧
    req.humanTap = true := by
  unfold isPermitted at h
  simp only [Bool.and_eq_true, decide_eq_true_eq] at h
  obtain ⟨⟨⟨⟨h1, h2⟩, h3⟩, h4⟩, h5⟩ := h
  exact ⟨h1, h2, h3, h4, h5⟩

theorem step_preserves_safe (p : SpendPolicy) (s : WalletState) (req : SpendReq)
    (hs : WalletSafe p s) : WalletSafe p (step p s req) := by
  unfold step
  by_cases hp : isPermitted p s req = true
  · simp only [hp, ↓reduceIte]
    obtain ⟨hpos, hcall, hsess, hallow, htap⟩ := isPermitted_implies_props p s req hp
    constructor
    · exact hsess
    · intro r hr
      simp only [List.mem_cons] at hr
      cases hr with
      | inl heq =>
        rw [heq]
        exact ⟨hpos, hcall, hallow, htap⟩
      | inr hmem =>
        exact hs.2 r hmem
  · simp only [hp, Bool.false_eq_true, ↓reduceIte]
    exact hs

/-- Main theorem: Any finite sequence of arbitrary (including adversarial) payment requests
    never violates the session cap, per-call cap, payee allowlist, or human 1-Tap requirement. -/
theorem proudotter_cap_and_tap_safety_invariant (p : SpendPolicy) (s : WalletState)
    (trace : List SpendReq) (hs : WalletSafe p s) :
    WalletSafe p (runTrace p s trace) := by
  induction trace generalizing s with
  | nil => exact hs
  | cons req rest ih =>
    exact ih (step p s req) (step_preserves_safe p s req hs)

/-- Corollary: An initial empty wallet is always safe for any policy. -/
theorem empty_wallet_safe (p : SpendPolicy) :
    WalletSafe p { spent := 0, receipts := [] } := by
  constructor
  · exact Nat.zero_le p.sessionCap
  · intro r hr
    cases hr

/-- Corollary: A single request without human 1-Tap approval never changes wallet spend or receipts. -/
theorem no_human_tap_is_noop (p : SpendPolicy) (s : WalletState) (req : SpendReq)
    (hno : req.humanTap = false) :
    step p s req = s := by
  unfold step isPermitted
  simp [hno]

-- Non-vacuity witnesses proving the policy both approves valid spends and blocks attacks.
def nextarkDefaultPolicy : SpendPolicy :=
  { perCallCap := 500, sessionCap := 1000, allowlist := [101, 202] }

example :
    (step nextarkDefaultPolicy { spent := 0, receipts := [] }
      { payee := 101, amount := 500, humanTap := true }).spent = 500 := by
  rfl

example :
    (step nextarkDefaultPolicy { spent := 0, receipts := [] }
      { payee := 101, amount := 500, humanTap := false }).spent = 0 := by
  rfl

example :
    (runTrace nextarkDefaultPolicy { spent := 0, receipts := [] }
      [ { payee := 101, amount := 500, humanTap := true },
        { payee := 202, amount := 500, humanTap := true },
        { payee := 101, amount := 100, humanTap := true } ]).spent = 1000 := by
  rfl

end ForeverBrain.Proudotter
