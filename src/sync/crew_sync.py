"""Offline Crew Commons exchange. No vault handles, owner grants or model calls.

See docs/SYNC.md for the wire contract, conflict policy and trust assumptions.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
import hashlib
import heapq
import json
import re

from steward_v25.safety import require_clean
from .storage import MAX_BYTES, publish as _publish, read_document as _read_document

SEATS = ("frost", "lucy", "sable", "merlin")
BUNDLE = "crew-bundle/1"
SNAPSHOT = "crew-commons/1"
MAX_ROWS = 8192
MAX_DOCUMENTS = 64
FLAGS = ("contains_private_memory", "contains_personal_data", "contains_secrets")
_FIELDS = {"id", "topic", "text", "source", "scope", "author", "trust", "kind",
           "status", "recorded_at", "event_at", "supersedes"}
_ENVELOPE = {"format", "scope", "trust", "records", "sha256", *FLAGS}
_ID = re.compile(r"[a-z0-9][a-z0-9._-]{1,100}")
_TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
                   r"(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])")
_PRIVATE = re.compile(
    r"\b(?!forever-brain\b)[a-z0-9_]+-brain\b|/(?:memories|secrets)/|"
    r"(?:soul|memory)\.md|owner\.key|\.fbvault|vault\.(?:cold\.)?enc\.json|"
    r"\.forever-brain|vault\.key|ledger\.db|local\.key", re.I
)


def _instant(value):
    if type(value) is not str or not _TIME.fullmatch(value) or value.endswith("-00:00"):
        raise ValueError("expected a timestamp with a known UTC offset")
    # Python 3.9 only accepts three or six fractional digits.
    value = re.sub(r"\.([0-9]+)", lambda m: "." + m[1].ljust(6, "0"), value)
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise ValueError("invalid timestamp") from None


def _check_row(row, seat=None):
    if type(row) is not dict or set(row) != _FIELDS:
        raise ValueError("invalid crew record fields")
    if any(type(v) is not str for k, v in row.items()
           if not (v is None and k in {"supersedes", "event_at"})):
        raise ValueError("invalid crew record types")
    if (row["scope"] != "crew" or row["trust"] != "external" or row["author"] not in SEATS
            or (seat is not None and row["author"] != seat)):
        raise ValueError("crew scope, external trust and matching seat required")
    if (row["kind"] not in {"decision", "principle", "preference", "work", "lesson", "focus",
                            "fact", "history"} or row["status"] not in {"current", "completed", "unknown"}):
        raise ValueError("unsupported kind or status")
    if re.match(r"(private|identity|authority|ring1|owner)(?:[._-]|$)", row["topic"]):
        raise ValueError("reserved topic")
    if row["supersedes"] == row["id"]:
        raise ValueError("self correction")
    for key in ("id", "topic", "supersedes"):
        if row[key] is not None and not _ID.fullmatch(row[key]):
            raise ValueError("invalid identifier")
    for key, limit in (("text", 12000), ("source", 2000)):
        if not row[key].strip() or len(row[key]) > limit:
            raise ValueError("invalid record length")
    _instant(row["recorded_at"])
    if row["event_at"] is not None:
        _instant(row["event_at"])
    for key in ("id", "topic", "text", "source", "supersedes"):
        if row[key] is not None:
            require_clean(row[key])
            if _PRIVATE.search(row[key]):
                raise ValueError("private marker refused")


def _canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def _digest(doc):
    body = {k: v for k, v in doc.items() if k != "sha256"}
    return hashlib.sha256(_canonical(body)).hexdigest()


def _check_size(doc):
    size = len(_canonical(doc)) + 1
    if size > MAX_BYTES:
        raise ValueError("crew document exceeds size limit")
    return size


def _check_rows(rows, seat):
    if type(rows) is not list or not 1 <= len(rows) <= MAX_ROWS:
        raise ValueError("expected a bounded nonempty array of records")
    seen = set()
    for row in rows:
        _check_row(row, seat)
        if row["id"] in seen:
            raise ValueError("duplicate ID within document")
        seen.add(row["id"])


def _seal(rows, seat=None):
    doc = dict(format=SNAPSHOT if seat is None else BUNDLE, scope="crew",
               trust="external", records=rows, **dict.fromkeys(FLAGS, False))
    if seat is not None:
        doc["seat"] = seat
    doc["sha256"] = _digest(doc)
    _check_size(doc)
    return doc


def make_bundle(seat, records, *, contains_private_memory, contains_personal_data,
                contains_secrets):
    """Export reviewed Gold crew records for one seat. Project all trust to external."""
    if any(flag is not False for flag in (contains_private_memory, contains_personal_data,
                                          contains_secrets)):
        raise ValueError("three explicit negative attestations required")
    if seat not in SEATS or type(records) is not list or not 1 <= len(records) <= MAX_ROWS:
        raise ValueError("expected a known seat and bounded record list")
    rows = []
    for r in records:
        if type(r) is not dict or r.get("trust") not in ("agent", "user", "external"):
            raise ValueError("expected a Gold crew record")
        rows.append(dict(r, trust="external"))
    _check_rows(rows, seat)
    return _seal(sorted(rows, key=lambda r: r["id"]), seat)


def _ordered(by_id):
    """Stable topological order even if a parent and a correction share one clock tick."""
    children = defaultdict(list)
    ready = []
    for r in by_id.values():
        recorded = _instant(r["recorded_at"])
        parent_id = r["supersedes"]
        if parent_id is None:
            ready.append((recorded, r["id"]))
            continue
        parent = by_id.get(parent_id)
        if parent is None or parent["topic"] != r["topic"]:
            raise ValueError("missing or cross-topic parent")
        if _instant(parent["recorded_at"]) > recorded:
            raise ValueError("correction recorded before parent")
        children[parent_id].append((recorded, r["id"]))
    heapq.heapify(ready)
    ordered = []
    while ready:
        _, key = heapq.heappop(ready)
        ordered.append(by_id[key])
        for pair in children[key]:
            heapq.heappush(ready, pair)
    if len(ordered) != len(by_id):
        raise ValueError("cyclic revision history")
    return ordered


def verify_document(doc, *, expected_sha256=None):
    """Check the envelope, payload and optional independent pin, returning its SHA-256."""
    if type(doc) is not dict or doc.get("format") not in (BUNDLE, SNAPSHOT):
        raise ValueError("unsupported crew envelope")
    is_bundle = doc["format"] == BUNDLE
    if (set(doc) != (_ENVELOPE | {"seat"} if is_bundle else _ENVELOPE)
            or doc["scope"] != "crew" or doc["trust"] != "external"
            or any(doc[k] is not False for k in FLAGS)
            or (is_bundle and doc["seat"] not in SEATS)):
        raise ValueError("invalid crew envelope")
    if type(doc["sha256"]) is not str or not re.fullmatch(r"[0-9a-f]{64}", doc["sha256"]):
        raise ValueError("invalid checksum")
    rows = doc["records"]
    _check_rows(rows, doc.get("seat"))
    _check_size(doc)
    if doc["sha256"] != _digest(doc) or (expected_sha256 is not None and
                                        expected_sha256 != doc["sha256"]):
        raise ValueError("checksum mismatch")
    if not is_bundle and rows != _ordered({r["id"]: r for r in rows}):
        raise ValueError("noncanonical snapshot order")
    return doc["sha256"]


def merge(bundles):
    """Merge complete snapshots and seat deltas into one deterministic immutable history."""
    by_id = {}
    size = 0
    for n, doc in enumerate(bundles, 1):
        if n > MAX_DOCUMENTS:
            raise ValueError("too many crew inputs")
        verify_document(doc)
        size += len(_canonical(doc))
        if size > 4 * MAX_BYTES:
            raise ValueError("crew inputs exceed size limit")
        for row in doc["records"]:
            if by_id.setdefault(row["id"], row.copy()) != row:
                raise ValueError("conflicting payload for immutable ID")
        if len(by_id) > MAX_ROWS:
            raise ValueError("too many distinct records")
    if not by_id:
        raise ValueError("empty merge")
    return _seal(_ordered(by_id))


def resolve(snapshot, *, effective_at=None, known_by=None):
    """Select one advisory head per topic. Both timestamp cutoffs are inclusive."""
    verify_document(snapshot)
    if snapshot["format"] != SNAPSHOT:
        raise ValueError("resolve requires a merged snapshot")
    event_limit = _instant(effective_at) if effective_at is not None else None
    record_limit = _instant(known_by) if known_by is not None else None
    heads = defaultdict(list)
    hidden = set()
    superseded = []
    # A visible descendant supersedes through intermediate corrections even when
    # their own effective dates lie beyond the query.
    for row in reversed(snapshot["records"]):
        recorded = _instant(row["recorded_at"])
        event = _instant(row["event_at"]) if row["event_at"] else recorded
        visible = ((event_limit is None or event <= event_limit)
                   and (record_limit is None or recorded <= record_limit))
        key = row["id"]
        if visible or key in hidden:
            if row["supersedes"] is not None:
                hidden.add(row["supersedes"])
        if visible:
            if key in hidden:
                superseded.append(key)
            else:
                heads[row["topic"]].append((event, recorded, key))
    winners, conflicts = {}, {}
    for topic in sorted(heads):
        candidates = [key for _, _, key in sorted(heads[topic], reverse=True)]
        winners[topic] = candidates[0]
        if len(candidates) > 1:
            conflicts[topic] = candidates
    return dict(winners=winners, conflicts=conflicts, superseded=sorted(superseded))


def sample_bundles():
    """Four fictional observations including a fork and a backdated correction."""
    result = []
    for seat, parent, event, recorded, direction in (
        ("frost", None, 2, 3, "east"),
        ("lucy", "frost", 1, 4, "south"),
        ("sable", "frost", 2, 4, "west"),
        ("merlin", "sable", 2, 5, "north"),
    ):
        row = dict(id="gate." + seat, topic="exhibit.gate", text="Gate faces " + direction,
                   source="fictional exhibit", scope="crew", trust="external", author=seat,
                   status="current", kind="fact",
                   event_at=f"2026-11-0{event}T10:00:00Z", recorded_at=f"2026-11-0{recorded}T10:00:00Z",
                   supersedes="gate." + parent if parent else None)
        result.append(make_bundle(seat, [row], **dict.fromkeys(FLAGS, False)))
    return result


def read_document(path, *, expected_sha256=None):
    """Read and validate one exchange file with an optional externally held pin."""
    doc = _read_document(path)
    verify_document(doc, expected_sha256=expected_sha256)
    return doc


def write_document(path, document):
    """Publish a checked bundle or snapshot under a fresh exchange filename."""
    verify_document(document)
    _publish(path, _canonical(document) + b"\n")


def sync_files(paths=(), *, output=None, expected_sha256=None, effective_at=None, known_by=None):
    """Preview explicit input files or a synthetic sample. Pin the preview to publish."""
    paths = tuple(paths)
    if output is not None and (not paths or expected_sha256 is None):
        raise ValueError("publishing requires inputs and a preview checksum")
    if len(paths) > MAX_DOCUMENTS:
        raise ValueError("too many crew inputs")
    docs = (_read_document(path) for path in paths) if paths else sample_bundles()
    snapshot = merge(docs)
    if expected_sha256 is not None and expected_sha256 != snapshot["sha256"]:
        raise ValueError("preview checksum mismatch")
    view = resolve(snapshot, effective_at=effective_at, known_by=known_by)
    if output is not None:
        write_document(output, snapshot)
    return dict(preview=output is None, synthetic=not paths, scope="crew", trust="external",
                sha256=snapshot["sha256"], seats=sorted({r["author"] for r in snapshot["records"]}),
                records=len(snapshot["records"]), effective_at=effective_at, known_by=known_by, **view)
