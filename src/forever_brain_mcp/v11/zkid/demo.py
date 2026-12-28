"""Explicitly synthetic enrollment ceremony for the offline drop-in and its tests."""
import fcntl
import os
import time
from forever_brain_mcp.v11.compat.forever_brain import native
from forever_brain_mcp.v11.compat.forever_brain.wire import check
from forever_brain_mcp.v11.zkid import credential as c


def ceremony(store, now, subject="Synthetic Builder 27"):
    tag = c.token(8)
    provider, issuer = "provider-"+tag, "issuer-"+tag
    with store.transaction():
        provider_key = store.new_signer(provider, 2)
        issuer_key = store.new_signer(issuer, 4)
    agent, root = os.urandom(32), os.urandom(32)
    reviewers = [os.urandom(32) for _ in range(3)]
    observers = [os.urandom(32) for _ in range(2)]
    public = lambda keys: [native.public(k).hex() for k in keys]
    price = {"tier":"local-builder","currency":"USD","minor_units":0,"period_days":30}
    terms = c.issue_terms(store,provider,now-3600,now+86400*30,price,public(reviewers),public(observers),60)
    trust = {"provider":provider_key,"issuer":issuer_key,"terms":terms["id"],"pricing":price,"epoch":0}
    enrollment = c.enroll(subject, root, native.public(agent).hex(), terms["id"])
    wallet, escrow, shares = c.issue(store,issuer,enrollment,terms,trust,now)
    owner = {"wallet":wallet,"agent":agent.hex(),"trust":trust,"issuer":issuer}
    custody = {"reviewers":reviewers,"observers":observers,"shares":shares,"escrow":escrow}
    return owner, custody


def setup(store):
    with os.fdopen(os.open(store.path / "demo-enroll.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "a+b") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        owner = store.get("demo-wallet")
        if owner is None:
            owner, _ = ceremony(store,int(time.time()))
            with store.transaction():
                store.put("demo-wallet",owner)
        return {"issuer":owner["trust"]["issuer"]["root"],"terms":owner["trust"]["terms"],
                "credential":owner["wallet"]["credential"]["id"],"fixture":True}


def presentation(store, audience, full=False):
    owner = store.get("demo-wallet")
    check(owner is not None,"initialize the synthetic credential with zkid-demo-enroll")
    now = int(time.time())
    status = c.current_status(store,owner["issuer"],now)
    trust = dict(owner["trust"],epoch=status["body"]["epoch"])
    nonce = c.challenge(store,audience,now)
    proof = c.prove(owner["wallet"],bytes.fromhex(owner["agent"]),audience,nonce)
    receipt = c.consume(store,proof,trust,status,audience,now)
    return {"receipt":receipt,"proof":proof,"trust":trust,"current_status":status,"verified_at":now} if full else receipt
