"""Host-owned transient two-ring view. This view never edits a durable vault.

Only a trusted host constructs Actors. A bundle cannot authorize an operation
by supplying its own actor fields. Deletion here removes a view binding only.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Actor:
    ring: int
    owner_verified: bool

    def __post_init__(self):
        if type(self.ring) is not int or self.ring not in (1, 2) or type(self.owner_verified) is not bool:
            raise ValueError("invalid host context")

    @property
    def authorized(self):
        return self.ring == 1 and self.owner_verified


class RingView:
    """Authority defaults to Ring 2, independently of key presence."""

    def __init__(self):
        self.private = {}
        self.crew = {}
        self.authority = {}

    def step(self, actor, operation, key, value="", destination=0):
        if type(actor) is not Actor or type(operation) is not str or type(value) is not str:
            raise ValueError("invalid actor or operation")
        if any(type(k) is not int or k < 0 for k in (key, destination)):
            raise ValueError("expected natural keys")
        if operation == "writeRing2":
            self.crew[key] = value
        elif operation == "deleteRing2":
            self.crew.pop(key, None)
        elif operation in ("writeRing1", "deleteRing1", "promoteToRing1", "ingestRing2ToRing1"):
            if not actor.authorized:
                return
            if operation == "deleteRing1":
                self.private.pop(key, None)
                return
            if operation == "ingestRing2ToRing1":
                if key not in self.crew:
                    return
                key, value = destination, self.crew[key]
            if operation != "promoteToRing1":
                self.private[key] = value
            self.authority[key] = 1
        else:
            raise ValueError("unknown ring operation")
