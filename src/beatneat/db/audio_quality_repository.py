"""The cache of audio-quality profiles (0.7.88 part B, migration ``0073_audio_quality_profiles``).

One row per analysed file, keyed by its normalized path (``db/repositories.normalize_path``, as
the inventory's), current while the file's size, modification time and the analysis version are
the recorded ones. Writes are short transactions (an upsert per chunk of files).
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from beatneat.db.repositories import normalize_path
from beatneat.domain.audio_quality import ANALYSIS_VERSION, QualityProfile

_CHUNK: Final = 500
MAX_DOCUMENT_BYTES: Final = 65_536


def profile_key(path: str | Path) -> str:
    """The cache key of one file (the inventory's normalized path)."""

    return normalize_path(Path(path))


@dataclass(frozen=True, slots=True)
class StoredProfile:
    """One cached profile and the file identity it was measured on."""

    normalized_path: str
    path: str
    size_bytes: int
    modified_time_ns: int
    version: str
    status: str
    decoded: bool
    profile: QualityProfile
    analysed_at: str
    analysis_seconds: float | None

    def current_for(self, size_bytes: int, modified_time_ns: int) -> bool:
        """Measured on these bytes (same size and modification time) by today's analysis."""

        return (
            self.size_bytes == int(size_bytes)
            and self.modified_time_ns == int(modified_time_ns)
            and self.version == ANALYSIS_VERSION
        )


@dataclass(frozen=True, slots=True)
class ProfileEntry:
    """One profile to store and the file identity it was measured on."""

    path: str
    size_bytes: int
    modified_time_ns: int
    profile: QualityProfile


def _document(profile: QualityProfile) -> str:
    document = json.dumps(profile.document(), ensure_ascii=False, sort_keys=True)
    if len(document) <= MAX_DOCUMENT_BYTES:
        return document
    # Never expected (a profile is about 1 KiB); keep the facts without the error texts.
    trimmed = profile.document()
    decoded = trimmed.get("decoded")
    if isinstance(decoded, dict):
        decoded.pop("error_messages", None)
        decoded.pop("spectrum_db", None)
    trimmed.pop("error", None)
    return json.dumps(trimmed, ensure_ascii=False, sort_keys=True)[:MAX_DOCUMENT_BYTES]


class AudioQualityStore:
    """Read and write the cached profiles."""

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def get_many(self, keys: Iterable[str]) -> dict[str, StoredProfile]:
        """The stored rows of these normalized paths (whatever their identity)."""

        wanted = sorted(set(keys))
        found: dict[str, StoredProfile] = {}
        if not wanted:
            return found
        with self._session_factory() as session:
            for start in range(0, len(wanted), _CHUNK):
                chunk = wanted[start : start + _CHUNK]
                parameters = {f"k{index}": key for index, key in enumerate(chunk)}
                placeholders = ", ".join(f":k{index}" for index in range(len(chunk)))
                rows = session.execute(
                    text(
                        "SELECT normalized_path, path, size_bytes, modified_time_ns, "
                        "analysis_version, status, decoded, profile_document, analysed_at, "
                        "analysis_seconds FROM audio_quality_profiles "
                        f"WHERE normalized_path IN ({placeholders})"  # nosec B608 # bound keys
                    ),
                    parameters,
                )
                for row in rows:
                    try:
                        profile = QualityProfile.from_document(json.loads(str(row[7])))
                    except (TypeError, ValueError):
                        continue
                    found[str(row[0])] = StoredProfile(
                        normalized_path=str(row[0]),
                        path=str(row[1]),
                        size_bytes=int(row[2]),
                        modified_time_ns=int(row[3]),
                        version=str(row[4]),
                        status=str(row[5]),
                        decoded=bool(row[6]),
                        profile=profile,
                        analysed_at=str(row[8]),
                        analysis_seconds=None if row[9] is None else float(row[9]),
                    )
        return found

    def current(self, files: Sequence[tuple[str, int, int]]) -> dict[str, QualityProfile]:
        """The current profiles of (path, size, modification time) files, by normalized path."""

        keyed = {profile_key(path): (size, mtime) for path, size, mtime in files}
        stored = self.get_many(keyed)
        return {key: row.profile for key, row in stored.items() if row.current_for(*keyed[key])}

    def put_many(self, entries: Sequence[ProfileEntry]) -> int:
        """Store (replace) these profiles in one short transaction."""

        if not entries:
            return 0
        now = datetime.now(UTC).isoformat()
        rows: list[Mapping[str, Any]] = [
            {
                "normalized_path": profile_key(entry.path),
                "path": str(entry.path),
                "size_bytes": int(entry.size_bytes),
                "modified_time_ns": int(entry.modified_time_ns),
                "analysis_version": entry.profile.version,
                "status": entry.profile.status,
                "decoded": 1 if entry.profile.decoded is not None else 0,
                "profile_document": _document(entry.profile),
                "analysed_at": now,
                "analysis_seconds": entry.profile.analysis_seconds,
            }
            for entry in entries
        ]
        with self._session_factory.begin() as session:
            session.execute(
                text(
                    "INSERT INTO audio_quality_profiles (normalized_path, path, size_bytes, "
                    "modified_time_ns, analysis_version, status, decoded, profile_document, "
                    "analysed_at, analysis_seconds) VALUES (:normalized_path, :path, "
                    ":size_bytes, :modified_time_ns, :analysis_version, :status, :decoded, "
                    ":profile_document, :analysed_at, :analysis_seconds) "
                    "ON CONFLICT(normalized_path) DO UPDATE SET path = excluded.path, "
                    "size_bytes = excluded.size_bytes, "
                    "modified_time_ns = excluded.modified_time_ns, "
                    "analysis_version = excluded.analysis_version, status = excluded.status, "
                    "decoded = excluded.decoded, profile_document = excluded.profile_document, "
                    "analysed_at = excluded.analysed_at, "
                    "analysis_seconds = excluded.analysis_seconds"
                ),
                rows,
            )
        return len(rows)

    def copy(self, source: str, target: str, *, identity: tuple[int, int] | None = None) -> bool:
        """Store the profile of ``source`` again under ``target`` (a restored copy's original
        path: the same bytes, size and modification time). False when there is none.

        0.8.59: ``identity`` (size, modification time) is the target's when it differs from the
        source's: a file restored from a backup copy has the bytes of the backup copy and the
        removed file's modification time. The profile is carried only when the sizes agree."""

        stored = self.get_many([profile_key(source)]).get(profile_key(source))
        if stored is None:
            return False
        size, modified = (
            (stored.size_bytes, stored.modified_time_ns) if identity is None else identity
        )
        if int(size) != int(stored.size_bytes):
            return False
        self.put_many([ProfileEntry(target, int(size), int(modified), stored.profile)])
        return True

    def counts(self) -> dict[str, int]:
        """Rows by status, and how many hold decoded measurements."""

        found: dict[str, int] = {}
        with self._session_factory() as session:
            for status, decoded, count in session.execute(
                text(
                    "SELECT status, decoded, count(*) FROM audio_quality_profiles "
                    "GROUP BY status, decoded"
                )
            ):
                found[str(status)] = found.get(str(status), 0) + int(count)
                if decoded:
                    found["decoded"] = found.get("decoded", 0) + int(count)
        return found


__all__ = [
    "MAX_DOCUMENT_BYTES",
    "AudioQualityStore",
    "ProfileEntry",
    "StoredProfile",
    "profile_key",
]
