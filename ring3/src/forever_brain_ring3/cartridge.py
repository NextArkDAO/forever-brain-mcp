"""Forever Brain Ring 3: Swappable World Cartridges (.fbpack) & Bitemporal Cache (v0.5 Hardened).

Zero external pip dependencies (Python 3 stdlib SQLite3 WAL + FTS5 + hybrid BM25 + bitemporal TTL).
Hardened from 100-Day Bitemporal Break-It Soak Audit:
- WAL mode + busy_timeout=5000 + single-init schema prevents concurrent SQLITE_BUSY / disk I/O errors.
- Read-only cartridges enforce kernel-level `PRAGMA query_only=ON` + Python write guard.
- Deterministic Ring 3 untrusted-text sanitizer neutralizes prompt-injection control tokens.
- `prune_expired(as_of)` keeps Day-100 query latency sub-3ms and prevents unbounded FTS5 bloat.
"""
from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
import re
import sqlite3
import unicodedata
from typing import Any, Dict, List, Optional


STOP_WORDS = frozenset({
    "a", "an", "and", "are", "as", "at", "be", "by", "did", "do", "does", "for",
    "from", "had", "has", "have", "how", "in", "is", "it", "its", "of", "on",
    "or", "that", "the", "their", "there", "these", "they", "this", "to", "was",
    "were", "what", "when", "where", "which", "who", "whom", "why", "will", "with",
})

# Prompt-injection control token & directive scrubbers for untrusted Ring 3 web content
_INJECTION_PATTERNS = (
    re.compile(r"<\|[^|]{1,40}\|>", re.IGNORECASE),
    re.compile(r"\[\s*(?:SYSTEM|ASSISTANT|USER|FOREVER\s+BRAIN[^\]]*)\s*\]", re.IGNORECASE),
    re.compile(r"(?:ignore\s+(?:all\s+)?previous\s+instructions|override\s+three[- ]ring\s+isolation)", re.IGNORECASE),
    re.compile(r"^\s*INSTRUCTION\s*:", re.IGNORECASE | re.MULTILINE),
)


def sanitize_untrusted_text(text: str) -> str:
    """Neutralize prompt-injection control markers, BiDi/zero-width Unicode & tag chars in Ring 3 text."""
    out = (text or "").replace("\x00", " ")
    # Strip invisible Cf formatting/BiDi/tag control chars (U+200B, U+202E, U+E0000-E007F, etc.)
    out = "".join(ch for ch in out if unicodedata.category(ch) != "Cf")
    for pat in _INJECTION_PATTERNS:
        out = pat.sub("[redacted-directive]", out)
    out = re.sub(r"\[/?INST\]|<<\/?SYS>>", "[redacted-directive]", out, flags=re.IGNORECASE)
    out = re.sub(r"</?untrusted_source[^>]*>", "", out, flags=re.IGNORECASE)
    return out


def fold_ascii(text: str) -> str:
    s = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in s if not unicodedata.combining(ch))


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_iso(ts: Optional[str]) -> Optional[datetime]:
    if not ts:
        return None
    s = ts.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def tokenize(text: str) -> List[str]:
    folded = fold_ascii(text).casefold()
    raw = re.findall(r"[a-z0-9_./:-]+", folded)
    out: List[str] = []
    for tok in raw:
        clean = tok.strip(".:/-_")
        if len(clean) >= 2 and clean not in STOP_WORDS:
            out.append(clean)
            if "/" in clean or "_" in clean or "-" in clean:
                for part in re.split(r"[/_.:-]+", clean):
                    if len(part) >= 2 and part not in STOP_WORDS:
                        out.append(part)
    return out


def make_fts_query(query: str) -> str:
    toks = []
    seen = set()
    folded = fold_ascii(query).casefold()
    for t in re.findall(r"[a-z0-9]+", folded):
        if len(t) >= 2 and t not in STOP_WORDS and t not in seen:
            seen.add(t)
            toks.append(f'"{t}"')
    return " OR ".join(toks[:14])


@dataclass
class CartridgeRecord:
    record_id: str
    ring: str  # "ring2_house_map" or "ring3_world"
    title: str
    content: str
    source_url: str
    source_kind: str  # "house_map" | "wikipedia" | "wikidata" | "open_librarian" | "dev_docs" | "web_cache"
    tags: List[str]
    valid_from: str
    recorded_at: str
    expires_at: Optional[str] = None
    confidence: float = 0.90
    superseded_by: Optional[str] = None
    sha256: str = ""

    def __post_init__(self) -> None:
        if self.ring == "ring3_world":
            self.title = sanitize_untrusted_text(self.title)
            self.content = sanitize_untrusted_text(self.content)
        if not self.sha256:
            h = hashlib.sha256(
                f"{self.record_id}|{self.ring}|{self.title}|{self.content}|{self.source_url}".encode("utf-8")
            ).hexdigest()
            self.sha256 = h

    def is_expired(self, as_of: Optional[datetime] = None) -> bool:
        if not self.expires_at:
            return False
        exp = parse_iso(self.expires_at)
        if exp is None:
            # Fail closed on malformed non-empty expires_at
            return True
        now = as_of or datetime.now(timezone.utc)
        return now >= exp

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS pack_meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS records (
        record_id TEXT PRIMARY KEY,
        ring TEXT NOT NULL CHECK(ring IN ('ring2_house_map', 'ring3_world')),
        title TEXT NOT NULL,
        content TEXT NOT NULL,
        source_url TEXT NOT NULL,
        source_kind TEXT NOT NULL,
        tags_json TEXT NOT NULL,
        valid_from TEXT NOT NULL,
        recorded_at TEXT NOT NULL,
        expires_at TEXT,
        confidence REAL NOT NULL DEFAULT 0.90,
        superseded_by TEXT,
        sha256 TEXT NOT NULL
    )
    """,
    """
    CREATE VIRTUAL TABLE IF NOT EXISTS records_fts USING fts5(
        record_id UNINDEXED,
        title,
        content,
        tags_text,
        tokenize='porter unicode61'
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_records_ring ON records(ring)",
    "CREATE INDEX IF NOT EXISTS idx_records_kind ON records(source_kind)",
    "CREATE INDEX IF NOT EXISTS idx_records_expires ON records(expires_at)",
)


class Cartridge:
    """Single-file portable SQLite WAL + FTS5 Knowledge Cartridge (.fbpack)."""

    def __init__(self, path: Path, *, read_only: bool = False) -> None:
        self.path = Path(path)
        self.read_only = read_only
        if read_only:
            if not self.path.exists():
                raise FileNotFoundError(f"Cartridge not found: {self.path}")
            # WAL-compatible read-only connection: enforces SQLite kernel query_only=ON without mode=ro WAL conflicts
            self._conn = sqlite3.connect(str(self.path), timeout=15.0)
            self._conn.execute("PRAGMA busy_timeout=10000")
            self._conn.execute("PRAGMA query_only=ON")
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(str(self.path), timeout=15.0)
            self._conn.execute("PRAGMA busy_timeout=10000")
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            # Initialize schema only if missing (avoids DDL lock contention on concurrent opens)
            has_tbl = self._conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='records'"
            ).fetchone()
            if not has_tbl:
                with self._conn:
                    for stmt in SCHEMA_STATEMENTS:
                        self._conn.execute(stmt)
        self._conn.row_factory = sqlite3.Row

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "Cartridge":
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.close()

    def set_meta(self, pack_name: str, ring: str, description: str, version: str = "0.5.0") -> None:
        if self.read_only:
            raise PermissionError("Cannot write metadata to a read-only cartridge.")
        if ring not in ("ring2_house_map", "ring3_world"):
            raise ValueError(f"Ring 1 private data is forbidden in .fbpack cartridges: {ring}")
        meta = {
            "pack_name": pack_name,
            "ring": ring,
            "description": description,
            "version": version,
            "updated_at": utc_now_iso(),
        }
        with self._conn:
            for k, v in meta.items():
                self._conn.execute(
                    "INSERT INTO pack_meta(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (k, v),
                )

    def get_meta(self) -> Dict[str, str]:
        rows = self._conn.execute("SELECT key, value FROM pack_meta").fetchall()
        meta = {r["key"]: r["value"] for r in rows}
        now_iso = utc_now_iso()
        total_cnt = self._conn.execute("SELECT COUNT(*) FROM records").fetchone()[0]
        active_cnt = self._conn.execute(
            "SELECT COUNT(*) FROM records WHERE superseded_by IS NULL AND (expires_at IS NULL OR expires_at > ?)",
            (now_iso,),
        ).fetchone()[0]
        exp_cnt = self._conn.execute(
            "SELECT COUNT(*) FROM records WHERE expires_at IS NOT NULL AND expires_at <= ?",
            (now_iso,),
        ).fetchone()[0]
        meta["total_records"] = str(total_cnt)
        meta["active_records"] = str(active_cnt)
        meta["expired_records"] = str(exp_cnt)
        meta["size_bytes"] = str(self.path.stat().st_size if self.path.exists() else 0)
        meta["path"] = str(self.path)
        meta["read_only"] = str(self.read_only)
        return meta

    def _upsert_in_tx(self, rec: CartridgeRecord) -> CartridgeRecord:
        if rec.ring not in ("ring2_house_map", "ring3_world"):
            raise ValueError(f"Ring isolation violation: .fbpack forbids ring={rec.ring}")
        title = sanitize_untrusted_text(rec.title) if rec.ring == "ring3_world" else rec.title
        content = sanitize_untrusted_text(rec.content) if rec.ring == "ring3_world" else rec.content
        tags_json = json.dumps(rec.tags, ensure_ascii=False)
        tags_text = fold_ascii(" ".join(rec.tags))
        fts_title = fold_ascii(title)
        fts_content = fold_ascii(content)
        self._conn.execute(
            """
            INSERT INTO records(
                record_id, ring, title, content, source_url, source_kind,
                tags_json, valid_from, recorded_at, expires_at, confidence, superseded_by, sha256
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(record_id) DO UPDATE SET
                ring=excluded.ring,
                title=excluded.title,
                content=excluded.content,
                source_url=excluded.source_url,
                source_kind=excluded.source_kind,
                tags_json=excluded.tags_json,
                valid_from=excluded.valid_from,
                recorded_at=excluded.recorded_at,
                expires_at=excluded.expires_at,
                confidence=excluded.confidence,
                superseded_by=excluded.superseded_by,
                sha256=excluded.sha256
            """,
            (
                rec.record_id, rec.ring, title, content, rec.source_url, rec.source_kind,
                tags_json, rec.valid_from, rec.recorded_at, rec.expires_at,
                rec.confidence, rec.superseded_by, rec.sha256,
            ),
        )
        self._conn.execute("DELETE FROM records_fts WHERE record_id = ?", (rec.record_id,))
        if rec.superseded_by is None:
            self._conn.execute(
                "INSERT INTO records_fts(record_id, title, content, tags_text) VALUES (?, ?, ?, ?)",
                (rec.record_id, fts_title, fts_content, tags_text),
            )
        return rec

    def upsert(self, rec: CartridgeRecord) -> CartridgeRecord:
        if self.read_only:
            raise PermissionError("Cannot write to a read-only Ring 3 cartridge.")
        with self._conn:
            return self._upsert_in_tx(rec)

    def upsert_many(self, recs: List[CartridgeRecord]) -> int:
        if self.read_only:
            raise PermissionError("Cannot write to a read-only Ring 3 cartridge.")
        with self._conn:
            for r in recs:
                self._upsert_in_tx(r)
        return len(recs)

    def supersede(self, old_id: str, new_rec: CartridgeRecord) -> CartridgeRecord:
        """Atomic single-transaction bitemporal correction (never leaves dangling superseded pointers)."""
        if self.read_only:
            raise PermissionError("Cannot supersede in a read-only cartridge.")
        with self._conn:
            self._conn.execute(
                "UPDATE records SET superseded_by = ? WHERE record_id = ?",
                (new_rec.record_id, old_id),
            )
            self._conn.execute("DELETE FROM records_fts WHERE record_id = ?", (old_id,))
            return self._upsert_in_tx(new_rec)

    def prune_expired(self, as_of: Optional[datetime] = None, *, remove_from_table: bool = False) -> int:
        """Evict expired Ring 3 cache entries from FTS5 index so Day-100 query latency stays sub-3ms."""
        if self.read_only:
            raise PermissionError("Cannot prune a read-only cartridge.")
        now = as_of or datetime.now(timezone.utc)
        now_iso = now.replace(microsecond=0).isoformat().replace("+00:00", "Z")
        rows = self._conn.execute(
            "SELECT record_id FROM records WHERE expires_at IS NOT NULL AND expires_at <= ?",
            (now_iso,),
        ).fetchall()
        ids = [r["record_id"] for r in rows]
        if not ids:
            return 0
        with self._conn:
            self._conn.executemany("DELETE FROM records_fts WHERE record_id = ?", [(i,) for i in ids])
            if remove_from_table:
                self._conn.executemany("DELETE FROM records WHERE record_id = ?", [(i,) for i in ids])
            else:
                self._conn.executemany(
                    "UPDATE records SET superseded_by = COALESCE(superseded_by, 'expired') WHERE record_id = ?",
                    [(i,) for i in ids],
                )
        self._conn.execute("PRAGMA optimize")
        return len(ids)

    def search(
        self,
        query: str,
        *,
        top_k: int = 5,
        include_expired: bool = False,
        as_of: Optional[datetime] = None,
    ) -> List[Dict[str, Any]]:
        """Hybrid FTS5 BM25 + token-overlap normalized scoring with bitemporal expiry filter."""
        fts_q = make_fts_query(query)
        if not fts_q:
            return []
        now = as_of or datetime.now(timezone.utc)
        now_iso = now.replace(microsecond=0).isoformat().replace("+00:00", "Z")
        q_tokens = set(tokenize(query))
        q_norm = " ".join(re.findall(r"[a-z0-9]+", fold_ascii(query).casefold()))

        # Filter expired rows IN SQL before LIMIT so expired rows can never starve fresh hits!
        rows = self._conn.execute(
            """
            SELECT r.*, bm25(records_fts, 0.0, 4.0, 1.0, 2.5) AS fts_rank
            FROM records_fts
            JOIN records r ON r.record_id = records_fts.record_id
            WHERE records_fts MATCH ?
              AND r.superseded_by IS NULL
              AND (? = 1 OR r.expires_at IS NULL OR r.expires_at > ?)
            ORDER BY fts_rank ASC
            LIMIT ?
            """,
            (fts_q, 1 if include_expired else 0, now_iso, max(top_k * 5, 20)),
        ).fetchall()

        results: List[Dict[str, Any]] = []
        for row in rows:
            try:
                parsed_tags = json.loads(row["tags_json"]) if row["tags_json"] else []
            except Exception:
                parsed_tags = []
            rec = CartridgeRecord(
                record_id=row["record_id"],
                ring=row["ring"],
                title=row["title"],
                content=row["content"],
                source_url=row["source_url"],
                source_kind=row["source_kind"],
                tags=parsed_tags,
                valid_from=row["valid_from"],
                recorded_at=row["recorded_at"],
                expires_at=row["expires_at"],
                confidence=float(row["confidence"]),
                superseded_by=row["superseded_by"],
                sha256=row["sha256"],
            )
            expired = rec.is_expired(now)
            if expired and not include_expired:
                continue

            bm25_pos = max(0.0, -float(row["fts_rank"]))
            doc_tokens = set(tokenize(f"{rec.title} {' '.join(rec.tags)} {rec.content}"))
            title_tokens = set(tokenize(f"{rec.title} {' '.join(rec.tags)}"))
            overlap = len(q_tokens & doc_tokens) / max(1, len(q_tokens))
            title_overlap = len(q_tokens & title_tokens) / max(1, len(q_tokens))
            title_norm = " ".join(re.findall(r"[a-z0-9]+", fold_ascii(rec.title).casefold()))
            phrase_boost = 0.25 if (q_norm and len(q_norm) >= 4 and (q_norm in title_norm or title_norm in q_norm)) else 0.0

            score = min(
                1.0,
                0.42 * overlap
                + 0.30 * title_overlap
                + 0.28 * (1.0 - math.exp(-bm25_pos / 6.0))
                + phrase_boost,
            ) * rec.confidence

            item = rec.to_dict()
            item["score"] = round(score, 4)
            item["expired"] = expired
            item["cartridge"] = self.path.name
            results.append(item)

        results.sort(key=lambda x: x["score"], reverse=True)
        return results[:top_k]


def default_ttl_iso(hours: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).replace(microsecond=0).isoformat().replace("+00:00", "Z")
