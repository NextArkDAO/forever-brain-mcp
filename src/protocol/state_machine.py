"""Single-writer consent controller. The host, never a request, supplies Actor."""

from dataclasses import dataclass
from datetime import datetime, timezone
from functools import wraps
import math
from threading import RLock
import time
from typing import Optional

from .audit_ledger import ACTIONS, CHANNELS, STATES, AuditLedger, timestamp
from .interlock import SimulatedInterlock, matches


@dataclass(frozen=True)
class Confirmation:
    """Simulated trusted console evidence bound to one command and observation."""
    intent: str
    override: bool
    generation: int
    head: str


@dataclass(frozen=True)
class Actor:
    role: str
    channel: str
    verified: bool = False
    confirmation: Optional[Confirmation] = None


UNTRUSTED = Actor("UNKNOWN", "UNKNOWN")
AGENT = Actor("AGENT", "INTERNAL", True)
HARDWARE = Actor("HARDWARE", "HARDWARE", True)
LOCAL_ROLES = ("HOUSEHOLD", "MINOR", "GUEST", "THIRD_PARTY")
COOLDOWN = 10
WINDOW = 30
THRESHOLD = 3


class SafetyFault(RuntimeError):
    """Controller quarantined. No further release or action is authorized."""


def _identity(actor):
    if type(actor) is not Actor or type(actor.channel) is not str or actor.channel not in CHANNELS:
        return UNTRUSTED
    if type(actor.role) is not str or type(actor.verified) is not bool:
        return Actor("UNKNOWN", actor.channel)
    # Transport provenance dominates any claimed role or local confirmation.
    if actor.channel in ("RING2", "UNKNOWN"):
        return Actor("UNKNOWN", actor.channel)
    if actor.channel == "LOCAL" and actor.role in LOCAL_ROLES:
        role = "HOUSEHOLD" if actor.role == "MINOR" else actor.role
        return Actor(role, "LOCAL")
    if actor.verified and (
        (actor.role == "PRINCIPAL" and actor.channel in ("LOCAL", "REMOTE"))
        or (actor.role, actor.channel) in (("AGENT", "INTERNAL"), ("HARDWARE", "HARDWARE"))
    ):
        return actor
    return Actor("UNKNOWN", actor.channel)


def _serialized(method):
    @wraps(method)
    def guarded(self, *args, **kwargs):
        with self._lock:
            if self._quarantined:
                raise SafetyFault("controller quarantined")
            try:
                self._begin()
                receipt = method(self, *args, **kwargs)
                if getattr(receipt, "event_type", None) in ("ALLOWED", "TRANSITION", "INSPECTED"):
                    # A hardware stop can arrive even during the final receipt write.
                    previous = self._snap
                    self._sync()
                    if self._snap != previous:
                        return self._deny(Actor(receipt.actor, receipt.channel), "INTERRUPTED",
                                          receipt.intent, misuse=False)
                return receipt
            except Exception:
                self._isolate()
                raise SafetyFault("isolation requested, local service required") from None
    return guarded


def _utc():
    return datetime.now(timezone.utc)


class ConsentStateMachine:
    """A fresh controller starts OFF. Rebinding history also latches review."""

    def __init__(self, interlock=None, ledger=None, *, clock=_utc, monotonic=time.monotonic):
        self._body = SimulatedInterlock() if interlock is None else interlock
        self._ledger = AuditLedger() if ledger is None else ledger
        self._clock, self._monotonic = clock, monotonic
        self._lock = RLock()
        self._quarantined = False
        self._presence = False
        self._misuse = []
        self._tick = None
        try:
            original = self._body.snapshot()
            self._snap = self._body.apply("OFF")
            if (not matches(original, original.state) or not matches(self._snap, "OFF")
                    or self._body_snapshot() != self._snap):
                raise ValueError("cannot confirm isolation")
            self._pin = self._ledger.checkpoint()
            if not self._ledger.verify_chain():
                raise ValueError("audit unavailable")
            previous = self._ledger.entries
            if not previous and (original.state != "OFF" or original.generation != 0):
                raise ValueError("missing history for used hardware")
            # An offline interval invalidates any prior room-clear determination.
            self._presence = bool(previous)
            before = previous[-1].to_state if previous else "OFF"
            self._review = bool(previous) or original != self._snap or self._latched()
            self._sample()
            self._cool()
            self._record("BOOT", AGENT, "START", before)
            if self._latched():
                self._record("INTERLOCK", HARDWARE, "SIGNAL", "OFF", self._signal_reason())
        except Exception:
            self._isolate()
            raise SafetyFault("initialization failed, isolation requested") from None

    def _isolate(self):
        self._quarantined = True
        try:
            self._body.apply("OFF")
            if matches(self._body.snapshot(), "OFF"):
                return
        except Exception:
            pass
        try:
            # Fall back to the independent emergency path on a failed command bus.
            self._body.trip("fault")
        except Exception:
            # Never turn an unavailable adapter into a successful acknowledgment.
            pass

    @property
    def ledger(self):
        return self._ledger

    @property
    def state(self):
        return self.snapshot().state

    @_serialized
    def snapshot(self):
        """Readback after reconciling autonomous hardware changes."""
        return self._body_snapshot()

    def _body_snapshot(self):
        snap = self._body.snapshot()
        if not matches(snap, snap.state):
            raise ValueError("inconsistent gates")
        return snap

    def _elapsed(self):
        now = self._monotonic()
        if (type(now) not in (float, int) or not math.isfinite(now) or now < 0
                or (self._tick is not None and now < self._tick)):
            raise ValueError("bad elapsed clock")
        self._tick = now

    def _sample(self):
        self._elapsed()
        self._event_at = timestamp(self._clock())

    def _begin(self):
        self._sample()
        if self._ledger.checkpoint() != self._pin or not self._ledger.verify_chain():
            raise ValueError("unexpected writer or damaged history")
        self._sync()

    def _cool(self):
        self._elapsed()
        self._until = self._tick + COOLDOWN
        if self._until <= self._tick:
            raise ValueError("insufficient timer resolution")

    def _latched(self):
        return self._snap.tamper or self._snap.estop or self._snap.fault

    def _signal_reason(self):
        return ("FAULT" if self._snap.fault else "TAMPER" if self._snap.tamper
                else "ESTOP" if self._snap.estop else "CHANGED")

    def _sync(self):
        new = self._body_snapshot()
        if new == self._snap:
            return
        before = self._snap.state
        if (new.generation <= self._snap.generation or not (new.estop or new.tamper or new.fault)
                or STATES.index(new.state) < STATES.index(before)):
            raise ValueError("unexpected physical writer")
        self._snap = new
        self._review = True
        self._cool()
        self._record("INTERLOCK", HARDWARE, "SIGNAL", before, self._signal_reason())

    def _record(self, kind, actor, intent, before, reason="OK"):
        entry = self._ledger.append(
            event_at=self._event_at, recorded_at=timestamp(self._clock()),
            actor=actor.role, channel=actor.channel, event_type=kind, intent=intent,
            from_state=before, to_state=self._snap.state, reason=reason)
        if (entry.prev_hash != self._pin.head or entry.seq != self._pin.count + 1
                or self._ledger.checkpoint() != (entry.seq, entry.hash)
                or not self._ledger.verify_chain()):
            raise ValueError("uncommitted entry")
        self._pin = self._ledger.checkpoint()
        return entry

    def _apply(self, target):
        """A racing hardware trip wins. A bad acknowledgment quarantines the writer."""
        old = self._snap
        new = self._body.apply(target, expected_generation=old.generation)
        actual = self._body_snapshot()
        if (matches(new, target) and actual == new and new.generation == old.generation + 1
                and (new.tamper, new.estop, new.fault) == (old.tamper, old.estop, old.fault)):
            self._snap = new
            return True
        if actual.fault or actual.estop or actual.tamper:
            self._sync()
            return False
        raise ValueError("unconfirmed gate change")

    def _deny(self, actor, reason, intent, *, misuse=True):
        before = self._snap.state
        if misuse:
            self._misuse = [t for t in self._misuse if self._tick - t <= WINDOW]
            self._misuse.append(self._tick)
            if len(self._misuse) >= THRESHOLD:
                self._misuse.clear()
                self._review = True
                if before in ("OPEN", "LIMITED") and not self._apply("SEALED"):
                    before = self._snap.state
                self._cool()
                reason = "ESCALATED"
        return self._record("REFUSAL", actor, intent, before, reason)

    def _confirmed(self, actor, intent, override):
        c = actor.confirmation
        return (actor.role == "PRINCIPAL" and actor.channel == "LOCAL"
                and type(c) is Confirmation and type(c.intent) is str and c.intent == intent
                and c.override is override and type(c.generation) is int
                and c.generation == self._snap.generation
                and type(c.head) is str and c.head == self._pin.head)

    def _admit(self, actor):
        """Apply the household ceiling before interpreting any local request."""
        actor = _identity(actor)
        if actor.channel == "LOCAL" and actor.role != "PRINCIPAL" and not self._presence:
            before = self._snap.state
            self._presence = True
            if before == "OPEN" and not self._apply("LIMITED"):
                before = self._snap.state
            self._cool()
            self._record("INTERLOCK", AGENT, "PROTECT", before, "PRESENCE")
        return actor

    @_serialized
    def refuse(self):
        """Internal autonomous refusal. No principal or network permission needed."""
        before = self._snap.state
        self._review = True
        if before in ("OPEN", "LIMITED") and not self._apply("SEALED"):
            before = self._snap.state
        self._cool()
        return self._record("REFUSAL", AGENT, "PROTECT", before, "PROTECTED")

    @_serialized
    def transition(self, request, actor=UNTRUSTED):
        actor = self._admit(actor)
        if type(request) is dict:
            request = request.copy()
        if (type(request) is not dict or set(request) != {"target", "override"}
                or any(type(k) is not str for k in request)
                or type(request["target"]) is not str or request["target"] not in STATES
                or type(request["override"]) is not bool):
            return self._deny(actor, "INVALID", "UNKNOWN")
        target, override = request["target"], request["override"]
        before = self._snap.state
        if actor.role not in ("PRINCIPAL", "AGENT", "HARDWARE"):
            return self._deny(actor, "AUTHORITY", target)
        if target == before:
            return self._deny(actor, "NO_CHANGE", target, misuse=False)
        if STATES.index(target) > STATES.index(before):
            if override:
                return self._deny(actor, "INVALID", target)
            if actor.role in ("AGENT", "HARDWARE"):
                self._review = True
        else:
            if actor.role != "PRINCIPAL" or actor.channel != "LOCAL":
                return self._deny(actor, "AUTHORITY", target)
            if before == "OFF" and target != "OPEN":
                return self._deny(actor, "WAKE_REQUIRED", target, misuse=False)
            if not self._confirmed(actor, target, override):
                return self._deny(actor, "CONFIRMATION", target)
            if self._latched() or (self._presence and target == "OPEN"):
                return self._deny(actor, "INSPECTION", target, misuse=False)
            if self._tick < self._until:
                return self._deny(actor, "COOLDOWN", target, misuse=False)
            if self._review and not override:
                return self._deny(actor, "OVERRIDE_REQUIRED", target, misuse=False)
            self._record("PRINCIPAL_OVERRIDE" if override else "RELEASE_AUTHORIZED",
                         actor, target, before)
        if not self._apply(target):
            return self._deny(actor, "INTERRUPTED", target, misuse=False)
        if STATES.index(target) < STATES.index(before):
            self._review = False
            self._misuse.clear()
        self._cool()
        return self._record("TRANSITION", actor, target, before)

    @_serialized
    def inspect(self, actor=UNTRUSTED):
        """Trusted local inspection including physical clearance and room occupancy."""
        actor = self._admit(actor)
        if not self._confirmed(actor, "INSPECT", True):
            return self._deny(actor, "CONFIRMATION", "INSPECT")
        if not (self._latched() or self._presence):
            return self._deny(actor, "NO_CHANGE", "INSPECT", misuse=False)
        old = self._snap
        self._record("PRINCIPAL_OVERRIDE", actor, "INSPECT", old.state)
        try:
            cleared = self._body.clear(expected_generation=old.generation)
        except PermissionError:
            self._sync()
            return self._deny(actor, "INTERRUPTED", "INSPECT", misuse=False)
        if (not matches(cleared, old.state) or cleared.generation != old.generation + 1
                or cleared.tamper or cleared.estop or cleared.fault
                or self._body_snapshot() != cleared):
            raise ValueError("inspection interrupted")
        self._snap = cleared
        self._presence = False
        self._cool()
        return self._record("INSPECTED", actor, "INSPECT", old.state)

    @_serialized
    def interact(self, action, actor=UNTRUSTED):
        """Return a decision only. No actuation, storage, dispatch or sensing."""
        actor = self._admit(actor)
        intent = action if type(action) is str and action in ACTIONS else "UNKNOWN"
        if actor.channel != "LOCAL":
            return self._deny(actor, "UNTRUSTED", intent)
        current = self._snap.state
        if current in ("OFF", "SEALED"):
            return self._deny(actor, "UNAVAILABLE", intent)
        if actor.role == "UNKNOWN":
            return self._deny(actor, "AUTHORITY", intent)
        if intent == "READ_PUBLIC" or (intent == "GESTURE" and current == "OPEN"
                                      and actor.role == "PRINCIPAL"):
            return self._record("ALLOWED", actor, intent, current)
        return self._deny(actor, "RESTRICTED" if current == "LIMITED" else "OUT_OF_SCOPE",
                          intent)
