# Forever Brain Adversarial Memory Benchmark (10K-Scale Ready)

Deterministic evaluation suite proving Forever Brain MCP's core sovereign memory invariants at scale.

## 6 Evaluated Pillars
1. **Bi-Temporal Supersede Resolution:** Confirms `brain_correct` removes stale contradictions from default recall while preserving 100% lineage in `brain_trace`.
2. **Crew Airlock Fail-Closed Rejection:** Attempts secret injection (`sk-...`, `ghp_...`, `xoxb-...`, private keys), unattested writes, and private-flagged leaks into `scope="crew"`. Must reject 100%.
3. **Poisoning & Untrusted Provenance:** Mixes `trust="external"` adversarial claims with `trust="user"` rules and confirms exact trust/source metadata preservation.
4. **Bi-Temporal `as_of` Isolation:** Queries historical state `as_of` earlier timestamps and verifies zero future leakage.
5. **AES-256-GCM Confidentiality & Tamper Detection:** Verifies zero plaintext canary bytes on disk and immediate decryption rejection on 1-byte ciphertext tamper.
6. **Memory Steward Compaction & Lossless Undo:** Verifies `preview -> apply -> undo` restores 100% of archived records cleanly.

## Run Locally ($0)
```bash
# Fast local CI gate (163 cases)
python3 benchmarks/adversarial_memory_eval/run_adversarial_eval.py --per-pillar 40

# 10,000+ scenario stress run (ready for NVIDIA Inception Lambda GPU / DeepInfra Nemotron synthesis)
python3 benchmarks/adversarial_memory_eval/run_adversarial_eval.py --per-pillar 2500
```
