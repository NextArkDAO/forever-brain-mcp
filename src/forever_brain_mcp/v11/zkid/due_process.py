"""Purpose-bound authorization and 2-of-3 custody for the identity opening."""
from forever_brain_mcp.v11.compat.forever_brain import native
from forever_brain_mcp.v11.compat.forever_brain.wire import canonical, check, parse, fields, integer, digest_id
from forever_brain_mcp.v11.crypto.aead_envelope import open_backup, seal, unseal
from forever_brain_mcp.v11.zkid.credential import (hash_object, ed_sign, ed_check, grant, verify_terms, open_attribute, root_commitment, registry_status)


def attestation(seed, domain, body):
    return {"by": native.public(seed).hex(), "sig": ed_sign(seed, domain, body)}


def attestations(items, allowed, quorum, domain, body):
    check(type(items) is list and quorum <= len(items) <= len(allowed), "insufficient endorsements")
    seen = set()
    for item in items:
        fields(item, "by sig")
        key = item["by"]
        check(key in allowed and key not in seen, "unauthorized or duplicate endorser")
        ed_check(key, domain, body, item["sig"])
        seen.add(key)
    return seen


def evaluate(bundle, wallet, trust, purpose, recipient, now):
    terms = verify_terms(wallet["terms"], trust, now)
    grant(wallet, trust, now)
    fields(bundle, "evidence observers order reviewers")
    f = bundle["evidence"]
    fields(f, "case credential finding environment observed records")
    check(digest_id(f["case"]) and f["credential"] == wallet["credential"]["id"])
    check(f["finding"] == "confirmed-unauthorized-private-export" and f["environment"] == "production",
          "outside the harm predicate")
    ids = f["records"]
    check(type(ids) is list and 100 <= len(ids) <= 10000 and all(digest_id(x) for x in ids)
          and ids == sorted(set(ids)), "100 distinct verified record commitments required")
    check(integer(f["observed"]) and 0 <= now - f["observed"] <= 604800, "stale evidence")
    attestations(bundle["observers"], terms["observers"], 2, "observation", f)
    o = bundle["order"]
    fields(o, "case credential evidence purpose recipient notice notice_at expires")
    check(o["case"] == f["case"] and o["credential"] == f["credential"] and
          o["evidence"] == hash_object("evidence", f) and digest_id(o["notice"]) and
          purpose in ("attribute-identity","revoke-license") and o["purpose"] == purpose and
          digest_id(recipient) and o["recipient"] == recipient, "order scope mismatch")
    check(integer(o["notice_at"]) and integer(o["expires"]) and f["observed"] <= o["notice_at"] and
          o["notice_at"] + terms["appeal_seconds"] <= now < o["expires"] <=
          o["notice_at"] + terms["appeal_seconds"] + 86400, "notice or appeal window")
    reviewers = attestations(bundle["reviewers"], terms["reviewers"], 2, "due-process-order", o)
    return hash_object("order", o), reviewers


def route_commitment(transport_key):
    check(type(transport_key) is bytes and len(transport_key) == 32)
    return hash_object("holder-transport", transport_key.hex())


def recipient_id(routes):
    check(len(routes) == 3 and len(set(routes)) == 3 and all(digest_id(k) for k in routes))
    return hash_object("release-recipient", routes)


def release_share(reviewer_seed, share, bundle, wallet, trust, routes, transport_key, now):
    recipient = recipient_id(routes)
    oid, approved = evaluate(bundle,wallet,trust,"attribute-identity",recipient,now)
    key = native.public(reviewer_seed).hex()
    reviewers = wallet["terms"]["body"]["reviewers"]
    check(key in approved and share["x"] == reviewers.index(key) + 1, "holder or slot mismatch")
    index = share["x"] - 1
    check(route_commitment(transport_key) == routes[index], "wrong recipient route")
    packet = seal(transport_key,"holder-release",oid,canonical(share))
    body = {"order": oid, "recipient": recipient, "slot": index+1, "packet": packet}
    return dict(body, attestation=attestation(reviewer_seed,"escrow-release",body))


def attribute(escrow, releases, bundle, wallet, trust, recipient_keys, now):
    routes = [route_commitment(key) for key in recipient_keys]
    recipient = recipient_id(routes)
    oid, approved = evaluate(bundle,wallet,trust,"attribute-identity",recipient,now)
    check(type(releases) is list and len(releases) == 2, "two custody releases required")
    holders, seen = [], set()
    for rel in releases:
        fields(rel, "order recipient slot packet attestation")
        a = rel["attestation"]
        key = a["by"]
        check(rel["order"] == oid and rel["recipient"] == recipient and key in approved and key not in seen and
              integer(rel["slot"],1,3) and rel["slot"] == wallet["terms"]["body"]["reviewers"].index(key)+1,
              "release scope mismatch")
        ed_check(key,"escrow-release",{k: rel[k] for k in ("order","recipient","slot","packet")},a["sig"])
        share = parse(unseal(recipient_keys[rel["slot"]-1],"holder-release",oid,rel["packet"]))
        check(share["x"] == rel["slot"])
        seen.add(key)
        holders.append(share)
    cred = wallet["credential"]
    secret = parse(open_backup("attribution",cred["id"],escrow,holders))
    e = secret["enrollment"]
    root = open_attribute(secret["opening"],"user_root",cred["body"]["attributes"])
    check(root == root_commitment(e["subject"],e["root_public"],e["blind"]) == e["body"]["root"] and
          e["body"]["serial"] == cred["body"]["serial"] and e["body"]["terms"] == wallet["terms"]["id"])
    agent = open_attribute(wallet["openings"][1],"agent",cred["body"]["attributes"])
    check(e["body"]["agent"] == agent)
    ed_check(e["root_public"],"root-enrollment",e["body"],e["consent"])
    return {"case": bundle["order"]["case"], "subject": e["subject"], "order": oid}


def revoke(store, issuer, bundle, wallet, trust, now):
    issuer_id = trust["issuer"]["ed"]
    oid, _ = evaluate(bundle,wallet,trust,"revoke-license",issuer_id,now)
    cid = wallet["credential"]["id"]
    with store.transaction():
        check(store.get("signer/"+issuer)["key"] == trust["issuer"], "wrong registry authority")
        key = "registry/" + issuer
        reg = store.get(key) or {"epoch": 0, "revoked": [], "orders": {}}
        if cid not in reg["revoked"]:
            next_epoch = reg["epoch"]+1
            commitment = hash_object("revocation-receipt",{"at":now,"epoch":next_epoch,"order":oid})
            reg = {"epoch": next_epoch, "revoked": sorted(reg["revoked"]+[cid]),
                   "orders": {**reg["orders"], cid:commitment}}
            store.put("revocation/"+issuer+"/"+cid, {"at":now,"bundle":bundle,"epoch":reg["epoch"]})
            store.put(key,reg)
        return reg["epoch"]


def verify_revocation_receipt(receipt, wallet, trust, current_status, now):
    fields(receipt, "at bundle epoch")
    status = registry_status(current_status,trust,now)
    cid = wallet["credential"]["id"]
    check(integer(receipt["at"],0,now) and integer(receipt["epoch"],1,status["epoch"]) and
          cid in status["orders"], "missing revocation commitment")
    oid, _ = evaluate(receipt["bundle"],wallet,trust,"revoke-license",trust["issuer"]["ed"],receipt["at"])
    commitment = hash_object("revocation-receipt",{"at":receipt["at"],"epoch":receipt["epoch"],"order":oid})
    check(commitment == status["orders"][cid], "wrong revocation receipt")
    return {"credential":cid,"order":oid,"epoch":receipt["epoch"]}
