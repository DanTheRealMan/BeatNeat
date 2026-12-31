"""0.9.10: a file that comes back byte for byte keeps what BeatNeat had measured of it."""

from __future__ import annotations

import os
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy.orm import Session, sessionmaker
from tests.integration.test_file_projection import _setup as _written_tags
from tests.unit.application.lossless_conversion_support import FakeCodec as LosslessCodec
from tests.unit.application.lossless_conversion_support import write_wav
from tests.unit.application.test_format_conversion_transactions import (
    _OPTIONS,
    FakeCodec,
    _setup,
)
from tests.unit.application.test_v0742_lossless_conversion_service import Harness, _convert

from beatneat.application.backup_copies import project_backup_restore
from beatneat.application.file_projection import FileProjectionService
from beatneat.application.metadata_mutation import MutationAuthorization
from beatneat.application.scan_service import ScanService
from beatneat.db.engine import create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.repositories import InventoryRecord, InventoryRepository
from beatneat.domain.pipeline import IdentificationState, ReviewState
from beatneat.domain.scope import OperationScope, ScanRoot

Factory = sessionmaker[Session]
_NOW = datetime(2026, 12, 25, 9, 0, tzinfo=UTC)
_SEEN = (
    "status",
    "size_bytes",
    "modified_time_ns",
    "current_fingerprint_id",
    "fingerprint_state",
    "fingerprint_duration_seconds",
    "audio_integrity_state",
    "audio_integrity_summary",
    "audio_integrity_checked_at",
)


def _record(factory: Factory, path: Path) -> InventoryRecord:
    with factory() as session:
        record = InventoryRepository(session).get_by_path(path)
    assert record is not None
    return record


def _seen(factory: Factory, path: Path) -> dict[str, object]:
    record = _record(factory, path)
    return {name: getattr(record, name) for name in _SEEN}


def _scan(factory: Factory, folder: Path) -> None:
    ScanService(factory, inspector=lambda _path: {"status": "ok"}).scan(
        OperationScope(roots=(ScanRoot(folder),))
    )


def _measured(factory: Factory, path: Path, *, sound: str = "the song") -> dict[str, object]:
    """The song in the Library, with a fingerprint and a checked sound."""

    record = _record(factory, path)
    with factory.begin() as session:
        IdentificationWorkRepository(session).attach_fingerprint(
            inventory_record_id=record.id,
            fingerprint_payload=sound,
            duration_seconds=200.0,
            generated_at=_NOW,
        )
        assert InventoryRepository(session).save_audio_integrity_if_current(
            inventory_record_id=record.id,
            expected_size_bytes=record.size_bytes,
            expected_modified_time_ns=record.modified_time_ns,
            state="pass",
            summary="No problem found.",
            findings_document="[]",
            audit_version="1",
            checked_at=_NOW,
        )
    known = _seen(factory, path)
    assert known["current_fingerprint_id"] is not None
    return known


@pytest.mark.parametrize("scanned", [False, True], ids=["at once", "after a scan"])
@pytest.mark.parametrize("name", ["Track.wav", "Track.flac"], ids=["new name", "same name"])
def test_undo_of_a_conversion_gives_the_measurements_back(
    tmp_path: Path, name: str, scanned: bool
) -> None:
    music = tmp_path / "Music"
    music.mkdir()
    codec = FakeCodec()
    factory, root, item, transaction = _setup(music, name, codec)
    _scan(factory, music)
    known = _measured(factory, item.source)
    outcome = transaction.execute(
        item,
        options=_OPTIONS,
        recovery_root=root,
        run_id="a" * 32,
        codec=codec,
        apply_tags=lambda _source, _stage, _plan: None,
    )
    assert outcome.state == "COMMITTED"
    if scanned:
        _scan(factory, music)

    assert transaction.undo(outcome.entry_id).state == "UNDONE"
    _scan(factory, music)

    assert _seen(factory, item.source) == known


def test_the_new_file_of_a_conversion_never_takes_the_measurements_of_the_old_one(
    tmp_path: Path,
) -> None:
    codec = FakeCodec()
    factory, root, item, transaction = _setup(tmp_path, "Track.flac", codec)
    _scan(factory, tmp_path)
    _measured(factory, item.source)
    outcome = transaction.execute(
        item,
        options=_OPTIONS,
        recovery_root=root,
        run_id="a" * 32,
        codec=codec,
        apply_tags=lambda _source, _stage, _plan: None,
    )
    assert outcome.state == "COMMITTED"
    _scan(factory, tmp_path)

    now = _record(factory, item.source)
    assert now.current_fingerprint_id is None
    assert now.audio_integrity_state == "not_checked"


@pytest.mark.parametrize("scanned", [False, True], ids=["at once", "after a scan"])
def test_undo_of_a_lossless_conversion_gives_the_measurements_back(
    tmp_path: Path, scanned: bool
) -> None:
    harness = Harness(tmp_path)
    assert isinstance(harness.codec, LosslessCodec)
    factory = create_session_factory(harness.engine)
    source = harness.media / "Song.wav"
    write_wav(source)
    _scan(factory, harness.media)
    known = _measured(factory, source)
    service = harness.service()
    operation_id = _convert(service, source)["items"][0]["operation_id"]
    if scanned:
        _scan(factory, harness.media)

    assert service.undo(operation_id)["outcome"] == "undone"
    _scan(factory, harness.media)

    assert _seen(factory, source) == known
    harness.engine.dispose()


@pytest.mark.parametrize("moved", [False, True], ids=["tags", "tags and name"])
def test_undo_of_written_tags_gives_the_measurements_back(tmp_path: Path, moved: bool) -> None:
    written = _written_tags(tmp_path, moved=moved)
    factory, song = written.session_factory, written.source
    known = _measured(factory, song)
    receipt = written.executor.apply(
        manifest=written.manifest,
        authorization=MutationAuthorization(
            written.manifest.manifest_id, True, moved, written.candidate_id
        ),
    )
    projection = FileProjectionService(session_factory=factory)
    projection.project(receipt.operation_id)
    # Review Apply changes tags, not audio. The verified fingerprint stays current.
    assert (
        _record(factory, receipt.target_path).current_fingerprint_id
        == known["current_fingerprint_id"]
    )

    projection.project(written.executor.undo(receipt).operation_id)

    assert _seen(factory, song) == known
    after = _record(factory, song)
    assert after.review_state is ReviewState.NOT_READY  # what Review had settled stays settled
    assert after.identification_state is IdentificationState.IDENTIFIED


def _removed(tmp_path: Path) -> tuple[Factory, Path, dict[str, object], dict[str, object]]:
    """A measured song that Duplicates removed, with what the removal's journal kept."""

    factory = create_session_factory(create_database(tmp_path / "test.sqlite"))
    song = tmp_path / "Music" / "Song.flac"
    song.parent.mkdir()
    song.write_bytes(b"synthetic song")
    _scan(factory, song.parent)
    known = _measured(factory, song)
    with factory.begin() as session:
        inventory = InventoryRepository(session)
        evidence = inventory.identification_evidence(song)
        inventory.mark_source_unavailable(path=song, reason="Removed as a duplicate.")
    assert _record(factory, song).current_fingerprint_id is None
    return factory, song, known, {"prior_status": "ok", "prior_evidence": evidence}


def test_a_song_back_from_a_backup_copy_keeps_its_measurements(tmp_path: Path) -> None:
    factory, song, known, details = _removed(tmp_path)

    project_backup_restore(factory, song, details, original=False)

    assert _seen(factory, song) == known


def _other_original(factory: Factory, song: Path, details: dict[str, object]) -> None:
    project_backup_restore(factory, song, details, original=True)


def _other_size(factory: Factory, song: Path, details: dict[str, object]) -> None:
    evidence = details["prior_evidence"]
    assert isinstance(evidence, dict)
    evidence["size_bytes"] = 1
    project_backup_restore(factory, song, details, original=False)


@pytest.mark.parametrize("restore", [_other_original, _other_size])
def test_other_bytes_keep_nothing(
    tmp_path: Path, restore: Callable[[Factory, Path, dict[str, object]], None]
) -> None:
    factory, song, _known, details = _removed(tmp_path)
    os.utime(song, ns=(1, 1))

    restore(factory, song, details)

    now = _record(factory, song)
    assert now.current_fingerprint_id is None
    assert now.audio_integrity_state == "not_checked"
