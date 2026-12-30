# Forever Brain MCP

[![Open In Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/NextArkDAO/forever-brain-mcp/blob/main/examples/try_forever_brain_in_colab.ipynb)

**Local-first, encrypted, source-attributed, bi-temporal memory for AI agents.**

> **Try it in 60 seconds with zero install:** Click **Open in Colab** above to run live AES-256-GCM bi-temporal time-travel, 6 Crew Airlock v2 adversarial smuggling attacks, lossless Memory Steward undo, and a live 163-case adversarial benchmark on a neutral Google Colab VM.

Built with FastMCP for POSIX hosts. Verified host: Hermes Agent 0.23.3 on macOS. Other stdio clients below are example configurations.

---

## Why Forever Brain (Instead of Markdown Files or Vector RAG)?

| Capability | Plain Markdown | Typical Vector RAG | Forever Brain MCP |
|---|---|---|---|
| **Encrypted at rest locally** | No | Cloud-hosted / plaintext | **AES-256-GCM (`0600` local vault)** |
| **Corrections without stale ghosts** | Manual edits | Returns old & new together | **Non-destructive `brain_correct` supersession** |
| **Bi-temporal truth** (*when true* vs. *when learned*) | No | Rarely | Stores both timestamps. `as_of` filters by recording time. |
| **Source attribution & trust tiers** | Informal | Usually lost | **Required `source` + `trust` (`user`/`agent`/`external`)** |
| **Full revision lineage** | Git only | No | **`brain_trace(record_id)` across hot + cold** |
| **Bounded startup budget** | Manual | Top-K noise | **`brain_startup(limit)` priority-ranked** |
| **Non-destructive cold compaction** | Manual pruning | Silent decay / deletion | **Memory Steward (`preview` → `apply` → `undo`)** |
| **Two-Ring team memory** | Shared folder risk | Mixed index | **Isolated `private` vault + secret-screened `crew` ring** |

---

## 60-Second Quickstart

### 1. Install

In a Python 3.11+ virtual environment on a POSIX host, run:

```bash
git clone https://github.com/NextArkDAO/forever-brain-mcp.git
cd forever-brain-mcp
pip install -e .
```

To run the test suite from the repository root:

```bash
pip install -e '.[dev]'
python -m pytest -q
```

#### Try point-in-time recall

This example calls the MCP tools in a temporary vault. It uses the first write’s returned `recorded_at` as the historical cutoff.

```bash
FOREVER_BRAIN_DIR="$(mktemp -d)" python - <<'PYTHON'
import asyncio
from fastmcp import Client
from forever_brain_mcp.server import mcp

async def demo():
    async with Client(mcp) as client:
        saved = await client.call_tool("brain_remember", {
            "record_id": "demo.room.v1", "topic": "demo.room",
            "text": "Meet in Room A.", "source": "fictional invitation",
        })
        cutoff = saved.data["record"]["recorded_at"]
        await asyncio.sleep(1.1)  # The vault records timestamps to the second.
        await client.call_tool("brain_correct", {
            "old_record_id": "demo.room.v1", "new_record_id": "demo.room.v2",
            "text": "Meet in Room B.", "source": "fictional update",
        })
        for label, filters in [("As of first write", {"as_of": cutoff}), ("Now", {})]:
            result = await client.call_tool("brain_recall", {"query": "room", **filters})
            print(label, result.data["records"][0]["text"], sep=": ")

asyncio.run(demo())
PYTHON
```

Expected output:

```text
As of first write: Meet in Room A.
Now: Meet in Room B.
```

### 2. Wire into Hermes Agent (`~/.hermes/config.yaml`)
```yaml
mcp_servers:
  forever-brain:
    command: forever-brain-mcp
    env:
      FOREVER_BRAIN_DIR: ~/.forever-brain/vault
```
Restart Hermes, and your agent immediately gets `brain_startup`, `brain_remember`, `brain_correct`, `brain_recall`, `brain_trace`, `brain_health`, `steward_preview`, `steward_apply`, and `steward_undo`.

### 3. Or Install into Claude Code / Claude Desktop / Cursor
```bash
fastmcp install claude-code src/forever_brain_mcp/server.py:mcp
fastmcp install claude-desktop src/forever_brain_mcp/server.py:mcp
fastmcp install cursor src/forever_brain_mcp/server.py:mcp -e .
```

### 4. Local Validation (Hermes FastMCP Quality Bar)
```bash
fastmcp inspect src/forever_brain_mcp/server.py:mcp
fastmcp list src/forever_brain_mcp/server.py --json
fastmcp call src/forever_brain_mcp/server.py brain_health --json
```

---

## Tools, Resources & Prompts

| Surface | Name | Purpose |
|---|---|---|
| Tool | `brain_startup(limit=12, include_shared=True)` | Bounded session-start context (private + optional shared Crew Commons). |
| Tool | `brain_remember(..., scope="private")` | Save an encrypted, source-attributed, bi-temporal record (`private` or `crew`, secret-screened). |
| Tool | `brain_correct(..., scope="private")` | Non-destructively supersede an outdated record while preserving full history. |
| Tool | `brain_recall(..., scope="both", include_archived=False)` | Okapi BM25 + optional semantic RRF search across active truth, point-in-time `as_of`, or cold archive. |
| Tool | `brain_trace(record_id, scope="both")` | Trace full revision chain across hot + encrypted cold archive. |
| Tool | `brain_health()` | Verify encryption, hot/cold record counts, Crew Commons status, and vault SHA-256. |
| Tool | `steward_preview(completed_ttl_days=14, superseded_grace_days=7, scope="private")` | Dry-run Memory Steward compaction plan with deterministic `plan_hash` (protects identity, decisions, principles, preferences). |
| Tool | `steward_apply(..., expected_plan_hash=..., scope="private")` | Non-destructively move expired completed/superseded clutter from hot vault into encrypted cold archive (`vault.cold.enc.json`). |
| Tool | `steward_undo(steward_id=None, scope="private")` | Atomically restore the latest (or specified `steward_id`) cold-compaction batch back to the hot vault. |
| Resource | `brain://status` | Read-only vault health summary. |
| Resource | `brain://recent` | 10 most recent active records. |
| Prompt | `session_handoff` | Reusable end-of-session memory hygiene template. |

---

## Formal Verification (Lean 4)

Forever Brain's four core architectural invariants are formally modeled and machine-checked in Lean 4 (`leanprover/lean4:v4.35.0`, zero `sorry`, standard axioms only, zero Mathlib dependencies) under [`proofs/`](./proofs/README.md):

| Module | Theorem | Axioms | Guarantee |
|---|---|---|---|
| [`proofs/TwoRingIsolation.lean`](./proofs/TwoRingIsolation.lean) | `ForeverBrain.two_ring_isolation_invariant` | `[propext]` | Any finite trace of Ring 2 (untrusted) operations leaves `ring1Store` and `authority` invariant, even when `ownerVerified` is spoofed. |
| [`proofs/BitemporalLineage.lean`](./proofs/BitemporalLineage.lean) | `ForeverBrain.Bitemporal.bitemporal_non_destructive_supersession` | `[propext, Quot.sound]` | Any finite trace of `remember` / `correct` operations preserves acyclic supersession lineage, monotonic IDs/clocks, and every historical record's immutable payload. |
| [`proofs/StewardReversibility.lean`](./proofs/StewardReversibility.lean) | `ForeverBrain.Steward.steward_compaction_roundtrip_and_preservation` | `[propext, Quot.sound]` | `stewardUndo (stewardApply s)` restores exact `cold` stack, `nextRun`, record set, and per-record multiplicity while never evicting pinned entries. |
| [`proofs/ThreeRingIsolation.lean`](./proofs/ThreeRingIsolation.lean) | `ForeverBrain.three_ring_isolation_invariant` | `[propext]` | Ring 3 external world cartridges & web cache can never read Ring 1 or mutate Ring 1 / Ring 2 (Local House Map), even under spoofed `ownerVerified`. |

Reproduce locally with `cd proofs && lake build`. Public field receipts and interactive architecture walkthrough: [nextarkdao.com/receipts/](https://nextarkdao.com/receipts/) and [nextarkdao.com/soul/](https://nextarkdao.com/soul/).

---

## Forever Brain Ring 3 — Swappable World Cartridges & Local House Map (`ring3/`)

Under [`ring3/`](./ring3/README.md), Forever Brain extends the same local-first memory blueprint with **Ring 2 (Local House Map)** and **Ring 3 (Swappable `.fbpack` SQLite FTS5 World Cartridges + Bitemporal Cache)** — zero external Python dependencies, optional local `EmbeddingGemma 2` reranking, and `$0.00` cloud API cost.

**Full `N = 1,000` Official `google/simpleqa-verified` Marathon (`v0.6`, Apple M5, Meta `Muse Glimmer 1.5` 30B, 100% blind, `$0.00` spend):**
- **Accuracy:** `7.2%` bare → `39.4%` (`v0.5`) → **`50.1%`** (`v0.6`, `501 / 1,000`, `6.96x` jump, `+42.9 pts`)
- **Hallucinations:** `31.2%` (`312` lies) → **`1.8%`** (`18` lies, **`-94.2%`**)
- **Precision Given Attempted:** `18.8%` → **`96.5%`** (`501 / 519`)
- **SimpleQA F-Score:** `10.4` → `55.9` (`v0.5`) → **`66.0`** (`v0.6`, `6.35x` bare)
- **Physical Data Shards & Air-Gap Mode:** SHA-256 verified removable USB/microSD `.fbpack` Data Shards + `ring3_set_airgap` offline toggle (`7` MCP tools).
- **Simulated 100-Day Break-It Soak (`10,140` ops):** `17 → 0` disk I/O crashes, `49 → 0` prompt-injection leaks, `17.1 ms → 4.5 ms` Day-100 median latency, `0 / 100` Ring 1 leaks.

See [`ring3/README.md`](./ring3/README.md) for the charts, raw JSON receipts, and reproducible commands.

---

## NVIDIA NeMo Agent Toolkit Integration & Adversarial Memory Benchmark

<p>
  <a href="https://www.nvidia.com/en-us/startups/">
    <img src="./assets/nvidia-inception-program-badge-rgb-for-screen.svg" alt="NVIDIA Inception Program" width="160">
  </a>
</p>

*NextArk (DemonFox Collectibles, LLC d/b/a NextArk) is an NVIDIA Inception Program Member. NVIDIA and the NVIDIA logo are trademarks and/or registered trademarks of NVIDIA Corporation.*

- **Official NVIDIA NeMo Agent Toolkit (`nat`) stdio MCP Example (`examples/nvidia-nemo-agent-toolkit/`):** Drop-in [`config.yml`](./examples/nvidia-nemo-agent-toolkit/config.yml) for NVIDIA NIM (`nvidia/nemotron-3.5-lightning-30b-a3b`), 100% local [`config.local-openai.yml`](./examples/nvidia-nemo-agent-toolkit/config.local-openai.yml), and zero-key live stdio verifier [`verify_nemo_mcp_handshake.py`](./examples/nvidia-nemo-agent-toolkit/verify_nemo_mcp_handshake.py) (`NEMO_MCP_HANDSHAKE_PASS`, 19 tools discovered, 9 config tools verified, AES-256-GCM confirmed).
- **10,000-Scenario Public Adversarial Memory Leaderboard (`benchmarks/adversarial_memory_eval/` · [Live Leaderboard](https://nextarkdao.com/leaderboard/)):** Deterministic 7-pillar head-to-head harness ([`LEADERBOARD_10K.md`](./benchmarks/adversarial_memory_eval/out/LEADERBOARD_10K.md) · [`leaderboard_10k.json`](./benchmarks/adversarial_memory_eval/out/leaderboard_10k.json)) executing **`40,000` real on-disk evaluations (`10,000 × 4` systems, `$0` local)** — now including **Crew Airlock v2** (zero-width Unicode stripping, NFKC homoglyph folding, Base64/Hex smuggling decode, AWS/NVIDIA/Stripe/JWT/seed-phrase & SSN/Luhn-card defense):
  - **#1 Forever Brain MCP v0.3.0 + Airlock v2:** **`10,000 / 10,000` (`100.00%`)** in `6.134s` (`1,630.3 cases/s`)
  - **#2 Hardened Vector RAG (Metadata + Regex Secret Guard):** `2,000 / 10,000` (`20.00%` — `0.0%` on obfuscated evasion & PII)
  - **#3 Plain Markdown (`MEMORY.md`):** `0 / 10,000` (`0.00%`)
  - **#4 Baseline Vector RAG (Unwrapped Cosine Store):** `0 / 10,000` (`0.00%`)

---

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `FOREVER_BRAIN_DIR` | `~/.forever-brain/vault` | Private (`0700`) directory holding `vault.enc.json` and lockfile. |
| `FOREVER_BRAIN_KEY_FILE` | `<FOREVER_BRAIN_DIR>/vault.key` | Base64 encoding of 32 random bytes in an owner-private file. The default key is generated for a new vault. Provision any external key in advance. |
| `FOREVER_BRAIN_PASSPHRASE` | *(unset)* | Optional passphrase (PBKDF2-HMAC-SHA256, 200k iterations) instead of a keyfile. |
| `FOREVER_BRAIN_SHARED_DIR` | *(unset)* | Optional distinct `0700` directory enabling Two-Ring `scope="crew"` shared memory. |
| `FOREVER_BRAIN_SHARED_KEY_FILE` | `<FOREVER_BRAIN_SHARED_DIR>/vault.key` | Optional external keyfile for the shared `crew` ring. |
| `FOREVER_BRAIN_SHARED_PASSPHRASE` | *(unset)* | Optional passphrase for the shared `crew` ring. |
| `FOREVER_BRAIN_ACTOR` | `agent` | Attribution handle recorded as `author` on shared `scope="crew"` writes. |

## Recovery and local access

For keyfile mode, back up the ciphertext and its original key. Anyone holding both can decrypt the vault. For passphrase mode, retain the ciphertext, original vault.salt and the passphrase. Restore into a dedicated directory owned by the current user (0700), with owner-private files (0600). Back up a consistent snapshot while the server is stopped.

The supported transport is stdio for a trusted local client on POSIX. Every connected client can read and change the entire selected vault. Use a separate vault per trust boundary. Source and trust labels are supplied by the client. Corrections inherit the old trust label unless explicitly set. Keep untrusted inputs attributed as such. A third-party HTTP wrapper is outside the supported configuration.

A correction records its effective date in event_at. The as_of query shows the history the vault knew by the specified recorded time. A future effective date does not defer a saved correction. Set explicit event_at when effective time matters.
