"""Bounded provider-cache measurement and user-directed retention pruning.

0.8.64 (review T1011h): the cache folder also holds live data, which is neither a cache file
nor pruned by age: :data:`KEPT_FILE_PREFIXES` (names at the top of the folder) and
:data:`KEPT_FOLDERS` (everything in them).
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final

from beatneat.db.engine import SessionFactory
from beatneat.db.repositories import ProviderCacheRepository

# 0.8.64 (review T1011h): live data kept in the cache folder, never pruned by age and not counted
# as cache files. A rename keeps a file's own modified time, so age says nothing about these.
KEPT_FILE_PREFIXES: Final = (
    # Keep the earlier Plex plays file, its journal and any damaged copies even after
    # importing the history into the data folder.
    "plex-plays-v1.sqlite3",
    # Plex facts for Duplicates review (db/plex_facts): a live SQLite file and its journal.
    "plex-review-facts-v1.sqlite3",
    # The saved duplicate comparison, a paused comparison's checkpoint and its run markers
    # (automation/duplicate_pattern_snapshot, automation/duplicate_compare_checkpoint).
    "duplicate-patterns-v1.",
)
KEPT_FOLDERS: Final = frozenset(
    {
        # The checkpoints of paused CSV exports of a saved view (automation/saved_views_operations).
        "saved-view-exports",
        # The window's kept Cancels of the duplicate comparison, one small file each, and their
        # answers until collected (automation/duplicate_compare_checkpoint INTENTS_NAME).
        "duplicate-patterns-v1.intents",
    }
)


@dataclass(frozen=True, slots=True)
class CacheStatistics:
    """Cache and host-volume facts safe to show without revealing cached content."""

    record_count: int
    cache_file_count: int
    database_cache_bytes: int
    cache_file_bytes: int
    disk_total_bytes: int
    disk_free_bytes: int

    @property
    def total_cache_bytes(self) -> int:
        return self.database_cache_bytes + self.cache_file_bytes

    @property
    def disk_free_percent(self) -> float:
        if self.disk_total_bytes <= 0:
            return 0.0
        return self.disk_free_bytes * 100.0 / self.disk_total_bytes


@dataclass(frozen=True, slots=True)
class CachePruneResult:
    """Exact scope and logical bytes removed after a retention reduction."""

    record_count: int
    file_count: int
    byte_count: int
    failed_file_count: int


class CacheMaintenanceService:
    """Maintain only the versioned cache directory and provider cache table."""

    def __init__(self, session_factory: SessionFactory, cache_dir: Path) -> None:
        self._session_factory = session_factory
        self._cache_dir = cache_dir.resolve(strict=False)

    def statistics(self) -> CacheStatistics:
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        file_count, file_bytes = self._file_usage()
        with self._session_factory() as session:
            database = ProviderCacheRepository(session).summary()
        disk = shutil.disk_usage(self._cache_dir)
        return CacheStatistics(
            record_count=database.record_count,
            cache_file_count=file_count,
            database_cache_bytes=database.byte_count,
            cache_file_bytes=file_bytes,
            disk_total_bytes=disk.total,
            disk_free_bytes=disk.free,
        )

    def disk_free_percent(self) -> float:
        """The free share of the cache volume in percent: one volume query, no cache walk (the
        desktop's cache-space banner checks it periodically)."""

        self._cache_dir.mkdir(parents=True, exist_ok=True)
        disk = shutil.disk_usage(self._cache_dir)
        return disk.free * 100.0 / disk.total if disk.total > 0 else 0.0

    def prune(
        self,
        retention_days: int,
        *,
        now: datetime | None = None,
        fixed_id_retention_days: int | None = None,
    ) -> CachePruneResult:
        """Remove cache rows and files older than ``retention_days``.

        ``fixed_id_retention_days`` (0.7.69, ``musicbrainz_fixed_id_cache_days``): MusicBrainz
        lookups by a fixed id are removed only when older than the longer of the two.
        """

        if isinstance(retention_days, bool) or not 1 <= retention_days <= 3650:
            raise ValueError("Cache retention must be between 1 and 3650 days.")
        timestamp = datetime.now(UTC) if now is None else _as_utc(now)
        cutoff = timestamp - timedelta(days=retention_days)
        keep = None
        if fixed_id_retention_days is not None and fixed_id_retention_days > retention_days:
            from beatneat.providers.musicbrainz import FIXED_ID_CACHE_KEY_PREFIXES

            keep = (
                "musicbrainz",
                FIXED_ID_CACHE_KEY_PREFIXES,
                timestamp - timedelta(days=fixed_id_retention_days),
            )
        with self._session_factory() as session:
            database = ProviderCacheRepository(session).prune_older_than(cutoff, keep=keep)
            session.commit()

        file_count = 0
        file_bytes = 0
        failed_file_count = 0
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        for path in self._cache_files():
            try:
                stat = path.stat(follow_symlinks=False)
                modified = datetime.fromtimestamp(stat.st_mtime, tz=UTC)
                if modified >= cutoff:
                    continue
                size = stat.st_size
                path.unlink()
            except OSError:
                failed_file_count += 1
                continue
            file_count += 1
            file_bytes += size
        return CachePruneResult(
            record_count=database.record_count,
            file_count=file_count,
            byte_count=database.byte_count + file_bytes,
            failed_file_count=failed_file_count,
        )

    def _file_usage(self) -> tuple[int, int]:
        count = 0
        byte_count = 0
        for path in self._cache_files():
            try:
                byte_count += path.stat(follow_symlinks=False).st_size
            except OSError:
                continue
            count += 1
        return count, byte_count

    def _cache_files(self) -> tuple[Path, ...]:
        if not self._cache_dir.exists():
            return ()
        return tuple(
            path
            for path in self._cache_dir.rglob("*")
            if path.is_file() and not path.is_symlink() and not self._kept(path)
        )

    def _kept(self, path: Path) -> bool:
        """Live data (review T1011h): a kept name at the top of the folder, or anything in a
        kept folder."""

        parts = path.relative_to(self._cache_dir).parts
        if parts and parts[0] in KEPT_FOLDERS:
            return True
        return len(parts) == 1 and parts[0].startswith(KEPT_FILE_PREFIXES)


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)
