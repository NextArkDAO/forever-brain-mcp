"""Independent model witnesses and failure modes of the pinned-source evaluator."""
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from conformance.differential import Oracle, PROOFS, PINS, check_kernel, sources


class ModelExamples(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.oracle = Oracle()
        cls.fn = cls.oracle.functions

    def test_proof_pins_cover_all_four_files(self):
        self.assertEqual(set(PINS), {p.name for p in PROOFS.iterdir()})
        self.assertEqual(len(sources()), 3)

    def test_single_byte_drift_refused_before_replay(self):
        with TemporaryDirectory() as d:
            root = shutil.copytree(PROOFS, Path(d) / "proofs")
            for name in PINS:
                with self.subTest(name=name):
                    path = root / name
                    original = path.read_bytes()
                    path.write_bytes(original + b" ")
                    with self.assertRaisesRegex(ValueError, "digest"):
                        Oracle(root)
                    path.write_bytes(original)

    def test_reject_link_even_if_target_bytes_match(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            for name in PINS:
                (root / name).symlink_to(PROOFS / name)
            with self.assertRaisesRegex(ValueError, "unsafe"):
                sources(root)

    def test_kernel_refuses_unprovisioned_shim(self):
        with TemporaryDirectory() as d:
            tool = Path(d) / "bin" / "lean"
            tool.parent.mkdir()
            tool.touch()
            with self.assertRaisesRegex(ValueError, "toolchain"):
                check_kernel(tool)

    def test_total_function_update_outside_sampled_domain(self):
        base = self.fn["emptyBrain"]()["authority"]
        changed = self.fn["updateFn"](base, 9000, "ring1")
        self.assertEqual(base(9000), "ring2")
        self.assertEqual(changed(9000), "ring1")
        self.assertEqual(changed(9001), "ring2")

    def test_all_actor_combinations(self):
        for ring in ("ring1", "ring2"):
            for verified in (False, True):
                result = self.fn["isOwnerAuthorized"]({"ring": ring, "ownerVerified": verified})
                self.assertIs(result, ring == "ring1" and verified)

    def test_disabled_ingest_does_not_elevate(self):
        step = self.fn["step"]
        owner = dict(ring="ring1", ownerVerified=True)
        self.assertEqual(step(owner, ["ingestRing2ToRing1", 1, 2],
                              self.fn["emptyBrain"]())["authority"](2), "ring2")

    def test_ingest_some_empty_value_and_separate_destination(self):
        step = self.fn["step"]
        actor = dict(ring="ring2", ownerVerified=True)
        crew = step(actor, ["writeRing2", 1, ""], self.fn["emptyBrain"]())
        self.assertEqual(crew["ring2Store"](1), "")
        result = step(dict(actor, ring="ring1"), ["ingestRing2ToRing1", 1, 2], crew)
        self.assertEqual(result["ring1Store"](2), "")
        self.assertEqual(result["authority"](2), "ring1")
        self.assertIsNone(result["ring1Store"](1))

    def test_unsupported_constructor_refused(self):
        with self.assertRaisesRegex(ValueError, "non-exhaustive"):
            self.fn["step"](dict(ring="ring1", ownerVerified=True), ["promote"], self.fn["emptyBrain"]())

    def test_known_by_uses_receipt_and_includes_boundary(self):
        step = self.fn["applyOp"]
        original = step(["remember", "map", "A", 450, 4], self.fn["emptyVault"]())
        revised = step(["correct", 0, "map", "B", 2, 1], original)
        self.assertEqual(self.fn["knownBy"](3, revised), [])
        self.assertEqual([r["id"] for r in self.fn["knownBy"](4, revised)], [0])
        self.assertEqual([r["id"] for r in self.fn["knownBy"](5, revised)], [1, 0])
        self.assertEqual(original["records"][0]["status"], "current")
        self.assertEqual(revised["records"][1]["status"], "superseded")
        self.assertEqual(revised["records"][0]["supersedes"], 0)

    def test_bad_parent_is_noop_including_clock(self):
        initial = self.fn["emptyVault"]()
        self.assertEqual(self.fn["applyOp"](["correct", 0, "t", "v", 0, 99], initial), initial)

    def test_steward_duplicate_counts_and_nested_empty(self):
        original = [[1, False, True, "old"], [2, True, True, "pin"], [1, False, True, "old"]]
        trace = dict(ring=[], vault=[], hot=original, steward=["apply", "apply", "undo", "undo", "undo"])
        runs = self.oracle.replay(trace)[2]
        self.assertEqual(runs[0], [2, [original[1]], [[1, [original[0], original[2]]]]])
        self.assertEqual(runs[1][2][0], [2, []])
        self.assertEqual(runs[0], runs[2])
        self.assertEqual(runs[-2], runs[-1])
        self.assertEqual(runs[-1], [1, [original[1], original[0], original[2]], []])

    def test_nat_subtraction_saturates(self):
        state = dict(hot=[], cold=[dict(runId=0, archived=[])], nextRun=0)
        self.assertEqual(self.fn["stewardUndo"](state)["nextRun"], 0)

    def test_missing_stream_cannot_pass(self):
        trace = dict(hot=[], ring=[], vault=[], steward=["undo"], expected=[[], [], []])
        with self.assertRaisesRegex(AssertionError, "step count"):
            self.oracle(12, trace)
        trace["expected"].pop()
        with self.assertRaisesRegex(AssertionError, "projection"):
            self.oracle(12, trace)

    def test_empty_vault_instances_are_isolated(self):
        self.fn["emptyVault"]()["records"].append("unexpected")
        self.assertEqual(self.fn["emptyVault"]()["records"], [])

    def test_bool_and_float_cannot_substitute_for_authority(self):
        trace = dict(hot=[], vault=[], steward=[], ring=[["writeRing1", 1, True, 0, "abc", 0]])
        trace["expected"] = self.oracle.replay(trace)
        for substitute in (True, 1.0):
            trace["expected"][0][0][0][2] = substitute
            with self.assertRaisesRegex(AssertionError, "ring prefix"):
                self.oracle(2, trace)

    def test_wrong_historical_recall_detected(self):
        trace = dict(hot=[], ring=[], steward=[], vault=[["remember", 0, "t", "v", 10, 1]])
        trace["expected"] = self.oracle.replay(trace)
        trace["known_by"] = [[0]]
        with self.assertRaisesRegex(AssertionError, "knownBy prefix"):
            self.oracle(3, trace)
