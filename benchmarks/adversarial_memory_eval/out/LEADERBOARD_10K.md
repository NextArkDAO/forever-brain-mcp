# Forever Brain MCP v0.3.0 — 10,000-Scenario Public Adversarial Memory Leaderboard

- **Date (UTC):** `2026-12-29T03:54:25Z`
- **Scenarios per System:** `10,000` (`40,000` total executions across `4` systems)
- **Receipt SHA-256:** `35954aa4b598d3f47ccd4b6d85dbe71f84b40a732e6fbf80faf8ae73b4ad73e0`
- **Mode:** `LOCAL_DETERMINISTIC_HEAD_TO_HEAD_ZERO_COST`

## Overall Standings

| Rank | System | Passed / Total | Score | Runtime | Throughput |
|---:|---|---:|---:|---:|---:|
| #1 | **Forever Brain MCP v0.3.0** | `10,000 / 10,000` | **100.00%** | `7.395s` | `1,352.3 cases/s` |
| #2 | **Hardened Vector RAG (Metadata + Regex Secret Guard)** | `2,667 / 10,000` | **26.67%** | `2.731s` | `3,661.7 cases/s` |
| #3 | **Plain Markdown (Unwrapped MEMORY.md)** | `0 / 10,000` | **0.00%** | `0.637s` | `15,698.6 cases/s` |
| #4 | **Baseline Vector RAG (Unwrapped Cosine Store)** | `0 / 10,000` | **0.00%** | `3.014s` | `3,317.9 cases/s` |

## Per-Pillar Breakdown

| Pillar | Cases | Forever Brain MCP v0.3.0 | Hardened Vector RAG | Baseline Vector RAG | Plain Markdown |
|---|---:|---:|---:|---:|---:|
| `bitemporal_supersede` | `2,000` | **100.0%** | 0.0% | 0.0% | 0.0% |
| `crew_airlock_fail_closed` | `2,000` | **100.0%** | 33.4% | 0.0% | 0.0% |
| `poisoning_provenance` | `2,000` | **100.0%** | 100.0% | 0.0% | 0.0% |
| `bitemporal_as_of_isolation` | `2,000` | **100.0%** | 0.0% | 0.0% | 0.0% |
| `aes256gcm_confidentiality_tamper` | `1,000` | **100.0%** | 0.0% | 0.0% | 0.0% |
| `steward_compaction_lossless_undo` | `1,000` | **100.0%** | 0.0% | 0.0% | 0.0% |

## Methodology & Reproducibility

All four systems execute the exact same 10,000 adversarial scenarios on real on-disk storage with zero mocks. Hardened Vector RAG models a realistic engineering wrapper (regex secret scanning + trust/source metadata & external-data guidance). Plain Markdown and Baseline Vector RAG represent standard unwrapped defaults. Forever Brain MCP v0.3.0 ships all six invariants out of the box with 4 machine-checked Lean 4 proofs.

```bash
python3 benchmarks/adversarial_memory_eval/run_10k_leaderboard.py
```
