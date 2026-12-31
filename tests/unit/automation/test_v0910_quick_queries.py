"""0.9.10: the counts and lookups of the new pages cost the same work however long the Library is.
The answers are those of the plain way, file by file; the tests look at the statements, not at the
seconds. Synthetic files only."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import event, update
from tests.unit.automation.cover_facts_support import track
from tests.unit.automation.test_v0863_stale_verdicts import CURRENT_DAMAGE, _store

from beatneat.application.repair_candidates import count_by_fit, repair_candidates
from beatneat.automation.integrity_check_results import checked_files
from beatneat.automation.integrity_recheck_runs import count_unchecked, select_targets
from beatneat.automation.mood_batch import MoodBatchOperations
from beatneat.automation.service import AutomationService
from beatneat.automation.tempo_key_batch import TempoKeyScope
from beatneat.config import AppPaths
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.audit_currency import AUDIT_VERSION


@pytest.fixture
def library(tmp_path: Path) -> Iterator[tuple[AutomationService, Path, dict[str, Path]]]:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    files = {
        name: track(music / "Synthetic Act" / album / f"{name}.mp3", title=name)
        for name, album in {"Good": "One", "Bad": "One", "Never": "Two", "Fine": "Two"}.items()
    }
    for name in ("Notes.ogg", "Take.flac", "Take.xyz.wav"):
        (music / name).write_bytes(b"not a song")
    service.add_root(music)
    service.update_settings({"cover_facts_at_scan": "off"})
    service.scan(roots=[music])
    _store(service, files["Bad"], CURRENT_DAMAGE, version=AUDIT_VERSION)
    for name in ("Good", "Fine"):
        _store(service, files[name], [], version=AUDIT_VERSION, state="pass")
    try:
        yield service, music, files
    finally:
        service.close()


@contextmanager
def _statements(service: AutomationService) -> Iterator[list[tuple[str, Any]]]:
    seen: list[tuple[str, Any]] = []
    engine = service.session_factory.kw["bind"]

    def record(_connection: Any, _cursor: Any, sql: str, parameters: Any, *_rest: Any) -> None:
        if "inventory_records" in sql:
            seen.append((sql, parameters))

    event.listen(engine, "before_cursor_execute", record)
    try:
        yield seen
    finally:
        event.remove(engine, "before_cursor_execute", record)


def test_the_result_of_named_files_is_found_by_their_names(library: Any) -> None:
    service, _music, files = library
    record = InventoryRecordModel
    checked = update(record).where(record.audio_integrity_state != "not_checked")
    with service.session_factory.begin() as session:
        session.execute(checked.values(audio_integrity_checked_at=datetime.now(UTC)))
    since = datetime.now(UTC) - timedelta(days=1)
    everything = checked_files(service.session_factory, since)
    with _statements(service) as seen:
        named = checked_files(service.session_factory, since, paths=list(files.values()))
    assert named == everything and len(named.files) == 3
    lists = [(sql, parameters) for sql, parameters in seen if "audio_integrity_findings" in sql]
    assert len(lists) >= 2
    with service.session_factory() as session:
        connection = session.connection()
        for sql, parameters in lists:
            plan = connection.exec_driver_sql(f"EXPLAIN QUERY PLAN {sql}", parameters)
            steps = " ".join(str(row[3]) for row in plan)
            assert "normalized_path=?" in steps and "audio_integrity_state=?" not in steps, steps


@pytest.mark.parametrize("which", ["all", "never_checked", "outdated"])
def test_what_is_left_to_check_is_counted_and_not_listed(library: Any, which: Any) -> None:
    service, music, _files = library
    for folder in (None, music / "Synthetic Act" / "One"):
        since = datetime.now(UTC) + timedelta(days=1)
        targets = select_targets(
            service.session_factory, which=which, folder=folder, checked_before=since
        )
        with _statements(service) as seen:
            left = count_unchecked(service.session_factory, which, since, folder=folder)
        assert left == len(targets.ids)
        assert len(seen) == 1 and seen[0][0].startswith("SELECT count(")


def test_the_files_a_repair_fits_and_the_others_are_one_count(library: Any) -> None:
    service, music, _files = library
    factory = service.session_factory
    every = len(select_targets(factory, which="all").ids)
    for kinds in (("final_frames",), ("flac_rebuild", "mp4_container"), ()):
        for folder in (None, music / "Synthetic Act", music / "Nowhere"):
            fitting = len(repair_candidates(factory, kinds, flagged=False, folder=folder))
            with _statements(service) as seen:
                counts = count_by_fit(factory, kinds, folder=folder)
            counted = [sql for sql, _parameters in seen if "count(" in sql]
            assert counts[0] == fitting and len(counted) == 1
            if folder is None:
                assert sum(counts) == every


def test_a_measurements_two_numbers_are_one_count(library: Any) -> None:
    service, _music, _files = library
    with _statements(service) as seen:
        plan = MoodBatchOperations(service).plan(TempoKeyScope(library=True))
    # A .wav keeps no mood tag BeatNeat writes, so it can be measured but not tagged.
    assert plan["total"] == 7 and 4 <= plan["potential_count"] < 7
    plain = [" ".join(sql.split()) for sql, _parameters in seen]
    assert sum("count(CASE" in sql for sql in plain) == 1
    assert not any("FROM (SELECT" in sql for sql in plain)


def test_records_are_read_together_in_the_order_asked(library: Any) -> None:
    service, music, files = library
    asked = [files["Never"], music / "Not here.mp3", files["Bad"], files["Good"], files["Never"]]
    with service.session_factory() as session:
        repository = InventoryRepository(session)
        one_by_one = [repository.get_by_path(path) for path in asked]
        with _statements(service) as seen:
            together = repository.get_by_paths(asked)
    assert together == one_by_one and together[1] is None and len(seen) == 1
    with pytest.raises(ValueError, match=r"Unknown inventory path: .*Not here"):
        service._inventory_records(asked[:3], maximum=5)
