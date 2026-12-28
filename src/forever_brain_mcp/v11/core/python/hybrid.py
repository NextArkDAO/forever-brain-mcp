"""FB-1.1 stateful WOTS+ Merkle profile. sign_at is internal to a durable slot allocator."""
import hashlib
import hmac
import struct
from forever_brain_mcp.v11.compat.forever_brain import native
from forever_brain_mcp.v11.compat.forever_brain.wire import canonical, check, fields, integer, digest_id

SCHEMA = "fb-1.1"
SUITE = "ed25519+hashpqc-wots-merkle-sha256"
SUITE4 = "ed25519+hashpqc-wots4-merkle-sha256"
SUITES = {SUITE: 4, SUITE4: 2}  # log2 of the Winternitz base
KINDS = {"genesis", "memory", "rotate", "checkpoint", "grant", "provider-terms", "status"}


def domain(label):
    return ("FB11/" + label).encode("ascii") + b"\0"


def digest(label, data):
    return hashlib.sha256(domain(label) + data).digest()


def hx(value, length):
    check(isinstance(value, str) and len(value) == 2 * length, "wrong hex length")
    raw = bytes.fromhex(value)
    check(raw.hex() == value, "noncanonical hex")
    return raw


def derive(master, suite, height):
    check(isinstance(master, bytes) and len(master) == 32 and suite in SUITES and integer(height, 2, 8))
    base = hmac.digest(master, domain("key") + suite.encode() + bytes([height]), "sha256")
    return tuple(hmac.digest(base, domain(k), "sha256") for k in ("ed", "pub", "wots", "random"))


def digits(message, bits):
    mask = (1 << bits) - 1
    data = [(byte >> shift) & mask for byte in message for shift in range(8-bits, -1, -bits)]
    checksum = sum(mask - d for d in data)
    size = (len(data) * mask).bit_length()
    return data + [(checksum >> (i * bits)) & mask for i in reversed(range((size + bits - 1) // bits))]


def start(sk, leaf, chain):
    return hmac.digest(sk, domain("ots") + struct.pack(">HH", leaf, chain), "sha256")


def chain(value, pubseed, leaf, number, first, stop):
    address = pubseed + struct.pack(">HH", leaf, number)
    for step in range(first, stop):
        addr = address + bytes([step])
        key, mask = digest("chain/key", addr), digest("chain/mask", addr)
        masked = (int.from_bytes(value, "big") ^ int.from_bytes(mask, "big")).to_bytes(32, "big")
        value = digest("chain/f", key + masked)
    return value


def leaf_node(pubseed, i, endpoints):
    return digest("leaf", pubseed + struct.pack(">H", i) + b"".join(endpoints))


def parent(pubseed, level, i, a, b):
    return digest("node", pubseed + struct.pack(">BH", level, i) + a + b)


def keygen(master, height=3, suite=SUITE):
    ed, pubseed, sk, _ = derive(master, suite, height)
    bits = SUITES[suite]
    length, last = len(digits(bytes(32), bits)), (1 << bits) - 1
    nodes = [leaf_node(pubseed, i, (chain(start(sk, i, j), pubseed, i, j, 0, last)
                                   for j in range(length))) for i in range(1 << height)]
    levels = [[n.hex() for n in nodes]]
    for level in range(1, height + 1):
        nodes = [parent(pubseed, level, i // 2, nodes[i], nodes[i+1]) for i in range(0, len(nodes), 2)]
        levels.append([n.hex() for n in nodes])
    key = {"suite": suite, "height": height, "ed": native.public(ed).hex(),
           "pubseed": pubseed.hex(), "root": nodes[0].hex()}
    return key, levels


def key_id(key):
    fields(key, "suite height ed pubseed root")
    check(key["suite"] in SUITES and integer(key["height"], 2, 8), "unknown signing profile")
    for name in ("ed", "pubseed", "root"):
        hx(key[name], 32)
    return digest("key-id", canonical(key)).hex()


def header(key, kind, body):
    check(kind in KINDS and type(body) is dict)
    return {"schema_v": SCHEMA, "sig_suite": key["suite"], "kind": kind, "kid": key_id(key),
            "id": digest("content/" + kind, canonical(body)).hex()}


def message(head, index):
    return domain("signature") + canonical(dict(head, leaf=index))


def ots_digest(randomizer, key, index, msg):
    return digest("message", randomizer + hx(key["root"], 32) + struct.pack(">H", index) + msg)


def sign_at(master, key, levels, index, kind, body):
    check(integer(index, 0, (1 << key["height"]) - 1), "one-time key exhausted")
    head = header(key, kind, body)
    msg = message(head, index)
    ed, pubseed, sk, prf = derive(master, key["suite"], key["height"])
    randomizer = hmac.digest(prf, msg, "sha256")
    ds = digits(ots_digest(randomizer, key, index, msg), SUITES[key["suite"]])
    vector = [chain(start(sk, index, j), pubseed, index, j, 0, d) for j, d in enumerate(ds)]
    path = [level[(index >> h) ^ 1] for h, level in enumerate(levels[:-1])]
    return dict(head, body=body, sig={"ed": native.sign(ed, msg).hex(), "leaf": index,
                                     "r": randomizer.hex(), "wots": b"".join(vector).hex(), "path": path})


def verify(key, kind, envelope):
    fields(envelope, "schema_v sig_suite kind kid id body sig")
    head = header(key, kind, envelope["body"])
    check(all(envelope[k] == v for k, v in head.items()), "signature policy, key or content mismatch")
    sig = envelope["sig"]
    fields(sig, "ed leaf r wots path")
    i, h, bits = sig["leaf"], key["height"], SUITES[key["suite"]]
    check(integer(i, 0, (1 << h) - 1), "bad leaf")
    msg = message(head, i)
    check(native.verify(hx(key["ed"], 32), msg, hx(sig["ed"], 64)), "Ed25519 verification failed")
    ds = digits(ots_digest(hx(sig["r"], 32), key, i, msg), bits)
    vector = hx(sig["wots"], 32 * len(ds))
    pubseed = hx(key["pubseed"], 32)
    node = leaf_node(pubseed, i, (chain(vector[32*j:32*j+32], pubseed, i, j, d, (1 << bits)-1)
                                  for j, d in enumerate(ds)))
    check(type(sig["path"]) is list and len(sig["path"]) == h, "bad authentication path")
    for level, sibling in enumerate(sig["path"], 1):
        other = hx(sibling, 32)
        a, b = (other, node) if i & 1 else (node, other)
        i >>= 1
        node = parent(pubseed, level, i, a, b)
    check(hmac.compare_digest(node, hx(key["root"], 32)), "WOTS+ or Merkle verification failed")
    return envelope["body"]
