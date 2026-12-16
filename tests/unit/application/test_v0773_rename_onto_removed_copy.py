"""0.7.73: a rename onto a removed duplicate copy's name (production bug on 0.7.71).

``library.duplicates.remove.execute`` moved "Sonny Rollins - St. Thomas.mp3" to managed recovery
and kept its same-folder copy "Sonny Rollins - St. Thomas-Copy(1).mp3" (seven such pairs). The
removed file's record stays, unavailable, as the removal's evidence. ``library.rename.preview``
of the kept copies planned the renames onto the freed names (nothing skipped), and
``library.rename.execute`` answered HTTP 500: "Cannot rename onto an existing inventory path",
then "Filename update failed safely; completed moves were restored."

Now the removed file's record moves to a retired key with its evidence, the kept copy takes the
name, and a restore of the removal finds the record again; a destination another current record
holds is skipped in the preview; every rename refusal is a typed 409 (HTTP) or a typed tool error
(MCP). Full Auto's own rename onto such a name keeps the written file's record instead of
promoting the removed file's. Synthetic files and the UAT sandbox only.
"""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mcp import Client
from mutagen.id3 import ID3, TALB, TIT2, TPE1, TPE2, TRCK
from sqlalchemy import select

import beatneat.automation.service as automation_module
from beatneat.application import uat_seed
from beatneat.application.artwork_service import ArtworkDiscovery
from beatneat.application.duplicate_recycle import (
    DuplicateRecycleError,
    DuplicateRecycleReceipt,
    DuplicateRecycleService,
    RecoverableFileRemovalReceipt,
    RecoverableFileRemovalService,
)
from beatneat.application.filename_rename import FilenameRenameError, FilenameRenameService
from beatneat.application.fingerprint_service import FingerprintService
from beatneat.application.uat_seed import UatSeedResult, seed_synthetic_uat
from beatneat.audio.fingerprint import FingerprintAvailability, FingerprintResult
from beatneat.automation.api import create_api_app
from beatneat.automation.mcp_server import create_mcp_server
from beatneat.automation.service import AutomationService
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.models import InventoryRecordModel
from beatneat.db.repositories import (
    RETIRED_PATH_KEY_MARKER,
    InventoryRepository,
    RootRepository,
    normalize_path,
)
from beatneat.domain.scope import ScanRoot

_TEMPLATE = "{artist} - {title}.mp3"
_REMOVED_REASON = "Moved to recoverable storage by explicit Library deletion."


def _track(session_factory: SessionFactory, root: Path, name: str) -> Path:
    source = root / name
    source.parent.mkdir(parents=True, exist_ok=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["St. Thomas"]))
    tags.add(TPE1(encoding=3, text=["Sonny Rollins"]))
    tags.add(TPE2(encoding=3, text=["Sonny Rollins"]))
    tags.add(TALB(encoding=3, text=["Saxophone Colossus"]))
    tags.add(TRCK(encoding=3, text=["1/5"]))
    tags.save(source, v2_version=3)
    stat = source.stat()
    with session_factory.begin() as session:
        RootRepository(session).upsert_root(ScanRoot(path=root, recursive=True), available=True)
        inventory = InventoryRepository(session)
        inventory.upsert_discovered_file(
            path=source, size_bytes=stat.st_size, modified_time_ns=stat.st_mtime_ns, status="ok"
        )
        inventory.mark_inspected(
            path=source, status="ok", error_message=None, title="St. Thomas",
            artist="Sonny Rollins", album="Saxophone Colossus", album_artist="Sonny Rollins",
            track_number=1, track_total=5, disc_number=None, disc_total=None, year=1956,
            date="1956", genre="Jazz", artwork_count=0, duration_seconds=400.0, bitrate=192000,
            sample_rate=44100, channels=2,
        )  # fmt: skip
        inventory.mark_fingerprint_ready(
            source, fingerprint="synthetic-fingerprint", duration_seconds=400.0
        )
    return source


def _record_id(session_factory: SessionFactory, path: Path) -> int:
    with session_factory() as session:
        record = InventoryRepository(session).get_by_path(path)
    assert record is not None
    return record.id


def _remove(
    session_factory: SessionFactory,
    path: Path,
    recovery: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> RecoverableFileRemovalReceipt:
    """Remove ``path`` to managed recovery (as a share removal is), never the Recycle Bin."""

    monkeypatch.setattr(
        "beatneat.application.duplicate_recycle.is_network_path", lambda _path: True
    )
    return RecoverableFileRemovalService(session_factory).remove(
        path=path, recovery_directory=recovery
    )


def _restore_receipt(removal: RecoverableFileRemovalReceipt) -> DuplicateRecycleReceipt:
    return DuplicateRecycleReceipt(
        path=removal.path,
        size_bytes=removal.size_bytes,
        remaining_group_members=0,
        destination=removal.destination,
        recovery_path=removal.recovery_path,
        recovery_sha256=removal.recovery_sha256,
        prior_status=removal.prior_status,
        prior_error_message=removal.prior_error_message,
    )


@pytest.fixture
def library(tmp_path: Path) -> tuple[SessionFactory, Path, Path, Path]:
    root = tmp_path / "library"
    folder = root / "_JAZZ"
    session_factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    removed = _track(session_factory, folder, "Sonny Rollins - St. Thomas.mp3")
    kept = _track(session_factory, folder, "Sonny Rollins - St. Thomas-Copy(1).mp3")
    return session_factory, removed, kept, tmp_path


def test_a_kept_copy_takes_the_removed_copys_name_and_the_removal_stays_restorable(
    library: tuple[SessionFactory, Path, Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    session_factory, removed, kept, tmp_path = library
    removed_id = _record_id(session_factory, removed)
    kept_id = _record_id(session_factory, kept)
    kept_bytes = kept.read_bytes()
    removal = _remove(session_factory, removed, tmp_path / "recovery", monkeypatch)
    assert not removed.exists()
    service = FilenameRenameService(session_factory)

    preview = service.preview(
        (kept,),
        naming_template=_TEMPLATE,
        include_disc_when_single=False,
        backup_root=tmp_path / "backups",
    )

    # The preview plans the move onto the freed name and says whose record holds it.
    assert [member.target_path for member in preview.plan.members] == [removed]
    assert preview.skipped == ()
    assert preview.replaced_unavailable_paths == (removed,)

    receipt = service.execute(preview.plan, confirmation_id=preview.plan.plan_id)

    assert removed.read_bytes() == kept_bytes and not kept.exists()
    with session_factory() as session:
        inventory = InventoryRepository(session)
        moved = inventory.get_by_path(removed)
        retired = inventory.retired_record_for(removed)
        retired_model = session.get(InventoryRecordModel, removed_id)
    # The kept copy's own record (its fingerprint and evidence) holds the name now ...
    assert moved is not None and moved.id == kept_id
    assert moved.fingerprint == "synthetic-fingerprint"
    # ... and the removed file's record keeps the removal's evidence under its retired key.
    assert retired is not None and retired.id == removed_id
    assert retired.status == "unavailable" and retired.error_message == _REMOVED_REASON
    assert retired.path == removed
    assert retired_model is not None
    assert retired_model.normalized_path == (
        f"{normalize_path(removed)}{RETIRED_PATH_KEY_MARKER}{removed_id}"
    )

    # A restore never overwrites the file that holds the name now.
    with pytest.raises(DuplicateRecycleError, match="now occupied"):
        DuplicateRecycleService(session_factory).restore(_restore_receipt(removal))
    assert removed.read_bytes() == kept_bytes

    # Undo the rename; the removal's restore then finds its retired record again.
    service.undo(receipt.operation_id)
    assert kept.read_bytes() == kept_bytes and not removed.exists()
    DuplicateRecycleService(session_factory).restore(_restore_receipt(removal))

    assert removed.exists() and kept.exists()
    with session_factory() as session:
        inventory = InventoryRepository(session)
        back = inventory.get_by_path(removed)
        still_kept = inventory.get_by_path(kept)
        assert inventory.retired_record_for(removed) is None
    assert back is not None and back.id == removed_id and back.status == "ok"
    assert still_kept is not None and still_kept.id == kept_id


def test_a_destination_another_current_record_holds_is_skipped_in_the_preview(
    library: tuple[SessionFactory, Path, Path, Path],
) -> None:
    session_factory, removed, kept, tmp_path = library
    # The other copy's file is gone, but a scan has not seen it yet: its record is current.
    removed.unlink()
    service = FilenameRenameService(session_factory)

    preview = service.preview(
        (kept,),
        naming_template=_TEMPLATE,
        include_disc_when_single=False,
        backup_root=tmp_path / "backups",
    )

    assert preview.plan.members == ()
    assert [item.target_path for item in preview.skipped] == [removed]
    assert "another current Library record" in preview.skipped[0].reason
    with pytest.raises(FilenameRenameError) as refused:
        service.execute(preview.plan, confirmation_id=preview.plan.plan_id)
    assert refused.value.code == "filename_rename_refused"


def test_a_rolled_back_rename_names_its_code() -> None:
    error = FilenameRenameError(
        "Filename update failed safely.", code="filename_rename_rolled_back"
    )
    error.__cause__ = ValueError("Cannot rename onto an existing inventory path: X")

    assert error.document() == {
        "error": "filename_rename_rolled_back",
        "message": "Filename update failed safely.",
        "cause": "Cannot rename onto an existing inventory path: X",
        "files_restored": True,
        "recovery_required": False,
    }


# ---- the interfaces ---------------------------------------------------------------------------


def _uat(tmp_path: Path, name: str) -> tuple[UatSeedResult, AutomationService]:
    seeded = seed_synthetic_uat(tmp_path / f"mp3-cleaner-uat-{name}")
    service = AutomationService.open(seeded.app_paths)
    service.update_settings(
        {
            "path_update_mode": "standardized",
            "naming_template": _TEMPLATE,
            "backup_directory": str(seeded.backup_directory),
        }
    )
    return seeded, service


@pytest.mark.allow_loopback
def test_every_interface_reports_a_refused_rename_as_a_typed_409(tmp_path: Path) -> None:
    seeded, service = _uat(tmp_path, "rename-refusal")
    arguments = {"paths": [str(seeded.source_path)], "confirmation_id": "not-the-preview"}
    try:
        preview = service.preview_filename_rename([seeded.source_path])
        assert preview["renamed_count"] == 1
        with TestClient(create_api_app(service, api_token="test-token")) as client:
            headers = {"Authorization": "Bearer test-token"}
            dedicated = client.post("/v1/library/rename/execute", json=arguments, headers=headers)
            generic = client.post(
                "/v1/operations/library.rename.execute",
                json={"arguments": arguments},
                headers=headers,
            )

        async def call_mcp() -> tuple[bool, str]:
            async with Client(create_mcp_server(service)) as mcp:
                result = await mcp.call_tool("library_rename_execute", arguments)
                text = "".join(getattr(item, "text", "") for item in result.content)
                return bool(result.is_error), text

        is_error, text = asyncio.run(call_mcp())
    finally:
        service.close()

    for response in (dedicated, generic):
        assert response.status_code == 409, response.text
        detail = response.json()["detail"]
        assert detail["error"] == "filename_rename_refused"
        assert "preview changed" in detail["message"]
    assert is_error
    payload = json.loads(text.split(": ", 1)[1])
    assert payload["status"] == 409 and payload["error"] == "filename_rename_refused"
    assert seeded.source_path.exists()  # nothing moved


def test_the_preview_document_names_a_replaced_removed_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _uat(tmp_path, "rename-replaces")
    try:
        target = seeded.source_path.with_name("MP3 Cleaner UAT - Synthetic Source.mp3")
        shutil.copyfile(seeded.source_path, target)
        service.scan(selected_files=[target])
        _remove(service.session_factory, target, seeded.backup_directory, monkeypatch)
        preview = service.preview_filename_rename([seeded.source_path])
        result = service.execute_filename_rename(
            [seeded.source_path], confirmation_id=str(preview["confirmation_id"])
        )
    finally:
        service.close()

    assert preview["skipped_count"] == 0 and preview["replaced_unavailable_count"] == 1
    assert preview["changes"] == [
        {
            "source": str(seeded.source_path),
            "target": str(target),
            "replaces_unavailable_record": True,
        }
    ]
    assert result["renamed_count"] == 1 and target.exists()


# ---- Full Auto's own rename -------------------------------------------------------------------


class _Fingerprints:
    @staticmethod
    def availability() -> FingerprintAvailability:
        return FingerprintAvailability(True, "test-adapter", "Test adapter")

    def fingerprint(self, path: Path) -> FingerprintResult:
        del path
        return FingerprintResult(uat_seed._FINGERPRINT, 3.0)


class _NoArtwork:
    def discover(self, _release_id: str | None, **kwargs: Any) -> ArtworkDiscovery:
        return ArtworkDiscovery(release=None, candidates=(), context_id=str(kwargs["context_id"]))


def test_full_auto_renames_onto_a_removed_same_folder_copy_and_keeps_both_records(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded, service = _uat(tmp_path, "full-auto-rename")
    standard = seeded.source_path.with_name("MP3 Cleaner UAT - Synthetic Source.mp3")
    try:
        # A same-folder copy held the standardized name and was removed as a duplicate.
        shutil.copyfile(seeded.source_path, standard)
        service.scan(selected_files=[standard])
        FingerprintService(service.session_factory, _Fingerprints()).fingerprint_file(standard)
        source_id = _record_id(service.session_factory, seeded.source_path)
        copy_id = _record_id(service.session_factory, standard)
        _remove(service.session_factory, standard, seeded.backup_directory, monkeypatch)
        service.update_settings(
            {
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
                "embed_artwork": True,
            }
        )
        monkeypatch.setattr(service, "process_library", lambda _paths, **_kwargs: {})
        monkeypatch.setattr(service, "_automatic_plex_repair_first", lambda *_a, **_k: None)
        monkeypatch.setattr(service, "_automatic_plex_after_apply", lambda *_a, **_k: None)
        monkeypatch.setattr(
            automation_module, "create_artwork_discovery_service", lambda *_a, **_k: _NoArtwork()
        )
        # A reviewer's values (written as they stand) with a change, so Full Auto writes and
        # renames the file to its standardized name.
        service.approve_values(
            seeded.source_path,
            genre="Soundtrack",
            evidence_note="The genre, decided by the reviewer.",
        )
        preview = service.preview_full_auto([seeded.source_path])
        result = service.execute_full_auto(
            [seeded.source_path], confirmation_id=str(preview["confirmation_id"])
        )
        item = result["items"][0]
        with service.session_factory() as session:
            inventory = InventoryRepository(session)
            holder = inventory.get_by_path(standard)
            retired = inventory.retired_record_for(standard)
            leftover = session.scalar(
                select(InventoryRecordModel).where(
                    InventoryRecordModel.normalized_path == normalize_path(seeded.source_path)
                )
            )
    finally:
        service.close()

    assert item["outcome"] == "applied", item
    assert item["target_path"] == str(standard) and standard.exists()
    # The written file keeps its own record; before 0.7.73 the removed copy's record was
    # promoted to hold it and the written file's record was retired instead.
    assert holder is not None and holder.id == source_id
    assert retired is not None and retired.id == copy_id
    assert retired.status == "unavailable" and retired.error_message == _REMOVED_REASON
    assert leftover is None
