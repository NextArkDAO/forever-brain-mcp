"""Local single-writer ledger. A committed transaction owns every released WOTS+ leaf."""
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from forever_brain_mcp.v11.compat.forever_brain import engine
from forever_brain_mcp.v11.compat.forever_brain.client import Vault as SolarVault, new_directory
from forever_brain_mcp.v11.compat.forever_brain.wire import canonical, parse, check, fields, integer, digest_id, b64, seal, unseal
from forever_brain_mcp.v11.core.python import hybrid
from forever_brain_mcp.v11.crypto import aead_envelope as box


def verify_view(view, pin, expected_tip=None):
    fields(view, "initial entries")
    key = view["initial"]
    check(hybrid.key_id(key) == pin and isinstance(view["entries"], list) and view["entries"], "untrusted genesis")
    tip, used, epochs, counts = None, set(), {pin}, {}
    roots = {key["root"]}
    for pos, e in enumerate(view["entries"]):
        kind = e["kind"]
        check(kind in ("genesis", "memory", "rotate", "checkpoint") and ((pos == 0) == (kind == "genesis")),
              "unexpected ledger record")
        b = hybrid.verify(key, kind, e)
        fields(b, "vault seq prev payload")
        check(b["vault"] == pin and integer(b["seq"], pos, pos) and b["prev"] == tip, "broken SHA-256 chain")
        slot = (e["kid"], e["sig"]["leaf"])
        check(slot not in used, "one-time slot reused")
        used.add(slot)
        data = b["payload"]
        if kind == "genesis":
            check(data == {"profile": "local-writer-v1"}, "invalid genesis")
        elif kind == "memory":
            fields(data, "text ring")
            check(data["ring"] in ("private", "commons") and type(data["text"]) is str and
                  0 < len(data["text"].encode()) <= 16384, "invalid memory")
        elif kind == "rotate":
            fields(data, "next")
            key = data["next"]
            kid = hybrid.key_id(key)
            check(kid not in epochs and key["root"] not in roots, "cannot reactivate a retired root")
            roots.add(key["root"])
            epochs.add(kid)
        else:
            fields(data, "profile pin root count accepted pending quarantined conflicts")
            check(data["profile"] == "FB1/Solar1" and digest_id(data["pin"]) and digest_id(data["root"])
                  and all(integer(data[n]) for n in ("count","accepted","pending","quarantined","conflicts"))
                  and data["count"] == data["accepted"] + data["pending"] + data["quarantined"], "invalid checkpoint")
        counts[kind] = counts.get(kind, 0) + 1
        tip = e["id"]
    check(expected_tip is None or tip == expected_tip, "trusted head mismatch")
    return {"pin": pin, "tip": tip, "events": len(view["entries"]), "epochs": len(epochs),
            "active": hybrid.key_id(key), "current_suite": key["suite"], "kinds": counts,
            "policy": "ed25519 AND wots+merkle"}


def checkpoint(source, pin):
    check(digest_id(pin), "supply the independently held Solar1 genesis pin")
    path = Path(source)
    if path.is_dir():
        legacy = SolarVault(path)  # decrypts only the explicitly supplied replica
        check(legacy.credential["pin"] == pin, "legacy genesis pin mismatch")
        state = legacy.read()
    else:
        state = parse(path.read_bytes())
    return dict(engine.audit(state, pin), profile="FB1/Solar1", pin=pin)


class Store:
    def __init__(self, path):
        self.path = Path(path).resolve()
        self.master = (self.path / "local.key").read_bytes()
        check(len(self.master) == 32)
        self.db = sqlite3.connect((self.path / "ledger.db").as_uri() + "?mode=rw", uri=True,
                                  timeout=15, isolation_level=None)
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("PRAGMA fullfsync=ON")

    def close(self):
        self.db.close()

    @classmethod
    def create(cls, path, height=3, suite=hybrid.SUITE):
        p = Path(path).resolve()
        with new_directory(p) as stage:
            with os.fdopen(os.open(stage / "local.key", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
                f.write(os.urandom(32))
                f.flush()
                os.fsync(f.fileno())
            with os.fdopen(os.open(stage / "transport.key", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as key:
                key.write(os.urandom(32))
            os.close(os.open(stage / "ledger.db", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
            conn = sqlite3.connect(stage / "ledger.db")
            conn.executescript("""CREATE TABLE state (name TEXT PRIMARY KEY, value BLOB NOT NULL);
                CREATE TABLE log (seq INTEGER PRIMARY KEY, entry BLOB NOT NULL);
                CREATE TABLE challenges (nonce TEXT PRIMARY KEY, audience TEXT NOT NULL, expires INTEGER NOT NULL);""")
            conn.close()
            child = cls(stage)
            try:
                with child.transaction():
                    first = child.new_signer("writer", height, suite)
                    child.put("initial", first)
                    child.put("head", {"size": 0, "tip": None})
                    child._append("genesis", {"profile": "local-writer-v1"})
            finally:
                child.close()
        return cls(p)

    @contextmanager
    def transaction(self, write=True):
        self.db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        try:
            yield
            self.db.execute("COMMIT")
        except BaseException:
            if self.db.in_transaction:
                self.db.execute("ROLLBACK")
            raise

    def put(self, name, value):
        check(self.db.in_transaction, "transaction required")
        data = canonical(seal(b64(self.master), "fb11/" + name, value))
        self.db.execute("INSERT OR REPLACE INTO state VALUES (?,?)", (name, data))

    def get(self, name):
        row = self.db.execute("SELECT value FROM state WHERE name=?", (name,)).fetchone()
        return None if row is None else unseal(b64(self.master), "fb11/" + name, parse(row[0]))

    @property
    def pin(self):
        return hybrid.key_id(self.get("initial"))

    def new_signer(self, name, height=3, suite=hybrid.SUITE):
        check(self.db.in_transaction and self.get("signer/" + name) is None, "signer already exists")
        return self._install(name, height, suite)

    def _install(self, name, height, suite):
        seed = os.urandom(32)
        key, levels = hybrid.keygen(seed, height, suite)
        self.put("signer/" + name, {"seed": seed.hex(), "key": key, "levels": levels, "next": 0})
        return key

    def _sign(self, name, kind, body):
        check(self.db.in_transaction, "signatures may be released only after commit")
        s = self.get("signer/" + name)
        check(s is not None, "unknown signer")
        e = hybrid.sign_at(bytes.fromhex(s["seed"]), s["key"], s["levels"], s["next"], kind, body)
        s["next"] += 1
        self.put("signer/" + name, s)
        return e

    def sign(self, name, kind, body):
        check(name != "writer", "ledger writer is reserved")
        with self.transaction():
            result = self._sign(name, kind, body)
        return result

    def _append(self, kind, payload):
        head = self.get("head")
        body = {"vault": self.pin, "seq": head["size"], "prev": head["tip"], "payload": payload}
        event = self._sign("writer", kind, body)
        data = canonical(seal(b64(self.master), "fb11/event/" + str(head["size"]), event))
        self.db.execute("INSERT INTO log VALUES (?,?)", (head["size"], data))
        self.put("head", {"size": head["size"] + 1, "tip": event["id"]})
        return event

    def _rotate(self, suite):
        writer = self.get("signer/writer")
        next_key = self.new_signer("pending", writer["key"]["height"], suite)
        event = self._append("rotate", {"next": next_key})
        self.put("signer/writer", self.get("signer/pending"))
        self.db.execute("DELETE FROM state WHERE name='signer/pending'")
        return event

    def rotate(self, suite):
        with self.transaction():
            self.checked_view()
            return self._rotate(suite)

    def _reserve_record(self):
        s = self.get("signer/writer")
        if s["next"] >= (1 << s["key"]["height"]) - 1:
            self._rotate(s["key"]["suite"])

    def remember(self, text, ring="private"):
        check(type(text) is str and 0 < len(text.encode()) <= 16384 and ring in ("private", "commons"), "invalid memory")
        with self.transaction():
            self.checked_view()
            self._reserve_record()
            return self._append("memory", {"text": text, "ring": ring})

    def migrate(self, source, legacy_pin):
        summary = checkpoint(source, legacy_pin)
        with self.transaction():
            view, _ = self.checked_view()
            for e in view["entries"]:
                if e["kind"] == "checkpoint" and e["body"]["payload"] == summary:
                    return e
            self._reserve_record()
            return self._append("checkpoint", summary)

    def checked_view(self, pin=None, expected_tip=None):
        head = self.get("head")
        rows = self.db.execute("SELECT seq,entry FROM log ORDER BY seq")
        view = {"initial": self.get("initial"), "entries": [
            unseal(b64(self.master), "fb11/event/" + str(n), parse(data)) for n, data in rows]}
        audit = verify_view(view, pin if pin is not None else self.pin, head["tip"])
        check(head["size"] == audit["events"] and (expected_tip is None or audit["tip"] == expected_tip),
              "trusted count/head mismatch")
        return view, audit

    def snapshot(self, pin=None, tip=None):
        with self.transaction(False):
            return self.checked_view(pin, tip)

    def recall(self, query, ring="private"):
        check(type(query) is str and ring in ("private","commons"))
        view, _ = self.snapshot()
        return [dict(id=e["id"], text=e["body"]["payload"]["text"], ring=ring) for e in view["entries"]
                if e["kind"] == "memory" and e["body"]["payload"]["ring"] == ring and
                query.lower() in e["body"]["payload"]["text"].lower()]


def export_delta(view, pin, known, secret):
    verify_view(view, pin)
    check(integer(known, 0, len(view["entries"])))
    body = {"initial": view["initial"], "base": known,
            "prev": view["entries"][known-1]["id"] if known else None, "suffix": view["entries"][known:]}
    return box.seal(secret, "log-delta", pin, canonical(body))


def merge_delta(view, pin, secret, envelope):
    delta = parse(box.unseal(secret, "log-delta", pin, envelope))
    fields(delta, "initial base prev suffix")
    check(hybrid.key_id(delta["initial"]) == pin and isinstance(delta["suffix"], list))
    have = [] if view is None else view["entries"]
    if view is not None:
        verify_view(view, pin)
    base = delta["base"]
    check(integer(base, 0, len(have)) and (have[base-1]["id"] if base else None) == delta["prev"], "missing delta base")
    overlap = min(len(have)-base, len(delta["suffix"]))
    check(have[base:base+overlap] == delta["suffix"][:overlap], "divergent writer history")
    merged = {"initial": delta["initial"], "entries": have + delta["suffix"][overlap:]}
    verify_view(merged, pin)
    return merged


def backup_history(store):
    view, audit = store.snapshot()
    return box.pack_backup("history-backup", audit["pin"], canonical(view))


def recover_history(envelope, holders, pin, tip=None):
    view = parse(box.open_backup("history-backup", pin, envelope, holders))
    verify_view(view, pin, tip)
    return view
