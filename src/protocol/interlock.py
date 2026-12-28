"""Local single-writer gate contract and deterministic in-memory simulation.

The controller owns this interface. A generation binds its decision to an
observation, never to a person's identity. Hardware emergency inputs must trip
independently of the controller, including while an audit write is pending.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, fields, replace
from threading import Lock
from typing import Optional


_RANK = {"OPEN": 0, "LIMITED": 1, "SEALED": 2, "OFF": 3}


@dataclass(frozen=True)
class Snapshot:
    state: str
    generation: int
    tamper: bool
    estop: bool
    fault: bool
    actuators_locked: bool
    sensors_locked: bool
    mic_muted: bool
    camera_shut: bool
    ports_sealed: bool
    chassis_sealed: bool
    powered: bool


_FIELDS = frozenset(field.name for field in fields(Snapshot))


def _image(state, generation, tamper=False, estop=False, fault=False):
    locked = state != "OPEN"
    return Snapshot(
        state=state, generation=generation, tamper=tamper, estop=estop, fault=fault,
        actuators_locked=locked, sensors_locked=locked, mic_muted=locked,
        camera_shut=locked, ports_sealed=locked, chassis_sealed=locked,
        powered=state != "OFF",
    )


def matches(snapshot: Snapshot, state: str) -> bool:
    """Require a complete, consistent readback, including the latch invariants."""
    if type(snapshot) is not Snapshot or type(state) is not str or state not in _RANK:
        return False
    if vars(snapshot).keys() != _FIELDS:
        return False
    if type(snapshot.state) is not str or snapshot.state != state:
        return False
    if type(snapshot.generation) is not int or not 0 <= snapshot.generation < (1 << 53):
        return False
    # Dataclass equality alone would treat integer 1 as an asserted lock.
    if any(type(value) is not bool for name, value in vars(snapshot).items()
           if name not in ("state", "generation")):
        return False
    if snapshot.fault and state != "OFF":
        return False
    if (snapshot.tamper or snapshot.estop) and state not in ("SEALED", "OFF"):
        return False
    return snapshot == _image(state, snapshot.generation, snapshot.tamper,
                              snapshot.estop, snapshot.fault)


class PhysicalInterlock(ABC):
    """Every successful change advances generation and publishes one readback."""

    @abstractmethod
    def snapshot(self) -> Snapshot:
        """Read all gates together. Never substitute the requested state."""

    @abstractmethod
    def apply(self, state: str, *, expected_generation: Optional[int] = None) -> Snapshot:
        """Tighten immediately. A release needs current generation and no latches."""

    @abstractmethod
    def trip(self, kind: str) -> Snapshot:
        """Revoke outstanding decisions and latch a stop, tamper or fault."""

    @abstractmethod
    def clear(self, *, expected_generation: int) -> Snapshot:
        """Acknowledge local inspection without waking or releasing any gate."""


InterlockController = PhysicalInterlock


class SimulatedInterlock(PhysicalInterlock):
    """One lock serializes the compare and whole-image swap.

    A jam models transfer to independent fail-safe isolation and power cut.
    This model cannot establish actual shutter position or stopping distance.
    """

    def __init__(self):
        self._lock = Lock()
        self._current = _image("OFF", 0)

    def snapshot(self):
        with self._lock:
            return replace(self._current)

    def _commit(self, state, *, tamper=False, estop=False, fault=False):
        self._current = _image(state, self._current.generation + 1, tamper, estop, fault)
        return replace(self._current)

    def apply(self, state, *, expected_generation=None):
        with self._lock:
            old = self._current
            if type(state) is not str or state not in _RANK:
                return self._commit("OFF", tamper=old.tamper, estop=old.estop, fault=True)
            if state == old.state:
                return replace(old)
            if _RANK[state] < _RANK[old.state]:
                if (type(expected_generation) is not int
                        or expected_generation != old.generation
                        or old.tamper or old.estop or old.fault):
                    return replace(old)
            return self._commit(state, tamper=old.tamper, estop=old.estop, fault=old.fault)

    def trip(self, kind):
        with self._lock:
            old = self._current
            if type(kind) is not str or kind not in ("tamper", "estop"):
                # Includes actuator and seal jams, and unrecognized fault inputs.
                return self._commit("OFF", tamper=old.tamper, estop=old.estop, fault=True)
            return self._commit(
                "OFF" if old.state == "OFF" else "SEALED",
                tamper=old.tamper or kind == "tamper",
                estop=old.estop or kind == "estop", fault=old.fault,
            )

    def clear(self, *, expected_generation):
        with self._lock:
            old = self._current
            if type(expected_generation) is not int or expected_generation != old.generation:
                raise PermissionError("inspection no longer current")
            return self._commit(old.state)
