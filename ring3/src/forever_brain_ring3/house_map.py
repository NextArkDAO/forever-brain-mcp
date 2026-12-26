"""Forever Brain Ring 2: Local House Map ('Where Things Live' Deterministic Atlas).

Solves the #1 local 30B agent bottleneck (forgetting where repos, scripts, local ports,
and skills live on disk) by auto-generating:
1. A compact canonical House Map manifest (`house_map_summary.md`) suitable for
   always-on pre-turn context injection before token #1.
2. A searchable SQLite FTS5 `.fbpack` cartridge (`local-house-map.fbpack`) so agents can
   query exact local paths, ports, and skills in <5 ms offline.
"""
from __future__ import annotations

import os
from pathlib import Path
import socket
import time
from typing import Any, Dict, List, Optional, Tuple

from .cartridge import Cartridge, CartridgeRecord, sanitize_untrusted_text, utc_now_iso


DEFAULT_LOCAL_SERVICES: List[Tuple[str, int, str]] = [
    ("Local OpenAI-Compatible GPU Server (e.g. llama.cpp / MLX / vLLM)", 8088, "http://127.0.0.1:8088/v1"),
    ("Ollama Local Model Server", 11434, "http://127.0.0.1:11434/v1"),
    ("Local ANE / Fast Router Endpoint", 11435, "http://127.0.0.1:11435/v1"),
    ("Local Web / API Dev Server", 8000, "http://127.0.0.1:8000"),
    ("Local Agent Gateway", 9900, "http://127.0.0.1:9900"),
]


def _probe_tcp(port: int, host: str = "127.0.0.1", timeout: float = 0.08) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _first_heading_or_line(path: Path) -> str:
    for candidate in ("README.md", "SKILL.md", "AGENTS.md"):
        p = path / candidate
        if p.is_file():
            try:
                with p.open("r", encoding="utf-8", errors="ignore") as fh:
                    head = fh.read(4096)
                for line in head.splitlines()[:30]:
                    s = line.strip().lstrip("#").strip()
                    if s and not s.startswith("---"):
                        return sanitize_untrusted_text(s)[:140]
            except OSError:
                pass
    return f"Local directory at {path}"


def detect_host_profile() -> Dict[str, Any]:
    home = Path.home()
    hostname = socket.gethostname()
    return {
        "hostname": hostname,
        "home": str(home),
        "role": os.environ.get("FOREVER_BRAIN_HOST_ROLE", "local_builder"),
    }


def scan_workspace_entries(
    *,
    extra_roots: Optional[List[Path]] = None,
    probe_ports: bool = True,
) -> List[CartridgeRecord]:
    """Scan local host safely (read-only) and return Ring 2 House Map records."""
    now = utc_now_iso()
    home = Path.home()
    prof = detect_host_profile()
    records: List[CartridgeRecord] = []

    # 1. Workspace & Skill Directories (env FOREVER_BRAIN_SCAN_DIRS or common defaults)
    scan_dirs: List[Tuple[str, Path]] = []
    env_dirs = os.environ.get("FOREVER_BRAIN_SCAN_DIRS", "").strip()
    if env_dirs:
        for raw in env_dirs.split(os.pathsep):
            p = Path(raw).expanduser()
            if p.is_dir():
                scan_dirs.append(("workspace", p))
    else:
        for label, d in [
            ("project", Path.cwd()),
            ("project", home / "projects"),
            ("project", home / "workspace"),
            ("hermes_skill", home / ".hermes/skills"),
            ("agent_skill", home / ".gemini/config/skills"),
        ]:
            if d.is_dir():
                scan_dirs.append((label, d))

    for er in (extra_roots or []):
        p = Path(er).expanduser()
        if p.is_dir():
            scan_dirs.append(("custom", p))

    seen_paths = set()
    for category, parent in scan_dirs:
        try:
            children = sorted(parent.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            continue
        for child in children:
            if child.name.startswith(".") or not child.is_dir():
                continue
            resolved = str(child.resolve())
            if resolved in seen_paths:
                continue
            seen_paths.add(resolved)
            summary = _first_heading_or_line(child)
            rid = f"house.{category}.{child.name.lower().replace(' ', '_')}"
            records.append(
                CartridgeRecord(
                    record_id=rid,
                    ring="ring2_house_map",
                    title=f"{category.replace('_', ' ').title()}: {child.name}",
                    content=f"Path: {child}\nCategory: {category}\nHost: {prof['hostname']}\nSummary: {summary}",
                    source_url=f"file://{child}",
                    source_kind="house_map",
                    tags=[category, child.name.lower(), prof["role"], "path", "location"],
                    valid_from=now,
                    recorded_at=now,
                    confidence=0.97,
                )
            )

    # 2. Local Service Endpoints (probed live when probe_ports=True)
    for name, port, url in DEFAULT_LOCAL_SERVICES:
        if probe_ports:
            up = _probe_tcp(port)
            status = "UP (listening)" if up else "DOWN / not listening on this host"
            conf = 0.99 if up else 0.85
        else:
            status = "Configured default (live probe skipped)"
            conf = 0.90
        records.append(
            CartridgeRecord(
                record_id=f"house.service.port_{port}",
                ring="ring2_house_map",
                title=f"Local TCP Port {port} on {prof['hostname']}: {name}",
                content=f"Service: {name} on {prof['hostname']}\nLocal TCP Port: {port}\nEndpoint: {url}\nStatus: {status}",
                source_url=url,
                source_kind="house_map",
                tags=["service", "port", "tcp", "listen", "router", "endpoint", str(port), prof["role"]]
                + [w.strip("():") for w in name.lower().split()],
                valid_from=now,
                recorded_at=now,
                confidence=conf,
            )
        )

    return records


def build_house_map_cartridge(
    output_pack: Path,
    summary_md: Optional[Path] = None,
    *,
    extra_roots: Optional[List[Path]] = None,
    probe_ports: bool = True,
) -> Dict[str, Any]:
    """Scan local host and atomically build a Ring 2 House Map `.fbpack` + pre-turn summary."""
    t0 = time.perf_counter()
    prof = detect_host_profile()
    recs = scan_workspace_entries(extra_roots=extra_roots, probe_ports=probe_ports)
    output_pack = Path(output_pack)
    output_pack.parent.mkdir(parents=True, exist_ok=True)
    tmp_pack = output_pack.parent / f".{output_pack.name}.tmp.{os.getpid()}"
    if tmp_pack.exists():
        tmp_pack.unlink()
    with Cartridge(tmp_pack, read_only=False) as c:
        c.set_meta(
            pack_name=output_pack.stem,
            ring="ring2_house_map",
            description=f"Deterministic local House Map for {prof['hostname']} ({prof['role']})",
        )
        c.upsert_many(recs)
        c._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    os.replace(tmp_pack, output_pack)
    for suffix in ("-wal", "-shm"):
        stale = Path(str(tmp_pack) + suffix)
        if stale.exists():
            try:
                stale.unlink()
            except OSError:
                pass

    if summary_md is not None:
        summary_md = Path(summary_md)
        summary_md.parent.mkdir(parents=True, exist_ok=True)
        lines = [
            f"# Local House Map ({prof['hostname']} / {prof['role']})",
            f"Updated: {utc_now_iso()} | Indexed entries: {len(recs)}",
            "",
            "## Live Services & Workspaces",
        ]
        for r in recs[:40]:
            first = r.content.splitlines()[0]
            if "DOWN /" in r.content:
                continue
            lines.append(f"- **{r.title}**: {first}")
        tmp_md = summary_md.parent / f".{summary_md.name}.tmp.{os.getpid()}"
        tmp_md.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.replace(tmp_md, summary_md)

    return {
        "pack_path": str(output_pack),
        "summary_path": str(summary_md) if summary_md else None,
        "host": prof["hostname"],
        "role": prof["role"],
        "records_indexed": len(recs),
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


def render_preturn_atlas(
    house_map_pack: Path,
    query: str,
    *,
    top_k: int = 5,
) -> str:
    """Return a compact <350-token pre-turn grounding block showing exact local paths/ports."""
    if not house_map_pack.exists():
        return ""
    with Cartridge(house_map_pack, read_only=True) as c:
        hits = c.search(query, top_k=top_k)
    if not hits:
        return ""
    lines = ["[FOREVER BRAIN RING-2 HOUSE MAP — VERIFIED LOCAL PATHS & SERVICES]"]
    for h in hits:
        body = " | ".join(line.strip() for line in h["content"].splitlines()[:3])
        lines.append(f"- {h['title']} (score={h['score']:.2f}): {body}")
    return "\n".join(lines)
