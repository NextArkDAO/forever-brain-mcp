"""Comprehensive v0.2 tests: Two-Ring isolation, BM25 + Semantic RRF, and Memory Steward v1."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import stat

import pytest
from fastmcp import Client

import forever_brain_mcp.server as server_mod
from forever_brain_mcp import vault as vault_mod
from forever_brain_mcp.steward import MemorySteward
from forever_brain_mcp.vault import ForeverBrainVault


def test_secret_screening_blocks_sensitive_strings(tmp_path: Path) -> None:
    vault = ForeverBrainVault(vault_dir=tmp_path / "vault")
    bad_inputs = [
        "Here is my OpenAI key sk-proj-1234567890abcdefghijklmnop",
        "Slack bot token xoxb-1234567890-abcdefghijkl",
        "-----BEGIN OPENSSH PRIVATE KEY-----",
        "config api_key = 'supersecretvalue12345'",
    ]
    for bad in bad_inputs:
        with pytest.raises(ValueError, match="secret"):
            vault.remember(record_id="leak.1", topic="sec.test", text=bad, source="unit")


def test_bm25_stemming_and_hybrid_semantic_rrf(tmp_path: Path) -> None:
    def fake_local_embedder(query: str, pool: list[dict]) -> dict[str, float]:
        if "pixel screen" in query.lower():
            return {r["id"]: (0.91 if "led matrix" in r["text"].lower() else 0.05) for r in pool}
        return {}

    vault = ForeverBrainVault(
        vault_dir=tmp_path / "vault",
        semantic_ranker=fake_local_embedder,
    )
    vault.remember(
        record_id="hw.display.v1",
        topic="hardware.desk",
        text="LED matrix display uses local Wi-Fi JSON HTTP API.",
        source="audit 2026-11-27",
        kind="fact",
    )
    vault.remember(
        record_id="web.deploy.v1",
        topic="web.deploy",
        text="Configured edge deployment for example.org.",
        source="deploy 2026-11-27",
        kind="work",
    )

    # Stemming match: "deployments" matches "deployment" via BM25 stemmer even without semantic hits
    lex = vault.recall(query="edge deployments")
    assert lex["count"] == 1
    assert lex["records"][0]["id"] == "web.deploy.v1"

    # Pure semantic match via local embedder hook ("pixel screen" -> "LED matrix")
    sem = vault.recall(query="desk pixel screen")
    assert sem["retrieval"] == "hybrid_bm25_semantic"
    assert sem["records"][0]["id"] == "hw.display.v1"
    assert sem["records"][0]["retrieval_match"] in ("semantic", "hybrid")


def test_two_ring_private_isolation_and_crew_commons(tmp_path: Path) -> None:
    shared_dir = tmp_path / "crew_commons"
    agent_a = ForeverBrainVault(
        vault_dir=tmp_path / "agent_a_private",
        shared_vault_dir=shared_dir,
        actor="agent_a",
    )
    agent_b = ForeverBrainVault(
        vault_dir=tmp_path / "agent_b_private",
        shared_vault_dir=shared_dir,
        actor="agent_b",
    )

    agent_a.remember(
        record_id="agent_a.priv.1",
        topic="private.notes",
        text="Agent A private debugging scratch note.",
        source="local session",
        scope="private",
    )
    # Crew writes without explicit sanitization attestation fail closed
    with pytest.raises(ValueError, match="explicit attestations"):
        agent_b.remember(
            record_id="crew.unattested.1",
            topic="decision.release",
            text="Missing attestation flags.",
            source="unit",
            scope="crew",
        )

    agent_b.remember(
        record_id="crew.release.v1",
        topic="decision.release",
        text="Hold off enabling public webhook retries until soak verification completes.",
        source="team decision 2026-11-27",
        kind="decision",
        trust="user",
        scope="crew",
        contains_private_memory=False,
        contains_personal_data=False,
        contains_secrets=False,
    )

    # Crew-only trace MUST NEVER leak a private record even if queried by private ID
    with pytest.raises(ValueError, match="Unknown record_id"):
        agent_a.trace("agent_a.priv.1", scope="crew")

    # Agent B NEVER sees Agent A's private vault
    agent_b_priv_check = agent_b.recall(query="debugging scratch", scope="both")
    assert agent_b_priv_check["count"] == 0

    # Agent A IMMEDIATELY sees Agent B's crew-scoped decision at startup & recall
    agent_a_start = agent_a.startup(limit=10)
    startup_ids = {r["id"] for r in agent_a_start["records"]}
    assert "crew.release.v1" in startup_ids
    assert "agent_a.priv.1" in startup_ids

    crew_only = agent_a.recall(query="webhook retries", scope="crew")
    assert crew_only["count"] == 1
    assert crew_only["records"][0]["author"] == "agent_b"
    assert crew_only["records"][0]["scope"] == "crew"


def test_memory_steward_ttl_cold_encryption_trace_and_undo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    vault_dir = tmp_path / "steward_vault"
    vault = ForeverBrainVault(vault_dir=vault_dir)

    # 1. Old standing preference (60 days old) -> MUST NEVER be compacted!
    monkeypatch.setattr(vault_mod, "utc_now", lambda: "2026-09-25T12:00:00Z")
    vault.remember(
        record_id="pref.visual.v1",
        topic="user.preferences",
        text="Team lead prefers visual progress bars and percentage scorecards.",
        source="user direct",
        kind="preference",
        trust="user",
    )

    # 2. Old completed work receipt (30 days old) -> SHOULD be compacted!
    monkeypatch.setattr(vault_mod, "utc_now", lambda: "2026-10-20T12:00:00Z")
    secret_old_work = "Finished legacy staging migration alpha-bravo-charlie."
    vault.remember(
        record_id="work.old.v1",
        topic="eng.migration",
        text=secret_old_work,
        source="log 2026-10-20",
        kind="work",
        status="completed",
    )

    # 3a. Standing decision chain -> ENTIRE standing chain stays protected in hot vault!
    monkeypatch.setattr(vault_mod, "utc_now", lambda: "2026-11-01T12:00:00Z")
    vault.remember(
        record_id="dec.arch.v1",
        topic="decision.hosting",
        text="Standing decision v1.",
        source="v1",
        kind="decision",
    )
    monkeypatch.setattr(vault_mod, "utc_now", lambda: "2026-11-15T12:00:00Z")
    vault.correct(
        old_record_id="dec.arch.v1",
        new_record_id="dec.arch.v2",
        text="Standing decision v2.",
        source="cutover",
    )

    # 3b. Operational work item superseded >7 days ago -> v1 moves cold, active v2 stays hot!
    monkeypatch.setattr(vault_mod, "utc_now", lambda: "2026-11-01T12:00:00Z")
    vault.remember(
        record_id="host.site.v1",
        topic="infra.hosting",
        text="Staging website check on preview.example.org.",
        source="v1",
        kind="work",
    )
    monkeypatch.setattr(vault_mod, "utc_now", lambda: "2026-11-15T12:00:00Z")
    vault.correct(
        old_record_id="host.site.v1",
        new_record_id="host.site.v2",
        text="Active website soak check on app.example.org with Let's Encrypt HTTPS.",
        source="cutover",
    )

    # Advisory hook simulating external preflight recommendation
    steward = MemorySteward(
        vault,
        advisory_hook=lambda cands: {c["id"]: ["advisory_preflight:safe_to_archive"] for c in cands},
    )

    monkeypatch.setattr(vault_mod, "utc_now", lambda: "2026-11-28T00:00:00Z")
    plan = steward.preview(
        completed_ttl_days=14,
        superseded_grace_days=7,
        reference_time="2026-11-28T00:00:00Z",
    )
    cand_ids = {c["id"] for c in plan["candidates"]}
    assert cand_ids == {"work.old.v1", "host.site.v1"}
    assert "dec.arch.v1" not in cand_ids  # Standing decision predecessor stays protected!
    assert plan["protected_hot_records"] == 4  # pref.visual.v1 + dec.arch.v1 + dec.arch.v2 + host.site.v2
    assert all("advisory_preflight:safe_to_archive" in c["advisory_flags"] for c in plan["candidates"])

    # Wrong plan_hash fails closed
    with pytest.raises(ValueError, match="Plan hash mismatch"):
        steward.apply(reference_time="2026-11-28T00:00:00Z", expected_plan_hash="sha256:bad")

    # Apply compaction
    applied = steward.apply(
        completed_ttl_days=14,
        superseded_grace_days=7,
        reference_time="2026-11-28T00:00:00Z",
        expected_plan_hash=plan["plan_hash"],
    )
    assert applied["applied"] is True
    assert applied["moved_count"] == 2
    assert applied["hot_after"] == 4
    assert applied["cold_after"] == 2

    # Verify cold vault is AES-256-GCM encrypted & 0600 on disk (no plaintext!)
    cold_file = vault_dir / "vault.cold.enc.json"
    assert stat.S_IMODE(cold_file.stat().st_mode) == 0o600
    assert secret_old_work not in cold_file.read_text(encoding="utf-8")

    # Startup now ONLY returns clean active standing truth + active work (no old completed/superseded clutter!)
    st = vault.startup(limit=10)
    assert {r["id"] for r in st["records"]} == {"pref.visual.v1", "dec.arch.v2", "host.site.v2"}

    # Default recall omits cold completed work, but include_archived=True finds it!
    assert vault.recall(query="alpha-bravo-charlie")["count"] == 0
    arch = vault.recall(query="alpha-bravo-charlie", include_archived=True)
    assert arch["count"] == 1
    assert arch["records"][0]["is_archived"] is True

    # Trace STILL walks across cold v1 -> hot v2 seamlessly!
    tr = vault.trace("host.site.v1")
    assert tr["revisions"] == 2
    assert tr["chain"][0]["id"] == "host.site.v1"
    assert tr["chain"][0]["is_archived"] is True
    assert tr["chain"][1]["id"] == "host.site.v2"
    assert tr["chain"][1]["is_current_truth"] is True

    # Undo restores everything cleanly back to hot vault!
    undone = steward.undo(steward_id=applied["steward_id"])
    assert undone["undone"] is True
    assert undone["restored_count"] == 2
    assert undone["cold_after"] == 0
    assert vault.recall(query="alpha-bravo-charlie")["count"] == 1


def test_fastmcp_steward_and_crew_tools_e2e(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FOREVER_BRAIN_DIR", str(tmp_path / "priv"))
    monkeypatch.setenv("FOREVER_BRAIN_SHARED_DIR", str(tmp_path / "shared"))
    monkeypatch.setenv("FOREVER_BRAIN_ACTOR", "agent_primary")
    server_mod._vault_instance = None

    async def _run() -> None:
        async with Client(server_mod.mcp) as client:
            res = await client.call_tool(
                "brain_remember",
                {
                    "record_id": "done.task.1",
                    "topic": "eng.done",
                    "text": "Completed initial DNS check.",
                    "source": "session",
                    "kind": "work",
                    "status": "completed",
                    "scope": "private",
                },
            )
            assert json.loads(res.content[0].text)["saved"] is True

            prev = await client.call_tool("steward_preview", {"completed_ttl_days": 0})
            prev_data = json.loads(prev.content[0].text)
            assert prev_data["candidate_count"] == 1

            app = await client.call_tool(
                "steward_apply",
                {"completed_ttl_days": 0, "expected_plan_hash": prev_data["plan_hash"]},
            )
            assert json.loads(app.content[0].text)["applied"] is True

            un = await client.call_tool("steward_undo", {})
            assert json.loads(un.content[0].text)["undone"] is True

    asyncio.run(_run())
