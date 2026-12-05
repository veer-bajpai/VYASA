"""SQLite memory store with FTS5 full-text search. One local file: data/memory.db.

- Deleted memories are really gone: rows are removed from the table and the search index,
  vectors are dropped, and `secure_delete` overwrites freed pages on disk.
- If this SQLite build lacks FTS5, search falls back to word matching (slower, still works).
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from pathlib import Path

from .models import Memory, normalize

SCHEMA_VERSION = 1
_STOP = {"the", "a", "an", "is", "are", "was", "my", "me", "i", "you", "your", "to", "of", "and", "or",
         "in", "on", "at", "for", "what", "do", "does", "did", "about", "that", "this", "it", "be", "with",
         "know", "remember", "tell", "how", "which", "who", "when", "where"}
_COLS = ["id", "kind", "text", "norm", "subject", "source", "provenance", "confidence", "importance",
         "sensitivity", "status", "created", "updated", "last_used", "use_count", "expires", "data"]


def query_terms(q: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", q.lower()) if w not in _STOP and len(w) > 1]


class MemoryStore:
    def __init__(self, path: Path | str) -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA secure_delete=ON")
        self.db.execute("PRAGMA journal_mode=WAL" if self.path != ":memory:" else "PRAGMA journal_mode=MEMORY")
        self.fts = self._has_fts5()
        self._migrate()

    def _has_fts5(self) -> bool:
        try:
            self.db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS temp._fts_probe USING fts5(x)")
            self.db.execute("DROP TABLE temp._fts_probe")
            return True
        except sqlite3.OperationalError:
            return False

    def _migrate(self) -> None:
        with self._lock, self.db:
            self.db.execute("""CREATE TABLE IF NOT EXISTS memories(
                id TEXT PRIMARY KEY, kind TEXT NOT NULL CHECK(kind IN ('episodic','semantic','procedural')),
                text TEXT NOT NULL, norm TEXT NOT NULL, subject TEXT DEFAULT '', source TEXT,
                provenance TEXT DEFAULT '', confidence REAL, importance REAL,
                sensitivity TEXT CHECK(sensitivity IN ('normal','personal','sensitive')),
                status TEXT CHECK(status IN ('active','pending')), created REAL, updated REAL,
                last_used REAL, use_count INTEGER DEFAULT 0, expires REAL, data TEXT DEFAULT '{}')""")
            self.db.execute("CREATE INDEX IF NOT EXISTS ix_mem_norm ON memories(kind, norm)")
            self.db.execute("CREATE INDEX IF NOT EXISTS ix_mem_status ON memories(status, kind)")
            self.db.execute("CREATE TABLE IF NOT EXISTS memory_vectors(id TEXT PRIMARY KEY, dim INTEGER, vec BLOB)")
            if self.fts:
                self.db.execute("""CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
                    text, subject, content='memories', content_rowid='rowid', tokenize='porter unicode61')""")
                self.db.executescript("""
                CREATE TRIGGER IF NOT EXISTS mem_ai AFTER INSERT ON memories BEGIN
                  INSERT INTO memories_fts(rowid, text, subject) VALUES (new.rowid, new.text, new.subject); END;
                CREATE TRIGGER IF NOT EXISTS mem_ad AFTER DELETE ON memories BEGIN
                  INSERT INTO memories_fts(memories_fts, rowid, text, subject) VALUES ('delete', old.rowid, old.text, old.subject); END;
                CREATE TRIGGER IF NOT EXISTS mem_au AFTER UPDATE OF text, subject ON memories BEGIN
                  INSERT INTO memories_fts(memories_fts, rowid, text, subject) VALUES ('delete', old.rowid, old.text, old.subject);
                  INSERT INTO memories_fts(rowid, text, subject) VALUES (new.rowid, new.text, new.subject); END;
                """)
            self.db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")

    # ---------- rows ----------
    @staticmethod
    def _row(r: sqlite3.Row) -> Memory:
        d = dict(r)
        d.pop("norm", None)
        d["data"] = json.loads(d.get("data") or "{}")
        return Memory(**d)

    def add(self, m: Memory) -> Memory:
        vals = {**m.model_dump(), "norm": m.norm, "data": json.dumps(m.data)}
        with self._lock, self.db:
            self.db.execute(f"INSERT INTO memories({','.join(_COLS)}) VALUES ({','.join('?' * len(_COLS))})",
                            [vals[c] for c in _COLS])
        return m

    def get(self, mid: str) -> Memory | None:
        with self._lock:
            r = self.db.execute("SELECT * FROM memories WHERE id=?", (mid,)).fetchone()
        return self._row(r) if r else None

    def update(self, mid: str, **fields) -> Memory | None:
        m = self.get(mid)
        if m is None:
            return None
        m = m.model_copy(update={**fields, "updated": time.time()})
        Memory.model_validate(m.model_dump())                    # re-validate the edited record
        vals = {**m.model_dump(), "norm": m.norm, "data": json.dumps(m.data)}
        sets = ",".join(f"{c}=?" for c in _COLS if c != "id")
        with self._lock, self.db:
            self.db.execute(f"UPDATE memories SET {sets} WHERE id=?", [vals[c] for c in _COLS if c != "id"] + [mid])
        return m

    def delete(self, mid: str) -> bool:
        with self._lock, self.db:
            n = self.db.execute("DELETE FROM memories WHERE id=?", (mid,)).rowcount
            self.db.execute("DELETE FROM memory_vectors WHERE id=?", (mid,))
        return n > 0

    def list(self, kind: str | None = None, status: str | None = "active", limit: int = 100,
             offset: int = 0) -> list[Memory]:
        q, args = "SELECT * FROM memories WHERE 1=1", []
        if kind:
            q += " AND kind=?"; args.append(kind)
        if status:
            q += " AND status=?"; args.append(status)
        q += " ORDER BY updated DESC LIMIT ? OFFSET ?"
        args += [limit, offset]
        with self._lock:
            return [self._row(r) for r in self.db.execute(q, args).fetchall()]

    def count(self) -> dict:
        with self._lock:
            rows = self.db.execute("SELECT kind, status, COUNT(*) n FROM memories GROUP BY kind, status").fetchall()
        out: dict = {}
        for r in rows:
            out.setdefault(r["kind"], {})[r["status"]] = r["n"]
        return out

    def find_exact(self, kind: str, norm: str) -> Memory | None:
        with self._lock:
            r = self.db.execute("SELECT * FROM memories WHERE kind=? AND norm=?", (kind, norm)).fetchone()
        return self._row(r) if r else None

    # ---------- search ----------
    def search(self, query: str, limit: int = 10, statuses: tuple[str, ...] = ("active",),
               kind: str | None = None) -> list[tuple[Memory, float]]:
        """Keyword search. Returns (memory, score) with score in 0..1, higher is better."""
        terms = query_terms(query)
        if not terms:
            return []
        marks = ",".join("?" * len(statuses))
        extra, args = "", list(statuses)
        if kind:
            extra = " AND m.kind=?"
            args.append(kind)
        with self._lock:
            if self.fts:
                match = " OR ".join(f'"{t}"' for t in terms)
                rows = self.db.execute(
                    f"""SELECT m.*, bm25(memories_fts) AS rank FROM memories_fts
                        JOIN memories m ON m.rowid = memories_fts.rowid
                        WHERE memories_fts MATCH ? AND m.status IN ({marks}){extra}
                        ORDER BY rank LIMIT ?""", [match, *args, limit]).fetchall()
                hits = [(self._row(r), -float(r["rank"])) for r in rows]
            else:
                like = " OR ".join("m.norm LIKE ?" for _ in terms)
                rows = self.db.execute(
                    f"SELECT m.* FROM memories m WHERE ({like}) AND m.status IN ({marks}){extra} LIMIT ?",
                    [f"%{t}%" for t in terms] + args + [limit * 3]).fetchall()
                hits = []
                for r in rows:
                    words = set(r["norm"].split())
                    hits.append((self._row(r), float(sum(t in words for t in terms))))
                hits.sort(key=lambda h: -h[1])
                hits = hits[:limit]
        top = max((s for _, s in hits), default=0) or 1.0
        return [(m, max(0.0, s) / top) for m, s in hits]

    def touch(self, ids: list[str]) -> None:
        if not ids:
            return
        now = time.time()
        with self._lock, self.db:
            self.db.executemany("UPDATE memories SET last_used=?, use_count=use_count+1 WHERE id=?",
                                [(now, i) for i in ids])

    # ---------- vectors (optional semantic search) ----------
    def put_vector(self, mid: str, vec: list[float]) -> None:
        import array
        blob = array.array("f", vec).tobytes()
        with self._lock, self.db:
            self.db.execute("INSERT OR REPLACE INTO memory_vectors(id, dim, vec) VALUES (?,?,?)", (mid, len(vec), blob))

    def vectors(self, statuses: tuple[str, ...] = ("active",)) -> list[tuple[str, list[float]]]:
        import array
        marks = ",".join("?" * len(statuses))
        with self._lock:
            rows = self.db.execute(f"""SELECT v.id, v.vec FROM memory_vectors v JOIN memories m ON m.id=v.id
                                       WHERE m.status IN ({marks})""", list(statuses)).fetchall()
        out = []
        for r in rows:
            a = array.array("f")
            a.frombytes(r["vec"])
            out.append((r["id"], list(a)))
        return out

    # ---------- maintenance ----------
    def purge(self, now: float | None = None, episodic_days: float | None = None) -> int:
        """Delete expired memories, and episodic ones older than the retention window."""
        now = now or time.time()
        with self._lock, self.db:
            ids = [r[0] for r in self.db.execute("SELECT id FROM memories WHERE expires IS NOT NULL AND expires < ?", (now,))]
            if episodic_days:
                cutoff = now - episodic_days * 86400
                ids += [r[0] for r in self.db.execute(
                    "SELECT id FROM memories WHERE kind='episodic' AND updated < ?", (cutoff,))]
        for i in set(ids):
            self.delete(i)
        return len(set(ids))

    def export(self) -> list[dict]:
        with self._lock:
            return [self._row(r).public() for r in self.db.execute("SELECT * FROM memories ORDER BY created")]

    def close(self) -> None:
        with self._lock:
            self.db.close()
