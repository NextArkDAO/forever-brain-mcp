"""Strict FB1 reference-profile canonical JSON and domain-separated primitives."""
import base64
import hashlib
import json
import os
import re
from . import native

MAX = 2**53 - 1
RINGS = ("private", "commons")
OPS = ("remember", "supersede", "correct", "tombstone", "resolve")


def check(condition, message="invalid wire value"):
    if not condition:
        raise ValueError(message)


def integer(value, lo=0, hi=MAX):
    return type(value) is int and lo <= value <= hi


def ident(value):
    return isinstance(value, str) and bool(re.fullmatch("[A-Za-z0-9_-]{1,80}", value))


def digest_id(value):
    return isinstance(value, str) and bool(re.fullmatch("[0-9a-f]{64}", value))


def fields(obj, names):
    check(type(obj) is dict and set(obj) == set(names.split()), "unexpected or missing field")


def normalize(value, depth=0):
    check(depth < 64, "nesting limit")
    if isinstance(value, str):
        value.encode("utf-8")
    elif value is None or type(value) is bool or integer(value, -MAX):
        pass
    elif type(value) is list:
        return [normalize(item, depth + 1) for item in value]
    elif type(value) is dict:
        check(all(isinstance(k, str) for k in value))
        return {k: normalize(value[k], depth + 1)
                for k in sorted(value, key=lambda s: s.encode("utf-16-be"))}
    else:
        raise ValueError("unsupported JSON number or type")
    return value


def canonical(value):
    return json.dumps(normalize(value), ensure_ascii=False, separators=(",", ":")).encode()


def parse(data):
    def pairs(items):
        obj = dict(items)
        check(len(obj) == len(items), "duplicate JSON key")
        return obj
    if isinstance(data, bytes):
        data = data.decode("utf-8")
    return normalize(json.loads(data, object_pairs_hook=pairs))


def b64(data):
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def un64(value, size=None):
    check(isinstance(value, str) and bool(re.fullmatch("[A-Za-z0-9_-]*", value)))
    data = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    check(b64(data) == value and (size is None or len(data) == size))
    return data


def fresh(n=16):
    return b64(os.urandom(n))


def tag(label, data=b""):
    return ("FB1/" + label).encode() + b"\0" + data


def hash_id(label, data=b""):
    return hashlib.sha256(tag(label, data)).hexdigest()


def signed(label, body, seed):
    eid = hash_id(label, canonical(body))
    sig = native.sign(un64(seed, 32), tag("sig/" + label, bytes.fromhex(eid)))
    return {"body": body, "id": eid, "sig": b64(sig)}


def authenticated(label, obj, key):
    fields(obj, "body id sig")
    eid = hash_id(label, canonical(obj["body"]))
    check(obj["id"] == eid and native.verify(un64(key, 32), tag("sig/" + label, bytes.fromhex(eid)),
                                             un64(obj["sig"], 64)), "invalid signature or hash")
    return obj["body"]


def seal(key, kind, value):
    nonce = os.urandom(12)
    body = native.aead(True, un64(key, 32), nonce, canonical(value), tag("box/" + kind))
    return {"v": 1, "kind": kind, "nonce": b64(nonce), "box": b64(body)}


def unseal(key, kind, box):
    fields(box, "v kind nonce box")
    check(integer(box["v"], 1, 1) and box["kind"] == kind)
    return parse(native.aead(False, un64(key, 32), un64(box["nonce"], 12),
                             un64(box["box"]), tag("box/" + kind)))
