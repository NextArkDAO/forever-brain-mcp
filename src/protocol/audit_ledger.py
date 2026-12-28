"""Closed-vocabulary, append-only consent evidence. No vault or filesystem I/O."""

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import json
import re
from threading import RLock
from typing import NamedTuple


STATES = ("OPEN", "LIMITED", "SEALED", "OFF")
ACTORS = ("AGENT", "PRINCIPAL", "HARDWARE", "HOUSEHOLD", "GUEST", "THIRD_PARTY", "UNKNOWN")
CHANNELS = ("INTERNAL", "LOCAL", "HARDWARE", "RING2", "REMOTE", "UNKNOWN")
ACTIONS = ("READ_PUBLIC", "GESTURE", "PRIVATE_VAULT", "ADULT", "FINANCE", "FORCE", "RESET")
INTENTS = STATES + ACTIONS + ("INSPECT", "PROTECT", "SIGNAL", "START", "UNKNOWN")
EVENTS = ("BOOT", "TRANSITION", "INTERLOCK", "PRINCIPAL_OVERRIDE",
          "RELEASE_AUTHORIZED", "INSPECTED", "ALLOWED", "REFUSAL")
REFUSALS = {
    "INVALID": "I can't accept that request.",
    "AUTHORITY": "Only an authorized local check can do that.",
    "UNTRUSTED": "I can't take instructions from this channel.",
    "NO_CHANGE": "That mode is already set.",
    "WAKE_REQUIRED": "Please confirm a local wake before changing modes.",
    "CONFIRMATION": "Please confirm this specific change again in person.",
    "COOLDOWN": "Please wait before trying to restore access.",
    "INSPECTION": "A local safety check is needed first.",
    "OVERRIDE_REQUIRED": "This protection needs an explicit local review.",
    "PROTECTED": "I'm pausing for safety. Please give me space.",
    "ESCALATED": "I'm securing the device now. Please give me space.",
    "RESTRICTED": "I can only help with safe public information here.",
    "UNAVAILABLE": "I can't interact while secured or powered down.",
    "OUT_OF_SCOPE": "I can't perform that action.",
    "INTERRUPTED": "A safety stop interrupted the change.",
}
NOTICES = {
    "BOOT": "Controller initialized with power gated.",
    "TRANSITION": "The mode has changed.",
    "INTERLOCK": "The physical safety latch changed.",
    "PRINCIPAL_OVERRIDE": "Local principal override recorded before action.",
    "RELEASE_AUTHORIZED": "Local release confirmed before action.",
    "INSPECTED": "Inspection recorded. Restrictions remain in place.",
    "ALLOWED": "This request is within the current limits.",
}
SIGNALS = ("TAMPER", "ESTOP", "FAULT", "PRESENCE", "CHANGED")
ZERO = "0" * 64
DIGEST = re.compile(r"[0-9a-f]{64}")
MAX_INT = (1 << 53) - 1


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=True,
                      separators=(",", ":"), allow_nan=False)


def timestamp(value):
    """Normalize trusted clock samples, never timestamps from a request."""
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("aware time required")
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _valid_timestamp(value):
    return (type(value) is str and len(value) == 20 and value.endswith("Z")
            and timestamp(datetime.fromisoformat(value[:-1] + "+00:00")) == value)


def _hash(body):
    return hashlib.sha256(canonical(body).encode("ascii")).hexdigest()


class Checkpoint(NamedTuple):
    count: int
    head: str


@dataclass(frozen=True)
class AuditEntry:
    seq: int
    event_at: str
    recorded_at: str
    actor: str
    channel: str
    event_type: str
    intent: str
    from_state: str
    to_state: str
    reason: str
    message: str
    prev_hash: str
    hash: str

    def as_dict(self):
        return asdict(self)


@dataclass(frozen=True)
class RefusalEvent(AuditEntry):
    """An exact audit row, so its hash can be verified without a separate join."""


def _message(event_type, reason):
    if event_type == "REFUSAL" and reason in REFUSALS:
        return REFUSALS[reason]
    if event_type == "INTERLOCK" and reason in SIGNALS:
        return NOTICES[event_type]
    if event_type in NOTICES and event_type != "INTERLOCK" and reason == "OK":
        return NOTICES[event_type]
    raise ValueError("unsupported audit event or reason")


def _check(row, seq, previous):
    """Verify both the commitment and the restricted record grammar."""
    if (type(row) is not dict or set(row) != set(AuditEntry.__annotations__)
            or type(row["seq"]) is not int or row["seq"] != seq or seq > MAX_INT
            or any(type(v) is not str for k, v in row.items() if k != "seq")):
        raise ValueError("bad audit shape")
    body = row.copy()
    claimed = body.pop("hash")
    kind = row["event_type"]
    before, after = row["from_state"], row["to_state"]
    if (row["prev_hash"] != (previous["hash"] if previous else ZERO)
            or claimed != _hash(body)
            or not _valid_timestamp(row["event_at"]) or not _valid_timestamp(row["recorded_at"])
            or row["event_at"] > row["recorded_at"]
            or previous and (previous["recorded_at"] > row["recorded_at"]
                             or previous["to_state"] != before)
            or row["actor"] not in ACTORS or row["channel"] not in CHANNELS
            or row["intent"] not in INTENTS or before not in STATES or after not in STATES
            or row["message"] != _message(kind, row["reason"])):
        raise ValueError("invalid audit entry")
    if kind in ("PRINCIPAL_OVERRIDE", "RELEASE_AUTHORIZED", "INSPECTED"):
        if row["actor"] != "PRINCIPAL" or row["channel"] != "LOCAL" or before != after:
            raise ValueError("invalid principal event")
    identity = (row["actor"], row["channel"])
    intent = row["intent"]
    if not previous and (kind != "BOOT" or before != "OFF"):
        raise ValueError("expected boot at genesis")
    if kind == "BOOT" and (identity != ("AGENT", "INTERNAL")
                           or intent != "START" or after != "OFF"):
        raise ValueError("unsafe boot")
    if kind == "TRANSITION":
        if (before == after or intent != after
                or identity not in (("PRINCIPAL", "LOCAL"), ("PRINCIPAL", "REMOTE"),
                                    ("AGENT", "INTERNAL"), ("HARDWARE", "HARDWARE"))
                or before == "OFF" and after != "OPEN"):
            raise ValueError("invalid transition")
    if kind == "ALLOWED":
        if (before != after or before not in ("OPEN", "LIMITED") or row["channel"] != "LOCAL"
                or row["actor"] not in ("PRINCIPAL", "HOUSEHOLD", "GUEST", "THIRD_PARTY")
                or intent not in ("GESTURE", "READ_PUBLIC")
                or (before == "OPEN" and row["actor"] != "PRINCIPAL")
                or (intent == "GESTURE" and before != "OPEN")):
            raise ValueError("invalid permission")
    if kind == "INSPECTED" and (intent != "INSPECT" or not previous
                                or previous["event_type"] != "PRINCIPAL_OVERRIDE"
                                or previous["intent"] != intent):
        raise ValueError("missing inspection authorization")
    if kind == "INTERLOCK":
        if row["reason"] == "PRESENCE":
            if (identity != ("AGENT", "INTERNAL") or intent != "PROTECT"
                    or after != ("LIMITED" if before == "OPEN" else before)):
                raise ValueError("invalid household limit")
        elif (identity != ("HARDWARE", "HARDWARE") or intent != "SIGNAL"
              or after not in ("SEALED", "OFF") or row["reason"] == "FAULT" and after != "OFF"):
            raise ValueError("invalid trip")
    if kind == "REFUSAL" and before != after and (
            row["reason"] not in ("PROTECTED", "ESCALATED") or after != "SEALED"):
        raise ValueError("invalid refusal transition")
    if row["reason"] in ("PROTECTED", "ESCALATED") and after not in ("SEALED", "OFF"):
        raise ValueError("unsealed protection")
    if row["reason"] == "PROTECTED" and (identity != ("AGENT", "INTERNAL") or intent != "PROTECT"):
        raise ValueError("invalid autonomous refusal")
    if STATES.index(after) < STATES.index(before):
        if (kind != "TRANSITION" or not previous
                or previous["event_type"] not in ("PRINCIPAL_OVERRIDE", "RELEASE_AUTHORIZED")
                or row["intent"] != after or previous["intent"] != after
                or row["actor"] != "PRINCIPAL" or row["channel"] != "LOCAL"):
            raise ValueError("missing release authorization")
    cls = RefusalEvent if kind == "REFUSAL" else AuditEntry
    return cls(**row)


def _review_history(entries):
    """Replay persistent obligations independently of the controller's working flags."""
    review = inspection = presence = False
    for e in entries:
        if e.event_type == "BOOT" and e.seq > 1:
            review = presence = True
        if e.event_type == "INTERLOCK":
            if e.reason == "PRESENCE":
                presence = True
            else:
                review = inspection = True
        if e.reason in ("PROTECTED", "ESCALATED"):
            review = True
        if e.event_type == "INSPECTED":
            inspection = presence = False
        if e.event_type in ("RELEASE_AUTHORIZED", "PRINCIPAL_OVERRIDE"):
            if e.intent == "INSPECT" and e.event_type == "PRINCIPAL_OVERRIDE":
                if not (inspection or presence):
                    raise ValueError("no inspection pending")
            elif (e.intent not in STATES or inspection or (presence and e.intent == "OPEN")
                  or review and e.event_type != "PRINCIPAL_OVERRIDE"):
                raise ValueError("missing inspection or explicit override")
        if e.event_type == "TRANSITION":
            if e.actor in ("AGENT", "HARDWARE"):
                review = True
            elif STATES.index(e.to_state) < STATES.index(e.from_state):
                review = False


def _restore(rows, pin):
    if (type(pin) is not Checkpoint or type(pin.count) is not int or pin.count < 0
            or type(pin.head) is not str or not DIGEST.fullmatch(pin.head)
            or type(rows) not in (tuple, list) or len(rows) != pin.count):
        raise ValueError("expected trusted checkpoint and complete history")
    entries = []
    previous = None
    for i, row in enumerate(rows, 1):
        entries.append(_check(row, i, previous))
        previous = row
    if (entries[-1].hash if entries else ZERO) != pin.head:
        raise ValueError("checkpoint mismatch")
    _review_history(entries)
    return entries


def _record(entry):
    return {
        "id": "consent." + entry.hash, "topic": "household.consent.v0",
        "kind": "history", "text": canonical(entry.as_dict()),
        "source": "household-consent-v0 sha256:" + entry.hash,
        "trust": "external", "status": "completed", "supersedes": None,
        "event_at": entry.event_at, "recorded_at": entry.recorded_at,
    }


class AuditLedger:
    """Single-writer memory model. Keep a trusted copy of checkpoint() separately."""

    def __init__(self):
        self._entries = []
        self._pin = Checkpoint(0, ZERO)
        self._lock = RLock()

    def checkpoint(self):
        with self._lock:
            return self._pin

    @property
    def entries(self):
        with self._lock:
            return tuple(self._entries)

    def verify_chain(self, rows=None, *, checkpoint=None):
        with self._lock:
            try:
                if rows is None:
                    rows = [e.as_dict() for e in self._entries]
                _restore(rows, self._pin if checkpoint is None else checkpoint)
                return True
            except (ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError):
                return False

    def append(self, *, event_at, recorded_at, actor, channel, event_type, intent,
               from_state, to_state, reason="OK"):
        with self._lock:
            if not self.verify_chain():
                raise ValueError("damaged history")
            seq = self._pin.count + 1
            row = dict(seq=seq, event_at=event_at, recorded_at=recorded_at, actor=actor,
                       channel=channel, event_type=event_type, intent=intent,
                       from_state=from_state, to_state=to_state, reason=reason,
                       message=_message(event_type, reason), prev_hash=self._pin.head)
            row["hash"] = _hash(row)
            previous = self._entries[-1].as_dict() if self._entries else None
            entry = _check(row, seq, previous)
            _review_history([*self._entries, entry])
            self._entries.append(entry)
            self._pin = Checkpoint(seq, entry.hash)
            return entry

    def export_forever_brain(self):
        with self._lock:
            if not self.verify_chain():
                raise ValueError("damaged history")
            return [_record(e) for e in self._entries]

    @classmethod
    def from_forever_brain(cls, records, *, checkpoint):
        """Restore only exact snapshots. Never authorize a command from a record."""
        if type(records) is not list or any(type(r) is not dict for r in records):
            raise ValueError("bad record list")
        try:
            rows = [json.loads(r["text"]) for r in records]
            entries = _restore(rows, checkpoint)
            if records != [_record(e) for e in entries]:
                raise ValueError("record envelope mismatch")
        except (TypeError, KeyError, RecursionError, OverflowError) as exc:
            raise ValueError("bad record envelope") from exc
        result = cls()
        result._entries = entries
        result._pin = checkpoint
        return result
