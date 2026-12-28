# Forever Brain 0.2.0 — 3-Theorem Formal Verification Suite (Lean 4)

Machine-checked Lean 4 (`4.35.0`, `Lake 5.0.0`, zero `sorry`, standard axioms only) formal proofs for the three core architectural invariants of Forever Brain.

## Suite Summary

| # | File | Theorem | `proof-finder` Project | `challenge_sha256` | Axioms | `lake build` Status |
|---|---|---|---|---|---|---|
| 1 | `TwoRingIsolation.lean` | `ForeverBrain.two_ring_isolation_invariant` | `forever-brain-two-ring-isolation` | `c66db9c30801b339c7e3ceb02ebe9a1558715fe143c29dfca218e32ca2f70133` | `[propext]` | **PROVED** (`0` sorry) |
| 2 | `BitemporalLineage.lean` | `ForeverBrain.Bitemporal.bitemporal_non_destructive_supersession` | `forever-brain-bitemporal-lineage` | `8316c9cc477e9b0644698aa4f9855b31d22484aaafe01c6b63dd4dce5909cb1c` | `[propext, Quot.sound]` | **PROVED** (`0` sorry) |
| 3 | `StewardReversibility.lean` | `ForeverBrain.Steward.steward_compaction_roundtrip_and_preservation` | `forever-brain-steward-reversibility` | `5bab703f91eb18c39fa4814bc371e25410ec572a904b03a24e3d3c5b1989ea1b` | `[propext, Quot.sound]` | **PROVED** (`0` sorry) |

## What Each Theorem Guarantees

1. **Two-Ring Isolation (`TwoRingIsolation.lean`)** — For any initial `BrainState` and any finite trace of Ring 2 (untrusted) operations—even when the actor spoofs `ownerVerified = true`—`ring1Store` and `authority` remain completely invariant, and no key can elevate into `.ring1` authority.
2. **Bi-Temporal Non-Destructive Supersession & Lineage Integrity (`BitemporalLineage.lean`)** — Starting from any well-formed vault, any finite trace of `remember` and `correct` operations preserves well-formedness and strictly acyclic revision lineage (`supersedes = some p → p < r.id`), monotonically advances `nextId` and `clock`, and preserves every historical record's immutable payload (`id`, `topic`, `value`, `recordedAt`, `eventAt`, `supersedes`).
3. **Memory Steward Compaction Reversibility (`StewardReversibility.lean`)** — For any `StewardState`, `stewardUndo (stewardApply s)` restores the exact `cold` checkpoint stack, exact `nextRun`, exact record set, and exact per-record multiplicity (`count`) of `s.hot` (zero data loss or duplication), and `stewardApply` never evicts any pinned record from `hot`.

## Notes
- All three modules are self-contained (zero external Mathlib imports required) and include concrete non-vacuity / liveness `example` witnesses verified by Lean's kernel.
- Final `lake comparator` (`bwrap`) sandboxing requires Linux namespaces and is pending a Linux container/VM runner on M5/M6; Lean 4.35.0 kernel checking, `lake build`, and `#print axioms` checks all passed with `accepted: true`.
