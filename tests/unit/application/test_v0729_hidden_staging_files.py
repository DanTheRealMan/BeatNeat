"""v0.7.29: a library scan never inventories hidden files or BeatNeat staging copies.

Example: ``.Michael Schenker Group - Into the Arena.<operation>.undo-stage.mp3``, the hidden copy
an unpromoted tag Undo left, was inventoried by a library scan as a track (a read-only count found
it the only hidden or staging row among 164,943). A name that starts with "." is hidden on the
NAS and to Plex, and every staging copy BeatNeat writes beside media starts with ".". Scans
skip such files (and hidden folders), a completed rescan retires an existing row as it retires a
file that disappeared, listings stop selecting it, and processing skips it. No media is touched.
"""

from __future__ import annotations

import hashlib
import shutil
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from tests.unit.application.test_library_processing import Cancellation

from beatneat.application.library_processing import LibraryProcessingService
from beatneat.application.scan_service import ScanService
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.id3_reader import inspect_mp3
from beatneat.audio.media import is_hidden_or_staging_name, is_library_media_path
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.identification_repository import IdentificationWorkRepository
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import HIDDEN_OR_STAGING_FILE_REASON, InventoryRepository
from beatneat.domain.library import InventoryFilter
from beatneat.domain.scope import OperationScope, ScanRoot
from beatneat.filesystem.discovery import discover_media_files

_NOW = datetime(2026, 10, 1, tzinfo=UTC)
PRODUCTION_STAGE = (
    ".Michael Schenker Group - Into the Arena.f8b450b7b3e04b06b76a7df8f8232688.undo-stage.mp3"
)
_MANIFEST = "0123456789abcdef" * 4
_OPERATION = "f8b450b7b3e04b06b76a7df8f8232688"


@pytest.mark.parametrize(
    "name",
    [
        PRODUCTION_STAGE,
        PRODUCTION_STAGE.removeprefix("."),  # a staging copy whose dot was lost
        f".Song.{_MANIFEST}.stage.mp3",
        f"Song.{_MANIFEST}.stage.mp3",
        f".Song.{_OPERATION}.rename-stage.m4a",
        f"{_OPERATION}.case-rename.mp3",
        f".{_OPERATION}.frame-repair.mp3",
        ".4242-1696000000000000000.frame-restore.mp3",
        # 0.8.64: an Undo's staged copy and a copy put back keep these names after a stop.
        f".{_OPERATION}-undo.frame-restore.mp3",
        f"{_OPERATION}-undo.frame-restore.mp3",
        f"{_OPERATION}-put-back.frame-restore.mp3",
        ".38 Special - Hold On Loosely.mp3",  # hidden on the NAS and to Plex
        "._Song.mp3",  # macOS resource fork
        ".@__thumb",  # QNAP thumbnail folder
    ],
)
def test_hidden_and_staging_names_are_never_library_tracks(name: str) -> None:
    assert is_hidden_or_staging_name(name)
    assert not is_library_media_path(Path("M:/Music") / name)


@pytest.mark.parametrize(
    "name",
    [
        "Michael Schenker Group - Into the Arena.mp3",
        "Backstage.mp3",
        "Main.Stage.mp3",
        "The Stage.mp3",
        "01 - 1999.mp3",
        "deadbeef - Case Rename.mp3",
        "Song (Live at the Stage).m4a",
        "\N{ONE DOT LEADER}38 Special - Hold On Loosely.mp3",  # the 0.7.27 visible name
    ],
)
def test_ordinary_names_stay_library_tracks(name: str) -> None:
    assert not is_hidden_or_staging_name(name)
    assert is_library_media_path(Path("M:/Music") / name)


def _touch(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"synthetic")
    return path


def test_discovery_skips_hidden_files_folders_and_staging_copies(tmp_path: Path) -> None:
    root = tmp_path / "Unfiled"
    track = _touch(root / "M-P" / "Michael Schenker Group - Into the Arena.mp3")
    _touch(root / "M-P" / PRODUCTION_STAGE)
    _touch(root / "M-P" / f"Into the Arena.{_MANIFEST}.stage.mp3")
    _touch(root / ".@__thumb" / "Into the Arena.mp3")
    _touch(root / "M-P" / ".hidden" / "Deep" / "Track.mp3")
    selected_track = _touch(tmp_path / "Selected.mp3")
    selected_hidden = _touch(tmp_path / ".Selected.mp3")
    hidden_root = tmp_path / ".hidden-root"
    inside_hidden_root = _touch(hidden_root / "Track.mp3")

    discovered = set(
        discover_media_files(
            OperationScope(
                roots=(ScanRoot(root, recursive=True), ScanRoot(hidden_root, recursive=True)),
                selected_files=(selected_track, selected_hidden),
            )
        )
    )

    # A chosen root may itself be any folder; only names below it are judged.
    assert discovered == {track, selected_track, inside_hidden_root}


def _uat_library_with_a_stage(tmp_path: Path) -> SimpleNamespace:
    """The synthetic UAT sandbox plus a staging copy a pre-0.7.29 scan inventoried."""

    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-v0729-hidden")
    stage = seeded.media_directory / "M-P" / PRODUCTION_STAGE
    thumb = seeded.media_directory / ".@__thumb" / "Synthetic Source.mp3"
    for copy in (stage, thumb):
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(seeded.source_path, copy)
    session_factory = create_session_factory(create_database(seeded.app_paths.database_path))
    with session_factory.begin() as session:
        repository = InventoryRepository(session)
        for copy in (stage, thumb):
            inventory = repository.upsert_discovered_file(
                path=copy, size_bytes=copy.stat().st_size, modified_time_ns=1, status="ok"
            )
            IdentificationWorkRepository(session).attach_fingerprint(
                inventory_record_id=inventory.id,
                fingerprint_payload=f"stage-{copy.name}",
                duration_seconds=1.0,
                generated_at=_NOW,
            )
    return SimpleNamespace(
        seeded=seeded,
        session_factory=session_factory,
        stage=stage,
        thumb=thumb,
        digest=hashlib.sha256(stage.read_bytes()).hexdigest(),
    )


def _rows(session_factory: SessionFactory) -> dict[Path, InventoryRecordModel]:
    with session_factory() as session:
        return {Path(model.path): model for model in session.scalars(select(InventoryRecordModel))}


def test_listings_and_fingerprinting_do_not_select_a_hidden_row(tmp_path: Path) -> None:
    library = _uat_library_with_a_stage(tmp_path)
    with library.session_factory.begin() as session:
        model = session.scalar(
            select(InventoryRecordModel).where(InventoryRecordModel.filename == PRODUCTION_STAGE)
        )
        assert model is not None
        model.metadata_state = "read"
        model.fingerprint_state = "not_started"
    with library.session_factory() as session:
        repository = InventoryRepository(session)
        current = repository.list_page(
            limit=50, offset=0, inventory_filter=InventoryFilter(include_unavailable=False)
        )
        everything = repository.list_page(
            limit=50, offset=0, inventory_filter=InventoryFilter(include_unavailable=True)
        )
        pending = repository.list_pending_fingerprint_paths(limit=500)

    assert [record.path.name for record in current] == ["Synthetic Source.mp3"] * 2
    assert {record.path for record in current} == {
        library.seeded.source_path,
        library.thumb,
    }
    assert library.stage in {record.path for record in everything}
    assert library.stage not in pending


def test_a_completed_rescan_retires_hidden_and_staging_rows(tmp_path: Path) -> None:
    library = _uat_library_with_a_stage(tmp_path)

    result = ScanService(library.session_factory, inspector=inspect_mp3, batch_size=10).scan(
        OperationScope(roots=(ScanRoot(library.seeded.media_directory, recursive=True),))
    )

    assert (result.files_seen, result.reconciled_unavailable, result.errors) == (1, 2, 0)
    rows = _rows(library.session_factory)
    stage = rows[library.stage]
    assert (stage.status, stage.error_message) == ("unavailable", HIDDEN_OR_STAGING_FILE_REASON)
    assert stage.current_identification_run_id is None
    assert rows[library.thumb].status == "unavailable"
    assert rows[library.seeded.source_path].status == "ok"
    # The files are where they were, byte for byte.
    assert library.stage.is_file() and library.thumb.is_file()
    assert hashlib.sha256(library.stage.read_bytes()).hexdigest() == library.digest
    # A second rescan finds nothing more to retire.
    again = ScanService(library.session_factory, inspector=inspect_mp3, batch_size=10).scan(
        OperationScope(roots=(ScanRoot(library.seeded.media_directory, recursive=True),))
    )
    assert again.reconciled_unavailable == 0


def test_a_rescan_of_another_root_leaves_the_row_for_its_own_root(tmp_path: Path) -> None:
    library = _uat_library_with_a_stage(tmp_path)
    other = tmp_path / "Other"
    _touch(other / "Elsewhere.mp3")

    result = ScanService(library.session_factory, inspector=inspect_mp3, batch_size=10).scan(
        OperationScope(roots=(ScanRoot(other, recursive=True),))
    )

    assert result.reconciled_unavailable == 0
    assert _rows(library.session_factory)[library.stage].status == "ok"


class _Deep:
    def __init__(self) -> None:
        self.paths: list[Path] = []

    def identify(self, path: Path, *, is_cancelled: object = None) -> SimpleNamespace:
        self.paths.append(path)
        return SimpleNamespace()


def test_processing_skips_a_hidden_or_staging_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.unit.application.test_library_processing import AuditService

    import beatneat.application.library_processing as processing_module
    from beatneat.domain.pipeline import FingerprintState, IdentificationState, ReviewState

    track = (tmp_path / "Michael Schenker Group - Into the Arena.mp3").absolute()
    stage = (tmp_path / PRODUCTION_STAGE).absolute()
    record = SimpleNamespace(
        path=track,
        current_fingerprint_id=7,
        fingerprint_state=FingerprintState.READY,
        identification_state=IdentificationState.NOT_STARTED,
        review_state=ReviewState.NOT_READY,
        candidate_count=0,
        artwork_count=0,
        album=None,
    )
    deep = _Deep()
    service = LibraryProcessingService(
        session_factory=object(),  # type: ignore[arg-type]
        fingerprint=object(),  # type: ignore[arg-type]
        identification_factory=lambda: pytest.fail("no identification is needed"),
        deep_research_factory=lambda: deep,
    )
    monkeypatch.setattr(processing_module, "AudioIntegrityAuditService", AuditService)
    monkeypatch.setattr(
        service, "_record", lambda path: record if path == track else pytest.fail(str(path))
    )
    monkeypatch.setattr(service, "_records", lambda paths: tuple(record for _path in paths))
    monkeypatch.setattr(service, "_needs_identification", lambda _record: False)
    monkeypatch.setattr(service, "_needs_deep_research", lambda _record: True)
    monkeypatch.setattr(service, "_artwork_context", lambda _record: (None, ()))
    monkeypatch.setattr(service, "_reconcile_stale_review_states", lambda _paths: 0)
    messages: list[tuple[Path | None, str]] = []

    result = service.process(
        (stage, track),
        Cancellation(),
        progress=lambda update: messages.append((update.path, update.message)),
    )

    assert deep.paths == [track]
    assert (result.requested, result.deep_researched, result.skipped_hidden_or_staging) == (
        1,
        1,
        1,
    )
    assert (
        stage,
        "Skipped a hidden file or BeatNeat staging copy; it is not a library track.",
    ) in messages

    only_stage = service.process((stage,), Cancellation())
    assert (only_stage.requested, only_stage.skipped_hidden_or_staging) == (0, 1)
    assert deep.paths == [track]
