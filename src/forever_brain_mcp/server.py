"""Forever Brain FastMCP server v0.3 (Two-Ring Vault + Hybrid Recall + Memory Steward).

Single trusted local client over stdio.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Literal

# This distribution serves local stdio exclusively. Disable framework update lookups
# before FastMCP captures its settings, even when a GUI client inherits no config.
os.environ["FASTMCP_CHECK_FOR_UPDATES"] = "off"

from fastmcp import FastMCP

from forever_brain_mcp.steward import MemorySteward
from forever_brain_mcp.commons import crew_view, sleep_view
from forever_brain_mcp.vault import ForeverBrainVault
from forever_brain_mcp.v11.tools import register_tools

os.umask(0o077)

mcp = FastMCP(
    name="Forever Brain",
    instructions=(
        "Local-first, encrypted, source-attributed, bi-temporal memory + Memory Steward for AI agents. "
        "Call brain_startup at session start, brain_recall before assuming prior facts, "
        "brain_remember for new durable facts/decisions (scope='private' or 'crew'), "
        "brain_correct whenever a prior fact changes, and steward_preview/steward_apply "
        "to compact aged-out task clutter into cold encrypted history with full undo."
    ),
)

_vault_instance: ForeverBrainVault | None = None


def _get_vault() -> ForeverBrainVault:
    global _vault_instance
    if _vault_instance is None:
        _vault_instance = ForeverBrainVault()
    return _vault_instance


def _get_steward() -> MemorySteward:
    return MemorySteward(_get_vault())


@mcp.tool
def brain_startup(limit: int = 12, include_shared: bool = True) -> dict:
    """Recall bounded startup context (identity, principles, active decisions, focus) across private + optional shared crew vault."""
    return _get_vault().startup(limit=limit, include_shared=include_shared)


@mcp.tool
def brain_remember(
    record_id: str,
    topic: str,
    text: str,
    source: str,
    kind: Literal[
        "identity",
        "decision",
        "principle",
        "preference",
        "work",
        "lesson",
        "focus",
        "fact",
        "history",
    ] = "work",
    status: Literal["current", "completed", "unknown"] = "current",
    trust: Literal["user", "agent", "external"] = "agent",
    event_at: str | None = None,
    scope: Literal["private", "crew"] = "private",
    contains_private_memory: bool | None = None,
    contains_personal_data: bool | None = None,
    contains_secrets: bool | None = None,
) -> dict:
    """Save an encrypted, source-attributed, bi-temporal memory record in private or shared crew scope."""
    return _get_vault().remember(
        record_id=record_id,
        topic=topic,
        text=text,
        source=source,
        kind=kind,
        status=status,
        trust=trust,
        event_at=event_at,
        scope=scope,
        contains_private_memory=contains_private_memory,
        contains_personal_data=contains_personal_data,
        contains_secrets=contains_secrets,
    )


@mcp.tool
def brain_correct(
    old_record_id: str,
    new_record_id: str,
    text: str,
    source: str,
    event_at: str | None = None,
    status: Literal["current", "completed", "unknown"] | None = None,
    trust: Literal["user", "agent", "external"] | None = None,
    scope: Literal["private", "crew"] = "private",
    contains_private_memory: bool | None = None,
    contains_personal_data: bool | None = None,
    contains_secrets: bool | None = None,
) -> dict:
    """Non-destructively supersede an outdated memory with a corrected fact while preserving full lineage."""
    return _get_vault().correct(
        old_record_id=old_record_id,
        new_record_id=new_record_id,
        text=text,
        source=source,
        event_at=event_at,
        status=status,
        trust=trust,
        scope=scope,
        contains_private_memory=contains_private_memory,
        contains_personal_data=contains_personal_data,
        contains_secrets=contains_secrets,
    )


@mcp.tool
def brain_recall(
    query: str,
    topic: str | None = None,
    include_history: bool = False,
    include_archived: bool = False,
    as_of: str | None = None,
    scope: Literal["both", "private", "crew"] = "both",
    limit: int = 10,
) -> dict:
    """Search memory records using BM25 + optional local semantic fusion across private and/or shared crew scopes."""
    return _get_vault().recall(
        query=query,
        topic=topic,
        include_history=include_history,
        include_archived=include_archived,
        as_of=as_of,
        scope=scope,
        limit=limit,
    )


@mcp.tool
def brain_trace(record_id: str, scope: Literal["both", "private", "crew"] = "both") -> dict:
    """Trace the complete revision lineage (including cold-archived ancestors) for a record_id."""
    return _get_vault().trace(record_id=record_id, scope=scope)


@mcp.tool
def brain_health() -> dict:
    """Check vault encryption, capacity pressure, hot/cold record counts, shared crew status, and integrity hash."""
    return _get_vault().health()


@mcp.tool
def steward_preview(
    completed_ttl_days: int = 14,
    superseded_grace_days: int = 7,
    scope: Literal["private", "crew"] = "private",
) -> dict:
    """Read-only Memory Steward dry run: preview aged-out completed tasks and superseded clutter eligible for cold archiving."""
    return _get_steward().preview(
        completed_ttl_days=completed_ttl_days,
        superseded_grace_days=superseded_grace_days,
        scope=scope,
    )


@mcp.tool
def steward_apply(
    completed_ttl_days: int = 14,
    superseded_grace_days: int = 7,
    record_ids: list[str] | None = None,
    expected_plan_hash: str | None = None,
    scope: Literal["private", "crew"] = "private",
) -> dict:
    """Atomically compact eligible clutter into the encrypted cold checkpoint (non-destructive; reversible with steward_undo)."""
    return _get_steward().apply(
        completed_ttl_days=completed_ttl_days,
        superseded_grace_days=superseded_grace_days,
        record_ids=record_ids,
        expected_plan_hash=expected_plan_hash,
        scope=scope,
    )


@mcp.tool
def steward_undo(
    steward_id: str | None = None,
    scope: Literal["private", "crew"] = "private",
) -> dict:
    """Undo the latest (or specified) Memory Steward compaction run, restoring records to the hot startup vault."""
    return _get_steward().undo(steward_id=steward_id, scope=scope)


@mcp.tool
def crew_resolve(
    bundles: list[dict], effective_at: str | None = None, known_by: str | None = None,
) -> dict:
    """Check submitted Ring 2 bundles and report untrusted conflict IDs. No vault access or writes."""
    return crew_view(bundles, effective_at=effective_at, known_by=known_by)


@mcp.tool
def steward25_preview(bundles: list[dict], completed_before: str) -> dict:
    """Preview Steward 2.5 on submitted crew bundles. Use an ISO timestamp with offset. No model or writes."""
    return sleep_view(bundles, completed_before=completed_before)


@mcp.resource("brain://status")
def resource_status() -> str:
    """Read-only JSON summary of Forever Brain vault health and capacity."""
    return json.dumps(_get_vault().health(), indent=2)


@mcp.resource("brain://recent")
def resource_recent() -> str:
    """Read-only JSON list of the 10 most recent active memory records."""
    return json.dumps(_get_vault().recent(limit=10), indent=2)


@mcp.prompt
def session_handoff(project: str = "general") -> str:
    """Reusable end-of-session prompt to save verified decisions, corrections, and run Memory Steward preview."""
    return (
        f"Before ending this '{project}' session, review what changed:\n"
        "1. Call brain_recall to check if any existing record is now outdated.\n"
        "2. For any changed fact or decision, call brain_correct with the old_record_id, a new_record_id, "
        "exact source attribution, and event_at (when it became true).\n"
        "3. For genuinely new durable decisions or lessons, call brain_remember (use scope='crew' only for "
        "non-secret team-wide decisions, otherwise scope='private').\n"
        "4. Periodically call steward_preview() to keep startup context compact.\n"
        "5. Never store secrets, API keys, or unverified guesses."
    )


register_tools(mcp, _get_vault)


def main() -> None:
    if sys.argv[1:2] == ["quickstart"]:
        from forever_brain_mcp.quickstart import main as quickstart
        raise SystemExit(quickstart(sys.argv[2:]))
    parser = argparse.ArgumentParser(description="Run the Forever Brain FastMCP server.")
    parser.add_argument("--transport", choices=("stdio",), default="stdio")
    parser.parse_args()
    # Skip the optional FastMCP version-check banner for this offline stdio server.
    mcp.run(transport="stdio", show_banner=False)


if __name__ == "__main__":
    main()
