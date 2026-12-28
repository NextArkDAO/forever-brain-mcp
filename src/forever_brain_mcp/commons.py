"""Read-only, crew-only adapters for local MCP. No paths, credentials or model."""
from __future__ import annotations

from steward_v25.adapters import normalize
from steward_v25.sleep_daemon import make_vault, preview_bytes
from steward_v25.storage import encode
from sync.crew_sync import merge, resolve, _instant


def crew_view(bundles, *, effective_at=None, known_by=None):
    """Return revision IDs and an independently comparable content digest."""
    snapshot = merge(bundles)
    return {"scope": "crew", "trust": "external", "sha256": snapshot["sha256"],
            "records": len(snapshot["records"]),
            **resolve(snapshot, effective_at=effective_at, known_by=known_by)}


def sleep_view(bundles, *, completed_before):
    """Evaluate a minimized projection. Keep model, paths and approval outside MCP."""
    cutoff = _instant(completed_before)
    snapshot = merge(bundles)
    rows = []
    for index, record in enumerate(snapshot["records"], 1):
        # Exchange history remains in the original bundle. Projection IDs are
        # local numeric indices and no crew-supplied parent becomes an instruction.
        rows.append(normalize(record["author"], {
            "id": index, "topic": record["topic"],
            "recorded_at": record["recorded_at"],
            "event_at": record["event_at"] or record["recorded_at"],
            "payload": {"text": record["text"], "kind": record["kind"],
                        "status": record["status"], "observation_id": record["id"]},
            "aged": record["status"] == "completed" and _instant(record["recorded_at"]) < cutoff,
        }))
    plan = preview_bytes(encode(make_vault(rows)), scope="crew", at=completed_before)
    return {"scope": "crew", "trust": "external", "sha256": snapshot["sha256"],
            "candidates": [snapshot["records"][r["index"]]["id"] for r in plan["candidates"]],
            "protected": plan["protected_hot_records"], "advisory_groups": len(plan["lessons"]),
            "mode": "preview"}
