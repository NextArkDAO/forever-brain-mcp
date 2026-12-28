"""One-shot Steward and Lucy rehearsals. All storage is disposable and synthetic."""
import argparse
from collections import Counter
from copy import deepcopy
import fcntl
from itertools import product
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from steward_v25 import sleep_daemon as sleep
from steward_v25.adapters import SOURCES, normalize
from steward_v25.gemma import Gemma, MODEL
from steward_v25.storage import LIMIT, decode, encode, publish, read, sha


OWNER = {"scope": "private", "owner": True}
AT = sleep.REHEARSAL_TIME
PROSE = "Model prose must stay out of executable steps."


def complete():
    return encode({"model": MODEL, "choices": [{"finish_reason": "stop", "message": {
        "role": "assistant", "content": json.dumps({"principle": PROSE})}}]})


def row(i, *, text="Review passed", private=True, **overrides):
    return normalize("lucy", {
        "id": i, "topic": "run", "payload": {"text": text},
        "event_at": f"2026-10-12T01:0{5-i}:00Z", "recorded_at": f"2026-10-12T02:0{i}:00Z",
        "aged": True, "pinned": False, **overrides,
    }, private=private)


class CheckpointKernel(unittest.TestCase):
    def test_all_small_hot_lists_against_stable_filters(self):
        entries = [{"id": i, "data": str(i), "aged": a, "pinned": p}
                   for i, (a, p) in enumerate(product((True, False), repeat=2))]
        for n in range(4):
            for sample in product(entries, repeat=n):
                hot = list(sample)
                state = {"hot": hot, "nextRun": 2, "cold": [{"runId": 1, "archived": entries}]}
                old = deepcopy(state)
                after = sleep.steward_apply(state)
                restored = sleep.steward_undo(after)
                moved = [e for e in hot if e["aged"] and not e["pinned"]]
                kept = [e for e in hot if e["pinned"] or not e["aged"]]
                self.assertEqual(state, old)
                self.assertEqual(after["hot"], kept)
                self.assertEqual(after["cold"][0], {"runId": 2, "archived": moved})
                self.assertEqual(after["nextRun"], 3)
                self.assertEqual(restored["cold"], old["cold"])
                self.assertEqual(restored["nextRun"], old["nextRun"])
                self.assertEqual(restored["hot"], kept + moved)
                self.assertEqual(Counter(map(encode, restored["hot"])), Counter(map(encode, hot)))

    def test_empty_stack_undo_and_empty_partition(self):
        state = {"hot": [], "nextRun": 0, "cold": []}
        self.assertEqual(sleep.steward_undo(state), state)
        self.assertEqual(sleep.steward_undo(sleep.steward_apply(state)), state)

    def test_normalization_of_all_seven_origins_defaults_to_crew(self):
        for origin in SOURCES:
            item = normalize(origin, {"topic": "desk", "payload": {"text": "Reviewed"},
                                     "recorded_at": AT, "event_at": AT})
            self.assertEqual(item["actor"], origin)
            self.assertEqual(item["ring"], "crew")
            self.assertEqual(item["trust_label"], "untrusted")
            self.assertEqual(item["event_at"], "2026-12-13T08:30:00Z")
        self.assertEqual(len(SOURCES), 7)

    def test_lineage_rejects_cross_ring_later_parents_cycles_and_conflicting_ids(self):
        revision = row(2, supersedes=1)
        for rows in ([revision], [revision, row(1, private=False)], [revision, row(1, topic="other")],
                     [revision, row(1, recorded_at=AT)], [row(1), row(1, pinned=True)],
                     [dict(revision, supersedes=2)], [dict(revision, supersedes=3), row(3)]):
            with self.assertRaises(ValueError):
                sleep.make_vault(rows)

    def test_no_coercion_of_flags_or_malformed_time(self):
        for fields in ({"pinned": 0}, {"aged": "true"}, {"event_at": "2026-12-10"},
                       {"recorded_at": "2026-12-11T06:02:00"}, {"id": True},
                       {"payload": {"pinned": "yes"}}):
            with self.assertRaises(ValueError):
                sleep.make_vault([dict(row(1), **fields)])


class Projection(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.vault = self.root / "test.steward.json"
        self.stage = self.root / "awaiting_review"
        self.raw = sleep.fixture()
        publish(self.vault, self.raw)
        gate = patch("steward_v25.gemma._DeadlineSocket", side_effect=AssertionError("no sockets"))
        self.sockets = gate.start()
        self.addCleanup(gate.stop)

    def preview(self, model=None):
        return sleep.preview(self.vault, at=AT, model=model, **OWNER)

    def distill(self, plan):
        return sleep.distill(self.vault, plan, self.stage, owner=True)

    def fixtures(self, *rows):
        self.vault.write_bytes(encode(sleep.make_vault(rows)))

    def flow_rows(self):
        return decode(self.raw)["private"]["hot"][:2]

    def command(self, *argv):
        parser = argparse.ArgumentParser()
        sleep.configure(parser)
        return sleep.run(parser.parse_args(list(map(str, argv))))

    def test_identical_preview_preserves_input_and_directory(self):
        info = self.vault.stat()
        a = self.preview()
        self.assertEqual(a, self.preview())
        self.assertEqual(a["before"], sha(self.raw))
        self.assertEqual(a["candidate_count"], 3)
        self.assertEqual(a["protected_hot_records"], 2)
        self.assertEqual([r["index"] for r in a["candidates"]], [0, 1, 4])
        self.assertFalse(a["destructive_deletion"])
        self.assertEqual(self.vault.stat().st_mtime_ns, info.st_mtime_ns)
        self.assertEqual(read(self.vault), self.raw)
        self.assertEqual(list(self.root.iterdir()), [self.vault])

    def test_in_memory_preview_never_reads_a_path_and_applies_same_gates(self):
        expected = sleep.preview(self.vault, at=AT)
        with patch.object(sleep, "read", side_effect=AssertionError("unexpected read")):
            self.assertEqual(sleep.preview_bytes(self.raw, at=AT), expected)
            with self.assertRaises(ValueError):
                sleep.preview_bytes(self.raw, scope="private")
            with self.assertRaises(ValueError):
                sleep.preview_bytes(self.raw, model=Gemma())
            with self.assertRaises(ValueError):
                sleep.preview(self.vault, scope="private")
            with self.assertRaises(ValueError):
                sleep.preview(self.vault, model=Gemma())
            with self.assertRaises(ValueError):
                sleep.preview_bytes(self.raw.decode())

    def test_out_of_order_event_and_earlier_clock(self):
        items = [row(1), row(2, supersedes=1), row(3, recorded_at=AT, pinned=True)]
        self.fixtures(*items)
        plan = sleep.preview(self.vault, at="2001-01-01T00:00:00Z", **OWNER)
        principle, = plan["lessons"]
        self.assertEqual(principle["event_at"], items[0]["event_at"])
        self.assertEqual(principle["recorded_at"], items[2]["recorded_at"])
        self.assertEqual(principle["id"], 4)
        self.assertEqual(principle["supersedes"], 2)
        sleep.change(self.vault, plan, **OWNER)
        self.assertEqual(decode(read(self.vault))["private"]["cold"][0]["archived"], items[:2])

    def test_structured_and_number_generalization_fallback(self):
        self.fixtures(row(1, text="Run 1 passed"), row(2, text="Run 2 passed"),
                      row(3, payload={"passed": True}), row(4, payload={"passed": True}))
        lessons = self.preview()["lessons"]
        self.assertEqual(len(lessons), 2)
        self.assertTrue(any("[number]" in lesson["principle"] for lesson in lessons))
        self.assertTrue(all(lesson["method"] == "heuristic" for lesson in lessons))

    def test_protected_metadata_overrides_retention_marker(self):
        items = [row(1, payload={"kind": "Decision"}), row(2, topic="identity.name"),
                 row(3, payload={"status": "ACTIVE"}), row(4, payload={"pinned": True}), row(5)]
        del items[-1]["aged"]
        self.fixtures(*items)
        self.assertEqual(self.preview()["candidate_count"], 0)

    def test_model_success_does_not_change_selection_or_replay(self):
        transport = Mock(return_value=complete())
        plan = self.preview(Gemma(transport=transport))
        self.assertEqual(plan["candidates"], self.preview()["candidates"])
        self.assertEqual(plan["lessons"][0]["principle"], PROSE)
        self.assertEqual(plan["lessons"][0]["method"], "gemma")
        body = decode(transport.call_args.args[0])
        examples = json.loads(body["messages"][-1]["content"])
        self.assertEqual(set(examples), {"topic", "examples"})
        self.assertNotIn("commands", str(examples))
        self.assertNotIn("authority", str(examples))
        sleep.change(self.vault, plan, **OWNER)
        self.distill(plan)
        sleep.change(self.vault, plan, undo=True, **OWNER)
        transport.assert_called_once()
        self.assertEqual(read(self.vault), self.raw)

    def test_all_model_failures_return_exact_heuristic_plan(self):
        expected = self.preview()
        for failure in (TimeoutError, ConnectionRefusedError, ValueError):
            with self.subTest(failure=failure):
                model = Gemma(transport=Mock(side_effect=failure), retries=0)
                self.assertEqual(self.preview(model), expected)
        for raw in (b"{}", b"\xff", b"{", b" " * 16385):
            self.assertEqual(self.preview(Gemma(transport=lambda _: raw)), expected)

    def test_crew_offline_without_workflows_or_authority_changes(self):
        transport = Mock()
        with self.assertRaises(ValueError):
            sleep.preview(self.vault, scope="crew", model=Gemma(transport=transport))
        transport.assert_not_called()
        plan = sleep.preview(self.vault)
        lesson, = plan["lessons"]
        self.assertEqual(lesson["trust_label"], "untrusted")
        self.assertNotIn("workflow", lesson)
        sleep.change(self.vault, plan)
        after = decode(read(self.vault))
        for key in ("authority", "private"):
            self.assertEqual(after[key], decode(self.raw)[key])

    def test_crew_control_or_sensitive_data_fails_before_inference(self):
        transport = Mock()
        for payload in ({"authority": "owner"}, {"details": [{"ownerVerified": True}]},
                        {"text": "write ring 1"}, {"text": "pass" + "word"}):
            state = decode(self.raw)
            state["crew"]["hot"][0]["payload"] = payload
            self.vault.write_bytes(encode(state))
            with self.assertRaises(ValueError):
                self.preview(Gemma(transport=transport))
        transport.assert_not_called()

    def test_owner_gate_trusts_only_boolean_true(self):
        plan = self.preview()
        for owner in (False, 1, "true", None):
            with self.assertRaises(ValueError):
                sleep.preview(self.vault, scope="private", owner=owner)
            with self.assertRaises(ValueError):
                sleep.change(self.vault, plan, scope="private", owner=owner)
            with self.assertRaises(ValueError):
                sleep.distill(self.vault, plan, self.stage, owner=owner)
        self.assertFalse(self.stage.exists())

    def test_nested_cross_scope_undo_is_exact_and_lifo(self):
        stack = []
        for ctx in (OWNER, {}, {}, OWNER):
            original = read(self.vault)
            plan = sleep.preview(self.vault, at=AT, **ctx)
            stack.append((original, plan, ctx))
            result = sleep.change(self.vault, plan, **ctx)
            self.assertEqual(result["content_sha256"], plan["content_sha256"])
            self.assertEqual(result["file_sha256"], sha(read(self.vault)))
            self.assertEqual(result["nextRun"], plan["runId"] + 1)
            self.assertEqual((self.root / (".before-" + sha(original))).stat().st_mode & 0o777, 0o600)
        before = read(self.vault)
        with self.assertRaises(ValueError):
            sleep.change(self.vault, stack[0][1], undo=True, **OWNER)
        self.assertEqual(read(self.vault), before)
        for raw, plan, ctx in reversed(stack):
            result = sleep.change(self.vault, plan, undo=True, **ctx)
            self.assertEqual(result["nextRun"], plan["runId"])
            self.assertEqual(read(self.vault), raw)
        self.assertEqual(read(self.vault), self.raw)

    def test_rehashed_selection_changes_refused_before_backup(self):
        for field, value in (("candidates", []), ("scope", "crew"), ("lessons", []),
                             ("destructive_deletion", True), ("runId", 9), ("owner", True)):
            plan = self.preview()
            plan[field] = value
            del plan["plan_hash"]
            plan["plan_hash"] = sha(encode(plan))
            with self.assertRaises(ValueError):
                sleep.change(self.vault, plan, **OWNER)
        self.assertEqual(list(self.root.iterdir()), [self.vault])
        self.assertEqual(read(self.vault), self.raw)

    def test_input_bytes_changed_after_plan(self):
        plan = self.preview()
        self.vault.write_bytes(self.raw + b" ")
        with self.assertRaises(ValueError):
            sleep.change(self.vault, plan, **OWNER)
        self.assertEqual(read(self.vault), self.raw + b" ")

    def test_corrupt_preimage_or_modified_apply_blocks_undo_and_review(self):
        plan = self.preview()
        sleep.change(self.vault, plan, **OWNER)
        for path in (self.vault, self.root / (".before-" + plan["before"])):
            old = read(path)
            path.write_bytes(old + b" ")
            current = read(self.vault)
            with self.assertRaises(ValueError):
                sleep.change(self.vault, plan, undo=True, **OWNER)
            with self.assertRaises(ValueError):
                self.distill(plan)
            self.assertEqual(read(self.vault), current)
            path.write_bytes(old)
        self.assertFalse(self.stage.exists())

    def test_prior_checkpoint_validates_every_evidence_digest(self):
        sleep.change(self.vault, self.preview(), **OWNER)
        state = decode(read(self.vault))
        state["private"]["cold"][0]["lessons"][0]["evidence"][0]["sha256"] = "a" * 64
        self.vault.write_bytes(encode(state))
        with self.assertRaises(ValueError):
            self.preview()

    def test_checkpoint_detects_altered_lesson_or_missing_verified_steps(self):
        sleep.change(self.vault, self.preview(), **OWNER)
        raw = read(self.vault)
        for field in ("principle", "workflow"):
            state = decode(raw)
            lesson = state["private"]["cold"][0]["lessons"][0]
            if field == "principle":
                lesson[field] = "Altered history."
            else:
                del lesson[field]
            self.vault.write_bytes(encode(state))
            with self.assertRaises(ValueError):
                self.preview()

    def test_failed_replace_is_retriable_and_does_not_lose_source(self):
        plan = self.preview()
        with patch("os.replace", side_effect=OSError), self.assertRaises(OSError):
            sleep.change(self.vault, plan, **OWNER)
        self.assertEqual(read(self.vault), self.raw)
        sleep.change(self.vault, plan, **OWNER)
        sleep.change(self.vault, plan, undo=True, **OWNER)
        self.assertEqual(read(self.vault), self.raw)

    def test_busy_directory_preserves_input(self):
        fd = os.open(self.root, os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(BlockingIOError):
                sleep.change(self.vault, self.preview(), **OWNER)
        finally:
            os.close(fd)
        self.assertEqual(list(self.root.iterdir()), [self.vault])

    def test_unsafe_stage_permissions_and_read_only_target_refused(self):
        plan = self.preview()
        self.root.chmod(0o755)
        with self.assertRaises(ValueError):
            sleep.change(self.vault, plan, **OWNER)
        self.root.chmod(0o700)
        self.vault.chmod(0o400)
        with self.assertRaises(ValueError):
            sleep.change(self.vault, plan, **OWNER)
        self.assertEqual(read(self.vault), self.raw)

    def test_ambiguous_json_nonfinite_and_oversize_refused(self):
        for raw in (b'{"x":0,"x":1}', b'{"x":NaN}', b'{"x":1e999}', b"\xff"):
            with self.assertRaises(ValueError):
                decode(raw)
        with self.vault.open("wb") as stream:
            stream.truncate(LIMIT + 1)
        with self.assertRaises(ValueError):
            self.preview()

    def test_wrong_suffix_symlinks_fifo_hardlinks_and_live_paths_refused(self):
        alias = self.root / "alias.steward.json"
        alias.symlink_to(self.vault)
        pipe = self.root / "pipe.steward.json"
        os.mkfifo(pipe)
        for path in (alias, pipe, self.root / "memory.json", self.root / ".hermes" / self.vault.name):
            with self.assertRaises(ValueError):
                sleep.preview(path)
        os.link(self.vault, self.root / "linked")
        with self.assertRaises(ValueError):
            self.preview()

    def test_lucy_draft_is_bounded_and_omits_prose_and_input_logs(self):
        plan = self.preview(Gemma(transport=lambda _: complete()))
        receipt, = self.distill(plan)
        draft = self.stage / receipt["name"] / "SKILL.md"
        data = read(draft)
        self.assertTrue(data.startswith(b"---\nname: lucy-"))
        self.assertNotIn(PROSE.encode(), data)
        self.assertNotIn(b"Rehearsal", data)
        self.assertIn(b"unittest discover", data)
        self.assertIn(b"shasum", data)
        self.assertEqual(len(data), receipt["token_upper_bound"])
        self.assertLessEqual(len(data), 600)
        self.assertTrue(data.isascii())
        self.assertEqual(sha(data), receipt["sha256"])
        self.assertEqual(draft.stat().st_mode & 0o777, 0o600)
        with self.assertRaises(ValueError):
            self.distill(plan)
        self.assertEqual(read(draft), data)
        self.assertEqual(read(self.vault), self.raw)

    def test_myelin_requires_independent_verified_events(self):
        a, b = self.flow_rows()
        for rows in ([a], [a, a], [a, dict(b, event_at=a["event_at"])]):
            self.fixtures(*rows)
            self.assertEqual(self.distill(self.preview()), [])
        for r in (a, b):
            r["payload"]["workflow"]["verified"] = False
        self.fixtures(a, b)
        self.assertEqual(self.distill(self.preview()), [])
        self.assertFalse(self.stage.exists())

    def test_unapproved_or_long_sequences_fail_before_staging(self):
        for actions in (["git status --short\nextra"], ["python3 -V && extra"],
                        ["unapproved"], ["git diff --check"] * 30):
            items = self.flow_rows()
            for item in items:
                item["payload"]["workflow"]["commands"] = actions
            self.fixtures(*items)
            with self.assertRaises(ValueError):
                self.distill(self.preview())
            self.assertFalse(self.stage.exists())

    def test_only_awaiting_review_owner_directory_and_private_plan(self):
        plan = self.preview()
        alias = self.root / "alias"
        alias.symlink_to(self.root)
        for directory in (alias / "awaiting_review", self.root / "skills", self.root / ".claude" / "awaiting_review"):
            with self.assertRaises(ValueError):
                sleep.distill(self.vault, plan, directory, owner=True)
        with self.assertRaises(ValueError):
            self.distill(sleep.preview(self.vault))
        self.stage.mkdir()
        self.stage.chmod(0o755)
        with self.assertRaises(ValueError):
            self.distill(plan)
        self.assertFalse(list(self.root.rglob("SKILL.md")))

    def test_cli_offline_rehearsal_and_fixture_creation(self):
        self.assertEqual(self.command("--dry-run"), self.preview())
        other = self.root / "other.steward.json"
        result = self.command("--write-fixture", other)
        self.assertEqual(result["sha256"], sha(self.raw))
        with self.assertRaises(FileExistsError):
            self.command("--write-fixture", other)
        self.assertEqual(read(other), self.raw)
        self.assertEqual(self.command("--dry-run", "--vault", other)["scope"], "crew")
        self.sockets.assert_not_called()

    def test_cli_full_review_path(self):
        args = ["--vault", self.vault, "--scope", "private", "--owner-approved"]
        plan = self.command("--dry-run", *args, "--at", AT)
        path = self.root / "review.json"
        publish(path, encode(plan))
        args += ["--plan", path]
        self.assertEqual(self.command("--apply", *args)["mode"], "steward_apply")
        self.assertEqual(len(self.command("--distill", *args, "--stage", self.stage)["awaiting_review"]), 1)
        self.assertEqual(self.command("--undo", *args)["mode"], "steward_undo")
        self.assertEqual(read(self.vault), self.raw)

    def test_cli_rejects_conflicting_parameters_before_model_io(self):
        for args in (["--dry-run", "--gemma"], ["--dry-run", "--plan", self.vault],
                     ["--dry-run", "--vault", self.vault, "--gemma"],
                     ["--dry-run", "--timeout", "3"], ["--undo", "--plan", self.vault],
                     ["--apply", "--plan", self.vault, "--vault", self.vault, "--gemma"],
                     ["--distill", "--vault", self.vault, "--plan", self.vault]):
            with self.assertRaises(ValueError):
                self.command(*args)
        self.sockets.assert_not_called()
        self.assertEqual(read(self.vault), self.raw)
