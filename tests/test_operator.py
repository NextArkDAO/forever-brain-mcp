"""Integration tests for the public operator interface and the two MCP adapters."""
from contextlib import redirect_stdout, redirect_stderr
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import fb_cli
from forever_brain_mcp import commons, quickstart
from sync import crew_sync


class CLI(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()

    def invoke(self, *argv, code=0):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            status = fb_cli.main([str(a) for a in argv])
        self.assertEqual(status, code, err.getvalue())
        empty, data = (out, err) if code == 2 else (err, out)
        self.assertEqual(empty.getvalue(), "")
        return json.loads(data.getvalue())

    def test_direct_entry_point_from_other_directory(self):
        output = subprocess.check_output([sys.executable, "-B", str(fb_cli.ROOT / "fb_cli.py"),
                                          "sync", "--preview"], cwd=self.root)
        self.assertTrue(json.loads(output)["synthetic"])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_doctor_is_passive_on_configured_host(self):
        with patch.dict(os.environ, {"FOREVER_BRAIN_DIR": str(self.root/"unopened")}), \
                patch("socket.socket", side_effect=AssertionError("unexpected network probe")):
            result = self.invoke("doctor")
        self.assertEqual(result["forever_brain"], "0.3.0")
        self.assertEqual(result["memory_steward"], "2.5.0")
        self.assertFalse(result["vault_opened"] or result["gemma"]["probed"])
        self.assertFalse(list(self.root.iterdir()))

    def test_manifest_verified_then_tamper_refused(self):
        f = self.root / "sample.txt"
        f.write_bytes(b"ok")
        (self.root/"SHA256SUMS.txt").write_text(sha256(b"ok").hexdigest() + "  sample.txt\n")
        with patch.object(fb_cli, "ROOT", self.root):
            self.assertEqual(self.invoke("doctor")["manifest"]["files"], 1)
            f.write_bytes(b"different")
            self.assertEqual(self.invoke("doctor", code=2)["result"], "REFUSED")

    def test_manifest_rejects_traversal(self):
        (self.root/"SHA256SUMS.txt").write_text("0" * 64 + "  ../file\n")
        with self.assertRaises(ValueError):
            fb_cli._manifest(self.root)

    def test_bench_measures_synthetic_workloads(self):
        result = self.invoke("bench", "--samples", 3, "--traces", 2)
        self.assertEqual(result["conformance"]["traces"], 2)
        self.assertGreater(result["conformance"]["operations"], 0)
        for name in ("sync_preview", "sleep_preview"):
            self.assertGreaterEqual(result[name]["p95_ms"], result[name]["median_ms"])

    def test_bench_invalid_samples_refused(self):
        self.assertEqual(self.invoke("bench", "--samples", 0, code=2)["command"], "bench")

    def test_replay_pins_and_kernel_status(self):
        report = self.invoke("verify-proofs", "--start", 3, "--seed", 100, "--traces", 2)
        self.assertEqual(report["lean_kernel"]["status"], "not_requested")
        self.assertEqual(len(report["proof_sha256"]), 4)
        self.assertEqual(report["known_by_comparisons"], report["lean_source_comparisons"]["vault"])
        self.assertEqual(report["start"], 3)
        self.assertEqual(report["seed"], 100)

    def test_explicit_missing_lean_is_failure(self):
        result = self.invoke("verify-proofs", "--lean", self.root/"lean", "--traces", 1, code=2)
        self.assertEqual(result["result"], "REFUSED")

    def test_failing_campaign_returns_nonzero_status(self):
        with patch.object(fb_cli.lean_fuzzer, "run", return_value={"result": "FAIL"}):
            self.assertEqual(self.invoke("verify-proofs", code=1)["result"], "FAIL")

    def test_no_abbreviated_mutation(self):
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as exc:
            fb_cli.main(["sleep", "--app"])
        self.assertEqual(exc.exception.code, 2)

    def test_rehearsal_is_repeatable(self):
        plan = self.invoke("sleep", "--dry-run")
        self.assertGreater(plan["candidate_count"], 0)
        self.assertEqual(plan, self.invoke("sleep", "--dry-run"))
        self.assertEqual(plan["lessons"][0]["method"], "heuristic")

    def test_private_apply_distill_undo_cli_roundtrip(self):
        vault, plan_file, stage = (self.root/n for n in ("test.steward.json", "plan.json", "awaiting_review"))
        self.invoke("sleep", "--write-fixture", vault)
        before = vault.read_bytes()
        scope = ["--vault", vault, "--scope", "private", "--owner-approved"]
        plan = self.invoke("sleep", "--dry-run", "--at", "2026-12-13T03:30:00-05:00", *scope)
        plan_file.write_text(json.dumps(plan))
        plan_file.chmod(0o600)
        flags = [*scope, "--plan", plan_file]
        self.assertEqual(self.invoke("sleep", "--apply", *flags)["nextRun"], 2)
        self.assertNotEqual(before, vault.read_bytes())
        self.invoke("sleep", "--distill", "--stage", stage, *flags)
        draft, = stage.glob("*/SKILL.md")
        self.assertIn("Awaiting operator review", draft.read_text())
        self.assertLessEqual(len(draft.read_bytes()), 600)
        self.invoke("sleep", "--undo", *flags)
        self.assertEqual(vault.read_bytes(), before)

    def test_private_attestation_cannot_be_replaced_by_plan(self):
        path = self.root / "dry.steward.json"
        self.invoke("sleep", "--write-fixture", path)
        result = self.invoke("sleep", "--dry-run", "--scope", "private", "--vault", path, code=2)
        self.assertEqual(result["command"], "sleep")

    def test_model_cannot_be_requested_on_synthetic_or_crew_input(self):
        path = self.root / "test.steward.json"
        self.invoke("sleep", "--write-fixture", path)
        with patch("socket.socket", side_effect=AssertionError("network attempt")):
            self.invoke("sleep", "--dry-run", "--gemma", code=2)
            self.invoke("sleep", "--dry-run", "--gemma", "--vault", path, code=2)

    def test_sleep_never_initializes_a_projection_under_vault_config(self):
        for key in ("FOREVER_BRAIN_DIR", "FOREVER_BRAIN_SHARED_DIR"):
            with self.subTest(key=key), patch.dict(os.environ, {key: str(self.root)}):
                self.invoke("sleep", "--write-fixture", self.root / "example.steward.json", code=2)
                self.assertEqual(list(self.root.iterdir()), [])

    def test_sync_as_known_before_fork(self):
        report = self.invoke("sync", "--preview", "--known-by", "2026-11-03T10:00:00Z")
        self.assertEqual(report["winners"], {"exhibit.gate": "gate.frost"})
        self.assertEqual(report["conflicts"], {})

    def test_sync_publication_requires_hash_and_fresh_name(self):
        inputs = []
        for bundle in crew_sync.sample_bundles():
            path = self.root / (bundle["seat"] + ".crew.json")
            crew_sync.write_document(path, bundle)
            inputs.append(path)
        target = self.root / "out.crew.json"
        view = self.invoke("sync", "--preview", *inputs)
        flags = ["--output", target, *inputs]
        self.invoke("sync", *flags, code=2)
        self.invoke("sync", "--expected-sha256", "0"*64, *flags, code=2)
        self.assertFalse(target.exists())
        flags += ["--expected-sha256", view["sha256"]]
        self.assertFalse(self.invoke("sync", *flags)["preview"])
        self.assertEqual(crew_sync.read_document(target)["sha256"], view["sha256"])
        self.invoke("sync", *flags, code=2)

    def test_untrusted_file_values_not_echoed(self):
        path = self.root / "marker.crew.json"
        path.write_text('{"operator":"example-sensitive-text"}')
        message = json.dumps(self.invoke("sync", "--preview", path, code=2))
        self.assertNotIn("example-sensitive-text", message)
        self.assertNotIn("marker", message)

    def test_host_profiles_never_include_credentials(self):
        for client in ("claude-desktop", "hermes", "openclaw", "antigravity"):
            with self.subTest(client=client):
                out = quickstart.snippet(client, self.root/"a b", self.root/"v")
                self.assertNotIn("PASSPHRASE", out)
                self.assertIn("FOREVER_BRAIN_DIR", out)
                if client != "hermes":
                    self.assertEqual(json.loads(out)["mcpServers"]["forever-brain"]["args"], [])


class CrewAdapters(unittest.TestCase):
    @staticmethod
    def completed(kind="work"):
        row = dict(crew_sync.sample_bundles()[0]["records"][0], status="completed", kind=kind)
        return [crew_sync.make_bundle("frost", [row], **dict.fromkeys(crew_sync.FLAGS, False))]

    def test_mcp_view_is_independent_of_input_order(self):
        docs = crew_sync.sample_bundles()
        self.assertEqual(commons.crew_view(docs), commons.crew_view(docs[::-1]))

    def test_adapters_do_not_echo_observations(self):
        docs = crew_sync.sample_bundles()
        views = [commons.crew_view(docs), commons.sleep_view(docs, completed_before="2026-12-13T00:00:00Z")]
        for view in views:
            self.assertEqual(view["trust"], "external")
            self.assertNotIn("Gate faces", json.dumps(view))
            self.assertNotIn("authority", view)

    def test_mcp_retention_uses_receipt(self):
        docs = self.completed()
        before = commons.sleep_view(docs, completed_before="2026-11-03T10:00:00Z")
        after = commons.sleep_view(docs, completed_before="2026-11-03T10:00:01Z")
        self.assertEqual(before["candidates"], [])
        self.assertEqual(after["candidates"], ["gate.frost"])

    def test_mcp_protects_decisions(self):
        view = commons.sleep_view(self.completed("decision"), completed_before="2027-01-01T00:00:00Z")
        self.assertEqual(view["protected"], 1)

    def test_damaged_bundle_refused_before_sleep(self):
        docs = self.completed()
        docs[0]["records"][0]["text"] = "altered"
        with self.assertRaises(ValueError):
            commons.sleep_view(docs, completed_before="2027-01-01T00:00:00Z")

    def test_invalid_retention_labels_refused(self):
        for name in ("kind", "status"):
            row = dict(topic="demo", payload={name: ["decision"]},
                       recorded_at="2026-01-01T01:00:00Z", event_at="2026-01-01T00:00:00Z")
            with self.subTest(name=name), self.assertRaises(ValueError):
                commons.normalize("lucy", row)

    def test_unknown_timestamp_offset_refused(self):
        with self.assertRaises(ValueError):
            commons.normalize("lucy", dict(result="test", topic="demo",
                recorded_at="2026-01-01T01:00:00-00:00", event_at="2026-01-01T00:00:00Z"))
