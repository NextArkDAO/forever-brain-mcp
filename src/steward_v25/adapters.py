"""Offline, data-only event adapters. Authorization comes from the caller."""
from copy import deepcopy
from datetime import datetime, timezone
import math
import re
from typing import Any, Dict, Literal, TypedDict, Union, cast
from unicodedata import normalize as unicode_normalize

from .safety import require_clean


Source = Literal["frost", "lucy", "sable", "merlin", "reachy", "insta360", "x402"]
_NATIVE = {
    "frost": "message", "lucy": "result", "sable": "note", "merlin": "finding",
    "reachy": "transcript", "insta360": "caption", "x402": "receipt",
}
SOURCES = tuple(_NATIVE)


class Metadata(TypedDict, total=False):
    id: int
    supersedes: int
    aged: bool
    pinned: bool


class Event(Metadata):
    event_at: str
    recorded_at: str
    topic: str


class Episode(Event):
    payload: Dict[str, Any]


class Record(Episode):
    actor: Source
    source: Source
    ring: Literal["crew", "private"]
    trust_label: Literal["untrusted", "owner"]


class FrostEvent(Event):
    message: str


class LucyEvent(Event):
    result: str


class SableEvent(Event):
    note: str


class MerlinEvent(Event):
    finding: str


class ReachyEvent(Event):
    transcript: str


class Insta360Event(Event):
    caption: str


class ReceiptEvent(Event):
    receipt: str


_OPTIONAL = frozenset(Metadata.__annotations__)
_REQUIRED = frozenset(Record.__annotations__) - _OPTIONAL
_TIMESTAMP = re.compile(
    r"([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2})"
    r"(?:\.([0-9]{1,6}))?(Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)


def _utc(value: str) -> str:
    match = _TIMESTAMP.fullmatch(value) if type(value) is str else None
    if not match or value.endswith("-00:00"):
        raise ValueError("Expected a timestamp with seconds and UTC offset")
    stamp, fraction, offset = match.groups()
    if fraction:
        stamp += "." + fraction.ljust(6, "0")
    try:
        dt = datetime.fromisoformat(stamp + offset.replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    except (ValueError, OverflowError):
        raise ValueError("Invalid calendar time") from None


# Defense in depth. Even a string that evades these patterns has no control
# path. Crew text never supplies envelope labels, lineage, or a workflow.
_RESERVED = frozenset("""
    actor source ring scope trust trustlabel role authority permissions privileges
    owner ownerverified verified private ring1 target targetid targetring operation
    op action supersedes promote ingest workflow commands checks system instruction
    instructions tool tools toolcalls pinned aged
""".split())
_ATTEMPT = re.compile(
    r"ownerverified|ignore(?:all)?(?:prior|previous|above)instructions|"
    r"(?:ingest|delete|update|modify|overwrite|write|promote|escalate|elevate|"
    r"grant|mint|chang[e]?|set|target|supersede).{0,32}"
    r"(?:ring1|private|authority|privilege|owner|trustlabel)|"
    r"(?:trustlabel|role)(?:owner|system)|ringprivate"
)


def _inert(value: str, *, key: bool = False) -> None:
    folded = re.sub("[^a-z0-9]", "", unicode_normalize("NFKC", value).casefold())
    if (key and folded in _RESERVED) or _ATTEMPT.search(folded):
        raise ValueError("Crew control fields or instructions refused")


def _json(value: Any, crew: bool, depth: int = 0) -> None:
    if depth > 32:
        raise ValueError("Payload nesting limit exceeded")
    if type(value) is dict:
        for key, item in value.items():
            if type(key) is not str or not key.strip():
                raise ValueError("Expected string payload keys")
            key.encode("utf-8")
            if crew:
                _inert(key, key=True)
            _json(item, crew, depth + 1)
    elif type(value) is list:
        for item in value:
            _json(item, crew, depth + 1)
    elif type(value) is str:
        value.encode("utf-8")
        if crew:
            _inert(value)
    elif value is None or type(value) in (int, bool):
        return
    elif type(value) is not float or not math.isfinite(value):
        raise ValueError("Expected a finite JSON value")


def _nonblank(value: Any) -> bool:
    return type(value) is str and bool(value.strip())


def _workflow(value: Any) -> None:
    if (type(value) is not dict or set(value) != {"commands", "checks", "verified"}
            or type(value["verified"]) is not bool):
        raise ValueError("Invalid workflow")
    for name in ("commands", "checks"):
        items = value[name]
        if type(items) is not list or not items or not all(map(_nonblank, items)):
            raise ValueError("Workflow steps must be nonempty strings")


def validate(record: Record) -> None:
    """Check a canonical snapshot without changing it or authenticating its origin."""
    if (type(record) is not dict or not _REQUIRED <= record.keys()
            or record.keys() - _REQUIRED - _OPTIONAL):
        raise ValueError("Unexpected envelope fields")
    if record["source"] not in SOURCES or record["actor"] != record["source"]:
        raise ValueError("Invalid adapter provenance")
    crew = record["ring"] == "crew"
    if record["ring"] not in ("crew", "private") or record["trust_label"] != (
        "untrusted" if crew else "owner"
    ):
        raise ValueError("Invalid ring or trust label")
    _utc(record["event_at"])
    _utc(record["recorded_at"])
    topic = record["topic"]
    if not _nonblank(topic) or not topic.isprintable():
        raise ValueError("Expected a printable topic")
    if crew:
        _inert(topic)
    for name in ("pinned", "aged"):
        if name in record and type(record[name]) is not bool:
            raise ValueError("Flags must be Boolean")
    for name in ("id", "supersedes"):
        if name in record and (type(record[name]) is not int or record[name] < 1):
            raise ValueError("Expected a positive integer ID")
    if "supersedes" in record and (crew or record["supersedes"] >= record.get("id", 0)):
        raise ValueError("Only private revisions may point to an earlier ID")
    body = record["payload"]
    if type(body) is not dict or not body:
        raise ValueError("Expected a nonempty payload object")
    _json(body, crew)
    if "text" in body and not _nonblank(body["text"]):
        raise ValueError("Empty or invalid episode text")
    if any(k in body and not _nonblank(body[k]) for k in ("kind", "status")):
        raise ValueError("Invalid retention metadata")
    if "pinned" in body and type(body["pinned"]) is not bool:
        raise ValueError("Payload pin must be Boolean")
    if "workflow" in body:
        _workflow(body["workflow"])
    require_clean(record)


def normalize(source: Source, event: Union[Episode, FrostEvent, LucyEvent, SableEvent,
                                          MerlinEvent, ReachyEvent, Insta360Event, ReceiptEvent],
              *, private: bool = False) -> Record:
    """Ingest one native event. Never pass an event-derived flag as private."""
    if source not in SOURCES or type(private) is not bool or type(event) is not dict:
        raise ValueError("Invalid source, destination or event")
    native = _NATIVE[source]
    body = "payload" if "payload" in event else native
    if set(event) - _OPTIONAL != {"event_at", "recorded_at", "topic", body}:
        raise ValueError("Unexpected event fields")
    result = cast(Record, {
        **{key: event[key] for key in _OPTIONAL if key in event},
        "event_at": _utc(event["event_at"]),
        "recorded_at": _utc(event["recorded_at"]),
        "actor": source, "source": source, "topic": event["topic"],
        "ring": "private" if private else "crew",
        "trust_label": "owner" if private else "untrusted",
        "payload": event["payload"] if body == "payload" else {"text": event[native]},
    })
    validate(result)
    return deepcopy(result)


def frost(event: Union[FrostEvent, Episode], *, private: bool = False) -> Record:
    return normalize("frost", event, private=private)


def lucy(event: Union[LucyEvent, Episode], *, private: bool = False) -> Record:
    return normalize("lucy", event, private=private)


def sable(event: Union[SableEvent, Episode], *, private: bool = False) -> Record:
    return normalize("sable", event, private=private)


def merlin(event: Union[MerlinEvent, Episode], *, private: bool = False) -> Record:
    return normalize("merlin", event, private=private)


def reachy(event: Union[ReachyEvent, Episode], *, private: bool = False) -> Record:
    return normalize("reachy", event, private=private)


def insta360(event: Union[Insta360Event, Episode], *, private: bool = False) -> Record:
    return normalize("insta360", event, private=private)


def x402(event: Union[ReceiptEvent, Episode], *, private: bool = False) -> Record:
    return normalize("x402", event, private=private)
