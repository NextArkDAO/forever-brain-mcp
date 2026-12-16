"""Memory Steward v1 — Non-destructive vault hygiene, tiered TTL compaction, and undo.

Core invariants:
1. Standing Truth Never Auto-Expires: `identity`, `decision`, `principle`, `preference`
   (and any `status == 'current'` record unless superseded) are protected from automatic TTL compaction.
2. Zero Silent Erasure: Compaction moves eligible superseded or aged-out `completed` work/history
   records from the hot startup vault (`vault.enc.json`) into the encrypted cold checkpoint
   (`vault.cold.enc.json`) sealed with the same owner key. `brain_trace()` and
   `brain_recall(include_archived=True)` continue to resolve the full chain.
3. Preview -> Apply -> Undo: Every compaction can be previewed first with a deterministic
   `plan_hash`, verified with advisory flags (including optional external advisory hooks),
   and reversed cleanly via `undo()`.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import re
from typing import Any, Callable

from forever_brain_mcp.vault import ForeverBrainVault, parse_iso_timestamp, utc_now

PROTECTED_KINDS = frozenset({"identity", "decision", "principle", "preference"})
COMPACTABLE_COMPLETED_KINDS = frozenset({"work", "history", "fact"})

ADVISORY_CAUTION_WORDS = re.compile(
    r"\b(?:never|always|must\s+not|do\s+not|standing\s+rule|permanent|rollback|passphrase)\b",
    re.IGNORECASE,
)

AdvisoryHook = Callable[[list[dict[str, Any]]], dict[str, list[str]]]


class MemorySteward:
    """Owner-governed compaction and hygiene steward for a ForeverBrainVault."""

    def __init__(
        self,
        vault: ForeverBrainVault,
        *,
        advisory_hook: AdvisoryHook | None = None,
    ) -> None:
        self.vault = vault
        self.advisory_hook = advisory_hook

    @staticmethod
    def _builtin_advisory_flags(record: dict[str, Any], reason: str) -> list[str]:
        flags: list[str] = []
        if reason == "completed_ttl_expired":
            if record.get("trust") == "user":
                flags.append("user_authored_completed_record: confirm no standing rule is embedded")
            if ADVISORY_CAUTION_WORDS.search(record.get("text", "")):
                flags.append("contains_policy_keywords: verify standing rule was captured in a decision/principle record")
        return flags

    def preview(
        self,
        *,
        completed_ttl_days: int = 14,
        superseded_grace_days: int = 7,
        reference_time: str | None = None,
        scope: str = "private",
    ) -> dict[str, Any]:
        """Dry-run evaluation of compactable clutter vs. protected standing truth."""
        if completed_ttl_days < 0 or superseded_grace_days < 0:
            raise ValueError("TTL and grace days must be >= 0.")
        target = self.vault._target_ring(scope)
        ref_dt = parse_iso_timestamp(reference_time) if reference_time else datetime.now(timezone.utc)
        assert ref_dt is not None

        completed_cutoff = ref_dt - timedelta(days=completed_ttl_days)
        superseded_cutoff = ref_dt - timedelta(days=superseded_grace_days)

        with target._locked():
            hot = target._load_unlocked()
            cold = target._load_cold_unlocked()

        all_records = [*cold, *hot]
        superseded_ids = target._superseded_ids(all_records)
        # Map old_id -> successor recorded_at so grace period measures from WHEN it was superseded
        superseded_at: dict[str, datetime] = {}
        for r in all_records:
            old_id = r.get("supersedes")
            if old_id:
                dt = parse_iso_timestamp(r["recorded_at"])
                if dt is not None:
                    superseded_at[old_id] = dt

        candidates: list[dict[str, Any]] = []
        protected_count = 0

        for rec in hot:
            rid = rec["id"]
            rec_dt = parse_iso_timestamp(rec["recorded_at"]) or ref_dt

            # Protect entire standing chains (identity, decision, principle, preference)
            if rec["kind"] in PROTECTED_KINDS:
                protected_count += 1
                continue

            if rid in superseded_ids:
                sup_dt = superseded_at.get(rid, rec_dt)
                if sup_dt <= superseded_cutoff:
                    candidates.append({
                        "id": rid,
                        "topic": rec["topic"],
                        "kind": rec["kind"],
                        "status": rec["status"],
                        "recorded_at": rec["recorded_at"],
                        "reason": "superseded_past_grace",
                        "bytes_estimate": len(json.dumps(rec, separators=(",", ":")).encode("utf-8")),
                        "advisory_flags": self._builtin_advisory_flags(rec, "superseded_past_grace"),
                    })
                else:
                    protected_count += 1
                continue

            # Active (non-superseded) operational record
            if rec["status"] != "completed":
                protected_count += 1
                continue

            if rec["kind"] in COMPACTABLE_COMPLETED_KINDS and rec_dt <= completed_cutoff:
                candidates.append({
                    "id": rid,
                    "topic": rec["topic"],
                    "kind": rec["kind"],
                    "status": rec["status"],
                    "recorded_at": rec["recorded_at"],
                    "reason": "completed_ttl_expired",
                    "bytes_estimate": len(json.dumps(rec, separators=(",", ":")).encode("utf-8")),
                    "advisory_flags": self._builtin_advisory_flags(rec, "completed_ttl_expired"),
                })
            else:
                protected_count += 1

        if self.advisory_hook is not None and candidates:
            try:
                extra = self.advisory_hook(candidates) or {}
                for c in candidates:
                    for flag in extra.get(c["id"], []):
                        if flag not in c["advisory_flags"]:
                            c["advisory_flags"].append(flag)
            except Exception as exc:
                for c in candidates:
                    c["advisory_flags"].append(f"external_advisory_unavailable:{type(exc).__name__}")

        plan_Basis = json.dumps(
            [{"id": c["id"], "reason": c["reason"]} for c in sorted(candidates, key=lambda x: x["id"])],
            separators=(",", ":"),
        ).encode("utf-8")
        plan_hash = "sha256:" + hashlib.sha256(plan_Basis).hexdigest()

        return {
            "mode": "steward_preview",
            "scope": scope,
            "reference_time": ref_dt.isoformat(timespec="seconds").replace("+00:00", "Z"),
            "completed_ttl_days": completed_ttl_days,
            "superseded_grace_days": superseded_grace_days,
            "hot_records_inspected": len(hot),
            "protected_hot_records": protected_count,
            "candidate_count": len(candidates),
            "estimated_bytes_compacted": sum(c["bytes_estimate"] for c in candidates),
            "plan_hash": plan_hash,
            "candidates": candidates,
            "cold_archive_existing": len(cold),
            "destructive_deletes": 0,
        }

    def apply(
        self,
        *,
        completed_ttl_days: int = 14,
        superseded_grace_days: int = 7,
        reference_time: str | None = None,
        record_ids: list[str] | None = None,
        expected_plan_hash: str | None = None,
        scope: str = "private",
    ) -> dict[str, Any]:
        """Atomically move eligible clutter from hot startup vault into encrypted cold archive."""
        plan = self.preview(
            completed_ttl_days=completed_ttl_days,
            superseded_grace_days=superseded_grace_days,
            reference_time=reference_time,
            scope=scope,
        )
        if expected_plan_hash is not None and plan["plan_hash"] != expected_plan_hash:
            raise ValueError(
                f"Plan hash mismatch: expected '{expected_plan_hash}', current is '{plan['plan_hash']}'. "
                "Re-run steward_preview before applying."
            )

        eligible_by_id = {c["id"]: c for c in plan["candidates"]}
        if record_ids is not None:
            unknown = [rid for rid in record_ids if rid not in eligible_by_id]
            if unknown:
                raise ValueError(
                    f"Refusing to compact non-eligible or protected record_id(s): {', '.join(unknown)}"
                )
            selected_ids = set(record_ids)
        else:
            selected_ids = set(eligible_by_id)

        if not selected_ids:
            return {
                "applied": False,
                "reason": "no_eligible_candidates",
                "scope": scope,
                "moved_count": 0,
                "plan_hash": plan["plan_hash"],
            }

        target = self.vault._target_ring(scope)
        stamp = utc_now()
        with target._locked():
            hot = target._load_unlocked()
            cold = target._load_cold_unlocked()
            runs = target._load_steward_log_unlocked()

            cold_existing_ids = {r["id"] for r in cold}
            remaining_hot: list[dict[str, Any]] = []
            moved_records: list[dict[str, Any]] = []

            for rec in hot:
                if rec["id"] in selected_ids:
                    archived_copy = dict(rec)
                    archived_copy["archived_at"] = stamp
                    if rec["id"] not in cold_existing_ids:
                        cold.append(archived_copy)
                    moved_records.append(archived_copy)
                else:
                    remaining_hot.append(rec)

            steward_id = f"steward.{stamp.replace(':', '').replace('-', '').lower()}.{len(runs) + 1:04d}"
            receipt = {
                "steward_id": steward_id,
                "applied_at": stamp,
                "scope": scope,
                "plan_hash": plan["plan_hash"],
                "moved_ids": [r["id"] for r in moved_records],
                "reasons": {r["id"]: eligible_by_id[r["id"]]["reason"] for r in moved_records},
                "hot_before": len(hot),
                "hot_after": len(remaining_hot),
                "cold_after": len(cold),
                "state": "pending",
                "undone": False,
            }
            runs.append(receipt)

            # Persist pending receipt + cold archive FIRST, then hot, then mark committed.
            target._save_steward_log_unlocked(runs)
            target._save_cold_unlocked(cold)
            target._save_unlocked(remaining_hot)
            receipt["state"] = "committed"
            target._save_steward_log_unlocked(runs)

        return {
            "applied": True,
            "steward_id": steward_id,
            "scope": scope,
            "moved_count": len(moved_records),
            "moved_ids": receipt["moved_ids"],
            "hot_before": receipt["hot_before"],
            "hot_after": receipt["hot_after"],
            "cold_after": receipt["cold_after"],
            "destructive_deletes": 0,
        }

    def undo(
        self,
        *,
        steward_id: str | None = None,
        scope: str = "private",
    ) -> dict[str, Any]:
        """Reverse a prior steward compaction run, restoring its records to the hot active vault."""
        target = self.vault._target_ring(scope)
        with target._locked():
            hot = target._load_unlocked()
            cold = target._load_cold_unlocked()
            runs = target._load_steward_log_unlocked()

            active_runs = [r for r in runs if not r.get("undone")]
            if not active_runs:
                raise ValueError("No active steward compaction runs available to undo.")

            if steward_id is None:
                chosen = active_runs[-1]
            else:
                matched = [r for r in active_runs if r["steward_id"] == steward_id]
                if not matched:
                    raise ValueError(f"Unknown or already-undone steward_id: '{steward_id}'.")
                chosen = matched[-1]

            restore_set = set(chosen["moved_ids"])
            hot_by_id = {r["id"]: r for r in hot}
            cmp_keys = ("topic", "kind", "text", "source", "trust", "status", "event_at", "supersedes")

            # Abort before mutating cold if any target ID collided with non-identical hot content
            for rec in cold:
                if rec["id"] in restore_set and rec["id"] in hot_by_id:
                    existing = hot_by_id[rec["id"]]
                    if any(existing.get(k) != rec.get(k) for k in cmp_keys):
                        raise ValueError(f"Cannot undo: record '{rec['id']}' conflicts with modified hot record.")

            new_hot = list(hot)
            restored: list[dict[str, Any]] = []
            for rec in cold:
                if rec["id"] in restore_set:
                    clean = {k: v for k, v in rec.items() if k != "archived_at"}
                    if clean["id"] not in hot_by_id:
                        new_hot.append(clean)
                        hot_by_id[clean["id"]] = clean
                        restored.append(clean)

            missing = [rid for rid in restore_set if rid not in hot_by_id]
            if missing:
                raise ValueError(f"Undo aborted: missing expected archived record(s): {', '.join(missing)}")

            remaining_cold = [rec for rec in cold if rec["id"] not in restore_set]
            chosen["undone"] = True
            chosen["state"] = "undone"
            chosen["undone_at"] = utc_now()

            target._save_unlocked(new_hot)
            target._save_cold_unlocked(remaining_cold)
            target._save_steward_log_unlocked(runs)

        return {
            "undone": True,
            "steward_id": chosen["steward_id"],
            "scope": scope,
            "restored_count": len(restored),
            "restored_ids": [r["id"] for r in restored],
            "hot_after": len(new_hot),
            "cold_after": len(remaining_cold),
        }
