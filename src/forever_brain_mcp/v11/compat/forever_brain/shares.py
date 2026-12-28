"""A random linear polynomial per seed byte over the AES GF(256) field."""
import hmac
import os
from .wire import b64, canonical, check, fields, fresh, hash_id, integer, un64


def mul(a, b):
    out = 0
    for _ in range(8):
        if b & 1:
            out ^= a
        a = ((a << 1) ^ (0x11b if a & 128 else 0)) & 255
        b >>= 1
    return out


def inverse(a):
    check(a != 0)
    out = 1
    for bit in bin(254)[2:]:
        out = mul(out, out)
        if bit == "1":
            out = mul(out, a)
    return out


def split(secret):
    check(isinstance(secret, bytes) and len(secret) == 32, "expected 256-bit recovery key")
    slope, batch = os.urandom(32), fresh()
    commit = hash_id("secret", un64(batch) + secret)
    shares = []
    for x in (1, 2, 3):
        body = {"v": 1, "set": batch, "x": x, "commit": commit,
                "y": b64(bytes(a ^ mul(x, b) for a, b in zip(secret, slope)))}
        shares.append(dict(body, check=hash_id("share", canonical(body))))
    return shares


def recover(a, b):
    for s in (a, b):
        fields(s, "v set x commit y check")
        check(integer(s["v"], 1, 1) and integer(s["x"], 1, 3))
        un64(s["set"], 16)
        un64(s["y"], 32)
        check(hash_id("share", canonical({k: v for k, v in s.items() if k != "check"})) == s["check"])
    check(a["set"] == b["set"] and a["commit"] == b["commit"] and a["x"] != b["x"],
          "two distinct shares from the same set required")
    d = inverse(a["x"] ^ b["x"])
    y1, y2 = un64(a["y"]), un64(b["y"])
    secret = bytes(u ^ mul(a["x"], mul(u ^ v, d)) for u, v in zip(y1, y2))
    check(hmac.compare_digest(hash_id("secret", un64(a["set"]) + secret), a["commit"]),
          "recovery commitment failed")
    return secret
