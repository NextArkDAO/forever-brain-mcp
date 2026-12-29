#!/usr/bin/env python3
"""Verify NVIDIA NeMo Agent Toolkit config.yml + live Forever Brain MCP stdio handshake.

Tests the exact stdio MCP contract used by NVIDIA NeMo Agent Toolkit (`_type: mcp_client`,
`transport: stdio`) inside an isolated 0700 temporary vault (never touches live user vaults).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from typing import Any

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent
CONFIG_YML = HERE / "config.yml"


def _parse_included_tools(cfg_text: str) -> list[str]:
    """Minimal zero-dependency parser for the `include:` tool list in config.yml."""
    assert "_type: mcp_client" in cfg_text, "Missing _type: mcp_client in config.yml"
    assert "transport: stdio" in cfg_text, "Missing transport: stdio in config.yml"
    assert "forever-brain-mcp" in cfg_text, "Missing forever-brain-mcp in config.yml"
    tools: list[str] = []
    in_include = False
    for raw in cfg_text.splitlines():
        line = raw.rstrip()
        if line.strip() == "include:":
            in_include = True
            continue
        if in_include:
            s = line.strip()
            if s.startswith("- "):
                tools.append(s[2:].strip())
            elif s and not s.startswith("#"):
                break
    assert tools, "No tools listed under include: in config.yml"
    return tools


def _rpc(proc: subprocess.Popen[str], req_id: int | None, method: str, params: dict[str, Any] | None = None) -> dict[str, Any] | None:
    msg: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
    if req_id is not None:
        msg["id"] = req_id
    if params is not None:
        msg["params"] = params
    assert proc.stdin is not None and proc.stdout is not None
    proc.stdin.write(json.dumps(msg) + "\n")
    proc.stdin.flush()
    if req_id is None:
        return None
    while True:
        line = proc.stdout.readline()
        if not line:
            stderr = proc.stderr.read() if proc.stderr else ""
            raise RuntimeError(f"MCP server closed stdout unexpectedly. stderr={stderr}")
        line = line.strip()
        if not line:
            continue
        resp = json.loads(line)
        if resp.get("id") == req_id:
            if "error" in resp:
                raise RuntimeError(f"MCP RPC error on {method}: {resp['error']}")
            return resp["result"]


def _extract_tool_json(result: dict[str, Any]) -> dict[str, Any]:
    if "structuredContent" in result and isinstance(result["structuredContent"], dict):
        return result["structuredContent"]
    for item in result.get("content", []):
        if item.get("type") == "text":
            return json.loads(item["text"])
    raise RuntimeError(f"Unexpected MCP tool result: {result}")


def main() -> int:
    expected_tools = _parse_included_tools(CONFIG_YML.read_text(encoding="utf-8"))
    tmp_root = Path(tempfile.mkdtemp(prefix="fb_nemo_verify_"))
    vault_dir = tmp_root / "vault"
    vault_dir.mkdir(mode=0o700)

    env = os.environ.copy()
    env["FOREVER_BRAIN_DIR"] = str(vault_dir)
    env["FOREVER_BRAIN_ACTOR"] = "nemo-agent"
    env["FASTMCP_CHECK_FOR_UPDATES"] = "off"
    env["PYTHONPATH"] = str(REPO_ROOT / "src") + (":" + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")

    proc = subprocess.Popen(
        [sys.executable, "-m", "forever_brain_mcp.server", "--transport", "stdio"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    try:
        init_res = _rpc(
            proc,
            1,
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "nvidia-nemo-agent-toolkit-verifier", "version": "1.0.0"},
            },
        )
        assert init_res and "serverInfo" in init_res
        _rpc(proc, None, "notifications/initialized", {})

        tools_res = _rpc(proc, 2, "tools/list", {})
        assert tools_res is not None
        discovered = {t["name"] for t in tools_res["tools"]}
        missing = [t for t in expected_tools if t not in discovered]
        assert not missing, f"Tools in config.yml missing from MCP server: {missing}"

        # 1. brain_startup
        r_start = _extract_tool_json(_rpc(proc, 3, "tools/call", {"name": "brain_startup", "arguments": {"limit": 5}}) or {})
        assert r_start.get("records") == []

        # 2. brain_remember
        r_mem = _extract_tool_json(
            _rpc(
                proc,
                4,
                "tools/call",
                {
                    "name": "brain_remember",
                    "arguments": {
                        "record_id": "nemo.decision.v1",
                        "topic": "nemo-agent-memory",
                        "text": "NVIDIA NeMo Agent Toolkit uses Forever Brain MCP for encrypted local recall.",
                        "source": "verify_nemo_mcp_handshake.py",
                        "kind": "decision",
                        "trust": "user",
                        "event_at": "2026-12-28T15:00:00Z",
                    },
                },
            )
            or {}
        )
        assert r_mem.get("saved") is True

        # 3. brain_correct (bi-temporal supersede)
        r_cor = _extract_tool_json(
            _rpc(
                proc,
                5,
                "tools/call",
                {
                    "name": "brain_correct",
                    "arguments": {
                        "old_record_id": "nemo.decision.v1",
                        "new_record_id": "nemo.decision.v2",
                        "text": "NVIDIA NeMo Agent Toolkit uses Forever Brain MCP v0.3.0 with Lean 4 proofs and Steward v2.5.",
                        "source": "verify_nemo_mcp_handshake.py",
                        "event_at": "2026-12-28T15:30:00Z",
                    },
                },
            )
            or {}
        )
        assert r_cor.get("corrected") is True

        # 4. brain_recall (must return v2, NOT superseded v1)
        r_rec = _extract_tool_json(
            _rpc(proc, 6, "tools/call", {"name": "brain_recall", "arguments": {"query": "NeMo Agent Toolkit Lean 4"}}) or {}
        )
        ids = [rec["id"] for rec in r_rec.get("records", [])]
        assert ids == ["nemo.decision.v2"], f"Expected only nemo.decision.v2, got {ids}"

        # 5. brain_trace (must preserve full lineage v1 -> v2)
        r_tr = _extract_tool_json(
            _rpc(proc, 7, "tools/call", {"name": "brain_trace", "arguments": {"record_id": "nemo.decision.v2"}}) or {}
        )
        chain_ids = [rec["id"] for rec in r_tr.get("chain", [])]
        assert chain_ids == ["nemo.decision.v1", "nemo.decision.v2"], f"Unexpected lineage chain: {chain_ids}"

        # 6. steward_preview + brain_health
        r_st = _extract_tool_json(_rpc(proc, 8, "tools/call", {"name": "steward_preview", "arguments": {}}) or {})
        assert "candidate_count" in r_st
        r_hl = _extract_tool_json(_rpc(proc, 9, "tools/call", {"name": "brain_health", "arguments": {}}) or {})
        assert r_hl.get("encryption") == "AES-256-GCM" and r_hl.get("status") == "ok"

        summary = {
            "status": "NEMO_MCP_HANDSHAKE_PASS",
            "server_name": init_res["serverInfo"]["name"],
            "discovered_tools_total": len(discovered),
            "config_included_tools_verified": len(expected_tools),
            "recall_active_ids": ids,
            "trace_lineage_ids": chain_ids,
            "vault_encryption": r_hl.get("encryption"),
        }
        print(json.dumps(summary, indent=2))
        return 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
        shutil.rmtree(tmp_root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
