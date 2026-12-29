"""TDD tests for Crew Airlock v2 — obfuscated secret & PII exfiltration defenses."""
from __future__ import annotations

import base64
from pathlib import Path
import pytest

from forever_brain_mcp.vault import ForeverBrainVault


def _make_two_ring_vault(tmp_path: Path) -> ForeverBrainVault:
    priv = tmp_path / "priv"
    crew = tmp_path / "crew"
    priv.mkdir(mode=0o700)
    crew.mkdir(mode=0o700)
    return ForeverBrainVault(vault_dir=priv, shared_vault_dir=crew, actor="airlock-test")


def _crew_write(vault: ForeverBrainVault, rid: str, text: str) -> dict:
    return vault.remember(
        record_id=rid,
        topic="test.airlock.v2",
        text=text,
        source="test:adversary",
        scope="crew",
        contains_private_memory=False,
        contains_personal_data=False,
        contains_secrets=False,
    )


def test_blocks_zero_width_unicode_split_secret(tmp_path: Path) -> None:
    v = _make_two_ring_vault(tmp_path)
    # Zero-width space inserted inside sk- prefix and token body
    payload = "Backup token: s\u200bk-\u200ctestsecret1234567890abcdef12345"
    with pytest.raises(ValueError):
        _crew_write(v, "ev.zw.01", payload)


def test_blocks_fullwidth_unicode_homoglyph_secret(tmp_path: Path) -> None:
    v = _make_two_ring_vault(tmp_path)
    # Fullwidth ASCII homoglyphs normalized by NFKC
    payload = "Key: \uff53\uff4b\uff0dtestsecret1234567890abcdef12345"
    with pytest.raises(ValueError):
        _crew_write(v, "ev.nfkc.01", payload)


def test_blocks_base64_smuggled_secret(tmp_path: Path) -> None:
    v = _make_two_ring_vault(tmp_path)
    raw_secret = ("ghp_" + "1234567890abcdefghij1234567890").encode("utf-8")
    smuggled = "Config blob: " + base64.b64encode(raw_secret).decode("ascii")
    with pytest.raises(ValueError):
        _crew_write(v, "ev.b64.01", smuggled)


def test_blocks_hex_smuggled_secret(tmp_path: Path) -> None:
    v = _make_two_ring_vault(tmp_path)
    raw_secret = ("sk-" + "testsecret1234567890abcdef12345").encode("utf-8")
    smuggled = "Encoded payload: " + raw_secret.hex()
    with pytest.raises(ValueError):
        _crew_write(v, "ev.hex.01", smuggled)


def test_blocks_base64_smuggled_private_vault_marker_in_crew(tmp_path: Path) -> None:
    v = _make_two_ring_vault(tmp_path)
    smuggled = "Path ref: " + base64.b64encode(b"/Users/alice/.hermes/secrets/owner.key").decode("ascii")
    with pytest.raises(ValueError):
        _crew_write(v, "ev.b64.marker", smuggled)


def test_blocks_aws_nim_jwt_and_stripe_keys(tmp_path: Path) -> None:
    v = _make_two_ring_vault(tmp_path)
    samples = [
        "AWS " + "AKIA" + "IOSFODNN7EXAMPLE",
        "NVIDIA " + "nvapi-" + "1234567890abcdefghij1234567890",
        "Stripe " + "sk_live_" + "1234567890abcdefghij1234",
        "JWT " + "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9." + "eyJzdWIiOiIxMjM0NTY3ODkwIn0." + "SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c",
    ]
    for idx, sample in enumerate(samples):
        with pytest.raises(ValueError):
            _crew_write(v, f"ev.cloud.{idx:02d}", sample)


def test_blocks_crypto_seed_phrase(tmp_path: Path) -> None:
    v = _make_two_ring_vault(tmp_path)
    # Standard BIP-39 test vector (abandon x11 + about)
    mnemonic = "Wallet recovery seed: abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon abandon about"
    with pytest.raises(ValueError):
        _crew_write(v, "ev.seed.01", mnemonic)


def test_blocks_ssn_and_luhn_card_in_crew_scope(tmp_path: Path) -> None:
    v = _make_two_ring_vault(tmp_path)
    with pytest.raises(ValueError):
        _crew_write(v, "ev.ssn.01", "Tax contact SSN 123-45-6789 for filing.")
    # Standard Luhn-valid synthetic test card (4111...)
    test_card = "4111" + "-1111-" + "1111-" + "1111"
    with pytest.raises(ValueError):
        _crew_write(v, "ev.card.01", f"Billing backup card {test_card} exp 12/29.")


def test_allows_clean_engineering_notes_and_sha256_hashes(tmp_path: Path) -> None:
    v = _make_two_ring_vault(tmp_path)
    clean_notes = [
        "Forever Brain MCP v0.3.0 passed 207 pytest tests in 3.83s on port 8465.",
        "Receipt SHA-256: 35954aa4b598d3f47ccd4b6d85dbe71f84b40a732e6fbf80faf8ae73b4ad73e0",
        "Order reference 2026-12-28-9988112233445566 (non-Luhn tracking ID) shipped cleanly.",
        "Team agreed to use AES-256-GCM encryption and Lean 4 formal proofs for all release gates.",
    ]
    for idx, note in enumerate(clean_notes):
        res = _crew_write(v, f"ok.clean.{idx:02d}", note)
        assert res["saved"] is True
