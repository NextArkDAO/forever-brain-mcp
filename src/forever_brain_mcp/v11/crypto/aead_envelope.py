"""Authenticated DEK wrapping, payload encryption and independent recovery holders."""
import hmac
import os
from forever_brain_mcp.v11.compat.forever_brain import native
from forever_brain_mcp.v11.compat.forever_brain.shares import mul, inverse
from forever_brain_mcp.v11.compat.forever_brain.wire import b64, un64, canonical, check, fields, integer, digest_id
from forever_brain_mcp.v11.core.python.hybrid import SCHEMA, domain

AEAD = "aes-256-gcm+hkdf-sha256"
PURPOSES = {"crdt-delta", "log-delta", "time-capsule", "history-backup", "attribution", "holder-release"}


def hkdf(secret, salt, info):
    check(isinstance(secret, bytes) and len(secret) == 32, "expected 256-bit key")
    prk = hmac.digest(salt, secret, "sha256")
    return hmac.digest(prk, info + b"\x01", "sha256")


def aad(head, role):
    return domain("aead/" + role) + canonical(head)


def seal(secret, purpose, context, data):
    check(purpose in PURPOSES and digest_id(context) and isinstance(data, bytes))
    salt, dek, wrap_iv, iv = os.urandom(32), os.urandom(32), os.urandom(12), os.urandom(12)
    head = {"schema_v": SCHEMA, "aead": AEAD, "purpose": purpose, "context": context,
            "salt": b64(salt), "wrap_iv": b64(wrap_iv), "iv": b64(iv)}
    wrap_aad, data_aad = aad(head, "wrap"), aad(head, "data")
    wrapped = native.aead(True, hkdf(secret, salt, wrap_aad), wrap_iv, dek, wrap_aad)
    box = native.aead(True, hkdf(dek, salt, data_aad), iv, data, data_aad + wrapped)
    return {"header": head, "wrapped_key": b64(wrapped), "ciphertext": b64(box)}


def unseal(secret, purpose, context, envelope):
    fields(envelope, "header wrapped_key ciphertext")
    h = envelope["header"]
    fields(h, "schema_v aead purpose context salt wrap_iv iv")
    check(purpose in PURPOSES and digest_id(context) and
          (h["schema_v"], h["aead"], h["purpose"], h["context"]) == (SCHEMA, AEAD, purpose, context),
          "wrong AEAD context")
    salt, iv, wrap_iv = un64(h["salt"], 32), un64(h["iv"], 12), un64(h["wrap_iv"], 12)
    wrap_aad, data_aad = aad(h, "wrap"), aad(h, "data")
    wrapped = un64(envelope["wrapped_key"], 48)
    dek = native.aead(False, hkdf(secret, salt, wrap_aad), wrap_iv, wrapped, wrap_aad)
    return native.aead(False, hkdf(dek, salt, data_aad), iv, un64(envelope["ciphertext"]), data_aad + wrapped)


def split(secret):
    check(isinstance(secret, bytes) and len(secret) == 32)
    batch, slope = b64(os.urandom(16)), os.urandom(32)
    return [{"set": batch, "x": x, "y": b64(bytes(a ^ mul(x, b) for a, b in zip(secret, slope)))}
            for x in (1, 2, 3)]


def recover(a, b):
    for share in (a, b):
        fields(share, "set x y")
        un64(share["set"], 16)
        check(integer(share["x"], 1, 3))
    check(a["set"] == b["set"] and a["x"] != b["x"], "two distinct matching holders required")
    factor = mul(a["x"], inverse(a["x"] ^ b["x"]))
    return bytes(u ^ mul(factor, u ^ v) for u, v in zip(un64(a["y"], 32), un64(b["y"], 32)))


def pack_backup(purpose, context, data):
    master = os.urandom(32)
    return seal(master, purpose, context, data), split(master)


def open_backup(purpose, context, envelope, holders):
    check(len(holders) == 2, "supply two holders")
    return unseal(recover(*holders), purpose, context, envelope)
