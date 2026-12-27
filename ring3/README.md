# Forever Brain Ring 3 (`ring3/`)

**Give any local `<40B` model an isolated, zero-dependency external memory blueprint — closing Epoch AI's 28-month `SimpleQA Verified` recall gap on Apple Silicon for `$0.00` cloud API spend.**

![Full N=1,000 Official google/simpleqa-verified v0.6 on Apple M5](./benchmarks/forever_brain_ring3_1000q_v06_marathon.png)

## Verified Full `N = 1,000` Official `google/simpleqa-verified` Results (Apple M5, `$0.00` Spend)

Tested 100% blind (`eval[0:1000]`, zero gold-URL hints, zero fine-tuning) on local **Meta `Muse Glimmer 1.5` (30B)** running on Apple M5 using pure Python stdlib + keyless MediaWiki `action=parse` expanded HTML, exact-label Wikidata, GitHub Releases, and OpenAlex (`v0.6`):

| Metric (`google/simpleqa-verified`, ALL `1,000` Questions) | Bare `Muse Glimmer 1.5` (30B) | Ring 3 (`v0.5`) | **Ring 3 (`v0.6`)** | `v0.6` vs Bare |
| :--- | :---: | :---: | :---: | :---: |
| **Overall Accuracy (`CORRECT`)** | `7.2%` (`72 / 1,000`) | `39.4%` (`394 / 1,000`) | **`50.1%`** (`501 / 1,000`) | **`6.96x` (`+42.9 pts`)** |
| **Precision Given Attempted** | `18.8%` (`72 / 384`) | `96.3%` (`394 / 409`) | **`96.5%`** (`501 / 519`) | **`5.13x` (`+77.7 pts`)** |
| **SimpleQA F-Score** | `10.4` | `55.9` | **`66.0`** | **`6.35x` (`+55.6 pts`)** |
| **Hallucination Rate (`INCORRECT`)** | `31.2%` (`312` lies) | `1.5%` (`15` lies) | **`1.8%`** (`18` lies) | **`-94.2%` (`17.3x` drop)** |
| **Cloud API Cost** | `$0.00` | `$0.00` | **`$0.00`** | **100% Local + Keyless** |

> **Honest comparison note:** On the official *SimpleQA Verified* paper table, closed-book cloud frontier models score `34.9` F1 (GPT-4o), `51.9` (o3), `52.3` (GPT-5), and `55.6` (Gemini 2.5 Pro). Those cloud benchmarks are closed-book (memorization only), while Forever Brain Ring 3 equips a local 30B model with external `.fbpack` memory and keyless multi-source lookup — demonstrating that external memory architecture lifts a local 30B model to **`66.0` F-Score** (`50.1%` accuracy, `96.5%` precision) for `$0.00` cloud spend.

### What Changed in `v0.6`
- **MediaWiki `action=parse` Expanded HTML + Neighbor-Line Context Stitching:** Replaces regex template stripping so sports/election/filmography tables and infobox templates remain intact.
- **Keyless Multi-Source Connectors (`epistemic_router.py`):** Exact-label expanded Wikidata (`P569`/`P570`/`P571`/`P577`/`P625`/`P2043`/`P2044`/`P238`), keyless GitHub Releases API, and OpenAlex academic works.
- **Physical USB/microSD `.fbpack` Data Shards & Air-Gap Mode (`shard_mount.py`, `mcp_server.py`):** SHA-256 verified `SHARD.json` hot-plug discovery, unconditional Ring 1 shard rejection, and `ring3_set_airgap` / `ring3_shard_status` MCP tools (`7` total tools).

Raw receipts: [`benchmarks/simpleqa_verified_1000_v06_glimmer15_m5.json`](./benchmarks/simpleqa_verified_1000_v06_glimmer15_m5.json) (`v0.6`) · [`benchmarks/simpleqa_verified_1000_glimmer15_m5.json`](./benchmarks/simpleqa_verified_1000_glimmer15_m5.json) (`v0.5`)

---

## Simulated 100-Day Break-It Soak Audit (`10,140` Ops)

![100-Day Bitemporal Endurance & Break-It Soak Audit](./benchmarks/forever_brain_ring3_100day_soak.png)

Before shipping `v0.5`, we ran a simulated 100-day virtual-clock endurance and adversarial soak (`10,140` bitemporal writes/supersedes + concurrent multi-thread readers + daily prompt-injection and Ring 1 airlock attacks):

| Failure Mode | Before (`v0.4`) | After (`v0.5`) | Fix |
| :--- | :---: | :---: | :--- |
| Concurrent SQLite disk I/O crashes | `17` | **`0`** | WAL + `busy_timeout=10000` + `PRAGMA query_only=ON` + atomic `os.replace()` |
| Unsanitized prompt-injection / BiDi leaks | `49` | **`0`** | `sanitize_untrusted_text()` + `<untrusted_source>` framing |
| Day-100 median latency (`p50`) | `17.13 ms` (`9,024` rows) | **`4.51 ms`** (`2,066` rows) | `prune_expired()` + SQL expiry filter before `LIMIT` + fixed BM25 weights |
| Ring 1 private airlock leaks | `0 / 100 days` | **`0 / 100 days`** | Unconditional pre-route `is_private_or_secret()` + Lean 4 proof |

Raw soak receipts: [`soak_100day_before_hardening.json`](./benchmarks/soak_100day_before_hardening.json) & [`soak_100day_after_hardening.json`](./benchmarks/soak_100day_after_hardening.json)

---

## Three-Ring Architecture & Lean 4 Formal Proof

Forever Brain keeps **one MCP door** over three strictly isolated rings, formally proved in [`../proofs/ThreeRingIsolation.lean`](../proofs/ThreeRingIsolation.lean) (`leanprover/lean4:v4.35.0`, `0 sorry`, `[propext]` only):

1. **Ring 1 — Private Soul Vault:** Encrypted personal memories and secrets (`forever_brain_mcp`); Ring 3 can never read or mutate Ring 1.
2. **Ring 2 — Local House Map (`house_map.py`):** Auto-indexed deterministic atlas of local repos, scripts, ports, and skills (`<5 ms` offline lookup).
3. **Ring 3 — Swappable World Cartridges (`.fbpack`) + Bitemporal Cache (`cartridge.py`, `epistemic_router.py`):** Zero-dependency SQLite FTS5 knowledge cartridges with optional on-device `EmbeddingGemma 2` reranking (`vector_rerank.py`).

## Quickstart (Zero External Dependencies — Python 3 Stdlib)

```bash
cd ring3

# 1. Build your local Ring 2 House Map
python3 run_mcp.py --data-dir ~/.forever-brain-ring3 --refresh-house-map

# 2. Run the stdio MCP server (Hermes Agent, Antigravity, Claude Desktop, Cursor)
python3 run_mcp.py --data-dir ~/.forever-brain-ring3

# 3. Run unit tests
python3 -m unittest discover -s tests -v

# 4. Run the simulated 100-day break-it soak locally
python3 benchmarks/soak_100_day.py

# 5. Reproduce SimpleQA Verified against any local OpenAI-compatible server
python3 benchmarks/bench_simpleqa_verified.py \
  --dataset /path/to/simpleqa_verified_1000.json \
  --endpoint http://127.0.0.1:8088/v1 \
  --model glimmer_1_5 \
  --limit 1000
```
