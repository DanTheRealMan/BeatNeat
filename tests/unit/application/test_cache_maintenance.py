from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

from beatneat.application.cache_maintenance import CacheMaintenanceService
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.repositories import ProviderCacheRepository


def test_cache_statistics_include_database_rows_and_designated_files(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    (cache_dir / "preview.bin").write_bytes(b"preview-bytes")
    now = datetime(2026, 8, 2, tzinfo=UTC)
    with session_factory() as session:
        ProviderCacheRepository(session).upsert(
            provider="provider",
            key="recording:1",
            payload={"title": "Example"},
            retrieved_at=now,
        )
        session.commit()

    statistics = CacheMaintenanceService(session_factory, cache_dir).statistics()

    assert statistics.record_count == 1
    assert statistics.cache_file_count == 1
    assert statistics.database_cache_bytes > 0
    assert statistics.cache_file_bytes == len(b"preview-bytes")
    assert statistics.total_cache_bytes == (
        statistics.database_cache_bytes + statistics.cache_file_bytes
    )
    assert 0 <= statistics.disk_free_percent <= 100


def test_shorter_retention_prunes_only_old_cache_data(tmp_path: Path) -> None:
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    now = datetime(2026, 8, 2, 12, tzinfo=UTC)
    old_file = cache_dir / "old.bin"
    current_file = cache_dir / "current.bin"
    old_file.write_bytes(b"old-cache")
    current_file.write_bytes(b"current-cache")
    old_timestamp = (now - timedelta(days=31)).timestamp()
    current_timestamp = (now - timedelta(days=2)).timestamp()
    os.utime(old_file, (old_timestamp, old_timestamp))
    os.utime(current_file, (current_timestamp, current_timestamp))
    with session_factory() as session:
        cache = ProviderCacheRepository(session)
        cache.upsert(
            provider="provider",
            key="old",
            payload={"value": "old"},
            retrieved_at=now - timedelta(days=31),
        )
        cache.upsert(
            provider="provider",
            key="current",
            payload={"value": "current"},
            retrieved_at=now - timedelta(days=2),
        )
        session.commit()

    result = CacheMaintenanceService(session_factory, cache_dir).prune(7, now=now)

    assert result.record_count == 1
    assert result.file_count == 1
    assert result.byte_count >= len(b"old-cache")
    assert result.failed_file_count == 0
    assert not old_file.exists()
    assert current_file.exists()
    with session_factory() as session:
        summary = ProviderCacheRepository(session).summary()
    assert summary.record_count == 1


def test_the_prune_keeps_the_duplicate_comparisons_kept_cancels_and_checkpoint_files(
    tmp_path: Path,
) -> None:
    # 0.8.64 integration: the comparison's kept Cancels live in a folder of the cache
    # (``duplicate-patterns-v1.intents``) and its checkpoint has files beside it; an old one is
    # live data, not a cache file.
    from beatneat.automation import duplicate_compare_checkpoint as checkpoint

    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    cache_dir = tmp_path / "cache"
    intents = cache_dir / checkpoint.INTENTS_NAME
    kept = [
        cache_dir / checkpoint.JOURNAL_NAME,
        cache_dir / checkpoint.TORN_NAME,
        cache_dir / checkpoint.DISCARDING_NAME,
        cache_dir / (checkpoint.JOURNAL_NAME + ".restore"),
        *(intents / f"0123abcd.{suffix}" for suffix in ("json", "claim", "answer", "tmp")),
        intents / "0123abcd.answer-new",
    ]
    pruned = cache_dir / "old.bin"
    now = datetime(2027, 1, 10, 12, tzinfo=UTC)
    old_timestamp = (now - timedelta(days=90)).timestamp()
    for path in (*kept, pruned):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"live")
        os.utime(path, (old_timestamp, old_timestamp))

    service = CacheMaintenanceService(session_factory, cache_dir)
    assert service.statistics().cache_file_count == 1
    result = service.prune(30, now=now)

    assert result.file_count == 1 and result.failed_file_count == 0
    assert not pruned.exists()
    for path in kept:
        assert path.exists(), path
