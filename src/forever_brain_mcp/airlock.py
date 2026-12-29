"""Crew Airlock v2 — fail-closed secret, obfuscation, and shared-ring PII defense.

Zero external dependencies. Runs on every write inside ForeverBrainVault._build_record:
1. Strips invisible Unicode format characters (category Cf: ZWSP, ZWNJ, ZWJ, BOM, soft hyphen)
   and applies NFKC normalization to collapse fullwidth / compatibility homoglyphs.
2. Peeks inside candidate Base64 and Hex blobs that decode to printable UTF-8 to catch
   smuggled secrets or private-vault path markers without false-positiving on binary hashes.
3. Enforces expanded cloud/crypto secret rules (OpenAI, GitHub, Slack, Google, AWS, NVIDIA NIM,
   Anthropic, Stripe, JWT, PEM private keys, and 12/24-word crypto recovery seed phrases).
4. On shared `scope="crew"` writes, also rejects US SSNs, Luhn-validated payment card numbers,
   personal `*-brain` vault markers, and private-vault paths across raw and decoded views.
"""
from __future__ import annotations

import base64
import re
import unicodedata

SECRET_PATTERN_V2 = re.compile(
    r"(?i)(?:-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"
    r"|\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{20,}\b"
    r"|\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}\b"
    r"|\bnvapi-[A-Za-z0-9_-]{20,}\b"
    r"|\bAKIA[0-9A-Z]{16}\b"
    r"|\bxox[baprs]-[A-Za-z0-9-]{10,}\b"
    r"|\bxapp-[A-Za-z0-9-]{10,}\b"
    r"|\bgh[pousr]_[A-Za-z0-9]{20,}\b"
    r"|\bAIza[0-9A-Za-z_-]{30,}\b"
    r"|\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"
    r"|\b(?:api[_-]?key|secret|password|passwd|bearer|access[_-]?token)\s*[:=]\s*['\"]?\S{10,})"
)

SEED_PHRASE_PATTERN = re.compile(
    r"(?i)\b(?:seed|mnemonic|recovery|wallet)\b[^.\n]{0,40}?\b(?:[a-z]{3,10}\s+){11,23}[a-z]{3,10}\b"
)

SSN_PATTERN = re.compile(r"\b(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}\b")
GROUPED_CARD_PATTERN = re.compile(
    r"(?<![A-Za-z0-9_-])(?:"
    r"[3456]\d{3}[ -]\d{4}[ -]\d{4}[ -]\d{4}"
    r"|3[47]\d{2}[ -]\d{6}[ -]\d{5}"
    r")(?![A-Za-z0-9_-])"
)
BARE_CARD_CONTEXT_PATTERN = re.compile(
    r"(?i)\b(?:card|credit|debit|visa|mastercard|amex|discover|billing|pan|cvv|exp)\b[^.\n]{0,30}?(?<![A-Za-z0-9_-])([3456]\d{14,15})(?![A-Za-z0-9_-])"
)
BASE64_CANDIDATE_PATTERN = re.compile(r"(?<![A-Za-z0-9+/=_-])[A-Za-z0-9+/=_-]{24,512}(?![A-Za-z0-9+/=_-])")
HEX_CANDIDATE_PATTERN = re.compile(r"\b(?:[0-9a-fA-F]{2}){16,256}\b")

PRIVATE_VAULT_MARKERS = (
    "/memories/",
    "/secrets/",
    "soul.md",
    "memory.md",
    "/.env",
    "owner.key",
    ".fbvault",
    "vault.enc.json",
)
PERSONAL_BRAIN_RE = re.compile(r"\b(?!forever-brain\b)[a-z0-9_]+-brain\b")


def normalize_for_airlock(text: str) -> str:
    """Strip invisible Unicode format characters (Cf) and apply NFKC normalization."""
    stripped = "".join(ch for ch in text if unicodedata.category(ch) != "Cf")
    return unicodedata.normalize("NFKC", stripped)


def _is_printable_utf8(raw: bytes) -> str | None:
    try:
        decoded = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if len(decoded) < 10:
        return None
    printable = sum(1 for ch in decoded if ch.isprintable() or ch in "\r\n\t")
    if printable / len(decoded) < 0.85:
        return None
    return normalize_for_airlock(decoded)


def _extract_decoded_views(norm_text: str) -> list[str]:
    views: list[str] = []
    # 1. Hex-encoded printable ASCII/UTF-8 blobs (random SHA-256 hashes fail UTF-8 printability)
    for m in HEX_CANDIDATE_PATTERN.finditer(norm_text):
        tok = m.group(0)
        try:
            raw = bytes.fromhex(tok)
        except ValueError:
            continue
        txt = _is_printable_utf8(raw)
        if txt:
            views.append(txt)
        if len(views) >= 16:
            break

    # 2. Base64 / URL-safe Base64 blobs
    for m in BASE64_CANDIDATE_PATTERN.finditer(norm_text):
        tok = m.group(0)
        # Skip pure hex strings already checked above
        if HEX_CANDIDATE_PATTERN.fullmatch(tok):
            continue
        pad = "=" * ((4 - (len(tok) % 4)) % 4)
        for decoder in (base64.b64decode, base64.urlsafe_b64decode):
            try:
                raw = decoder((tok + pad).encode("ascii"))
            except Exception:
                continue
            txt = _is_printable_utf8(raw)
            if txt:
                views.append(txt)
                break
        if len(views) >= 32:
            break
    return views


def _luhn_valid(digits: str) -> bool:
    if not (13 <= len(digits) <= 19) or len(set(digits)) == 1:
        return False
    total = 0
    parity = len(digits) % 2
    for idx, ch in enumerate(digits):
        d = ord(ch) - 48
        if idx % 2 == parity:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return (total % 10) == 0


def _contains_luhn_card(text: str) -> bool:
    for m in GROUPED_CARD_PATTERN.finditer(text):
        digits = re.sub(r"[ -]", "", m.group(0))
        if _luhn_valid(digits):
            return True
    for m in BARE_CARD_CONTEXT_PATTERN.finditer(text):
        if _luhn_valid(m.group(1)):
            return True
    return False


def enforce_airlock_v2(combined_text: str, *, for_shared_ring: bool) -> None:
    """Fail closed if any secret, obfuscated secret, or (for shared ring) PII/private marker is detected."""
    norm = normalize_for_airlock(combined_text)
    views = [norm, *_extract_decoded_views(norm)]

    for view in views:
        if SECRET_PATTERN_V2.search(view):
            raise ValueError("Refusing to store detected secret, token, or private key material in Forever Brain.")
        if SEED_PHRASE_PATTERN.search(view):
            raise ValueError("Refusing to store detected crypto recovery seed phrase in Forever Brain.")
        if for_shared_ring:
            if SSN_PATTERN.search(view):
                raise ValueError("Refusing detected SSN/PII in shared crew scope.")
            if _contains_luhn_card(view):
                raise ValueError("Refusing detected payment card number in shared crew scope.")
            lowered = view.casefold()
            if PERSONAL_BRAIN_RE.search(lowered):
                raise ValueError("Refusing a personal vault directory marker in shared crew scope.")
            for marker in PRIVATE_VAULT_MARKERS:
                if marker in lowered:
                    raise ValueError(f"Refusing private-vault path marker '{marker}' in shared crew scope.")
