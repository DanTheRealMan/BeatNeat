"""The audio files a scan finds but BeatNeat does not read (0.7.98, part B; migration 0080).

``unsupported_media_files`` is a derived index a library scan refreshes: one row per such file
(path, extension, size, modification time, the content its first bytes hold), ``present`` while
the last scan of its folder found it and ``gone`` after a completed scan of its root did not.
Rows are updated in place; nothing here is history (the files themselves are never touched).
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session

from beatneat.db.repositories import normalize_path
from beatneat.domain.scope import ScanRoot

TABLE: Final = "unsupported_media_files"
MAX_LIMIT: Final = 1_000


@dataclass(frozen=True, slots=True)
class UnsupportedMediaFile:
    """One unsupported audio file as a scan saw it."""

    path: str
    suffix: str
    size_bytes: int
    modified_time_ns: int
    content: str | None
    status: str
    first_seen_at: str
    last_seen_at: str

    @property
    def zero_length(self) -> bool:
        return self.size_bytes == 0


def _now() -> str:
    return datetime.now(UTC).isoformat()


class UnsupportedMediaRepository:
    """Upsert, reconcile and list ``unsupported_media_files`` within one session."""

    def __init__(self, session: Session) -> None:
        self._session = session
        self._available: bool | None = None

    @property
    def available(self) -> bool:
        """Whether the table exists (a database migrated to 0080 or later); a scan of a database
        built without the migrations lists nothing instead of failing."""

        if self._available is None:
            self._available = (
                self._session.execute(
                    text("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = :name"),
                    {"name": TABLE},
                ).first()
                is not None
            )
        return self._available

    def upsert(
        self,
        *,
        path: Path,
        size_bytes: int,
        modified_time_ns: int,
        content: str | None,
        scan_job_id: str | None,
        seen_at: str | None = None,
    ) -> None:
        if not self.available:
            return
        moment = seen_at or _now()
        suffix = (path.suffix.casefold() or ".")[:16]
        self._session.execute(
            text(
                f"INSERT INTO {TABLE} (path, normalized_path, suffix, size_bytes, "  # nosec B608 # fixed table name
                "modified_time_ns, content, status, first_seen_at, last_seen_at, scan_job_id) "
                "VALUES (:path, :key, :suffix, :size, :mtime, :content, 'present', :seen, "
                ":seen, :job) ON CONFLICT (normalized_path) DO UPDATE SET path = excluded.path, "
                "suffix = excluded.suffix, size_bytes = excluded.size_bytes, "
                "modified_time_ns = excluded.modified_time_ns, content = excluded.content, "
                "status = 'present', last_seen_at = excluded.last_seen_at, "
                "scan_job_id = excluded.scan_job_id"
            ),
            {
                "path": str(path),
                "key": normalize_path(path),
                "suffix": suffix,
                "size": max(0, int(size_bytes)),
                "mtime": max(0, int(modified_time_ns)),
                "content": None if content is None else content[:32],
                "seen": moment,
                "job": None if scan_job_id is None else scan_job_id[:64],
            },
        )

    def mark_gone(
        self, *, roots: Sequence[ScanRoot], seen: Iterable[str], at: str | None = None
    ) -> int:
        """Mark the present rows under the completed scan's ``roots`` it did not see."""

        if not roots or not self.available:
            return 0
        seen_keys = set(seen)
        rows = self._session.execute(
            text(f"SELECT id, path, normalized_path FROM {TABLE} WHERE status = 'present'")  # nosec B608 # fixed table name
        ).all()
        gone = [
            int(row.id)
            for row in rows
            if str(row.normalized_path) not in seen_keys and _under(Path(str(row.path)), roots)
        ]
        moment = at or _now()
        for start in range(0, len(gone), 500):
            batch = gone[start : start + 500]
            names = ",".join(f":i{index}" for index in range(len(batch)))
            self._session.execute(
                text(
                    f"UPDATE {TABLE} SET status = 'gone', last_seen_at = :at "  # nosec B608 # fixed table name, bound ids
                    f"WHERE id IN ({names})"
                ),
                {"at": moment, **{f"i{index}": value for index, value in enumerate(batch)}},
            )
        return len(gone)

    def page(
        self,
        *,
        statuses: Sequence[str] = ("present",),
        suffixes: Sequence[str] | None = None,
        zero_length_only: bool = False,
        limit: int = 200,
        offset: int = 0,
    ) -> tuple[list[UnsupportedMediaFile], int, dict[str, Any]]:
        """One page by path, the matching total and the counts (by extension, empty files)."""

        if not self.available:
            return [], 0, {"by_suffix": {}, "zero_length": 0, "bytes": 0}
        where, parameters = self._where(statuses, suffixes, zero_length_only)
        total = int(
            self._session.execute(
                text(f"SELECT COUNT(*) FROM {TABLE} WHERE {where}"),  # nosec B608 # fixed table, bound values
                parameters,
            ).scalar_one()
        )
        rows = self._session.execute(
            text(
                "SELECT path, suffix, size_bytes, modified_time_ns, content, status, "  # nosec B608 # fixed table, bound values
                f"first_seen_at, last_seen_at FROM {TABLE} WHERE {where} "
                "ORDER BY normalized_path LIMIT :limit OFFSET :offset"
            ),
            {**parameters, "limit": int(limit), "offset": int(offset)},
        ).all()
        by_suffix: dict[str, dict[str, int]] = {}
        for suffix, count, empty, size in self._session.execute(
            text(
                "SELECT suffix, COUNT(*), SUM(CASE WHEN size_bytes = 0 THEN 1 ELSE 0 END), "  # nosec B608 # fixed table, bound values
                f"SUM(size_bytes) FROM {TABLE} WHERE {where} GROUP BY suffix ORDER BY suffix"
            ),
            parameters,
        ).all():
            by_suffix[str(suffix)] = {
                "files": int(count),
                "zero_length": int(empty or 0),
                "bytes": int(size or 0),
            }
        items = [
            UnsupportedMediaFile(
                path=str(row.path),
                suffix=str(row.suffix),
                size_bytes=int(row.size_bytes),
                modified_time_ns=int(row.modified_time_ns),
                content=None if row.content is None else str(row.content),
                status=str(row.status),
                first_seen_at=str(row.first_seen_at),
                last_seen_at=str(row.last_seen_at),
            )
            for row in rows
        ]
        counts = {
            "by_suffix": by_suffix,
            "zero_length": sum(item["zero_length"] for item in by_suffix.values()),
            "bytes": sum(item["bytes"] for item in by_suffix.values()),
        }
        return items, total, counts

    @staticmethod
    def _where(
        statuses: Sequence[str], suffixes: Sequence[str] | None, zero_length_only: bool
    ) -> tuple[str, dict[str, Any]]:
        parameters: dict[str, Any] = {}
        clauses: list[str] = []
        chosen = [status for status in dict.fromkeys(statuses) if status in {"present", "gone"}]
        names = ",".join(f":s{index}" for index in range(len(chosen))) or "''"
        clauses.append(f"status IN ({names})")
        parameters.update({f"s{index}": value for index, value in enumerate(chosen)})
        if suffixes:
            wanted = [
                value.casefold() if value.startswith(".") else "." + value.casefold()
                for value in suffixes
            ]
            names = ",".join(f":x{index}" for index in range(len(wanted)))
            clauses.append(f"suffix IN ({names})")
            parameters.update({f"x{index}": value for index, value in enumerate(wanted)})
        if zero_length_only:
            clauses.append("size_bytes = 0")
        return " AND ".join(clauses), parameters


def _under(path: Path, roots: Sequence[ScanRoot]) -> bool:
    key = normalize_path(path)
    parent = normalize_path(path.parent)
    for root in roots:
        root_key = normalize_path(root.path)
        if root.recursive:
            try:
                if os.path.commonpath((key, root_key)) == root_key:
                    return True
            except ValueError:
                continue
        elif parent == root_key:
            return True
    return False


__all__ = ["MAX_LIMIT", "TABLE", "UnsupportedMediaFile", "UnsupportedMediaRepository"]
