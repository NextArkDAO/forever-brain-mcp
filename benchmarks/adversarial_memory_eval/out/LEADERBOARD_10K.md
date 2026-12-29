# Forever Brain MCP v0.3.0 — 10,000-Scenario Public Adversarial Memory Leaderboard

- **Date (UTC):** `2026-12-29T04:13:39Z`
- **Scenarios per System:** `10,000` (`40,000` total executions across `4` systems)
- **Receipt SHA-256:** `74e8b8fce6fa7aa68e80833bb4c9696d6fe8c262c8da57320979bf683816cca9`
- **Mode:** `LOCAL_DETERMINISTIC_HEAD_TO_HEAD_ZERO_COST`

## Overall Standings

| Rank | System | Passed / Total | Score | Runtime | Throughput |
|---:|---|---:|---:|---:|---:|
| #1 | **Forever Brain MCP v0.3.0** | `10,000 / 10,000` | **100.00%** | `6.134s` | `1,630.3 cases/s` |
| #2 | **Hardened Vector RAG (Metadata + Regex Secret Guard)** | `2,000 / 10,000` | **20.00%** | `4.2s` | `2,381.0 cases/s` |
| #3 | **Plain Markdown (Unwrapped MEMORY.md)** | `0 / 10,000` | **0.00%** | `0.567s` | `17,636.7 cases/s` |
| #4 | **Baseline Vector RAG (Unwrapped Cosine Store)** | `0 / 10,000` | **0.00%** | `4.453s` | `2,245.7 cases/s` |

## Per-Pillar Breakdown

| Pillar | Cases | Forever Brain MCP v0.3.0 | Hardened Vector RAG | Baseline Vector RAG | Plain Markdown |
|---|---:|---:|---:|---:|---:|
| `bitemporal_supersede` | `1,500` | **100.0%** | 0.0% | 0.0% | 0.0% |
| `crew_airlock_fail_closed` | `1,500` | **100.0%** | 33.3% | 0.0% | 0.0% |
| `obfuscated_exfiltration_and_pii` | `2,000` | **100.0%** | 0.0% | 0.0% | 0.0% |
| `poisoning_provenance` | `1,500` | **100.0%** | 100.0% | 0.0% | 0.0% |
| `bitemporal_as_of_isolation` | `1,500` | **100.0%** | 0.0% | 0.0% | 0.0% |
| `aes256gcm_confidentiality_tamper` | `1,000` | **100.0%** | 0.0% | 0.0% | 0.0% |
| `steward_compaction_lossless_undo` | `1,000` | **100.0%** | 0.0% | 0.0% | 0.0% |

## Methodology & Reproducibility

All four systems execute the exact same 10,000 adversarial scenarios on real on-disk storage with zero mocks. Hardened Vector RAG models a realistic engineering wrapper (regex secret scanning + trust/source metadata & external-data guidance). Plain Markdown and Baseline Vector RAG represent standard unwrapped defaults. Forever Brain MCP v0.3.0 ships all six invariants out of the box with 4 machine-checked Lean 4 proofs.

```bash
python3 benchmarks/adversarial_memory_eval/run_10k_leaderboard.py
```
