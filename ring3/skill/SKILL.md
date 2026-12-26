---
name: forever-brain-ring3
description: Deterministic Ring 2 House Map (where local NextArk files, tools, repos, and services live) and Ring 3 World Recall Cartridges with bitemporal caching and epistemic abstention. Use before guessing any local file path, port, or obscure world fact.
---

# Forever Brain Ring 2 House Map & Ring 3 World Recall

This skill eliminates two failure modes in local `<40B` models (such as `Muse Glimmer 1.5` on M5):
1. **Forgetting where local NextArk files, scripts, ports, and repos live** (Ring 2 House Map).
2. **Bluffing obscure or recent world facts from compressed weights** (Ring 3 World Cartridges + Epistemic Gate).

## Mandatory Safety & Isolation Rules
- **Three-Ring Isolation (Lean 4 Verified):** Ring 3 world cartridges and external lookups may **never** read or write Ring 1 private memory, credentials, or personal secrets.
- **Never guess paths or facts:** If a user asks where a local script, repo, or service lives, call `house_map_lookup` first.
- **Abstain over hallucination:** If `ring3_recall_or_resolve` returns `decision: "abstain"`, explicitly tell the user the fact could not be verified instead of guessing from model weights.

## Tool Routing
1. **Local paths, ports, repos, scripts, or NextArk fleet topology:**
   - Call MCP tool `house_map_lookup(query="<what you are looking for>")`.
   - To refresh the local index after new projects or services are added, call `house_map_refresh()`.
2. **World facts, historical dates, science/engineering specs, or recent events:**
   - Call MCP tool `ring3_recall_or_resolve(query="<question>", allow_live_fetch=true)`.
   - Read the returned `grounding_block` and cite the verified `source_url` in your answer.
3. **Private Ring 1 memory (personal notes, secrets, identity):**
   - Keep strictly inside local Ring 1 Forever Brain tools; `ring3_recall_or_resolve` automatically blocks external fetches on private queries (`airlock_local_only`).
4. **Inspect mounted offline cartridges:**
   - Call `cartridge_status()` to see all loaded `.fbpack` files and record counts.
