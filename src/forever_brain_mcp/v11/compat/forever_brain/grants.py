from .wire import (RINGS, authenticated, check, fields, fresh, ident, integer, signed, un64)


def issue(state, cred, ring, topic, audience, actions, ttl, now):
    check(cred["owner"] is not None, "controller required")
    check(ring in RINGS and ident(topic) and ident(audience) and type(actions) is list
          and actions and all(a in ("recall", "trace") for a in actions) and integer(ttl, 1, 86400)
          and integer(now) and integer(now + ttl))
    return signed("grant", {"v": 1, "pin": cred["pin"], "epoch": state["epoch"], "jti": fresh(), "ring": ring,
                            "topic": topic, "aud": audience, "actions": sorted(set(actions)),
                            "iat": now, "exp": now + ttl}, cred["owner"])


def authorize(state, cred, token, ring, topic, audience, action, now, consume=True):
    check(cred["owner"] is not None, "live controller required")
    b = authenticated("grant", token, state["genesis"]["body"]["owner"])
    fields(b, "v pin epoch jti ring topic aud actions iat exp")
    un64(b["jti"], 16)
    check(integer(b["v"], 1, 1) and b["pin"] == cred["pin"] and b["epoch"] == state["epoch"] and ring in RINGS
          and (ring, topic, audience) == (b["ring"], b["topic"], b["aud"])
          and action in ("recall", "trace") and action in b["actions"] and integer(now)
          and integer(b["iat"]) and integer(b["exp"]) and b["iat"] <= now < b["exp"]
          and b["exp"] - b["iat"] <= 86400 and b["jti"] not in state["revoked"]
          and b["jti"] not in state["spent"], "grant denied")
    if consume:
        state["spent"].append(b["jti"])
    return True


def revoke(state, cred, jti):
    check(cred["owner"] is not None, "controller required")
    un64(jti, 16)
    if jti not in state["revoked"]:
        state["revoked"].append(jti)
