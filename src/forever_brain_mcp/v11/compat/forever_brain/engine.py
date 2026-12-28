"""Signed replica history. Graph classification is a pure function of the complete inventory."""
from collections import Counter
from . import native, merkle
from .wire import (MAX, OPS, RINGS, authenticated, b64, check, digest_id, fields, fresh,
                   ident, integer, signed, un64)


def household(names):
    names = list(names)
    check(1 <= len(names) <= 32 and all(ident(x) for x in names) and len(set(names)) == len(names))
    seeds = {n: fresh(32) for n in names}
    owner, key, vault = fresh(32), fresh(32), fresh()
    pub = lambda s: b64(native.public(un64(s, 32)))
    g = signed("genesis", {"v": 1, "vault": vault, "owner": pub(owner),
                           "members": {n: pub(s) for n, s in seeds.items()}}, owner)
    credentials = [{"v": 1, "vault": vault, "pin": g["id"], "device": n, "seed": seeds[n],
                    "key": key, "owner": owner if n == names[0] else None} for n in names]
    return {"genesis": g, "events": [], "epoch": fresh(), "revoked": [], "spent": []}, credentials


def genesis(snapshot, pin):
    g = snapshot["genesis"]
    fields(g["body"], "v vault owner members")
    b = authenticated("genesis", g, g["body"]["owner"])
    check(g["id"] == pin and integer(b["v"], 1, 1), "genesis pin mismatch")
    un64(b["vault"], 16)
    check(type(b["members"]) is dict and 1 <= len(b["members"]) <= 32)
    for n, pub in b["members"].items():
        check(ident(n))
        un64(pub, 32)
    return b


def event_check(e, g):
    b = e["body"]
    fields(b, "v vault device seq prev hlc recordedAt eventAt op record ring topic parents text authority")
    check(integer(b["recordedAt"]) and (b["eventAt"] is None or integer(b["eventAt"])))
    check(integer(b["v"], 1, 1) and b["vault"] == g["vault"] and b["device"] in g["members"])
    check(integer(b["seq"], 1) and (b["prev"] is None if b["seq"] == 1 else digest_id(b["prev"])))
    check(type(b["hlc"]) is list and len(b["hlc"]) == 2 and all(integer(n) for n in b["hlc"])
          and b["hlc"][0] >= b["recordedAt"])
    check(b["op"] in OPS and ident(b["record"]) and ident(b["topic"]) and b["ring"] in RINGS)
    ps = b["parents"]
    check(type(ps) is list and len(ps) <= 256 and all(digest_id(p) for p in ps)
          and sorted(set(ps)) == ps and (not ps) == (b["op"] == "remember"))
    check(len(ps) >= 2 if b["op"] == "resolve" else len(ps) <= 1)
    check(type(b["text"]) is str and len(b["text"].encode()) <= 16384
          and (not b["text"]) == (b["op"] == "tombstone"))
    check(integer(b["authority"], 0, 100) and (b["ring"] == "private" or b["authority"] == 0))
    authenticated("event", e, g["members"][b["device"]])


def scope(b):
    return b["ring"], b["topic"], b["record"]


def graph(events):
    lookup = {e["id"]: e["body"] for e in events}
    counts = Counter((b["device"], b["seq"]) for b in lookup.values())
    status, heads = {}, {}
    for eid, b in sorted(lookup.items(), key=lambda pair: (pair[1]["hlc"], pair[0])):
        deps = b["parents"] + ([b["prev"]] if b["prev"] else [])
        prev = lookup.get(b["prev"])
        invalid = (counts[b["device"], b["seq"]] > 1
                   or (prev and (prev["device"] != b["device"] or prev["seq"] + 1 != b["seq"]))
                   or any(scope(lookup[p]) != scope(b) for p in b["parents"] if p in lookup)
                   or any(lookup[p]["hlc"] >= b["hlc"] or status.get(p) == "quarantined"
                          for p in deps if p in lookup))
        if invalid:
            status[eid] = "quarantined"
        elif any(status.get(p) != "accepted" for p in deps):
            status[eid] = "pending"
        else:
            status[eid] = "accepted"
            current = heads.setdefault(scope(b), set())
            current.difference_update(b["parents"])
            current.add(eid)
    return status, heads


def audit(state, pin):
    g = genesis(state, pin)
    seen = set()
    for e in state["events"]:
        event_check(e, g)
        check(e["id"] not in seen, "duplicate stored event")
        seen.add(e["id"])
    status, heads = graph(state["events"])
    return {"root": merkle.root(seen), "count": len(seen),
            **{label: sum(v == label for v in status.values())
               for label in ("accepted", "pending", "quarantined")},
            "conflicts": sum(len(h) > 1 for h in heads.values())}


def merge(state, events, pin):
    g = genesis(state, pin)
    combined = {e["id"]: e for e in state["events"]}
    for e in events:
        event_check(e, g)
        check(e["id"] not in combined or combined[e["id"]] == e, "id collision")
        combined[e["id"]] = e
    state["events"] = [combined[k] for k in sorted(combined)]


def append(state, cred, op, ring, topic, text, now, record=None, parents=None, authority=None, event_at=None):
    events = state["events"]
    status, heads = graph(events)
    mine = [e for e in events if e["body"]["device"] == cred["device"]]
    check(all(status[e["id"]] == "accepted" for e in mine), "writer chain is pending or frozen")
    last = max(mine, key=lambda e: e["body"]["seq"], default=None)
    check(integer(now))
    observed = max([e["body"]["hlc"] for e in events if status[e["id"]] == "accepted"],
                   default=[0, 0])
    clock = [now, 0] if now > observed[0] else [observed[0], observed[1] + 1]
    if record is None:
        check(op == "remember")
        record = fresh()
    current = heads.get((ring, topic, record), set())
    if parents is None:
        check(len(current) <= 1 or op == "resolve", "conflict requires explicit resolution")
        parents = sorted(current) if op != "remember" else []
    if op == "resolve":
        check(len(current) > 1 and set(parents) == current, "resolution must name all current heads")
    elif op != "remember":
        check(len(parents) == 1 and set(parents) <= current, "select a current head")
    else:
        check(not current, "record already exists")
    b = {"v": 1, "vault": cred["vault"], "device": cred["device"], "seq": len(mine) + 1,
         "prev": last["id"] if last else None, "hlc": clock, "recordedAt": now, "eventAt": event_at,
         "op": op, "record": record,
         "ring": ring, "topic": topic, "parents": sorted(parents), "text": text,
         "authority": authority if authority is not None else (75 if ring == "private" else 0)}
    e = signed("event", b, cred["seed"])
    merge(state, [e], cred["pin"])
    return e


def summary(state):
    ids = sorted(e["id"] for e in state["events"])
    return {"v": 1, "pin": state["genesis"]["id"], "ids": ids, "root": merkle.root(ids)}


def validate_summary(s, pin):
    fields(s, "v pin ids root")
    check(integer(s["v"], 1, 1) and s["pin"] == pin and type(s["ids"]) is list
          and s["ids"] == merkle.ordered(s["ids"]) and merkle.root(s["ids"]) == s["root"],
          "invalid inventory commitment")


def delta(state, remote):
    local = summary(state)
    validate_summary(remote, local["pin"])
    known = set(remote["ids"])
    return {"base": remote, "target": local, "events": [e for e in state["events"] if e["id"] not in known]}


def apply_delta(state, packet, pin):
    fields(packet, "base target events")
    for s in (packet["base"], packet["target"]):
        validate_summary(s, pin)
    base = set(packet["base"]["ids"])
    check(base <= {e["id"] for e in state["events"]}, "receiver lacks base")
    offered = [e["id"] for e in packet["events"]]
    check(len(offered) == len(set(offered)) and set(offered) == set(packet["target"]["ids"]) - base,
          "incomplete or substituted delta")
    merge(state, packet["events"], pin)
