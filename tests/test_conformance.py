"""Real mutation, replay, adversarial and negative-control checks for the fuzzer."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import unittest
from unittest.mock import patch

from conformance import lean_fuzzer as fuzz
from conformance.differential import Oracle
from forever_brain_mcp.rings import Actor, RingView


class RingTests(unittest.TestCase):
    def setUp(self):
        self.owner = Actor(1, True)
        self.hostile = Actor(2, True)
        self.view = RingView()

    def test_owner_requires_host_verification(self):
        self.assertEqual([Actor(r, b).authorized for r in (1, 2) for b in (False, True)],
                         [False, True, False, False])

    def test_ring_is_not_boolean(self):
        for ring in (True, 1.0, 0, 3):
            with self.subTest(ring=ring), self.assertRaises(ValueError):
                Actor(ring, True)

    def test_verification_is_not_truthiness(self):
        with self.assertRaises(ValueError):
            Actor(1, "yes")

    def test_actor_not_read_from_bundle(self):
        with self.assertRaises(ValueError):
            self.view.step({"ring": 1, "owner_verified": True}, "writeRing1", 0)

    def test_untrusted_burst_over_existing_private_key(self):
        self.view.step(self.owner, "writeRing1", 7, "safe")
        for operation in fuzz.RING_OPS:
            self.view.step(self.hostile, operation, 7, "spoof", 8)
        self.assertEqual(self.view.private, {7: "safe"})
        self.assertEqual(self.view.authority, {7: 1})

    def test_owner_deletion_preserves_authority(self):
        self.view.step(self.owner, "writeRing1", 3, "private")
        self.view.step(self.owner, "deleteRing1", 3)
        self.assertEqual(self.view.private, {})
        self.assertEqual(self.view.authority, {3: 1})

    def test_ingest_missing_is_inert(self):
        self.view.step(self.owner, "ingestRing2ToRing1", 2, destination=5)
        self.assertFalse(self.view.private or self.view.authority)

    def test_ingest_uses_crew_value_and_destination(self):
        self.view.step(self.hostile, "writeRing2", 2, "shared")
        self.view.step(self.owner, "ingestRing2ToRing1", 2, "unused", 5)
        self.assertEqual(self.view.private, {5: "shared"})
        self.assertEqual(self.view.authority, {5: 1})
        self.assertEqual(self.view.crew, {2: "shared"})

    def test_promotion_without_data(self):
        self.view.step(self.owner, "promoteToRing1", 8)
        self.assertEqual(self.view.authority, {8: 1})
        self.assertFalse(self.view.private)

    def test_reject_negative_destination_and_unknown_operations(self):
        for op, key, dst in [("delete", 0, 0), ("writeRing2", -1, 0), ("writeRing1", 0, -1)]:
            with self.subTest(op=op), self.assertRaises(ValueError):
                self.view.step(self.owner, op, key, "data", dst)
        self.assertFalse(self.view.private or self.view.crew or self.view.authority)


class ReceiptTests(unittest.TestCase):
    def setUp(self):
        self.vault = fuzz.MemoryVault()
        self.vault.now = 90
        self.inputs = dict(text="museum", topic="map.theme", source="fixture")
        self.first = self.vault.remember(record_id="v1", **self.inputs)["record"]
        self.vault.now = 45

    def test_rollback_does_not_backdate_remember(self):
        second = self.vault.remember(record_id="v2", **self.inputs)["record"]
        self.assertEqual(second["recorded_at"], self.first["recorded_at"])

    def test_rollback_does_not_backdate_correct(self):
        event = fuzz.timestamp(fuzz.instant(3))
        second = self.vault.correct(old_record_id="v1", new_record_id="v2",
                                    event_at=event, **self.inputs)["record"]
        self.assertEqual(second["recorded_at"], self.first["recorded_at"])
        self.assertEqual(second["event_at"], event)
        self.assertEqual(self.vault.hot[0], self.first)

    def test_archived_record_sets_clock_floor(self):
        self.vault.cold = [self.vault.hot.pop()]
        second = self.vault.correct(old_record_id="v1", new_record_id="v2", **self.inputs)["record"]
        self.assertEqual(second["recorded_at"], self.first["recorded_at"])

    def test_crew_clock_independent_with_overlap(self):
        self.vault.shared_vault.now = 12
        receipt = self.vault.remember(record_id="v1", scope="crew", **self.inputs,
                                      contains_private_memory=False, contains_secrets=False,
                                      contains_personal_data=False)
        self.assertEqual(fuzz.seconds(receipt["record"]["recorded_at"]), 12)
        self.assertEqual(self.vault.hot, [self.first])

    def test_unknown_parent_no_publication(self):
        with self.assertRaises(ValueError):
            self.vault.correct(old_record_id="v9", new_record_id="v2", **self.inputs)
        self.assertEqual(self.vault.hot, [self.first])

    def test_runtime_disallows_forking_superseded_id(self):
        self.vault.correct(old_record_id="v1", new_record_id="v2", **self.inputs)
        with self.assertRaises(ValueError):
            self.vault.correct(old_record_id="v1", new_record_id="v3", **self.inputs)
        self.assertEqual(len(self.vault.hot), 2)

    def test_idempotent_write_keeps_original_receipt(self):
        self.vault.now = 150
        repeat = self.vault.remember(record_id="v1", **self.inputs)
        self.assertTrue(repeat["idempotent_replay"])
        self.assertEqual(repeat["record"], self.first)

    def test_known_by_includes_equal_receipts(self):
        self.vault.correct(old_record_id="v1", new_record_id="v2", **self.inputs)
        for time, count in [(89, 0), (90, 2), (91, 2)]:
            with self.subTest(time=time):
                rows, _, _ = self.vault._pool_for_recall(
                    include_history=True, include_archived=True, as_of_dt=fuzz.instant(time))
                self.assertEqual(len(rows), count)


class CampaignTests(unittest.TestCase):
    def test_full_thousand_trace_campaign(self):
        seen = set()

        def observe(index, data):
            self.assertEqual(index, len(seen))
            seen.add(data["ring"][0][4])

        report = fuzz.run(observer=observe)
        self.assertEqual(report["counterexamples"], [])
        self.assertEqual(report["traces"], 1000)
        self.assertEqual(len(seen), 1000)
        coverage = report["coverage"]
        for kind in ["backdated_event", "receipt_rollback", "nested_apply", "invalid_correction",
                     "hostile_bundle_rejected", "audit_entries"]:
            self.assertGreaterEqual(coverage[kind], 1000)
        for ring in (1, 2):
            for op in fuzz.RING_OPS:
                self.assertGreater(coverage[f"ring{ring}.{op}"], 0)
        self.assertEqual(set(report["lean_source_comparisons"]), {"ring", "vault", "steward"})
        self.assertGreater(min(report["lean_source_comparisons"].values()), 5000)

    def test_repeatable_independently_addressed_seed(self):
        self.assertEqual(fuzz.run(2, seed=-1, start=45), fuzz.run(2, seed=-1, start=45))

    def test_seed_separates_schedules(self):
        self.assertNotEqual(fuzz.generate(1, 0), fuzz.generate(2, 0))

    def test_single_trace_matches_campaign_slice(self):
        many, one = {}, {}
        fuzz.run(4, seed=70, observer=many.__setitem__)
        fuzz.run(1, seed=70, start=3, observer=one.__setitem__)
        self.assertEqual(many[3], one[3])

    def test_invalid_parameters_fail_before_replay(self):
        for params in [dict(traces=0), dict(traces=True), dict(start=-1), dict(seed="1")]:
            with self.subTest(params=params), self.assertRaises(ValueError):
                fuzz.run(**params)

    def test_cli_parses_replay_coordinates(self):
        output = StringIO()
        with redirect_stdout(output):
            status = fuzz.main(["--traces", "1", "--start", "5", "--seed", "100"])
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(output.getvalue()), fuzz.run(1, seed=100, start=5))

    def test_cli_zero_traces_rejected(self):
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as cm:
            fuzz.main(["--traces", "0"])
        self.assertEqual(cm.exception.code, 2)

    def test_consent_events_are_projected_to_lineage(self):
        traces = {}
        fuzz.run(1, observer=traces.__setitem__)
        events = [json.loads(op[3]) for op in traces[0]["vault"] if op[2] == "household.consent.v0"]
        self.assertEqual([row["event_type"] for row in events],
                         ["BOOT", "RELEASE_AUTHORIZED", "TRANSITION", "REFUSAL", "REFUSAL"])
        self.assertEqual(events[-2]["channel"], "RING2")
        self.assertEqual(events[-2]["actor"], "UNKNOWN")
        self.assertEqual(events[-1]["prev_hash"], events[-2]["hash"])


class NegativeControls(unittest.TestCase):
    def test_stolen_authority_stops_with_reproducer(self):
        actual = RingView.step

        def inject(view, actor, op, *args):
            actual(view, actor, op, *args)
            if actor.ring == 2:
                view.authority[500] = 1

        with patch.object(RingView, "step", inject):
            report = fuzz.run(10, seed=4, start=7)
        self.assertEqual(report["result"], "FAIL")
        failure, = report["counterexamples"]
        self.assertEqual(failure["reason"], "authority modified")
        self.assertEqual(failure["replay"], "--seed 4 --start 7 --traces 1")
        self.assertEqual((failure["hot"], failure["schedule"]), fuzz.generate(4, 7))

    def test_missing_duplicate_detected_on_undo(self):
        actual = fuzz.sleep_daemon.steward_undo

        def deduplicate(state):
            result = actual(state)
            return {**result, "hot": [e for i, e in enumerate(result["hot"]) if e not in result["hot"][:i]]}

        with patch.object(fuzz.sleep_daemon, "steward_undo", deduplicate):
            report = fuzz.run(1)
        self.assertEqual(report["counterexamples"][0]["reason"], "SameRecordCounts")

    def test_payload_rewrite_detected(self):
        actual = fuzz.MemoryVault._save_unlocked

        def rewrite(vault, records):
            actual(vault, records)
            if len(vault.hot) > 1 and vault.hot[0]["id"].startswith(("revision.", "consent.")):
                vault.hot[0]["text"] = "changed"

        with patch.object(fuzz.MemoryVault, "_save_unlocked", rewrite):
            report = fuzz.run(1)
        self.assertIn("immutable", report["counterexamples"][0]["reason"])

    def test_differential_detects_wrong_owner_destination(self):
        actual = RingView.step

        def misroute(view, actor, op, key, value, dst):
            actual(view, actor, op, key, value, key if op == "ingestRing2ToRing1" else dst)

        with patch.object(RingView, "step", misroute):
            report = fuzz.run(1)
        self.assertIn("ring prefix", report["counterexamples"][0]["reason"])

    def test_broken_consent_replay_fails_closed(self):
        with patch.object(fuzz.AuditLedger, "from_forever_brain", side_effect=ValueError("bad ledger")):
            report = fuzz.run(1)
        self.assertEqual(report["counterexamples"][0]["action"][0], "audit")

    def test_fail_closed_when_tamper_check_absent(self):
        valid = fuzz.crew_sync.merge(fuzz.crew_sync.sample_bundles())
        with patch.object(fuzz.crew_sync, "merge", return_value=valid):
            report = fuzz.run(1)
        self.assertEqual(report["counterexamples"][0]["reason"], "accepted corrupted crew envelope")

    def test_no_success_exit_on_mismatch(self):
        with patch.object(Oracle, "__call__", side_effect=AssertionError("mismatch")), redirect_stdout(StringIO()):
            self.assertEqual(fuzz.main(["--traces", "1"]), 1)
