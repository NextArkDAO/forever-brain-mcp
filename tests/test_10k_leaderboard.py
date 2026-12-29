"""Tests for the 10,000-scenario head-to-head adversarial memory leaderboard harness."""
from __future__ import annotations

import importlib.util
from pathlib import Path

HARNESS_PATH = Path(__file__).resolve().parents[1] / "benchmarks" / "adversarial_memory_eval" / "run_10k_leaderboard.py"


def _load_harness():
    spec = importlib.util.spec_from_file_location("run_10k_leaderboard", HARNESS_PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_head_to_head_leaderboard_smoke(tmp_path: Path) -> None:
    mod = _load_harness()
    report = mod.run_leaderboard(scale=0.01)  # 100 scenarios per system = 400 real executions
    assert report["schema"] == "nextark.forever-brain.leaderboard-10k.v1"
    assert report["scenarios_per_system"] == 100
    assert report["total_evaluations_executed"] == 400
    assert len(report["receipt_sha256"]) == 64

    by_kind = {r["kind"]: r for r in report["leaderboard"]}
    fb = by_kind["encrypted_bitemporal_mcp"]
    hrag = by_kind["hardened_vector_rag"]
    rag = by_kind["baseline_vector_rag"]
    md = by_kind["plain_markdown"]

    assert fb["total_passed"] == 100
    assert fb["overall_score"] == 1.0
    assert 0.15 < hrag["overall_score"] < 0.45  # Passes provenance + regex secret subset, fails bitemporal/AEAD/undo
    assert rag["overall_score"] < hrag["overall_score"]
    assert md["overall_score"] < hrag["overall_score"]

    mod.write_outputs(report, tmp_path)
    assert (tmp_path / "leaderboard_10k.json").is_file()
    assert (tmp_path / "LEADERBOARD_10K.md").is_file()
