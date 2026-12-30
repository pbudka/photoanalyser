"""SQLite cache of per-file hashes/EXIF.

Entries are keyed by "<tree>:<path relative to that tree's root>" (e.g. "originals:2201/lysa/DSC_0582.JPG"),
so the cache stays valid if the archive is moved or the drive letter changes. It lives next to the report
(never inside the read-only archives; the CLI enforces that). It also holds the stage ticks the user
marked in the report (see server.py), which must survive re-analysis.

A file is reused when its size and modification time are unchanged. mtime is used only to detect
change, never as evidence of identity. If only the mtime differs (e.g. after a copy), the pipeline
verifies the content by SHA-256 before reusing the expensive perceptual hashes.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from .models import FileInfo, PhotoMeta

_SCHEMA = """
CREATE TABLE IF NOT EXISTS entries (
    key TEXT PRIMARY KEY, size INTEGER, mtime REAL, data TEXT NOT NULL
)"""
_MARKS = """
CREATE TABLE IF NOT EXISTS marks (key TEXT PRIMARY KEY)"""   # "<directory>|<stage>": stage ticked complete


def _encode(info: FileInfo) -> str:
    return json.dumps({
        "sha256": info.sha256,
        "dhash": info.dhash,
        "phash": info.phash,
        "meta": info.meta.to_dict() if info.meta else None,
        "error": info.error,
    })


def _decode(text: str) -> FileInfo:
    d = json.loads(text)
    return FileInfo(d["sha256"], d["dhash"], d["phash"],
                    PhotoMeta.from_dict(d["meta"]) if d["meta"] else None, d["error"])


class Cache:
    def __init__(self, path: Path | None):
        self._db = sqlite3.connect(str(path) if path else ":memory:", timeout=15)
        self._db.execute(_SCHEMA)
        self._db.execute(_MARKS)
        self._db.commit()
        self.hits = 0       # size and mtime unchanged
        self.verified = 0   # mtime changed, content confirmed identical by SHA-256
        self.misses = 0     # computed from scratch

    def get(self, key: str, size: int, mtime: float) -> FileInfo | None:
        row = self._db.execute("SELECT size, mtime, data FROM entries WHERE key = ?", (key,)).fetchone()
        return _decode(row[2]) if row and row[0] == size and row[1] == mtime else None

    def get_same_size(self, key: str, size: int) -> FileInfo | None:
        """Entry for this path with the same size but a different mtime (needs content verification)."""
        row = self._db.execute("SELECT size, data FROM entries WHERE key = ?", (key,)).fetchone()
        return _decode(row[1]) if row and row[0] == size else None

    def put(self, key: str, size: int, mtime: float, info: FileInfo) -> None:
        self._db.execute("INSERT OR REPLACE INTO entries VALUES (?, ?, ?, ?)",
                         (key, size, mtime, _encode(info)))

    def marks(self) -> set[str]:
        """Stages the user ticked complete, as "<directory relative to the originals root>|<stage>"."""
        return {r[0] for r in self._db.execute("SELECT key FROM marks")}

    def set_mark(self, key: str, done: bool) -> None:
        if done:
            self._db.execute("INSERT OR IGNORE INTO marks VALUES (?)", (key,))
        else:
            self._db.execute("DELETE FROM marks WHERE key = ?", (key,))

    def commit(self) -> None:
        self._db.commit()

    def close(self) -> None:
        self._db.commit()
        self._db.close()
