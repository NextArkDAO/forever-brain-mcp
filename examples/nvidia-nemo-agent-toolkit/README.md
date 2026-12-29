# Forever Brain MCP + NVIDIA NeMo Agent Toolkit

Give any **NVIDIA NeMo Agent Toolkit (`nat`)** workflow encrypted, source-attributed, bi-temporal local memory in minutes, with zero cloud memory lock-in and built-in Memory Steward compaction.

## Why Pair Forever Brain MCP with NeMo Agent Toolkit?
- **Encrypted At Rest (AES-256-GCM):** Your agent's durable decisions, user preferences, and lessons stay in an owner-private `0700` local vault instead of a 30-day cloud chat window.
- **Bi-Temporal Supersede Chains:** Outdated facts are corrected non-destructively via `brain_correct` and audited via `brain_trace`, stopping stale context drift.
- **Formally Verified Invariants:** Core compaction and lineage guarantees are checked with 4 Lean 4 proofs (`forever-brain-mcp v0.3.0`).
- **Zero Extra Infrastructure:** Runs directly over NeMo Agent Toolkit's native `mcp_client` (`transport: stdio`).

## 3-Step Quickstart

### 1. Verify MCP Tool Discovery via `nat` CLI
```bash
nat mcp client tool list --transport stdio --command "uvx" --args "forever-brain-mcp"
```

### 2. Run a Nemotron ReAct Agent with Forever Brain Memory
```bash
export NVIDIA_API_KEY="nvapi-..."
nat run \
  --config_file examples/nvidia-nemo-agent-toolkit/config.yml \
  --input "Call brain_startup, save our decision to use local encrypted memory, then verify with brain_recall."
```

### 3. Want 100% Local Zero-Cloud Execution?
Use [config.local-openai.yml](./config.local-openai.yml) pointed at your local TensorRT-LLM, vLLM, Ollama, or MLX server.

## Offline Verification (No API Key Required)
Run the included live stdio MCP handshake test to validate `config.yml` and exercise every included Forever Brain tool against an isolated temporary vault:

```bash
python3 examples/nvidia-nemo-agent-toolkit/verify_nemo_mcp_handshake.py
```

---
*Built by NextArk (DemonFox Collectibles, LLC d/b/a NextArk), an NVIDIA Inception member. NVIDIA and NeMo are trademarks and/or registered trademarks of NVIDIA Corporation.*
