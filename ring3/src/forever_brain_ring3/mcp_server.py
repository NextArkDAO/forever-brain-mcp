"""Forever Brain Ring 3 & House Map — Zero-Dependency Stdio JSON-RPC 2.0 MCP Server.

Compatible with Hermes (Lucy on M5), Antigravity (Frost on M6), Claude Desktop, Cursor,
and any standard MCP client. Enforces Three-Ring Isolation (Ring 3 can never read or write Ring 1).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
from typing import Any, Dict, List

FORBIDDEN_INGEST_SEGMENTS = frozenset({
    ".hermes", "antigravity-brain", "forever-brain-private", "private-vault",
    ".ssh", ".gnupg", ".aws", ".gemini",
})
RESERVED_PACK_NAMES = frozenset({"", "nextark-house-map", "world-facts-cache"})

from .cartridge import Cartridge, CartridgeRecord, default_ttl_iso, utc_now_iso
from .epistemic_router import EpistemicResolver
from .house_map import build_house_map_cartridge, render_preturn_atlas
from .shard_mount import (
    discover_verified_shards,
    read_ring3_state,
    record_sanitized_pulse,
    set_airgap_mode,
)


TOOLS_MANIFEST = [
    {
        "name": "ring3_recall_or_resolve",
        "description": (
            "One-Door Epistemic Resolver across Ring 2 House Map (local paths/services) and "
            "Ring 3 World Cartridges (.fbpack) + Bitemporal Web Cache. Blocks external web calls "
            "for Ring 1 private queries, returns cited verified facts, or explicitly instructs abstention."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Factual question or local workspace lookup query."},
                "allow_live_fetch": {"type": "boolean", "default": True},
                "top_k": {"type": "integer", "default": 3},
            },
            "required": ["query"],
        },
    },
    {
        "name": "house_map_lookup",
        "description": (
            "Instant (<5ms offline) lookup of where local repos, scripts, skills, ports, and NextArk fleet "
            "services live on this machine. Use whenever unsure of a local file path or endpoint."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "top_k": {"type": "integer", "default": 5},
            },
            "required": ["query"],
        },
    },
    {
        "name": "house_map_refresh",
        "description": "Re-scan local workspace anchors, project folders, skills, and listening ports into Ring 2 House Map.",
        "inputSchema": {"type": "object", "properties": {"probe_ports": {"type": "boolean", "default": True}}},
    },
    {
        "name": "cartridge_status",
        "description": "List mounted Ring 2/Ring 3 .fbpack cartridges, active record counts, and paths.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "cartridge_ingest_markdown_dir",
        "description": "Pack cited Open Librarian or documentation Markdown files into a swappable Ring 3 .fbpack cartridge.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "source_dir": {"type": "string"},
                "pack_name": {"type": "string", "default": "open-librarian-core"},
            },
            "required": ["source_dir"],
        },
    },
    {
        "name": "ring3_shard_status",
        "description": "Inspect mounted physical USB/microSD .fbpack Data Shards, SHA-256 verification status, Air-Gap Mode, and sanitized Ring 3 telemetry counters.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "ring3_set_airgap",
        "description": "Toggle Forever Brain Ring 3 Air-Gap Mode (when enabled, forces allow_live_fetch=False offline-only resolution; synced with NextArk Crew Puck).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "enabled": {"type": "boolean", "description": "True to lock Ring 3 offline (air-gapped), False for online keyless fallback."},
            },
            "required": ["enabled"],
        },
    },
]


def ingest_markdown_directory(source_dir: Path, out_pack: Path, pack_name: str = "open-librarian-core") -> Dict[str, Any]:
    src_resolved = Path(source_dir).resolve()
    if any(seg in src_resolved.parts for seg in FORBIDDEN_INGEST_SEGMENTS):
        raise PermissionError(f"Ring 1 isolation violation: refusing to ingest private directory {src_resolved}")
    now = utc_now_iso()
    recs: List[CartridgeRecord] = []
    for md in sorted(src_resolved.rglob("*.md")):
        if md.name.startswith(".") or md.is_symlink():
            continue
        try:
            md_res = md.resolve()
            if not md_res.is_relative_to(src_resolved):
                continue
            if md_res.stat().st_size > 2_000_000:
                continue
            text = md_res.read_text(encoding="utf-8", errors="ignore").strip()
        except OSError:
            continue
        if len(text) < 40:
            continue
        title = md.stem.replace("-", " ").replace("_", " ").strip()
        for line in text.splitlines():
            s = line.strip()
            if s.startswith("#"):
                title = s.lstrip("#").strip()[:160]
                break
        url_match = re.search(r"https?://[^\s)\]>]+", text)
        src_url = url_match.group(0) if url_match else f"file://{md}"
        rid = f"world.{pack_name}." + hashlib.sha256(str(md).encode("utf-8")).hexdigest()[:14]
        recs.append(
            CartridgeRecord(
                record_id=rid,
                ring="ring3_world",
                title=title,
                content=text[:2400],
                source_url=src_url,
                source_kind="open_librarian",
                tags=[pack_name, md.stem.lower(), "open_librarian"],
                valid_from=now,
                recorded_at=now,
                expires_at=default_ttl_iso(24.0 * 180.0),
                confidence=0.95,
            )
        )
    out_pack = Path(out_pack)
    out_pack.parent.mkdir(parents=True, exist_ok=True)
    tmp_pack = out_pack.parent / f".{out_pack.name}.tmp.{os.getpid()}"
    if tmp_pack.exists():
        tmp_pack.unlink()
    with Cartridge(tmp_pack, read_only=False) as c:
        c.set_meta(pack_name=pack_name, ring="ring3_world", description=f"Ingested Ring 3 cartridge from {src_resolved}")
        c.upsert_many(recs)
        c._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    os.replace(tmp_pack, out_pack)
    return {"pack_path": str(out_pack), "pack_name": pack_name, "ingested_records": len(recs)}


class Ring3MCPApp:
    def __init__(
        self,
        data_dir: Path,
        *,
        shard_roots: list[Path] | None = None,
        state_file: Path | None = None,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.house_map_pack = self.data_dir / "nextark-house-map.fbpack"
        self.house_map_md = self.data_dir / "house_map_summary.md"
        self.web_cache_pack = self.data_dir / "world-facts-cache.fbpack"
        self.shard_roots = [Path(p) for p in shard_roots] if shard_roots is not None else None
        self.state_file = Path(state_file) if state_file is not None else (self.data_dir / "ring3_state.json")

    def _discover_world_cartridges(self) -> List[Path]:
        packs: List[Path] = []
        seen = set()
        for p in sorted(self.data_dir.glob("*.fbpack")):
            if p.name in ("nextark-house-map.fbpack", "world-facts-cache.fbpack"):
                continue
            packs.append(p)
            seen.add(str(p.resolve()))
        for shard in discover_verified_shards(self.shard_roots):
            for vp in shard.verified_packs:
                vpath = Path(vp.path)
                key = str(vpath.resolve())
                if key not in seen:
                    packs.append(vpath)
                    seen.add(key)
        return packs

    def resolver(self) -> EpistemicResolver:
        return EpistemicResolver(
            house_map_pack=self.house_map_pack,
            world_cartridges=self._discover_world_cartridges(),
            web_cache_pack=self.web_cache_pack,
        )

    def handle_message(self, msg: Any) -> Dict[str, Any] | None:
        if not isinstance(msg, dict):
            return None
        method = msg.get("method")
        # JSON-RPC 2.0: any message without 'id' is a notification -> MUST NOT reply
        if "id" not in msg:
            return None
        mid = msg.get("id")
        if method == "ping":
            return {"jsonrpc": "2.0", "id": mid, "result": {}}
        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": mid,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "forever-brain-ring3", "version": "0.1.0"},
                },
            }
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS_MANIFEST}}
        if method == "tools/call":
            params = msg.get("params") or {}
            name = params.get("name")
            args = params.get("arguments") or {}
            try:
                out = self._dispatch(name, args)
                return {
                    "jsonrpc": "2.0",
                    "id": mid,
                    "result": {
                        "isError": False,
                        "content": [{"type": "text", "text": json.dumps(out, indent=2, ensure_ascii=False)}],
                    },
                }
            except Exception as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": mid,
                    "result": {
                        "isError": True,
                        "content": [{"type": "text", "text": json.dumps({"error": str(exc)})}],
                    },
                }
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"Unknown method: {method}"}}

    def _dispatch(self, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        if name == "ring3_recall_or_resolve":
            q = str(args.get("query", "")).strip()
            if not q:
                raise ValueError("query is required")
            top_k = max(1, min(int(args.get("top_k") or 3), 20))
            state = read_ring3_state(self.state_file)
            airgap_on = bool(state.get("airgap_mode", False))
            effective_live = False if airgap_on else bool(args.get("allow_live_fetch", True))
            dec = self.resolver().resolve(
                q,
                allow_live_fetch=effective_live,
                top_k=top_k,
            )
            cart_label = "RING3"
            if dec.hits:
                cart_label = str(dec.hits[0].get("cartridge") or dec.hits[0].get("source_kind") or "RING3")
            record_sanitized_pulse(
                self.state_file,
                route=dec.route,
                decision=dec.decision,
                latency_ms=dec.latency_ms,
                hits_count=len(dec.hits),
                cartridge_name=cart_label,
            )
            out = dec.to_dict()
            out["airgap_mode"] = airgap_on
            return out

        if name == "house_map_lookup":
            q = str(args.get("query", "")).strip()
            if not q:
                raise ValueError("query is required")
            top_k = max(1, min(int(args.get("top_k") or 5), 20))
            if not self.house_map_pack.exists():
                build_house_map_cartridge(self.house_map_pack, self.house_map_md, probe_ports=True)
            with Cartridge(self.house_map_pack, read_only=True) as c:
                hits = c.search(q, top_k=top_k)
            record_sanitized_pulse(
                self.state_file,
                route="ring2_house_map",
                decision="grounded_local" if hits else "abstain",
                latency_ms=1.0,
                hits_count=len(hits),
                cartridge_name="HOUSE MAP",
            )
            lines = ["[FOREVER BRAIN RING-2 HOUSE MAP — VERIFIED LOCAL PATHS & SERVICES]"] if hits else []
            for h in hits:
                body = " | ".join(line.strip() for line in h["content"].splitlines()[:3])
                lines.append(f"- {h['title']} (score={h['score']:.2f}): {body}")
            return {"query": q, "atlas": "\n".join(lines), "hits": hits}

        if name == "house_map_refresh":
            return build_house_map_cartridge(
                self.house_map_pack,
                self.house_map_md,
                probe_ports=bool(args.get("probe_ports", True)),
            )

        if name == "cartridge_status":
            packs = []
            for p in sorted(self.data_dir.glob("*.fbpack")):
                try:
                    with Cartridge(p, read_only=True) as c:
                        packs.append(c.get_meta())
                except sqlite3.Error as exc:
                    packs.append({"path": str(p), "error": str(exc)})
            shards = [s.to_dict() for s in discover_verified_shards(self.shard_roots)]
            st = read_ring3_state(self.state_file)
            return {
                "data_dir": str(self.data_dir),
                "cartridges": packs,
                "usb_shards": shards,
                "airgap_mode": st["airgap_mode"],
                "counters": st["counters"],
                "last_pulse": st["last_pulse"],
            }

        if name == "ring3_shard_status":
            shards = [s.to_dict() for s in discover_verified_shards(self.shard_roots)]
            st = read_ring3_state(self.state_file)
            return {
                "shards": shards,
                "verified_shard_pack_count": sum(len(s["verified_packs"]) for s in shards),
                "airgap_mode": st["airgap_mode"],
                "counters": st["counters"],
                "last_pulse": st["last_pulse"],
            }

        if name == "ring3_set_airgap":
            if "enabled" not in args or not isinstance(args["enabled"], bool):
                raise ValueError("enabled (boolean) is required")
            st = set_airgap_mode(args["enabled"], self.state_file)
            return {"ok": True, "airgap_mode": st["airgap_mode"], "updated_at": st["updated_at"]}

        if name == "cartridge_ingest_markdown_dir":
            src = Path(str(args["source_dir"])).expanduser()
            pack_name = re.sub(r"[^a-zA-Z0-9_-]+", "-", str(args.get("pack_name", "open-librarian-core"))).strip("-")
            if pack_name in RESERVED_PACK_NAMES:
                raise ValueError(f"Refusing reserved or empty pack_name: {pack_name!r}")
            if not src.is_dir():
                raise FileNotFoundError(f"source_dir not found: {src}")
            return ingest_markdown_directory(src, self.data_dir / f"{pack_name}.fbpack", pack_name=pack_name)

        raise ValueError(f"Unknown tool: {name}")


def serve_stdio(data_dir: Path) -> None:
    app = Ring3MCPApp(data_dir)
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        resp = app.handle_message(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


def main() -> None:
    parser = argparse.ArgumentParser(description="Forever Brain Ring 3 & House Map MCP Server")
    parser.add_argument("--data-dir", type=Path, default=Path.home() / ".forever-brain-ring3")
    parser.add_argument("--refresh-house-map", action="store_true")
    args = parser.parse_args()
    if args.refresh_house_map:
        res = build_house_map_cartridge(
            args.data_dir / "nextark-house-map.fbpack",
            args.data_dir / "house_map_summary.md",
            probe_ports=True,
        )
        print(json.dumps(res, indent=2))
        return
    serve_stdio(args.data_dir)


if __name__ == "__main__":
    main()
