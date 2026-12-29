namespace ForeverBrain.Microduck

/-- 2D integer-millimeter coordinate inside the Home Digital Twin floorplan. -/
structure Point where
  x : Int
  y : Int
  deriving DecidableEq, Repr

/-- Axis-aligned rectangular NO-GO geofence zone (stairs, fragile gear, private rooms). -/
structure NoGoZone where
  minX : Int
  maxX : Int
  minY : Int
  maxY : Int
  deriving DecidableEq, Repr

/-- Decidable check: does `p` lie inside (or on the boundary of) `z`? -/
def inZone (z : NoGoZone) (p : Point) : Bool :=
  decide (z.minX ≤ p.x ∧ p.x ≤ z.maxX ∧ z.minY ≤ p.y ∧ p.y ≤ z.maxY)

/-- A point is geofence-safe iff it lies outside every declared NO-GO zone. -/
def isSafePoint (zones : List NoGoZone) (p : Point) : Bool :=
  zones.all (fun z => !inZone z p)

/-- Single-step guarded motion controller: accepts a proposed move only if safe;
    otherwise halts at the current safe position (fail-closed emergency stop). -/
def stepSafeMove (zones : List NoGoZone) (cur proposed : Point) : Point :=
  if isSafePoint zones proposed then proposed else cur

/-- Execute any finite sequence of proposed motion commands from starting point `cur`. -/
def runSafeMoves (zones : List NoGoZone) (cur : Point) : List Point → Point
  | [] => cur
  | next :: rest => runSafeMoves zones (stepSafeMove zones cur next) rest

/-- Filter a candidate waypoint path to retain only strictly NO-GO-safe waypoints. -/
def planSafePath (zones : List NoGoZone) (waypoints : List Point) : List Point :=
  waypoints.filter (isSafePoint zones)

theorem stepSafeMove_preserves_safety (zones : List NoGoZone) (cur proposed : Point)
    (hcur : isSafePoint zones cur = true) :
    isSafePoint zones (stepSafeMove zones cur proposed) = true := by
  unfold stepSafeMove
  by_cases hp : isSafePoint zones proposed = true
  · simp only [hp, ↓reduceIte]
  · simp only [hp, Bool.false_eq_true, ↓reduceIte]
    exact hcur

/-- Main theorem: Starting from any safe home position, any finite sequence of proposed
    motion targets (including adversarial or noisy planner outputs) never places the
    embodied robot inside any declared NO-GO zone. -/
theorem microduck_nogo_geofence_safety_invariant (zones : List NoGoZone) (start : Point)
    (moves : List Point) (hstart : isSafePoint zones start = true) :
    isSafePoint zones (runSafeMoves zones start moves) = true := by
  induction moves generalizing start with
  | nil => exact hstart
  | cons next rest ih =>
    exact ih (stepSafeMove zones start next) (stepSafeMove_preserves_safety zones start next hstart)

/-- Theorem: Every waypoint emitted by `planSafePath` is outside every declared NO-GO zone. -/
theorem safe_path_never_enters_nogo (zones : List NoGoZone) (waypoints : List Point) :
    ∀ p, p ∈ planSafePath zones waypoints → ∀ z, z ∈ zones → inZone z p = false := by
  intro p hp z hz
  unfold planSafePath at hp
  rw [List.mem_filter] at hp
  have hsafe := hp.2
  unfold isSafePoint at hsafe
  rw [List.all_eq_true] at hsafe
  have hnot := hsafe z hz
  simp only [Bool.not_eq_true'] at hnot
  exact hnot

/-- Theorem: Adding a new household NO-GO zone monotonically restricts safety and never
    turns a previously forbidden point into a safe one. -/
theorem adding_nogo_zone_monotone (z : NoGoZone) (zones : List NoGoZone) (p : Point)
    (h : isSafePoint (z :: zones) p = true) :
    isSafePoint zones p = true := by
  unfold isSafePoint at h ⊢
  simp only [List.all_cons, Bool.and_eq_true] at h
  exact h.2

-- Non-vacuity witnesses proving safe moves advance while NO-GO moves halt cleanly.
def stairsZone : NoGoZone :=
  { minX := 2000, maxX := 4000, minY := 1000, maxY := 3000 }

def labOrigin : Point := { x := 500, y := 500 }
def hallwayPoint : Point := { x := 1500, y := 500 }
def forbiddenStairs : Point := { x := 2500, y := 2000 }

example :
    stepSafeMove [stairsZone] labOrigin hallwayPoint = hallwayPoint := by
  rfl

example :
    stepSafeMove [stairsZone] hallwayPoint forbiddenStairs = hallwayPoint := by
  rfl

example :
    planSafePath [stairsZone] [labOrigin, hallwayPoint, forbiddenStairs] = [labOrigin, hallwayPoint] := by
  rfl

end ForeverBrain.Microduck
