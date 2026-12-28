"""Offline transport for Solar1 Merkle CRDT deltas and exact TC1 archive bytes."""
from forever_brain_mcp.v11.compat.forever_brain import engine
from forever_brain_mcp.v11.compat.forever_brain.wire import canonical, parse, check, fields, un64
from forever_brain_mcp.v11.core.python.hybrid import hx
from forever_brain_mcp.v11.crypto import aead_envelope as box


def offer(state, remote_summary, group_key, pin):
    engine.audit(state, pin)
    return box.seal(group_key, "crdt-delta", pin, canonical(engine.delta(state, remote_summary)))


def accept(state, group_key, packet, pin):
    delta = parse(box.unseal(group_key, "crdt-delta", pin, packet))
    copy = dict(state, events=list(state["events"]))
    engine.audit(copy, pin)
    engine.apply_delta(copy, delta, pin)
    engine.audit(copy, pin)
    return copy


def check_tc1(data):
    obj = parse(data)
    fields(obj, "format vault iv box")
    check(obj["format"] == "TC1" and len(un64(obj["box"])) >= 16, "expected TC1 archive")
    hx(obj["vault"], 16)
    un64(obj["iv"], 12)


def wrap_time_capsule(original, context):
    check_tc1(original)
    return box.pack_backup("time-capsule", context, original)


def unwrap_time_capsule(packet, holders, context):
    original = box.open_backup("time-capsule", context, packet, holders)
    check_tc1(original)
    return original
