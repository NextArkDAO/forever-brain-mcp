# Forever Brain Formal Verification Suite (Lean 4)

Self-contained, machine-checked Lean 4 proofs (`leanprover/lean4:v4.35.0`, Lake 5.0.0, zero external Mathlib imports, zero `sorry`, standard axioms only) verifying the four core architectural invariants of Forever Brain.

## Verified Theorems

| # | File | Main Theorem | SHA-256 | Axioms | Status |
|---|---|---|---|---|---|
| 1 | `TwoRingIsolation.lean` | `ForeverBrain.two_ring_isolation_invariant` | `c6136db2cb6147aaafa177457300d452219227da0bfe06da9d7d801be43bb882` | `[propext]` | **PROVED** (`0` sorry) |
| 2 | `BitemporalLineage.lean` | `ForeverBrain.Bitemporal.bitemporal_non_destructive_supersession` | `a705482cc0b691912a3f46b21118b082d4bf964f249b688d78c96b0dae27ae33` | `[propext, Quot.sound]` | **PROVED** (`0` sorry) |
| 3 | `StewardReversibility.lean` | `ForeverBrain.Steward.steward_compaction_roundtrip_and_preservation` | `c86624220d170a54bb47d61d245ea866c97cba3eedd4fa85b1bf686f21190685` | `[propext, Quot.sound]` | **PROVED** (`0` sorry) |
| 4 | `ThreeRingIsolation.lean` | `ForeverBrain.three_ring_isolation_invariant` | `461915dbb3862e00b04e6d88784ba6ae99b779e5fde3d5bdf6d420cdf2c15566` | `[propext]` | **PROVED** (`0` sorry) |

## What Each Theorem Proves

1. **Two-Ring Isolation (`TwoRingIsolation.lean`)**: For any initial `BrainState` and any finite trace of Ring 2 (untrusted shared/external) operations, even when an actor spoofs `ownerVerified := true`, both `ring1Store` and `authority` stay invariant, and no key can acquire `.ring1` authority that did not already hold it.
2. **Bi-Temporal Non-Destructive Supersession & Lineage Integrity (`BitemporalLineage.lean`)**: Starting from any well-formed vault, any finite trace of `remember` and `correct` operations preserves well-formedness and strictly acyclic revision lineage (`supersedes = some p -> p < r.id`), monotonically advances `nextId` and `clock`, and preserves every historical record's immutable payload (`id`, `topic`, `value`, `recordedAt`, `eventAt`, `supersedes`).
3. **Memory Steward Compaction Reversibility (`StewardReversibility.lean`)**: For any `StewardState`, `stewardUndo (stewardApply s)` restores the exact `cold` checkpoint stack, exact `nextRun`, exact record set, and exact per-record multiplicity (`count`) of `s.hot` (zero data loss and zero duplication), while `stewardApply` never evicts any pinned entry from `hot`.
4. **Three-Ring Isolation (`ThreeRingIsolation.lean`)**: Extends isolation across Ring 1 (Private Soul Vault), Ring 2 (Local House Map / Crew Commons), and Ring 3 (External World Cartridges & Bitemporal Web Cache) — proving `ring3_cannot_read_ring1`, `ring3_cannot_mutate_ring1_or_ring2`, and full mixed-trace invariance (`three_ring_isolation_invariant`) even under spoofed `ownerVerified := true`.

## Reproduce Locally

Install [elan](https://github.com/leanprover/elan), then run:

```bash
cd proofs
lake build
```

You can also inspect theorem axioms directly:

```bash
cd proofs
lake env lean --stdin <<'EOF'
import TwoRingIsolation
import BitemporalLineage
import StewardReversibility
#print axioms ForeverBrain.two_ring_isolation_invariant
#print axioms ForeverBrain.Bitemporal.bitemporal_non_destructive_supersession
#print axioms ForeverBrain.Steward.steward_compaction_roundtrip_and_preservation
EOF
```

## Scope and Limits

- Each module includes kernel-checked `example` liveness/non-vacuity witnesses confirming the models are not trivial no-ops.
- These Lean 4 theorems formally verify the abstract state-machine models for Two-Ring isolation, bi-temporal supersession, and Steward compaction round-tripping. Concrete Python encryption, file locking, serialization, and MCP stdio runtime behavior are tested separately by `pytest` in `tests/`.
- Public field receipts and raw downloads: `https://nextarkdao.com/receipts/` and `https://nextarkdao.com/soul/`.
