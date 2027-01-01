"""0.7.94 (part A, F3): SQLite indexes for the per-track scans, single-flight caches, the refusal
memory as a table, settings read once per batch, statistics, the coalesced Plex path cache.

EXPLAIN QUERY PLAN on the production database found full scans on the per-track path (about
0.3-1 s of SQLite per written track). Each query now uses its index (migration 0075), with the
same results.
"""

from __future__ import annotations

import threading
import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select, text
from sqlalchemy.dialects import sqlite
from sqlalchemy.orm import Session

from beatneat.application import album_spelling
from beatneat.application.batch_planning import (
    MAX_REMEMBERED_REFUSALS,
    Refusal,
    RefusalMemory,
)
from beatneat.application.single_flight import SingleFlightCache
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.models import (
    ArtworkExecutionSnapshotModel,
    BatchRefusalMemoryModel,
    InventoryRecordModel,
    ProviderArtistAliasModel,
    ReviewDecisionModel,
)
from beatneat.db.repositories import InventoryRepository, normalize_path


@pytest.fixture
def engine(tmp_path: Path) -> Any:
    created = create_database(tmp_path / "f3.sqlite3")
    try:
        yield created
    finally:
        created.dispose()


def _plan(engine: Any, statement: Any, parameters: dict[str, Any] | None = None) -> str:
    if not isinstance(statement, str):
        compiled = statement.compile(
            dialect=sqlite.dialect(), compile_kwargs={"literal_binds": True}
        )
        statement = str(compiled)
    with engine.connect() as connection:
        rows = connection.execute(text(f"EXPLAIN QUERY PLAN {statement}"), parameters or {}).all()
    return " | ".join(str(row[-1]) for row in rows)


def test_each_per_track_query_uses_its_index(engine: Any) -> None:
    plans = {
        "ix_candidates_applied_release_group": _plan(
            engine,
            # album_spelling names the index (0.8.63: 0160's index of the applied matches by
            # track also starts with the status).
            "SELECT i.album, i.album_artist, COUNT(*) FROM identification_candidates c "
            "INDEXED BY ix_candidates_applied_release_group "
            "JOIN inventory_records i ON i.id = c.inventory_record_id "
            "WHERE c.status = 'applied' AND c.release_group_id = :group "
            "AND i.id != :id AND i.album IS NOT NULL "
            "AND i.status NOT IN ('unavailable', 'error') GROUP BY i.album, i.album_artist",
            {"group": "rg", "id": 1},
        ),
        "ix_inventory_artist_lower": _plan(
            engine,
            "SELECT lower(inventory_records.artist), count(*) FROM inventory_records "
            "WHERE lower(inventory_records.artist) IN ('queen', 'the cars') "
            "GROUP BY lower(inventory_records.artist)",
        ),
        "ix_review_decisions_record_sequence": _plan(
            engine,
            select(ReviewDecisionModel)
            .where(ReviewDecisionModel.inventory_record_id == 7)
            .order_by(ReviewDecisionModel.sequence.desc())
            .limit(1),
        ),
        "ix_artwork_snapshots_source_path": _plan(
            engine,
            select(ArtworkExecutionSnapshotModel.snapshot_document).where(
                ArtworkExecutionSnapshotModel.source_path == "M:\\Music\\a.mp3"
            ),
        ),
        "ix_provider_aliases_alias": _plan(
            engine,
            select(ProviderArtistAliasModel.provider_artist_id).where(
                ProviderArtistAliasModel.provider == "musicbrainz",
                ProviderArtistAliasModel.normalized_alias == "queen",
            ),
        ),
    }
    for index, plan in plans.items():
        assert index in plan, (index, plan)
    directory = _plan(
        engine,
        "SELECT id FROM inventory_records "
        "WHERE normalized_path >= :low AND normalized_path < :high",
        {"low": "c:\\music\\a\\", "high": "c:\\music\\a]"},
    )
    assert "INDEX uq_inventory_records_normalized_path" in directory
    assert "normalized_path>" in directory.replace(" ", "")


def _record(session: Session, path: Path, artist: str) -> None:
    session.add(
        InventoryRecordModel(
            path=str(path),
            normalized_path=normalize_path(path),
            filename=path.name,
            discovered_at=datetime.now(UTC),
            size_bytes=10,
            modified_time_ns=1,
            status="metadata_read",
            artist=artist,
        )
    )


def _inventory(engine: Any, tmp_path: Path, rows: list[tuple[str, str]]) -> None:
    from beatneat.db.models import ScanRootModel

    factory = create_session_factory(engine)
    with factory.begin() as session:
        session.add(
            ScanRootModel(
                id=1,
                path=str(tmp_path),
                normalized_path=normalize_path(tmp_path),
                recursive=True,
            )
        )
        session.flush()
        for relative, artist in rows:
            _record(session, tmp_path / relative, artist)


def test_artist_spellings_count_as_before(engine: Any, tmp_path: Path) -> None:
    _inventory(
        engine,
        tmp_path,
        [
            ("a/1.mp3", "Queen"),
            ("a/2.mp3", "QUEEN"),
            ("a/3.mp3", "queen"),
            ("b/1.mp3", "The Cars"),
            ("b/2.mp3", "Sérgio Mendes"),
            ("b/3.mp3", "SÉRGIO MENDES"),  # 0.9.12: one name, which SQLite's lower() misses
        ],
    )
    factory = create_session_factory(engine)
    with factory() as session:
        counts = InventoryRepository(session).count_artist_spellings(
            "Queen", " queen ", "The Cars", "Sérgio Mendes", "", "Nobody"
        )
        expected = {
            name: int(
                session.scalar(
                    select(text("count(*)"))
                    .select_from(InventoryRecordModel)
                    .where(text("lower(artist) = :name"))
                    .params(name=name.lower())
                )
                or 0
            )
            for name in ("Queen", "queen", "The Cars", "Nobody")
        }
    assert counts == {**expected, "Sérgio Mendes": 2}
    assert counts == {"Queen": 3, "queen": 3, "The Cars": 1, "Sérgio Mendes": 2, "Nobody": 0}


def test_a_folder_lists_only_its_own_files(engine: Any, tmp_path: Path) -> None:
    _inventory(
        engine,
        tmp_path,
        [
            ("50% off_x/1.mp3", "A"),
            ("50% off_x/2.mp3", "A"),
            ("50% off_x/sub/3.mp3", "A"),
            ("50% off_xx/4.mp3", "A"),
            ("50_ offAx/5.mp3", "A"),
        ],
    )
    factory = create_session_factory(engine)
    with factory() as session:
        listed = InventoryRepository(session).list_by_directory(tmp_path / "50% off_x")
    assert sorted(Path(record.path).name for record in listed) == ["1.mp3", "2.mp3"]


def test_one_read_serves_six_threads_and_a_stale_value_answers_while_one_refreshes() -> None:
    started = threading.Event()
    release = threading.Event()
    reads: list[int] = []

    def slow_read() -> int:
        reads.append(1)
        started.set()
        release.wait(5)
        return len(reads)

    clock = [0.0]
    cache: SingleFlightCache[int] = SingleFlightCache(
        slow_read, seconds=300, clock=lambda: clock[0], minimum_refresh_seconds=0
    )
    results: list[int] = []
    threads = [threading.Thread(target=lambda: results.append(cache.get())) for _ in range(6)]
    for thread in threads:
        thread.start()
    started.wait(5)
    time.sleep(0.05)
    release.set()
    for thread in threads:
        thread.join(5)
    assert reads == [1] and results == [1] * 6  # the first read is shared

    release.clear()
    started.clear()
    cache.invalidate()  # a write changed a spelling
    answers = [cache.get() for _ in range(6)]
    assert answers == [1] * 6  # the old value answers while one background read runs
    started.wait(5)
    release.set()
    deadline = time.monotonic() + 5
    while cache.get() != 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert cache.get() == 2 and len(reads) == 2


def test_the_release_group_spelling_is_read_once_per_track_in_a_batch(
    monkeypatch: pytest.MonkeyPatch, engine: Any
) -> None:
    factory = create_session_factory(engine)
    executed: list[str] = []
    original = Session.execute

    def counting(self: Session, statement: Any, *args: Any, **kwargs: Any) -> Any:
        if "release_group_id = :group" in str(statement):
            executed.append("rg")
        return original(self, statement, *args, **kwargs)

    monkeypatch.setattr(Session, "execute", counting)
    cache = album_spelling.LibraryAlbumSpellingCache(factory, background=False)

    def ask() -> None:
        album_spelling.converged_album_spelling(
            "Hot Space",
            "Queen",
            session_factory=factory,
            cache=cache,
            release_group_id="rg-1",
            inventory_id=5,
            current=(None, None),
        )

    ask()
    ask()
    assert executed == ["rg", "rg"]  # outside a batch: every call reads
    executed.clear()
    with album_spelling.release_group_memo():
        for _ in range(4):
            ask()
    assert executed == ["rg"]  # inside a batch: once per (release group, track)


@pytest.fixture
def memory(engine: Any) -> RefusalMemory:
    return RefusalMemory(create_session_factory(engine))


def test_refusals_stand_clear_and_age_in_their_table(memory: RefusalMemory) -> None:
    now = datetime.now(UTC)
    memory.record("op", [Refusal("a", "write_refused", "1:2", "no", {"why": "x"})])
    memory.record("op", [Refusal("a", "write_refused", "1:2", "no")])
    standing = memory.standing("op", {"a": "1:2"}, max_age_days=30)
    assert standing["a"].count == 2 and standing["a"].first_seen <= standing["a"].last_seen
    assert memory.standing("op", {"a": "1:3"}, max_age_days=30) == {}  # the file changed
    memory.record("op", [Refusal("a", "other_code", "1:2")])
    assert memory.standing("op", {"a": "1:2"}, max_age_days=30)["a"].count == 1
    memory.record("op", cleared=["a"])
    assert memory.standing("op", {"a": "1:2"}, max_age_days=30) == {}
    old = RefusalMemory(memory._session_factory, now=lambda: now - timedelta(days=40))
    old.record("op", [Refusal("b", "write_refused", "5:6")])
    assert memory.remembered("op", ["b"], max_age_days=30) == {}
    memory.record("other", [Refusal("c", "target_collision", "7")])
    assert memory.summary() == {"other": {"target_collision": 1}}  # b was pruned with the age
    with memory._session_factory() as session:
        assert session.scalar(select(BatchRefusalMemoryModel.item)) == "c"
    assert MAX_REMEMBERED_REFUSALS == 50_000


def test_settings_are_read_once_per_batch(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from beatneat.application.uat_seed import seed_synthetic_uat
    from beatneat.automation.service import AutomationService
    from beatneat.db import settings_repository as repositories

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0794-settings")
    service = AutomationService.open(seeded.app_paths)
    loads: Counter[str] = Counter()
    original = repositories.UserSettingsRepository.load

    def counting(self: Any) -> Any:
        loads["load"] += 1
        return original(self)

    monkeypatch.setattr(repositories.UserSettingsRepository, "load", counting)
    try:
        service._settings()
        service._settings()
        assert loads["load"] == 2
        loads.clear()
        with service._batch_settings():
            first = service._settings()
            for _ in range(20):
                assert service._settings() is first
        assert loads["load"] == 1
        statistics = service.optimize_database(reason="test")
        again = service.optimize_database(reason="test")
    finally:
        service.close()
    assert statistics["status"] == "completed" and statistics["action"] == "analyze"
    assert again["action"] == "optimize"


def test_the_plex_path_cache_is_written_at_most_once_a_minute(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from beatneat.application.uat_seed import seed_synthetic_uat
    from beatneat.automation.service import AutomationService

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0794-plexcache")
    service = AutomationService.open(seeded.app_paths)
    writes: list[int] = []
    monkeypatch.setattr(service, "_write_plex_path_identity_cache", lambda: writes.append(1))
    try:
        service._persist_plex_path_identity_cache()
        for _ in range(5):
            service._persist_plex_path_identity_cache()
        assert writes == [1]  # the later changes wait for the minute (or the batch's end)
        service.flush_plex_path_identity_cache()
        assert writes == [1, 1]
        service.flush_plex_path_identity_cache()
        assert writes == [1, 1]  # nothing pending
        service._persist_plex_path_identity_cache()
    finally:
        service.close()  # a pending write is flushed when the service closes
    assert writes == [1, 1, 1]
