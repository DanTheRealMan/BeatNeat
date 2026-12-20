"""BeatNeat stops during a restore. The next start finishes it, or says what to do."""

from __future__ import annotations

import hashlib
import os
import subprocess
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.test_v092_foreign_saves import share  # noqa: F401

from beatneat.application import duplicate_recycle, exact_files, folder_art
from beatneat.application.activity_feed import _file_recovery_entries
from beatneat.application.backup_copies import BackupCopy, restore_from_backup
from beatneat.application.duplicate_recycle import DuplicateRecycleError
from beatneat.application.folder_art import FolderArtJournal
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore
from beatneat.db.repositories import InventoryRepository, RootRepository
from beatneat.domain.scope import ScanRoot
from beatneat.ui.tool_adapters_folder_art import QUARANTINE, FolderArtworkTool

_SONG, _PICTURE = b"the original song", b"the original picture"
_MOMENTS = {
    "before the file is back": (exact_files, "move"),
    "before the Library knows": (duplicate_recycle, "project_restored_removal"),
    "before the copy goes": (duplicate_recycle, "release_recovery_copy"),
}


class _Stop(BaseException):
    """The process ends. No handler for an ordinary error may run."""


def _stop(*_args: Any, **_options: Any) -> None:
    raise _Stop


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    with closing(AutomationService.open(AppPaths.from_base(tmp_path / "app"))) as opened:
        (tmp_path / "recovery").mkdir()
        opened.update_settings({"backup_directory": str(tmp_path / "recovery")})
        yield opened


def _removed(service: AutomationService, song: Path) -> tuple[str, Path]:
    song.parent.mkdir()
    song.write_bytes(_SONG)
    found = song.stat()
    with service.session_factory.begin() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=song, size_bytes=found.st_size, modified_time_ns=found.st_mtime_ns, status="ok"
        )
    preview = service.preview_library_delete([song])
    run = service.execute_library_delete([song], confirmation_id=preview["confirmation_id"])
    assert run["completed_count"] == 1 and not song.exists()
    store = DuplicateRecoveryEventStore(service.session_factory)
    (removal,) = store.completed_for_source(transaction_kind="library_delete", source_path=song)
    details: Any = removal.payload["details"]
    return removal.operation_id, Path(details["recovery_path"])


def _restores(service: AutomationService) -> list[Any]:
    events = DuplicateRecoveryEventStore(service.session_factory).list_recent(limit=100)
    return sorted(
        (event for event in events if event.transaction_kind == "duplicate_restore"),
        key=lambda event: event.sequence,
    )


def _status(service: AutomationService, song: Path) -> str | None:
    with service.session_factory() as session:
        record = InventoryRepository(session).get_by_path(song)
        return None if record is None else record.status


def _interrupt(service: AutomationService, removal: str, moment: str) -> None:
    module, name = _MOMENTS[moment]
    with pytest.MonkeyPatch.context() as patch, pytest.raises(_Stop):
        patch.setattr(module, name, _stop)
        service.restore_duplicate(removal)
    assert [event.event_type for event in _restores(service)] == ["STARTED"]


@pytest.mark.parametrize("parent", ["named", "not named before 0.9.2"])
@pytest.mark.parametrize("moment", list(_MOMENTS))
def test_the_next_start_closes_a_song_restore(
    tmp_path: Path, service: AutomationService, moment: str, parent: str
) -> None:
    song = tmp_path / "library" / "song.mp3"
    removal, copy = _removed(service, song)
    with pytest.MonkeyPatch.context() as patch:
        if parent != "named":
            append = DuplicateRecoveryEventStore.append
            patch.setattr(
                DuplicateRecoveryEventStore,
                "append",
                lambda store, **values: append(store, **{**values, "details": None}),
            )
        _interrupt(service, removal, moment)
    recover_media_transactions(service.session_factory)
    _started, closed = _restores(service)
    message = str(closed.payload["message"])
    assert copy.read_bytes() == _SONG and f'"{copy}"' in message
    assert [path.name for path in song.parent.iterdir()] == ([song.name] if song.exists() else [])
    if moment == "before the file is back":
        assert closed.event_type == "FAILED" and "Restore it again" in message
        service.restore_duplicate(removal)
    else:
        assert closed.event_type == "COMPLETED" and "is back and verified" in message
    assert song.read_bytes() == _SONG and _status(service, song) == "ok"
    before = len(_restores(service))
    recover_media_transactions(service.session_factory)
    assert len(_restores(service)) == before


def test_another_file_at_the_name_is_left_and_the_text_says_what_to_do(
    tmp_path: Path, service: AutomationService
) -> None:
    song = tmp_path / "library" / "song.mp3"
    removal, copy = _removed(service, song)
    _interrupt(service, removal, "before the Library knows")
    song.write_bytes(b"another version")
    recover_media_transactions(service.session_factory)
    closed = _restores(service)[-1]
    message = str(closed.payload["message"])
    assert closed.event_type == "FAILED" and song.read_bytes() == b"another version"
    assert f'Another file is at "{song}"' in message and f'"{copy}"' in message
    assert "Move the other file away" in message
    song.rename(song.with_name("theirs.mp3"))
    service.restore_duplicate(removal)
    assert song.read_bytes() == _SONG and _status(service, song) == "ok"


def test_a_later_restore_is_not_counted_twice(tmp_path: Path, service: AutomationService) -> None:
    song = tmp_path / "library" / "song.mp3"
    removal, _copy = _removed(service, song)
    _interrupt(service, removal, "before the Library knows")
    song.unlink()
    service.restore_duplicate(removal)
    recover_media_transactions(service.session_factory)
    (closed,) = (event for event in _restores(service) if event.event_type == "FAILED")
    assert "A later restore brought" in str(closed.payload["message"])
    assert song.read_bytes() == _SONG and _status(service, song) == "ok"


def test_a_file_that_cannot_be_read_now_waits_for_the_next_start(
    tmp_path: Path, service: AutomationService
) -> None:
    song = tmp_path / "library" / "song.mp3"
    removal, _copy = _removed(service, song)
    _interrupt(service, removal, "before the copy goes")
    from beatneat.application import interrupted_restores

    def busy(_path: Path) -> None:
        raise PermissionError(13, "in use")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(interrupted_restores, "_stable_identity", busy)
        recover_media_transactions(service.session_factory)
    assert [event.event_type for event in _restores(service)] == ["STARTED"]
    recover_media_transactions(service.session_factory)
    assert _restores(service)[-1].event_type == "COMPLETED"


def _stop_at_the_end(patch: pytest.MonkeyPatch) -> None:
    append = DuplicateRecoveryEventStore.append

    def closing_entry(store: Any, **values: Any) -> Any:
        if values["event_type"] == "COMPLETED":
            raise _Stop
        return append(store, **values)

    patch.setattr(DuplicateRecoveryEventStore, "append", closing_entry)


@pytest.mark.parametrize("back", [False, True])
def test_the_next_start_closes_the_restore_of_a_companion_file(
    tmp_path: Path, service: AutomationService, back: bool
) -> None:
    folder = tmp_path / "library"
    folder.mkdir()
    song, lyrics = folder / "song.mp3", folder / "song.lrc"
    song.write_bytes(_SONG)
    lyrics.write_bytes(b"[00:01.12]Words")
    found = song.stat()
    with service.session_factory.begin() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=song, size_bytes=found.st_size, modified_time_ns=found.st_mtime_ns, status="ok"
        )
        RootRepository(session).upsert_root(ScanRoot(folder), available=True)
    preview = service.preview_library_delete([song])
    run = service.execute_library_delete([song], confirmation_id=preview["confirmation_id"])
    (removed,) = run["companion_completed"]
    with pytest.MonkeyPatch.context() as patch, pytest.raises(_Stop):
        if back:
            _stop_at_the_end(patch)
        else:
            patch.setattr(exact_files, "move", _stop)
        service.restore_duplicate(removed["operation_id"])
    recover_media_transactions(service.session_factory)
    closed = _restores(service)[-1]
    message = str(closed.payload["message"])
    assert closed.event_type == ("COMPLETED" if back else "FAILED")
    assert f'"{removed["backup_path"]}"' in message
    assert [path.name for path in folder.iterdir()] == (["song.lrc"] if back else [])
    if not back:
        service.restore_duplicate(removed["operation_id"])
    assert lyrics.read_bytes() == b"[00:01.12]Words"


@pytest.mark.parametrize("destination", ["managed_recovery", "recycle_bin"])
@pytest.mark.parametrize("back", [False, True])
def test_the_next_start_closes_a_restore_from_a_backup_copy(
    tmp_path: Path, service: AutomationService, back: bool, destination: str
) -> None:
    song, mirror = tmp_path / "library" / "song.mp3", tmp_path / "mirror.mp3"
    removal, _copy = _removed(service, song)
    if destination == "recycle_bin":
        events = DuplicateRecoveryEventStore(service.session_factory)
        (done,) = events.completed_for_source(transaction_kind="library_delete", source_path=song)
        details: Any = done.payload["details"]
        removal = "9" * 32
        for kind in ("STARTED", "COMPLETED"):
            events.append(
                operation_id=removal,
                transaction_kind="library_delete",
                event_type=kind,  # type: ignore[arg-type]
                source_path=song,
                message="Removed.",
                details={**details, "destination": destination, "recovery_path": None},
            )
    mirror.write_bytes(_SONG)
    copy = BackupCopy(
        str(mirror),
        str(tmp_path),
        len(_SONG),
        mirror.stat().st_mtime_ns,
        hashlib.sha256(_SONG).hexdigest(),
        "size_and_sha256",
    )
    with pytest.MonkeyPatch.context() as patch, pytest.raises(_Stop):
        if back:
            _stop_at_the_end(patch)
        else:
            patch.setattr(exact_files, "move", _stop)
        restore_from_backup(service.session_factory, operation_id=removal, copy=copy)
    recover_media_transactions(service.session_factory)
    closed = _restores(service)[-1]
    message, facts = str(closed.payload["message"]), closed.payload["details"]
    assert mirror.read_bytes() == _SONG and "recovery copy" not in message
    if back:
        assert closed.event_type == "COMPLETED" and "is back and verified" in message
        assert facts["restored_modified_time_ns"] == song.stat().st_mtime_ns  # type: ignore[index]
        assert _status(service, song) == "ok"
    else:
        assert closed.event_type == "FAILED" and f'backup copy is at "{mirror}"' in message
        assert list(song.parent.iterdir()) == []
        restore_from_backup(service.session_factory, operation_id=removal, copy=copy)
    assert song.read_bytes() == _SONG


def _quarantined(service: AutomationService, folder: Path, count: int) -> tuple[str, list[Path]]:
    folder.mkdir()
    journal, receipts = FolderArtJournal(service.session_factory), []
    for number in range(count):
        places = folder.parent / "recovery" / "folder-art-recovery" / "batch" / "operation"
        copy = places / str(number) / f"{number}.jpg"
        copy.parent.mkdir(parents=True)
        copy.write_bytes(_PICTURE)
        receipts.append(
            {
                "path": str(folder / copy.name),
                "size_bytes": len(_PICTURE),
                "sha256": hashlib.sha256(_PICTURE).hexdigest(),
                "destination": "managed_recovery",
                "recovery_path": str(copy),
            }
        )
    operation = "1" * 32
    journal.quarantine_started(
        operation_id=operation, batch_id="a" * 32, folder=folder, planned=(), recovery_root=None
    )
    journal.quarantine_finished(
        operation_id=operation, batch_id="a" * 32, folder=folder, receipts=receipts, failed=[]
    )
    return operation, [Path(str(receipt["recovery_path"])) for receipt in receipts]


@pytest.mark.parametrize("moment", ["before the file is back", "before the copy goes"])
def test_the_next_start_closes_a_picture_restore(
    tmp_path: Path, service: AutomationService, moment: str
) -> None:
    folder = tmp_path / "library"
    operation, copies = _quarantined(service, folder, 2)
    module = exact_files if moment == "before the file is back" else folder_art
    with pytest.MonkeyPatch.context() as patch, pytest.raises(_Stop):
        patch.setattr(module, _MOMENTS[moment][1], _stop)
        service.restore_folder_art(operation)
    recover_media_transactions(service.session_factory)
    closed = _restores(service)[-1]
    back = moment == "before the copy goes"
    assert closed.event_type == ("COMPLETED" if back else "FAILED")
    assert "BeatNeat stopped during this restore" in str(closed.payload["message"])
    assert (f'"{copies[0]}"' in str(closed.payload["message"])) == back
    assert all(copy.read_bytes() == _PICTURE for copy in copies)
    service.restore_folder_art(operation)
    assert sorted(path.name for path in folder.iterdir()) == ["0.jpg", "1.jpg"]


def test_a_picture_restore_says_where_each_kept_copy_is(
    tmp_path: Path,
    share: pytest.MonkeyPatch,  # noqa: F811
    service: AutomationService,
) -> None:
    """Without a lasting file number every copy stays."""
    operation, copies = _quarantined(service, tmp_path / "library", 7)
    result = service.restore_folder_art(operation)
    (restore,) = result["restores"]
    assert restore["restored_count"] == 7 and all(copy.is_file() for copy in copies)
    for copy, notice in zip(copies, restore["notices"], strict=True):
        assert f'"{copy}"' in notice
    closed = _restores(service)[-1]
    message, details = str(closed.payload["message"]), closed.payload["details"]
    assert f'"{copies[0]}"' in message and "2 more copies are kept. All of them are in" in message
    assert details["notices"][:5] == restore["notices"][:5] and len(details["notices"]) == 6


# -- a restore that can't be judged yet, or whose copies are not as expected -------------------


@contextmanager
def _access_denied(path: Path) -> Iterator[None]:
    """The file is there, but this account may not read it."""
    if os.name != "nt":
        if os.geteuid() == 0:
            pytest.skip("root reads everything")
        path.chmod(0)
        yield
        path.chmod(0o644)
        return
    account = f"*{_own_sid()}"

    def change(*how: str) -> None:
        subprocess.run(["icacls", str(path), *how], check=True, capture_output=True)

    change("/deny", f"{account}:(RD)")
    try:
        yield
    finally:
        change("/remove:d", account)


def _own_sid() -> str:
    told = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], check=True, capture_output=True)
    return told.stdout.decode(errors="replace").strip().split(",")[-1].strip('"')


def _waiting(service: AutomationService) -> list[Any]:
    return [
        entry
        for entry in _file_recovery_entries(service.session_factory)
        if entry.journal == "file_waiting"
    ]


def test_a_song_that_may_not_be_read_waits_on_home_with_what_to_do(
    tmp_path: Path, service: AutomationService
) -> None:
    song = tmp_path / "library" / "song.mp3"
    removal, copy = _removed(service, song)
    _interrupt(service, removal, "before the Library knows")
    assert not _waiting(service)  # a restore that runs now never shows there
    with _access_denied(song):
        for _start in range(2):
            recover_media_transactions(service.session_factory)
        (entry,) = _waiting(service)
        (restore,) = _restores(service)
        assert entry.operation_ids == (restore.operation_id,)
        assert f'"{song}" can\'t be read' in entry.detail and "Try again now" in entry.detail
        (told_to_apps,) = service.recovery_attention()["waiting_restores"]
        assert told_to_apps["operation_id"] == restore.operation_id
        assert told_to_apps["target"] == str(song) and "can't be read" in told_to_apps["reason"]
        with pytest.raises(DuplicateRecycleError, match="can't be read") as told:
            service.restore_duplicate(removal)
        assert "occupied" not in str(told.value)
        retried = service.retry_file_recovery(restore.operation_id)
        assert retried["outcome"] == "waiting" and "can't be read" in retried["detail"]
    retried = service.retry_file_recovery(restore.operation_id)
    assert retried["outcome"] == "committed" and "is back and verified" in retried["detail"]
    assert not _waiting(service) and _restores(service)[-1].event_type == "COMPLETED"
    assert copy.read_bytes() == song.read_bytes() == _SONG and _status(service, song) == "ok"


def test_a_second_try_finishes_a_restore_that_waited(
    tmp_path: Path, service: AutomationService
) -> None:
    song = tmp_path / "library" / "song.mp3"
    removal, _copy = _removed(service, song)
    _interrupt(service, removal, "before the Library knows")
    with _access_denied(song):
        recover_media_transactions(service.session_factory)
    result = service.restore_duplicate(removal)
    assert "is back and verified" in result["receipt"]["notice"]
    assert [event.event_type for event in _restores(service)] == ["STARTED", "COMPLETED"]
    assert song.read_bytes() == _SONG and _status(service, song) == "ok"


def test_released_pictures_are_not_said_to_have_copies(
    tmp_path: Path, service: AutomationService
) -> None:
    operation, copies = _quarantined(service, tmp_path / "library", 3)
    with pytest.MonkeyPatch.context() as patch, pytest.raises(_Stop):
        _stop_at_the_end(patch)
        service.restore_folder_art(operation)
    assert not any(copy.exists() for copy in copies)
    recover_media_transactions(service.session_factory)
    closed = _restores(service)[-1]
    assert closed.event_type == "COMPLETED" and "recovery copy" not in str(closed.payload)


def test_a_second_try_for_pictures_finishes_the_waiting_restore(
    tmp_path: Path, service: AutomationService
) -> None:
    folder = tmp_path / "library"
    operation, _copies = _quarantined(service, folder, 2)
    with pytest.MonkeyPatch.context() as patch, pytest.raises(_Stop):
        patch.setattr(folder_art, "release_recovery_copy", _stop)
        service.restore_folder_art(operation)
    with _access_denied(folder / "0.jpg"):
        recover_media_transactions(service.session_factory)
        with pytest.raises(ValueError, match="can't be read"):
            service.restore_folder_art(operation)
    assert service.restore_folder_art(operation)["restored_count"] == 1
    assert sorted(path.name for path in folder.iterdir()) == ["0.jpg", "1.jpg"]


@pytest.mark.parametrize("copy_is", ["missing", "damaged"])
@pytest.mark.parametrize("occupied", [False, True])
def test_the_hidden_file_is_named_if_it_is_the_last_whole_one(
    tmp_path: Path, service: AutomationService, copy_is: str, occupied: bool
) -> None:
    song = tmp_path / "library" / "song.mp3"
    removal, copy = _removed(service, song)
    _interrupt(service, removal, "before the file is back")
    (hidden,) = song.parent.iterdir()
    if occupied:
        song.write_bytes(b"another version")
    if copy_is == "missing":
        copy.unlink()
    else:
        copy.write_bytes(b"damaged recovery")
    recover_media_transactions(service.session_factory)
    message = str(_restores(service)[-1].payload["message"])
    assert hidden.read_bytes() == _SONG and f'"{hidden}"' in message and f'"{copy}"' in message
    assert "Rename it" in message and "estore it again" not in message.replace(
        "can't restore it again", ""
    )


def test_without_any_whole_copy_the_text_asks_for_no_second_restore(
    tmp_path: Path, service: AutomationService
) -> None:
    song = tmp_path / "library" / "song.mp3"
    removal, copy = _removed(service, song)
    _interrupt(service, removal, "before the file is back")
    (hidden,) = song.parent.iterdir()
    hidden.write_bytes(b"half")
    copy.unlink()
    recover_media_transactions(service.session_factory)
    message = str(_restores(service)[-1].payload["message"])
    assert "can't restore it again" in message and "Restore it again" not in message
    assert f'"{copy}" is missing' in message and hidden.read_bytes() == b"half"


def test_a_missing_song_folder_is_no_answer(tmp_path: Path, service: AutomationService) -> None:
    """The drive answers, but the folder is away: renamed, or a mounted folder is missing."""
    song = tmp_path / "library" / "song.mp3"
    removal, copy = _removed(service, song)
    _interrupt(service, removal, "before the copy goes")
    away = song.parent.rename(tmp_path / "away")
    recover_media_transactions(service.session_factory)
    assert [event.event_type for event in _restores(service)] == ["STARTED"]
    (entry,) = _waiting(service)
    assert f'"{song.parent}" is missing' in entry.detail
    away.rename(song.parent)
    recover_media_transactions(service.session_factory)
    assert not _waiting(service) and _restores(service)[-1].event_type == "COMPLETED"
    assert song.read_bytes() == copy.read_bytes() == _SONG


def test_a_folder_that_never_comes_back_does_not_wait_for_ever(
    tmp_path: Path, service: AutomationService
) -> None:
    song = tmp_path / "library" / "song.mp3"
    removal, copy = _removed(service, song)
    _interrupt(service, removal, "before the copy goes")
    song.parent.rename(tmp_path / "away")
    recover_media_transactions(service.session_factory)
    (restore,) = _restores(service)
    retried = service.retry_file_recovery(restore.operation_id)
    closed = _restores(service)[-1]
    assert retried["outcome"] == "recovery_required" and closed.event_type == "FAILED"
    assert f'"{song.parent}" is missing' in retried["detail"] and f'"{copy}"' in retried["detail"]
    assert "did not come back" not in retried["detail"] and not _waiting(service)


def test_a_missing_recovery_folder_does_not_hide_the_kept_copy(
    tmp_path: Path, service: AutomationService
) -> None:
    song = tmp_path / "library" / "song.mp3"
    removal, copy = _removed(service, song)
    _interrupt(service, removal, "before the copy goes")
    (tmp_path / "recovery").rename(tmp_path / "away")
    recover_media_transactions(service.session_factory)
    closed = _restores(service)[-1]
    message = str(closed.payload["message"])
    assert closed.event_type == "COMPLETED" and "is back and verified" in message
    assert f'"{copy}"' in message and "recovery folder is missing" in message


def test_a_restore_of_many_pictures_fits_its_journal_entry_and_the_window(
    tmp_path: Path,
    share: pytest.MonkeyPatch,  # noqa: F811
    service: AutomationService,
) -> None:
    # More than BeatNeat puts into one operation (24). A longer list wouldn't fit the entry of the
    # removal itself when the folder of the tests has a long name.
    operation, copies = _quarantined(service, tmp_path / "library", 60)
    tool = FolderArtworkTool.__new__(FolderArtworkTool)
    tool._audit_document, tool._undo_targets = None, ()
    out = tool.undo(service, f"{QUARANTINE}:{operation}")
    assert all(copy.is_file() for copy in copies) and len(out.message) < 4000
    assert f'"{copies[0]}"' in out.message and "55 more copies" in out.message
    assert f'in "{copies[0].parent.parent}"' in out.message
    closed = _restores(service)[-1]
    assert closed.event_type == "COMPLETED" and len(str(closed.payload["details"])) < 18_000
