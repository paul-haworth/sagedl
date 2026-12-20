"""SQLite manifest tracking which documents have already been downloaded."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


@dataclass
class DocumentRecord:
    doc_id: int
    title: str
    period: int | None
    created_on: str
    filename: str
    sha256: str
    size: int
    downloaded_at: str


class Manifest:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path)
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS documents (
                id INTEGER PRIMARY KEY,
                title TEXT NOT NULL,
                period INTEGER,
                created_on TEXT,
                filename TEXT NOT NULL,
                sha256 TEXT NOT NULL,
                size INTEGER NOT NULL,
                downloaded_at TEXT NOT NULL
            )
            """
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "Manifest":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def is_downloaded(self, doc_id: int) -> bool:
        row = self._conn.execute(
            "SELECT 1 FROM documents WHERE id = ?", (int(doc_id),)
        ).fetchone()
        return row is not None

    def record(
        self,
        doc_id: int,
        title: str,
        period: int | None,
        created_on: str,
        filename: str,
        sha256: str,
        size: int,
    ) -> None:
        downloaded_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self._conn.execute(
            """
            INSERT INTO documents (id, title, period, created_on, filename, sha256, size, downloaded_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                title=excluded.title,
                period=excluded.period,
                created_on=excluded.created_on,
                filename=excluded.filename,
                sha256=excluded.sha256,
                size=excluded.size,
                downloaded_at=excluded.downloaded_at
            """,
            (
                int(doc_id),
                title,
                int(period) if period is not None else None,
                created_on or "",
                filename,
                sha256,
                int(size),
                downloaded_at,
            ),
        )
        self._conn.commit()

    def get(self, doc_id: int) -> DocumentRecord | None:
        row = self._conn.execute(
            """
            SELECT id, title, period, created_on, filename, sha256, size, downloaded_at
            FROM documents WHERE id = ?
            """,
            (int(doc_id),),
        ).fetchone()
        if row is None:
            return None
        return DocumentRecord(*row)

    def all(self) -> list[DocumentRecord]:
        rows = self._conn.execute(
            """
            SELECT id, title, period, created_on, filename, sha256, size, downloaded_at
            FROM documents ORDER BY id
            """
        ).fetchall()
        return [DocumentRecord(*row) for row in rows]

    def count(self) -> int:
        return int(self._conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0])

    def update_filename(self, doc_id: int, filename: str) -> bool:
        cur = self._conn.execute(
            "UPDATE documents SET filename = ? WHERE id = ?", (filename, int(doc_id))
        )
        self._conn.commit()
        return cur.rowcount > 0

    def reset(self, doc_ids: list[int] | None = None) -> list[DocumentRecord]:
        """Remove download state for the given IDs, or all documents if None.

        Returns the records that were removed.
        """
        if doc_ids is None:
            removed = self.all()
            self._conn.execute("DELETE FROM documents")
        else:
            removed = []
            seen: set[int] = set()
            for doc_id in doc_ids:
                if doc_id in seen:
                    continue
                seen.add(doc_id)
                rec = self.get(doc_id)
                if rec is not None:
                    removed.append(rec)
            self._conn.executemany(
                "DELETE FROM documents WHERE id = ?",
                [(doc_id,) for doc_id in seen],
            )
        self._conn.commit()
        return removed
