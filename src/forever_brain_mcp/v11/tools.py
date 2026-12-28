"""Local MCP adapters for the v1.1 signed commitment ledger.

The owner chooses the vault directory in server configuration. Tool arguments never
specify filesystem paths, transport secrets, signing seeds, or reader trust roots.
"""
from contextlib import closing
import hashlib
import os
from pathlib import Path
import re
import sqlite3
import stat

DEFAULT_SUITE = "ed25519+hashpqc-wots-merkle-sha256"
ALT_SUITE = "ed25519+hashpqc-wots4-merkle-sha256"
MAX_PACKET = 4 * 1024 * 1024
DIGEST = re.compile(r"[0-9a-f]{64}")
MARKER = "fb11/sha256/"


def _guard(path, directory=False):
    info = path.lstat()
    typ = stat.S_ISDIR if directory else stat.S_ISREG
    if not (info.st_uid == os.geteuid() and typ(info.st_mode) and
            stat.S_IMODE(info.st_mode) in ((0o700,) if directory else (0o400, 0o600)) and
            (directory or info.st_nlink == 1)):
        raise ValueError("Expected private owner-controlled v1.1 storage.")


def _key(path, size):
    _guard(path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        value = f.read(size + 1)
    if len(value) != size:
        raise ValueError("Invalid v1.1 transport configuration.")
    return value


def _state(parent, init=False):
    from .core.python.vault import Store
    if init and not os.path.lexists(parent):
        parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    _guard(parent, directory=True)
    path = parent / "fb11"
    if init and not os.path.lexists(path):
        return Store.create(path)
    if not os.path.lexists(path):
        raise ValueError("Initialize the v1.1 ledger with fb11_init first.")
    _guard(path, directory=True)
    for name in ("local.key", "ledger.db"):
        _guard(path / name)
    for name in ("transport.key", "peer.key", "peer.pin", "demo-enroll.lock",
                 "ledger.db-journal", "ledger.db-wal", "ledger.db-shm"):
        if os.path.lexists(path / name):
            _guard(path / name)
    return Store(path)


def _commit(s, value):
    if not isinstance(value, str) or not DIGEST.fullmatch(value):
        raise ValueError("Expected a lowercase SHA-256 fingerprint.")
    e = s.remember(MARKER + value, "commons")
    return {"commitment": value, "pin": s.pin, "tip": e["id"], "suite": e["sig_suite"]}


def _public(view):
    for e in view["entries"]:
        if e["kind"] == "memory":
            p = e["body"]["payload"]
            if (p["ring"] != "commons" or not p["text"].startswith(MARKER) or
                    not DIGEST.fullmatch(p["text"][len(MARKER):])):
                raise ValueError("Only signed commitments can cross this sync interface.")
        elif e["kind"] not in ("genesis", "rotate"):
            raise ValueError("Unexpected record in the commitment ledger.")


def _invoke(name, a, parent, trace=None):
    from .compat.forever_brain.wire import canonical, digest_id, integer
    from .core.python.vault import export_delta, merge_delta, verify_view
    from .zkid import demo

    with closing(_state(Path(parent), name == "fb11_init")) as s:
        if name == "fb11_init":
            return s.snapshot()[1]
        if name == "fb11_commit":
            return _commit(s, a["commitment"])
        if name == "fb11_attest_trace":
            # Remove storage location and derived status flags from the signed input.
            chain = trace(a["record_id"], scope="private")["chain"]
            rows = [{k:v for k,v in row.items() if k not in ("is_current_truth", "is_archived", "archived_at")} for row in chain]
            value = hashlib.sha256(b"FB11/legacy-trace-v1\x00" + canonical(rows)).hexdigest()
            return dict(_commit(s, value), revisions=len(rows), profile="legacy-trace-v1")
        if name == "fb11_verify":
            pin, tip = a.get("pin"), a.get("tip")
            if any(x is not None and not digest_id(x) for x in (pin, tip)):
                raise ValueError("Invalid ledger pin or tip.")
            return s.snapshot(pin, tip)[1]
        if name == "fb11_rotate":
            if a["suite"] not in (DEFAULT_SUITE, ALT_SUITE):
                raise ValueError("Unsupported signature suite.")
            e = s.rotate(a["suite"])
            return {"pin": s.pin, "tip": e["id"], "suite": a["suite"]}
        if name == "fb11_sync_export":
            known = a.get("known", 0)
            view, audit = s.snapshot()
            if not integer(known, 0, len(view["entries"])):
                raise ValueError("Invalid reader event count.")
            _public(view)
            packet = export_delta(view, s.pin, known, _key(s.path / "transport.key", 32))
            if len(canonical(packet)) > MAX_PACKET:
                raise ValueError("The delta exceeds the MCP transport size limit.")
            return {"packet": packet, "pin": s.pin, "tip": audit["tip"], "events": audit["events"]}
        if name == "fb11_sync_apply":
            packet = a["packet"]
            if not isinstance(packet, dict) or len(canonical(packet)) > MAX_PACKET:
                raise ValueError("Malformed or oversized delta.")
            # No default trust of a packet's header. Without peer provisioning only
            # the local writer is accepted. An incomplete peer configuration fails.
            paired = any(os.path.lexists(s.path/n) for n in ("peer.key","peer.pin"))
            key = _key(s.path / ("peer.key" if paired else "transport.key"), 32)
            pin = _key(s.path / "peer.pin", 64).decode("ascii") if paired else s.pin
            if not digest_id(pin):
                raise ValueError("Invalid configured peer pin.")
            with s.transaction():
                slot = "mcp-reader/" + pin
                view = merge_delta(s.get(slot), pin, key, packet)
                _public(view)
                audit = verify_view(view, pin)
                s.put(slot, view)
            return dict(audit, reader=True)
        if name == "fb11_zkid_receipt":
            audience = a["audience"]
            if not isinstance(audience, str) or not 0 < len(audience.encode()) <= 160:
                raise ValueError("Invalid audience.")
            demo.setup(s)
            return {"synthetic":True, "audience":audience, "receipt":demo.presentation(s, audience)}
        raise ValueError("Unknown tool.")


def call_tool(name, arguments, vault_dir, trace=None):
    """Return a JSON value; never propagate user data, local paths or key material in errors."""
    try:
        return _invoke(name, arguments, vault_dir, trace)
    except (ValueError, TypeError, OSError, KeyError, IndexError, sqlite3.Error, OverflowError, RecursionError):
        raise ValueError("v1.1 request failed. Check initialization, arguments, private file modes, peer trust and signature state.") from None


def register_tools(mcp, get_vault):
    def run(name, **kw):
        vault = get_vault()
        return call_tool(name, kw, vault.vault_dir, vault.trace)

    @mcp.tool
    def fb11_init() -> dict:
        """Initialize a separate local hybrid-signature commitment ledger, or verify the existing one."""
        return run("fb11_init")

    @mcp.tool
    def fb11_commit(commitment: str) -> dict:
        """Sign a lowercase SHA-256 digest with Ed25519 and a WOTS+ Merkle signature."""
        return run("fb11_commit", commitment=commitment)

    @mcp.tool
    def fb11_attest_trace(record_id: str) -> dict:
        """Sign the fingerprint of one private record's full revision chain. Returns no record text or source."""
        return run("fb11_attest_trace", record_id=record_id)

    @mcp.tool
    def fb11_verify(pin: str | None = None, tip: str | None = None) -> dict:
        """Verify every ledger signature and rotation. Supply independently saved pin and tip to check freshness."""
        return run("fb11_verify", pin=pin, tip=tip)

    @mcp.tool
    def fb11_rotate(suite: str) -> dict:
        """Rotate the writer to a supported WOTS+ profile with old-key authorization."""
        return run("fb11_rotate", suite=suite)

    @mcp.tool
    def fb11_sync_export(known: int = 0) -> dict:
        """Export an authenticated AES-256-GCM suffix containing commitments from this writer."""
        return run("fb11_sync_export", known=known)

    @mcp.tool
    def fb11_sync_apply(packet: dict) -> dict:
        """Authenticate and merge an encrypted suffix into a pinned read-only mirror. A replay is idempotent."""
        return run("fb11_sync_apply", packet=packet)

    @mcp.tool
    def fb11_zkid_receipt(audience: str) -> dict:
        """Create a local synthetic credential on first use and verify one fresh audience-bound presentation."""
        return run("fb11_zkid_receipt", audience=audience)
