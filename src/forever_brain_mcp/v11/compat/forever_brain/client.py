"""Portable encrypted local replicas. All writers in either runtime use the same lock and rename."""
import hashlib
import os
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from . import engine, grants, merkle, native, search, shares
from .wire import b64, canonical, check, fields, fresh, ident, parse, seal, un64, unseal


def millis():
    return time.time_ns() // 1000000


def save(path, value):
    fd, name = tempfile.mkstemp(prefix=".fb-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(canonical(value))
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
        dirfd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(dirfd)
        finally:
            os.close(dirfd)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def check_replica(s, c):
    fields(c, "v vault pin device seed key owner")
    fields(s, "genesis events epoch spent revoked")
    g = engine.genesis(s, c["pin"])
    check(type(c["v"]) is int and c["v"] == 1 and c["vault"] == g["vault"]
          and b64(native.public(un64(c["seed"], 32))) == g["members"].get(c["device"]))
    if c["owner"] is not None:
        check(b64(native.public(un64(c["owner"], 32))) == g["owner"])
    un64(s["epoch"], 16)
    for name in ("revoked", "spent"):
        check(type(s[name]) is list and len(set(s[name])) == len(s[name]))
        for item in s[name]:
            un64(item, 16)
    return engine.audit(s, c["pin"])


@contextmanager
def new_directory(path):
    """Publish a complete new replica or household in one same-filesystem rename."""
    name = hashlib.sha256(os.fsencode(path.name)).hexdigest()
    lock = path.parent / (".fb-create-" + name)
    lock.mkdir(mode=0o700)
    try:
        if os.path.lexists(path):
            raise FileExistsError(str(path))
        with tempfile.TemporaryDirectory(prefix=".fb-build-", dir=path.parent) as stage:
            ready = Path(stage) / "ready"
            ready.mkdir(mode=0o700)
            yield ready
            if os.path.lexists(path):
                raise FileExistsError(str(path))
            os.rename(ready, path)
    finally:
        lock.rmdir()


def install_files(directory, state, credential):
    check_replica(state, credential)
    save(directory / "vault.fb", seal(credential["key"], "state", state))
    save(directory / "device.fbkey", credential)


class Vault:
    def __init__(self, path):
        self.path = Path(path)
        self.credential = parse((self.path / "device.fbkey").read_bytes())
        self.read()

    @classmethod
    def install(cls, path, state, cred):
        path = Path(path)
        with new_directory(path) as ready:
            install_files(ready, state, cred)
        return cls(path)

    @classmethod
    def create(cls, path, device="M6"):
        state, keys = engine.household([device])
        return cls.install(path, state, keys[0])

    @classmethod
    def create_group(cls, path, names):
        path = Path(path)
        state, keys = engine.household(names)
        with new_directory(path) as ready:
            for k in keys:
                device_path = ready / k["device"]
                device_path.mkdir(mode=0o700)
                install_files(device_path, state, k)
        return {k["device"]: cls(path / k["device"]) for k in keys}

    def read(self):
        state = unseal(self.credential["key"], "state", parse((self.path / "vault.fb").read_bytes()))
        check_replica(state, self.credential)
        return state

    @contextmanager
    def transaction(self):
        lock = self.path / ".fb-lock"
        until = time.monotonic() + 5
        while True:
            try:
                lock.mkdir()
                break
            except FileExistsError:
                if time.monotonic() >= until:
                    raise ValueError("writer lock busy")
                time.sleep(0.015)
        try:
            state = self.read()
            yield state
            save(self.path / "vault.fb", seal(self.credential["key"], "state", state))
        finally:
            lock.rmdir()

    def write(self, op, ring, topic, text, *, now=None, **options):
        with self.transaction() as state:
            return engine.append(state, self.credential, op, ring, topic, text,
                                 millis() if now is None else now, **options)

    def remember(self, topic, text, ring="private", **options):
        return self.write("remember", ring, topic, text, **options)

    def supersede(self, record, topic, text, ring="private", **options):
        return self.write("supersede", ring, topic, text, record=record, **options)

    def recall(self, query="", ring="private", topic=None, now=None, limit=10):
        return search.recall(self.read(), ring, topic, query, millis() if now is None else now, limit)

    def trace(self, ring, topic, record):
        return trace_rows(self.read(), ring, topic, record)

    def audit(self):
        return engine.audit(self.read(), self.credential["pin"])

    def inclusion(self, eid):
        s = engine.summary(self.read())
        return {"root": s["root"], "proof": merkle.proof(s["ids"], eid)}

    def backup(self):
        key = fresh(32)
        archive = seal(key, "recovery", {"credential": self.credential, "state": self.read()})
        return archive, shares.split(un64(key))

    @classmethod
    def restore(cls, path, archive, a, b, pin):
        bundle = unseal(b64(shares.recover(a, b)), "recovery", archive)
        cred, state = bundle["credential"], bundle["state"]
        check(cred["pin"] == pin, "wrong household fingerprint")
        check_replica(state, cred)
        state.update(epoch=fresh(), spent=[], revoked=[])
        return cls.install(path, state, cred)


def trace_rows(state, ring, topic, record):
    check(ident(record) and ident(topic) and ring in ("private", "commons"))
    states, _ = engine.graph(state["events"])
    rows = []
    for e in state["events"]:
        b = e["body"]
        if engine.scope(b) == (ring, topic, record) and states[e["id"]] == "accepted":
            rows.append({"id": e["id"], "op": b["op"], "text": b["text"], "hlc": b["hlc"],
                         "recordedAt": b["recordedAt"], "eventAt": b["eventAt"],
                         "parents": b["parents"], "trust": "untrusted-data" if ring == "commons" else "owner-data"})
    return sorted(rows, key=lambda row: (row["hlc"], row["id"]))


class SyncPeer:
    def __init__(self, vault):
        self.vault = vault

    def summary(self):
        return engine.summary(self.vault.read())

    def delta(self, remote):
        return seal(self.vault.credential["key"], "delta", engine.delta(self.vault.read(), remote))

    def apply(self, encrypted):
        c = self.vault.credential
        packet = unseal(c["key"], "delta", encrypted)
        with self.vault.transaction() as s:
            engine.apply_delta(s, packet, c["pin"])
            return engine.summary(s)

    def exchange(self, other):
        other.apply(self.delta(other.summary()))
        return self.apply(other.delta(self.summary()))


class GrantManager:
    def __init__(self, vault):
        self.vault = vault

    def create(self, ring, topic, audience, actions, ttl=300, now=None):
        with self.vault.transaction() as s:
            return grants.issue(s, self.vault.credential, ring, topic, audience, actions, ttl,
                                int(time.time()) if now is None else now)

    def revoke(self, jti):
        with self.vault.transaction() as s:
            grants.revoke(s, self.vault.credential, jti)

    def verify(self, token, ring, topic, audience, action, now=None):
        with self.vault.transaction() as s:
            return grants.authorize(s, self.vault.credential, token, ring, topic, audience, action,
                                    int(time.time()) if now is None else now)

    def disclose(self, token, ring, topic, audience, action, query="", record=None, limit=10, now=None):
        with self.vault.transaction() as s:
            clock = millis() if now is None else now
            grants.authorize(s, self.vault.credential, token, ring, topic, audience, action, clock//1000)
            if action == "recall":
                return search.recall(s, ring, topic, query, clock, limit, disclosure=True)
            return trace_rows(s, ring, topic, record)


class ForeverBrainClient:
    def __init__(self, path):
        self.vault = Vault(path)
        self.sync = SyncPeer(self.vault)
        self.grants = GrantManager(self.vault)

    def remember(self, *args, **kwargs):
        return self.vault.remember(*args, **kwargs)

    def recall(self, *args, **kwargs):
        return self.vault.recall(*args, **kwargs)
