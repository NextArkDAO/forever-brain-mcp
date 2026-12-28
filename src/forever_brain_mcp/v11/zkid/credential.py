"""Salted Merkle credentials, holder challenges, provider commitments and issuer status."""
import os
from forever_brain_mcp.v11.compat.forever_brain import native
from forever_brain_mcp.v11.compat.forever_brain.wire import canonical, check, fields, integer, digest_id
from forever_brain_mcp.v11.core.python import hybrid
from forever_brain_mcp.v11.crypto.aead_envelope import pack_backup

RULE = "two-observers-two-of-three-reviewers-v1"
LICENSE = "builder"
NAMES = ("license", "agent", "user_root", "serial")


def token(n=32):
    return os.urandom(n).hex()


def hash_object(label, value):
    return hybrid.digest(label, canonical(value)).hex()


def ed_sign(seed, role, body):
    return native.sign(seed, hybrid.domain(role) + canonical(body)).hex()


def ed_check(public, role, body, signature):
    check(native.verify(hybrid.hx(public, 32), hybrid.domain(role) + canonical(body),
                        hybrid.hx(signature, 64)), "invalid " + role + " signature")


def issue_terms(store, provider, start, end, pricing, reviewers, observers, appeal_seconds=86400):
    body = {"valid_from": start, "access_until": end, "pricing_hash": hash_object("pricing", pricing),
            "revocation_rule": RULE, "appeal_seconds": appeal_seconds, "reviewers": reviewers, "observers": observers}
    terms_shape(body)
    return store.sign(provider, "provider-terms", body)


def terms_shape(t):
    fields(t, "valid_from access_until pricing_hash revocation_rule appeal_seconds reviewers observers")
    check(integer(t["valid_from"]) and integer(t["access_until"], t["valid_from"]+1) and
          integer(t["appeal_seconds"], 60, 2592000) and digest_id(t["pricing_hash"]) and t["revocation_rule"] == RULE)
    check(type(t["reviewers"]) is list and len(t["reviewers"]) == 3 and
          type(t["observers"]) is list and len(t["observers"]) == 2)
    keys = t["reviewers"] + t["observers"]
    check(len(set(keys)) == 5 and all(digest_id(k) for k in keys), "roles must have distinct keys")


def verify_terms(terms, trust, now):
    t = hybrid.verify(trust["provider"], "provider-terms", terms)
    terms_shape(t)
    check(terms["id"] == trust["terms"] and t["pricing_hash"] == hash_object("pricing", trust["pricing"]),
          "provider terms or pricing differ from accepted agreement")
    check(integer(now) and t["valid_from"] <= now < t["access_until"], "outside guaranteed window")
    return t


def leaf(name, value, salt):
    hybrid.hx(salt, 32)
    return hash_object("attribute", [name, value, salt])


def branch(level, a, b):
    return hybrid.digest("attribute-node", bytes([level])+hybrid.hx(a,32)+hybrid.hx(b,32)).hex()


def attributes(values):
    salts = [token() for _ in NAMES]
    leaves = [leaf(k,v,s) for k,v,s in zip(NAMES,values,salts)]
    pairs = [branch(1,*leaves[:2]), branch(1,*leaves[2:])]
    openings = [{"name": k, "value": values[i], "salt": salts[i], "path": [leaves[i^1],pairs[(i//2)^1]]}
                for i,k in enumerate(NAMES)]
    return branch(2,*pairs), openings


def open_attribute(opening, name, root):
    fields(opening, "name value salt path")
    check(opening["name"] == name and type(opening["path"]) is list and len(opening["path"]) == 2)
    i = NAMES.index(name)
    node = leaf(name, opening["value"], opening["salt"])
    for level, other in enumerate(opening["path"], 1):
        node = branch(level, other, node) if i & 1 else branch(level, node, other)
        i >>= 1
    check(node == root, "invalid selective opening")
    return opening["value"]


def root_commitment(subject, root_public, blind):
    check(type(subject) is str and 0 < len(subject.encode()) <= 512)
    hybrid.hx(root_public, 32)
    hybrid.hx(blind, 32)
    return hash_object("user-root", [subject, root_public, blind])


def enroll(subject, user_seed, agent_public, terms_id):
    public = native.public(user_seed).hex()
    blind = token()
    body = {"serial": token(16), "agent": agent_public, "terms": terms_id,
            "root": root_commitment(subject, public, blind)}
    return {"body": body, "subject": subject, "root_public": public, "blind": blind,
            "consent": ed_sign(user_seed, "root-enrollment", body)}


def issue(store, issuer, enrollment, terms, trust, now):
    t = verify_terms(terms, trust, now)
    e, b = enrollment, enrollment["body"]
    fields(b, "serial agent terms root")
    hybrid.hx(b["serial"],16)
    hybrid.hx(b["agent"],32)
    check(b["terms"] == terms["id"] and b["root"] == root_commitment(e["subject"],e["root_public"],e["blind"]))
    ed_check(e["root_public"], "root-enrollment", b, e["consent"])
    root, op = attributes([LICENSE, b["agent"], b["root"], b["serial"]])
    cred = store.sign(issuer, "grant", {"serial": b["serial"], "attributes": root, "terms": b["terms"],
                                      "issued": now, "expires": t["access_until"]})
    hybrid.verify(trust["issuer"], "grant", cred)
    escrow, shares = pack_backup("attribution", cred["id"], canonical({"enrollment": e, "opening": op[2]}))
    return {"credential": cred, "terms": terms, "openings": op[:2]}, escrow, shares


def grant(wallet, trust, now):
    t = verify_terms(wallet["terms"], trust, now)
    b = hybrid.verify(trust["issuer"], "grant", wallet["credential"])
    fields(b, "serial attributes terms issued expires")
    hybrid.hx(b["serial"],16)
    check(digest_id(b["attributes"]) and b["terms"] == wallet["terms"]["id"] and integer(b["issued"]) and
          integer(b["expires"]) and t["valid_from"] <= b["issued"] <= now < b["expires"] <= t["access_until"],
          "invalid credential window or terms")
    return b


def current_status(store, issuer, now):
    with store.transaction():
        registry = store.get("registry/" + issuer) or {"epoch": 0, "revoked": [], "orders": {}}
        last = store.get("status/" + issuer)
        if last and last["body"]["epoch"] == registry["epoch"] and last["body"]["from"] <= now < last["body"]["until"]:
            return last
        status = store._sign(issuer, "status", dict(registry, **{"from": now, "until": now+120}))
        store.put("status/" + issuer, status)
        return status


def registry_status(status, trust, now):
    b = hybrid.verify(trust["issuer"], "status", status)
    fields(b, "epoch revoked orders from until")
    check(integer(trust["epoch"]) and integer(b["epoch"]) and b["epoch"] == trust["epoch"] and
          integer(b["from"]) and integer(b["until"]) and b["from"] <= now < b["until"] <= b["from"]+120 and
          type(b["revoked"]) is list and all(digest_id(k) for k in b["revoked"]) and
          sorted(set(b["revoked"])) == b["revoked"] and type(b["orders"]) is dict and
          set(b["orders"]) == set(b["revoked"]) and all(digest_id(v) for v in b["orders"].values()),
          "stale or untrusted status")
    return b


def check_status(cred, status, trust, now):
    b = registry_status(status,trust,now)
    check(cred["id"] not in b["revoked"], "credential revoked")


def challenge(store, audience, now):
    check(type(audience) is str and 0 < len(audience.encode()) <= 160 and integer(now))
    nonce = token()
    with store.transaction():
        store.db.execute("DELETE FROM challenges WHERE expires<=?", (now,))
        store.db.execute("INSERT INTO challenges VALUES (?,?,?)", (nonce,audience,now+60))
    return nonce


def transcript(wallet, audience, nonce):
    return {"credential": wallet["credential"]["id"], "terms": wallet["terms"]["id"],
            "openings": wallet["openings"], "audience": audience, "nonce": nonce}


def prove(wallet, agent_seed, audience, nonce):
    hybrid.hx(nonce,32)
    return dict(wallet, audience=audience, nonce=nonce,
                possession=ed_sign(agent_seed, "presentation", transcript(wallet, audience, nonce)))


def verify_private(proof, trust, status, audience, nonce, now):
    fields(proof, "credential terms openings audience nonce possession")
    hybrid.hx(nonce,32)
    check(proof["audience"] == audience and proof["nonce"] == nonce, "challenge or audience mismatch")
    b = grant(proof, trust, now)
    check_status(proof["credential"], status, trust, now)
    check(type(proof["openings"]) is list and len(proof["openings"]) == 2)
    role, agent = [open_attribute(o,k,b["attributes"]) for o,k in zip(proof["openings"],NAMES[:2])]
    check(role == LICENSE)
    ed_check(agent, "presentation", transcript(proof, audience, nonce), proof["possession"])
    return {"license": role, "agent": agent, "terms": b["terms"], "status_epoch": status["body"]["epoch"],
            "disclosed": ["license","agent"], "credential": proof["credential"]["id"]}


def consume(store, proof, trust, status, audience, now):
    with store.transaction():
        nonce = proof["nonce"]
        row = store.db.execute("SELECT audience,expires FROM challenges WHERE nonce=?", (nonce,)).fetchone()
        check(row and row[0] == audience and now < row[1], "expired, unissued or spent challenge")
        receipt = verify_private(proof, trust, status, audience, nonce, now)
        store.db.execute("DELETE FROM challenges WHERE nonce=?", (nonce,))
        return receipt
