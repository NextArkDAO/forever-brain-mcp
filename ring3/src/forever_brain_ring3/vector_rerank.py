"""Optional local EmbeddingGemma 2 semantic reranker for Forever Brain Ring 2 & Ring 3 cartridges.

Privacy & Safety Invariants:
- Zero network calls; strictly uses an owner-controlled local EmbeddingGemma directory
  configured via `FOREVER_BRAIN_EMBED_MODEL` or `~/.forever-brain/models/embeddinggemma`.
- Verifies directory & interpreter ownership and non-world-writable permissions before execution.
- Gracefully returns original FTS5 hits if local EmbeddingGemma is absent so core stdlib-only
  usage never fails.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import subprocess
from typing import Any, Dict, List, Optional


def _candidate_roots() -> List[Path]:
    roots: List[Path] = []
    env_root = os.environ.get("FOREVER_BRAIN_EMBED_MODEL", "").strip()
    if env_root:
        roots.append(Path(env_root).expanduser())
    roots.append(Path.home() / ".forever-brain/models/embeddinggemma")
    return roots


def find_trusted_local_gemma() -> Optional[Path]:
    uid = os.getuid()
    for root in _candidate_roots():
        py = root / "venv/bin/python"
        model = root / "model"
        try:
            if not root.is_dir() or root.is_symlink() or not py.is_file() or not model.is_dir():
                continue
            for p in (root, py, model):
                st = p.stat()
                if st.st_uid not in (uid, 0) or (stat.S_IMODE(st.st_mode) & 0o022):
                    break
            else:
                return root
        except OSError:
            continue
    return None


def semantic_rerank_hits(
    query: str,
    hits: List[Dict[str, Any]],
    *,
    timeout: float = 5.0,
) -> List[Dict[str, Any]]:
    """Fuse FTS5 lexical scores with local EmbeddingGemma 2 cosine similarity.

    Never raises if EmbeddingGemma 2 is absent or times out; returns original hits cleanly.
    """
    if len(hits) <= 1 or not (2 <= len(query.strip()) <= 320):
        return hits
    root = find_trusted_local_gemma()
    if root is None:
        return hits

    py = root / "venv/bin/python"
    model_dir = root / "model"
    payload = {
        "model_dir": str(model_dir),
        "query": query.strip(),
        "docs": [
            {"id": h["record_id"], "text": f"{h.get('title', '')}. {h.get('content', '')[:450]}"}
            for h in hits[:12]
        ],
    }
    helper = (
        "import json, sys, numpy as np\n"
        "from sentence_transformers import SentenceTransformer\n"
        "req = json.loads(sys.stdin.read())\n"
        "m = SentenceTransformer(req['model_dir'], local_files_only=True)\n"
        "qv = m.encode([req['query']], normalize_embeddings=True)[0]\n"
        "dvs = m.encode([d['text'] for d in req['docs']], normalize_embeddings=True)\n"
        "scores = [float(np.dot(qv, dv)) for dv in dvs]\n"
        "out = [{'id': d['id'], 'cos': round(s, 4)} for d, s in zip(req['docs'], scores)]\n"
        "print(json.dumps(out))\n"
    )
    try:
        proc = subprocess.run(
            [str(py), "-c", helper],
            input=json.dumps(payload),
            text=True,
            capture_output=True,
            timeout=timeout,
            check=True,
        )
        cos_map = {row["id"]: float(row["cos"]) for row in json.loads(proc.stdout.strip())}
    except Exception:
        return hits

    reranked: List[Dict[str, Any]] = []
    for h in hits:
        item = dict(h)
        cos = cos_map.get(h["record_id"])
        if cos is not None:
            item["gemma_cos"] = cos
            item["score"] = round(min(1.0, 0.60 * float(h["score"]) + 0.40 * max(0.0, cos)), 4)
        reranked.append(item)
    reranked.sort(key=lambda x: x["score"], reverse=True)
    return reranked
