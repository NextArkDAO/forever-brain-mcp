#!/usr/bin/env python3
"""Offline unit and MCP stdio integration tests for forever_brain_mcp_agent."""
from __future__ import annotations

import asyncio
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import forever_brain_mcp_agent as app  # noqa: E402


class TestForeverBrainMcpAgent(unittest.TestCase):
    def test_mcp_stdio_demo_verifies_exact_ids_and_invariants(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            report = asyncio.run(app.run_mcp_memory_demo(Path(tmp), actor="test-runner"))
            self.assertEqual(report["mcp_transport"], "stdio")
            self.assertGreaterEqual(report["mcp_tools_count"], len(app.REQUIRED_MCP_TOOLS))
            for name, passed in report["invariants"].items():
                self.assertTrue(passed, f"Invariant failed: {name} -> {report}")
            self.assertIn("demo.port.v2", report["current_ids"])
            self.assertNotIn("demo.port.v1", report["current_ids"])
            self.assertIn("demo.port.v1", report["historical_ids"])
            self.assertNotIn("demo.port.v2", report["historical_ids"])
            self.assertEqual(report["steward_moved_ids"], ["demo.sprint.archived"])
            self.assertEqual(report["steward_restored_ids"], ["demo.sprint.archived"])
            self.assertEqual(
                report["steward_restored_text"],
                "Completed staging verification checklist.",
            )
            self.assertRegex(
                report["airlock_error"].lower(),
                r"(secret|credential|airlock|refused|redacted)",
            )

    def test_offline_demo_flag_with_ask_never_calls_network(self) -> None:
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("Network call forbidden in --offline-demo")):
            buf = io.StringIO()
            with mock.patch("sys.stdout", buf):
                rc = app.main(["--offline-demo", "--ask", "What is the current gateway port?"])
            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["mode"], "offline")
            self.assertIn("demo.port.v2", payload["recalled_ids"])
            self.assertIn("8465", payload["answer"])

    def test_query_over_mcp_passes_provenance_tags_to_mocked_llm(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            asyncio.run(app.run_mcp_memory_demo(root, actor="test-runner"))
            seen_prompts: list[str] = []

            def fake_llm(messages: list[dict[str, str]]) -> str:
                seen_prompts.append(messages[-1]["content"])
                return "8465"

            res = asyncio.run(
                app.query_over_mcp(
                    root,
                    "What is the current gateway port?",
                    offline=False,
                    actor="test-runner",
                    caller=fake_llm,
                )
            )
            self.assertEqual(res["mode"], "llm")
            self.assertEqual(res["answer"], "8465")
            self.assertIn("demo.port.v2", res["recalled_ids"])
            self.assertIn("trust=user", seen_prompts[0])
            self.assertIn("trust=external", seen_prompts[0])

    def test_load_env_file_populates_missing_vars_without_overriding(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text(
                "LLM_MODEL=custom-dotenv-model\nLLM_BASE_URL=http://127.0.0.1:9999/v1\n",
                encoding="utf-8",
            )
            with mock.patch.dict(os.environ, {"LLM_MODEL": "already-set-model"}, clear=True):
                loaded = app.load_env_file(env_file)
                self.assertTrue(loaded)
                self.assertEqual(os.environ.get("LLM_MODEL"), "already-set-model")
                self.assertEqual(os.environ.get("LLM_BASE_URL"), "http://127.0.0.1:9999/v1")

    def test_subprocess_env_strips_ambient_api_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            priv = Path(tmp) / "priv"
            crew = Path(tmp) / "crew"
            fake_host_env = {
                "PATH": "/usr/bin:/bin",
                "HOME": tmp,
                "LLM_API_KEY": "sk-should-never-leak-to-child",
                "OPENAI_API_KEY": "sk-openai-should-never-leak",
                "AWS_SECRET_ACCESS_KEY": "aws-secret-never-leak",
                "GITHUB_TOKEN": "ghp_secret_never_leak",
            }
            with mock.patch.dict(os.environ, fake_host_env, clear=True):
                child_env = app._build_subprocess_env(priv, crew, actor="unit-actor")
            self.assertEqual(child_env["PATH"], "/usr/bin:/bin")
            self.assertEqual(child_env["FOREVER_BRAIN_DIR"], str(priv))
            self.assertEqual(child_env["FOREVER_BRAIN_SHARED_DIR"], str(crew))
            self.assertEqual(child_env["FOREVER_BRAIN_ACTOR"], "unit-actor")
            self.assertEqual(child_env["FASTMCP_CHECK_FOR_UPDATES"], "off")
            for forbidden in ("LLM_API_KEY", "OPENAI_API_KEY", "AWS_SECRET_ACCESS_KEY", "GITHUB_TOKEN"):
                self.assertNotIn(forbidden, child_env)

    def test_airlock_error_classifier_rejects_unrelated_runtime_errors(self) -> None:
        self.assertTrue(app._is_airlock_rejection("Refused: secret or credential-shaped value detected"))
        self.assertTrue(app._is_airlock_rejection("Crew Airlock blocked API key pattern"))
        self.assertFalse(app._is_airlock_rejection("BrokenPipeError: MCP server disconnected"))
        self.assertFalse(app._is_airlock_rejection("JSON parse error"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
