"""Forever Brain Ring 3 — Physical USB/microSD .fbpack Data Shard Auto-Mounter & Air-Gap State.

Zero external dependencies (Python 3 stdlib).
Security invariants:
1. Only Ring 3 (`ring3_world`) cartridges may be mounted from removable Data Shards.
   Any Ring 1 record, symlink escape, path traversal, or SHA-256 mismatch is hard-rejected.
2. Telemetry/pulse state (`ring3_state.json`) contains ONLY numeric counters, short ASCII labels,
   ring IDs (1/2/3), and latency — NEVER query text, answers, secrets, or Ring 1 content.
3. Air-Gap Mode (`airgap_mode: true`) forces `allow_live_fetch=False` across Ring 3 resolvers,
   toggled from either MCP tools or the physical NextArk Crew Puck glass.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, asdict
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
import time
from typing import Any, Dict, List, Optional, Sequence

from .cartridge import Cartridge, utc_now_iso

SHARD_SCHEMA = "nextark.fbpack.shard.v1"
MAX_MANIFEST_BYTES = 65_536
MAX_PACK_BYTES = 256 * 1024 * 1024  # 256 MiB per single cartridge file
SKIP_VOLUMES = frozenset({"Macintosh HD", "Recovery", "Preboot", "VM", "Update", "TimeMachine"})


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65_536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _safe_ascii_label(text: str, max_len: int = 24) -> str:
    cleaned = "".join(ch if 32 <= ord(ch) <= 126 else " " for ch in (text or ""))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:max_len] if cleaned else "UNKNOWN"


def _atomic_write_json(path: Path, data: Dict[str, Any], mode: int = 0o644) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp-r3-", dir=str(path.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, sort_keys=True)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


@dataclass
class VerifiedShardPack:
    shard_name: str
    pack_name: str
    filename: str
    path: str
    sha256: str
    records: int
    size_bytes: int
    ring: str = "ring3_world"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ShardMountResult:
    shard_dir: str
    shard_name: str
    ok: bool
    verified_packs: List[VerifiedShardPack]
    rejected: List[Dict[str, str]]
    error: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "shard_dir": self.shard_dir,
            "shard_name": self.shard_name,
            "ok": self.ok,
            "verified_packs": [p.to_dict() for p in self.verified_packs],
            "rejected": list(self.rejected),
            "error": self.error,
        }


def _validate_pack_sqlite_ring3_only(pack_path: Path) -> tuple[bool, int, str]:
    """Verify SQLite .fbpack contains strictly ring3_world metadata and zero non-Ring-3 rows."""
    try:
        with Cartridge(pack_path, read_only=True) as c:
            meta = c.get_meta()
            meta_ring = meta.get("ring", "")
            if meta_ring != "ring3_world":
                return False, 0, f"forbidden pack_meta ring: {meta_ring!r}"
            bad_rows = c._conn.execute(
                "SELECT COUNT(*) FROM records WHERE ring != 'ring3_world'"
            ).fetchone()[0]
            if bad_rows:
                return False, 0, f"found {bad_rows} non-ring3 records inside cartridge"
            active = int(meta.get("active_records") or 0)
            return True, active, ""
    except (sqlite3.Error, OSError, ValueError) as exc:
        return False, 0, f"sqlite validation error: {exc}"


def verify_shard_directory(shard_dir: Path) -> ShardMountResult:
    """Strictly verify a removable USB/microSD Data Shard directory before mounting."""
    sdir = Path(shard_dir)
    manifest_path = sdir / "SHARD.json"
    if not sdir.is_dir() or sdir.is_symlink():
        return ShardMountResult(str(sdir), "INVALID", False, [], [], "shard directory missing or symlink")
    if not manifest_path.is_file() or manifest_path.is_symlink():
        return ShardMountResult(str(sdir), "INVALID", False, [], [], "SHARD.json missing or symlink")
    try:
        if manifest_path.stat().st_size > MAX_MANIFEST_BYTES:
            return ShardMountResult(str(sdir), "INVALID", False, [], [], "SHARD.json exceeds 64KB limit")
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return ShardMountResult(str(sdir), "INVALID", False, [], [], f"invalid SHARD.json: {exc}")

    if not isinstance(raw, dict):
        return ShardMountResult(str(sdir), "INVALID", False, [], [], "SHARD.json root must be object")
    if raw.get("schema") != SHARD_SCHEMA:
        return ShardMountResult(str(sdir), "INVALID", False, [], [], f"unsupported schema: {raw.get('schema')!r}")
    if raw.get("ring") != "ring3_world":
        return ShardMountResult(
            str(sdir),
            _safe_ascii_label(str(raw.get("shard_name", "BLOCKED"))),
            False,
            [],
            [],
            f"Ring 1 isolation violation: shard ring must be ring3_world, got {raw.get('ring')!r}",
        )

    shard_name = _safe_ascii_label(str(raw.get("shard_name") or sdir.name), max_len=24)
    entries = raw.get("cartridges")
    if not isinstance(entries, list):
        return ShardMountResult(str(sdir), shard_name, False, [], [], "cartridges field must be a list")

    sdir_res = sdir.resolve()
    verified: List[VerifiedShardPack] = []
    rejected: List[Dict[str, str]] = []

    for item in entries[:32]:
        if not isinstance(item, dict):
            rejected.append({"filename": "<non-dict>", "reason": "malformed entry"})
            continue
        fname = str(item.get("filename") or "")
        expected_sha = str(item.get("sha256") or "").strip().lower()
        pack_ring = str(item.get("ring") or "ring3_world")
        if pack_ring != "ring3_world":
            rejected.append({"filename": fname, "reason": f"forbidden ring {pack_ring!r}"})
            continue
        if (
            not fname
            or "/" in fname
            or "\\" in fname
            or ".." in fname
            or not fname.endswith(".fbpack")
        ):
            rejected.append({"filename": fname, "reason": "unsafe cartridge filename"})
            continue
        if not re.fullmatch(r"[0-9a-f]{64}", expected_sha):
            rejected.append({"filename": fname, "reason": "missing or invalid sha256"})
            continue

        cand = sdir / fname
        if cand.is_symlink() or not cand.is_file():
            rejected.append({"filename": fname, "reason": "missing file or symlink rejected"})
            continue
        try:
            cand_res = cand.resolve()
            if not cand_res.is_relative_to(sdir_res):
                rejected.append({"filename": fname, "reason": "path escapes shard root"})
                continue
            size = cand_res.stat().st_size
            if size <= 0 or size > MAX_PACK_BYTES:
                rejected.append({"filename": fname, "reason": f"invalid size {size}"})
                continue
            actual_sha = _sha256_file(cand_res)
        except OSError as exc:
            rejected.append({"filename": fname, "reason": f"I/O error: {exc}"})
            continue

        if actual_sha != expected_sha:
            rejected.append({"filename": fname, "reason": "SHA-256 mismatch (tampered or corrupted)"})
            continue

        ok_sql, active_recs, sql_err = _validate_pack_sqlite_ring3_only(cand_res)
        if not ok_sql:
            rejected.append({"filename": fname, "reason": sql_err})
            continue

        pack_name = _safe_ascii_label(str(item.get("pack_name") or cand.stem), max_len=24)
        verified.append(
            VerifiedShardPack(
                shard_name=shard_name,
                pack_name=pack_name,
                filename=fname,
                path=str(cand_res),
                sha256=actual_sha,
                records=active_recs,
                size_bytes=size,
            )
        )

    return ShardMountResult(
        shard_dir=str(sdir_res),
        shard_name=shard_name,
        ok=bool(verified) and not rejected,
        verified_packs=verified,
        rejected=rejected,
        error=None if verified else (rejected[0]["reason"] if rejected else "no cartridges in shard"),
    )


def default_volume_roots() -> List[Path]:
    env_roots = os.environ.get("NEXTARK_SHARD_ROOTS", "").strip()
    if env_roots:
        return [Path(p).expanduser() for p in env_roots.split(":") if p.strip()]
    vols = Path("/Volumes")
    return [vols] if vols.is_dir() else []


def discover_verified_shards(volume_roots: Optional[Sequence[Path]] = None) -> List[ShardMountResult]:
    """Scan mounted volume roots for NextArk SHARD.json cartridges without deep crawling."""
    roots = list(volume_roots) if volume_roots is not None else default_volume_roots()
    results: List[ShardMountResult] = []
    seen_dirs = set()

    for root in roots:
        rpath = Path(root)
        if not rpath.is_dir():
            continue
        candidates: List[Path] = []
        if (rpath / "SHARD.json").is_file():
            candidates.append(rpath)
        else:
            try:
                for child in sorted(rpath.iterdir()):
                    if child.name in SKIP_VOLUMES or child.name.startswith("."):
                        continue
                    if child.is_symlink() or not child.is_dir():
                        continue
                    if (child / "SHARD.json").is_file():
                        candidates.append(child)
            except OSError:
                continue

        for cand in candidates:
            try:
                key = str(cand.resolve())
            except OSError:
                continue
            if key in seen_dirs:
                continue
            seen_dirs.add(key)
            results.append(verify_shard_directory(cand))
    return results


def build_shard_directory(
    source_packs: Sequence[Path],
    out_dir: Path,
    shard_name: str,
    description: str = "NextArk Forever Brain Ring 3 Physical Data Shard",
) -> Dict[str, Any]:
    """Burn verified Ring 3 .fbpack cartridges + SHA-256 SHARD.json onto a USB/microSD folder."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    safe_name = _safe_ascii_label(shard_name, max_len=24)
    manifest_packs: List[Dict[str, Any]] = []

    for src in source_packs:
        sp = Path(src).expanduser().resolve()
        if not sp.is_file() or sp.suffix != ".fbpack":
            raise ValueError(f"Expected .fbpack file: {sp}")
        ok_sql, active_recs, sql_err = _validate_pack_sqlite_ring3_only(sp)
        if not ok_sql:
            raise PermissionError(f"Refusing to burn {sp.name} to Data Shard: {sql_err}")

        dst = out / sp.name
        tmp = out / f".{sp.name}.tmp.{os.getpid()}"
        # Use SQLite online backup API so WAL-mode source packs become clean standalone single-file copies!
        try:
            src_conn = sqlite3.connect(f"file:{sp}?mode=ro", uri=True)
            dst_conn = sqlite3.connect(str(tmp))
            try:
                src_conn.backup(dst_conn)
                dst_conn.execute("PRAGMA journal_mode=DELETE")
                dst_conn.commit()
            finally:
                dst_conn.close()
                src_conn.close()
            os.replace(tmp, dst)
        except sqlite3.Error:
            tmp.unlink(missing_ok=True)
            shutil.copy2(sp, dst)

        digest = _sha256_file(dst)
        size = dst.stat().st_size
        with Cartridge(dst, read_only=True) as c:
            meta = c.get_meta()
            pack_label = _safe_ascii_label(meta.get("pack_name") or dst.stem, max_len=24)
        manifest_packs.append(
            {
                "filename": dst.name,
                "pack_name": pack_label,
                "ring": "ring3_world",
                "records": active_recs,
                "size_bytes": size,
                "sha256": digest,
            }
        )

    manifest = {
        "schema": SHARD_SCHEMA,
        "shard_name": safe_name,
        "ring": "ring3_world",
        "created_at": utc_now_iso(),
        "description": description[:200],
        "cartridges": manifest_packs,
    }
    _atomic_write_json(out / "SHARD.json", manifest, mode=0o644)
    verify = verify_shard_directory(out)
    if not verify.ok:
        raise RuntimeError(f"Post-burn shard verification failed: {verify.error}")
    return {
        "ok": True,
        "shard_dir": str(out.resolve()),
        "shard_name": safe_name,
        "cartridges": manifest_packs,
        "manifest_path": str((out / "SHARD.json").resolve()),
    }


# ===== Air-Gap Mode & Zero-Leak Telemetry State (shared with NextArk Crew Puck) =====

DEFAULT_STATE_FILE = Path.home() / ".forever-brain-ring3" / "ring3_state.json"


def _default_state() -> Dict[str, Any]:
    return {
        "version": 1,
        "airgap_mode": False,
        "updated_at": 0.0,
        "counters": {
            "total_queries": 0,
            "r1_blocked": 0,
            "r2_hits": 0,
            "r3_hits": 0,
            "abstains": 0,
        },
        "last_pulse": {
            "at": 0.0,
            "ring": 3,
            "decision": "idle",
            "latency_ms": 0.0,
            "hits": 0,
            "cartridge": "READY",
            "airlock_blocked": False,
        },
    }


def read_ring3_state(state_path: Optional[Path] = None) -> Dict[str, Any]:
    path = Path(state_path) if state_path else DEFAULT_STATE_FILE
    base = _default_state()
    if not path.is_file():
        return base
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return base
        base["airgap_mode"] = bool(raw.get("airgap_mode", False))
        base["updated_at"] = float(raw.get("updated_at") or 0.0)
        if isinstance(raw.get("counters"), dict):
            for k in base["counters"]:
                v = raw["counters"].get(k, 0)
                if isinstance(v, int) and not isinstance(v, bool) and v >= 0:
                    base["counters"][k] = v
        if isinstance(raw.get("last_pulse"), dict):
            lp = raw["last_pulse"]
            base["last_pulse"] = {
                "at": float(lp.get("at") or 0.0),
                "ring": int(lp.get("ring") or 0) if isinstance(lp.get("ring"), int) else 0,
                "decision": _safe_ascii_label(str(lp.get("decision") or "idle"), max_len=24),
                "latency_ms": round(float(lp.get("latency_ms") or 0.0), 2),
                "hits": max(0, int(lp.get("hits") or 0)),
                "cartridge": _safe_ascii_label(str(lp.get("cartridge") or "READY"), max_len=24),
                "airlock_blocked": bool(lp.get("airlock_blocked", False)),
            }
        return base
    except (OSError, ValueError, TypeError):
        return base


def set_airgap_mode(enabled: bool, state_path: Optional[Path] = None) -> Dict[str, Any]:
    path = Path(state_path) if state_path else DEFAULT_STATE_FILE
    state = read_ring3_state(path)
    state["airgap_mode"] = bool(enabled)
    state["updated_at"] = round(time.time(), 3)
    _atomic_write_json(path, state, mode=0o644)
    return state


def record_sanitized_pulse(
    state_path: Optional[Path],
    *,
    route: str,
    decision: str,
    latency_ms: float,
    hits_count: int,
    cartridge_name: str = "RING3",
) -> Dict[str, Any]:
    """Record ONLY sanitized numeric/enum Ring 3 telemetry (NEVER query text or Ring 1 content)."""
    path = Path(state_path) if state_path else DEFAULT_STATE_FILE
    state = read_ring3_state(path)
    now = round(time.time(), 3)
    counters = state["counters"]
    counters["total_queries"] = int(counters.get("total_queries", 0)) + 1

    ring_num = 3
    airlock_blocked = False
    if route == "ring1_private_airlock":
        ring_num = 1
        airlock_blocked = True
        counters["r1_blocked"] = int(counters.get("r1_blocked", 0)) + 1
        safe_cart = "R1 AIRLOCK"
    elif route == "ring2_house_map":
        ring_num = 2
        if hits_count > 0:
            counters["r2_hits"] = int(counters.get("r2_hits", 0)) + 1
        else:
            counters["abstains"] = int(counters.get("abstains", 0)) + 1
        safe_cart = "HOUSE MAP"
    else:
        ring_num = 3
        if hits_count > 0 and decision != "abstain":
            counters["r3_hits"] = int(counters.get("r3_hits", 0)) + 1
        else:
            counters["abstains"] = int(counters.get("abstains", 0)) + 1
        safe_cart = _safe_ascii_label(cartridge_name, max_len=24)

    state["updated_at"] = now
    state["last_pulse"] = {
        "at": now,
        "ring": ring_num,
        "decision": _safe_ascii_label(decision, max_len=24),
        "latency_ms": round(max(0.0, float(latency_ms)), 2),
        "hits": max(0, int(hits_count)),
        "cartridge": safe_cart,
        "airlock_blocked": airlock_blocked,
    }
    _atomic_write_json(path, state, mode=0o644)
    return state


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="NextArk Forever Brain Ring 3 Physical Data Shard CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_scan = sub.add_parser("scan", help="Scan mounted volumes for verified SHARD.json .fbpack Data Shards")
    p_scan.add_argument("--root", action="append", type=Path, help="Override volume root(s) to scan")

    p_burn = sub.add_parser("burn", help="Burn Ring 3 .fbpack cartridges + SHA-256 SHARD.json onto a directory/USB volume")
    p_burn.add_argument("--out", required=True, type=Path, help="Target volume or directory")
    p_burn.add_argument("--name", default="NEXTARK-SHARD", help="Short ASCII shard name (<=24 chars)")
    p_burn.add_argument("--desc", default="NextArk Forever Brain Ring 3 Physical Data Shard")
    p_burn.add_argument("packs", nargs="+", type=Path, help="One or more Ring 3 .fbpack files")

    p_ag = sub.add_parser("airgap", help="Get or set Air-Gap Mode")
    p_ag.add_argument("--state", type=Path, default=DEFAULT_STATE_FILE)
    p_ag.add_argument("--set", choices=("on", "off"), default=None)

    args = parser.parse_args(argv)
    if args.cmd == "scan":
        shards = discover_verified_shards(args.root)
        print(json.dumps({"shards": [s.to_dict() for s in shards]}, indent=2))
        return 0
    if args.cmd == "burn":
        res = build_shard_directory(args.packs, args.out, args.name, args.desc)
        print(json.dumps(res, indent=2))
        return 0
    if args.cmd == "airgap":
        if args.set is not None:
            st = set_airgap_mode(args.set == "on", args.state)
        else:
            st = read_ring3_state(args.state)
        print(json.dumps(st, indent=2))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
