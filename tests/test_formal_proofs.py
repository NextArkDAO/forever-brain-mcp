import hashlib
from pathlib import Path
import re

REPO_ROOT = Path(__file__).resolve().parent.parent
PROOFS_DIR = REPO_ROOT / "proofs"

EXPECTED_PROOFS = {
    "TwoRingIsolation.lean": (
        "c6136db2cb6147aaafa177457300d452219227da0bfe06da9d7d801be43bb882",
        "theorem two_ring_isolation_invariant",
    ),
    "BitemporalLineage.lean": (
        "a705482cc0b691912a3f46b21118b082d4bf964f249b688d78c96b0dae27ae33",
        "theorem bitemporal_non_destructive_supersession",
    ),
    "StewardReversibility.lean": (
        "c86624220d170a54bb47d61d245ea866c97cba3eedd4fa85b1bf686f21190685",
        "theorem steward_compaction_roundtrip_and_preservation",
    ),
    "ThreeRingIsolation.lean": (
        "461915dbb3862e00b04e6d88784ba6ae99b779e5fde3d5bdf6d420cdf2c15566",
        "theorem three_ring_isolation_invariant",
    ),
    "ProudotterCapSafety.lean": (
        "4f28e88e99d1e9261ba051ee6489b05370c0c3a9dbcd39f913505374ab9b09ef",
        "theorem proudotter_cap_and_tap_safety_invariant",
    ),
    "WalkingIPAirlock.lean": (
        "8dea8d45984c1c425dc5ec4e3b6e85cdfd0aaab7af1c4268e64f9d0675f0ddc7",
        "theorem walking_ip_airlock_safety_invariant",
    ),
    "MicroduckNoGoSafety.lean": (
        "003b14d0af4d25ac96bcc9c302c84f0868d77d3a45be3e19de136f71267584ba",
        "theorem microduck_nogo_geofence_safety_invariant",
    ),
}

FORBIDDEN_PROOF_TOKENS = re.compile(r"\b(sorry|admit|axiom)\b")
PRIVATE_LEAK_PATTERNS = [
    re.compile(r"/Users/[A-Za-z0-9._-]+"),
    re.compile(r"/home/[A-Za-z0-9._-]+"),
    re.compile(r"\b192\.168\.\d{1,3}\.\d{1,3}\b"),
    re.compile(r"\b10\.\d{1,3}\.\d{1,3}\.\d{1,3}\b"),
]


def test_lean4_proof_files_integrity_and_zero_sorry():
    for filename, (expected_sha, theorem_decl) in EXPECTED_PROOFS.items():
        path = PROOFS_DIR / filename
        assert path.is_file(), f"Missing formal proof: {path}"
        raw = path.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        assert digest == expected_sha, f"SHA-256 mismatch for {filename}: {digest}"

        text = raw.decode("utf-8")
        assert theorem_decl in text, f"Missing main theorem {theorem_decl} in {filename}"
        assert FORBIDDEN_PROOF_TOKENS.search(text) is None, f"Forbidden sorry/admit/axiom in {filename}"


def test_lean4_project_metadata_and_no_private_leaks():
    lakefile = PROOFS_DIR / "lakefile.lean"
    toolchain = PROOFS_DIR / "lean-toolchain"
    readme = PROOFS_DIR / "README.md"

    assert lakefile.is_file()
    assert toolchain.is_file()
    assert readme.is_file()

    lake_text = lakefile.read_text(encoding="utf-8")
    for mod in (
        "TwoRingIsolation",
        "BitemporalLineage",
        "StewardReversibility",
        "ThreeRingIsolation",
        "ProudotterCapSafety",
        "WalkingIPAirlock",
        "MicroduckNoGoSafety",
    ):
        assert mod in lake_text

    assert toolchain.read_text(encoding="utf-8").strip() == "leanprover/lean4:v4.35.0"

    for path in PROOFS_DIR.iterdir():
        if path.is_file():
            content = path.read_text(encoding="utf-8")
            for pattern in PRIVATE_LEAK_PATTERNS:
                assert pattern.search(content) is None, f"Private pattern {pattern} leaked in {path.name}"
