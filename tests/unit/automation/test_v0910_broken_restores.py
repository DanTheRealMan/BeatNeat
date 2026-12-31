"""0.9.10: a restore breaks off after its file is back, while BeatNeat goes on running."""

from __future__ import annotations

import errno
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import event
from sqlalchemy.exc import OperationalError
from tests.unit.automation.test_v0910_restore_undo import _removed_ids
from tests.unit.automation.test_v092_interrupted_restores import (
    _SONG,
    _removed,
    _restores,
    _status,
)

from beatneat.application import duplicate_recycle, interrupted_restores, removal_playlists
from beatneat.application.activity_feed import read_activity
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore

type Break = Callable[[pytest.MonkeyPatch], None]


@pytest.fixture
def service(tmp_path: Path) -> Iterator[AutomationService]:
    with closing(AutomationService.open(AppPaths.from_base(tmp_path / "app"))) as opened:
        (tmp_path / "recovery").mkdir()
        opened.update_settings({"backup_directory": str(tmp_path / "recovery")})
        yield opened


def _full(*_args: Any, **_options: Any) -> None:
    raise OSError(errno.ENOSPC, "No space left on device")


def _no_record(patch: pytest.MonkeyPatch) -> None:
    patch.setattr(duplicate_recycle, "project_restored_removal", _full)


def _no_record_for_long(patch: pytest.MonkeyPatch) -> None:
    _no_record(patch)
    patch.setattr(interrupted_restores, "project_restored_removal", _full)


def _no_release(patch: pytest.MonkeyPatch) -> None:
    patch.setattr(duplicate_recycle, "release_recovery_copy", _full)


def _no_journal(patch: pytest.MonkeyPatch) -> None:
    append = DuplicateRecoveryEventStore.append

    def fails(store: Any, **values: Any) -> Any:
        if values["transaction_kind"] == "duplicate_restore" and values["event_type"] != "STARTED":
            raise OperationalError("INSERT INTO x", {}, Exception("database or disk is full"))
        return append(store, **values)

    patch.setattr(DuplicateRecoveryEventStore, "append", fails)


def _run(service: AutomationService, removal: str) -> dict[str, Any]:
    preview = service.preview_recovery_restore(operation_ids=[removal], synchronize_plex=False)
    return service.execute_recovery_restore(
        operation_ids=[removal],
        confirmation_id=str(preview["confirmation_id"]),
        synchronize_plex=False,
    )


def _waiting(service: AutomationService) -> list[Any]:
    entries = read_activity(service.session_factory).entries
    return [entry for entry in entries if entry.journal == "file_waiting"]


@pytest.mark.parametrize("broken", [_no_record, _no_release])
def test_a_restore_that_can_be_finished_is_finished_at_once(
    tmp_path: Path,
    service: AutomationService,
    broken: Break,
) -> None:
    song = tmp_path / "library" / "song.mp3"
    removal, copy = _removed(service, song)
    with pytest.MonkeyPatch.context() as patch:
        broken(patch)
        result = _run(service, removal)
    assert result["restored_count"] == 1 and not result["failed"]
    assert song.read_bytes() == copy.read_bytes() == _SONG and _status(service, song) == "ok"
    started, closed = _restores(service)
    assert closed.event_type == "COMPLETED" and closed.operation_id == started.operation_id
    message = str(closed.payload["message"])
    assert message.startswith("This restore broke off after the file was back.")
    assert f'"{copy}"' in message and "stopped" not in message
    assert not _waiting(service) and result["undo"]["available"]


@pytest.mark.parametrize("broken", [_no_record_for_long, _no_journal])
def test_a_restore_that_cannot_be_finished_waits_in_activity(
    tmp_path: Path,
    service: AutomationService,
    broken: Break,
) -> None:
    song = tmp_path / "library" / "song.mp3"
    removal, _copy = _removed(service, song)
    with pytest.MonkeyPatch.context() as patch:
        broken(patch)
        (failed,) = _run(service, removal)["failed"]
        assert failed["recovery_required"]
        assert f'"{song}" is back, but' in failed["message"]
        assert "SQL" not in failed["message"] and "INSERT" not in failed["message"]
        (entry,) = _waiting(service)
        assert f'"{song}" is back, but' in entry.detail and "Try again now" in entry.detail
        if broken is _no_record_for_long:
            assert "Free some space" in entry.detail
        # Its Undo says what comes first.
        undo = service.preview_recovery_restore_undo(synchronize_plex=False)
        (refused,) = undo["refused"]
        assert refused["code"] == "restore_unfinished" and undo["confirmation_id"] is None
        assert "Try again now" in refused["message"]
        # It still waits after a try that can't work yet.
        (restore,) = _restores(service)
        assert service.retry_file_recovery(restore.operation_id)["outcome"] == "waiting"
    done = service.retry_file_recovery(restore.operation_id)
    assert done["outcome"] == "committed" and "broke off" in done["detail"]
    assert not _waiting(service) and _status(service, song) == "ok"
    undo = service.preview_recovery_restore_undo(synchronize_plex=False)
    assert [item["path"] for item in undo["undoable"]] == [str(song)]


@pytest.mark.parametrize("copy_left", [True, False])
def test_a_song_that_was_edited_while_its_restore_waited_is_back(
    tmp_path: Path, service: AutomationService, copy_left: bool
) -> None:
    """Another program wrote new tags into it. Nobody has to look for another backup."""

    song = tmp_path / "library" / "song.mp3"
    removal, copy = _removed(service, song)
    with pytest.MonkeyPatch.context() as patch:
        (_no_record_for_long if copy_left else _no_journal)(patch)
        _run(service, removal)
    (entry,) = _waiting(service)
    assert copy.exists() == copy_left
    song.write_bytes(_SONG + b"new tags")
    done = service.retry_file_recovery(entry.operation_ids[0])
    assert f'"{song}" is back, and it was changed since.' in done["detail"]
    assert "another backup" not in done["detail"] and "Another file" not in done["detail"]
    assert (f'"{copy}"' in done["detail"]) == copy_left
    assert not _waiting(service) and song.read_bytes().endswith(b"new tags")


def test_a_mark_that_cannot_be_saved_is_kept_while_beatneat_runs(
    tmp_path: Path, service: AutomationService
) -> None:
    """The drive with the library is full, so not even the note about the restore fits."""

    song = tmp_path / "library" / "song.mp3"
    removal, _copy = _removed(service, song)

    def refuses(_connection: Any, _cursor: Any, statement: str, *_more: Any) -> None:
        if statement.startswith(("INSERT INTO app_settings", "UPDATE app_settings")):
            raise OperationalError(statement, {}, Exception("database or disk is full"))

    engine = service.session_factory.kw["bind"]
    with pytest.MonkeyPatch.context() as patch:
        _no_journal(patch)
        event.listen(engine, "before_cursor_execute", refuses)
        try:
            with pytest.raises(interrupted_restores.RestoreUnfinishedError):
                service.restore_duplicate(removal)
            assert len(_waiting(service)) == 1
        finally:
            event.remove(engine, "before_cursor_execute", refuses)
    recover_media_transactions(service.session_factory)
    assert not _waiting(service) and _restores(service)[-1].event_type == "COMPLETED"


def test_another_programs_file_never_reads_as_the_restored_one(
    tmp_path: Path,
    service: AutomationService,
) -> None:
    song = tmp_path / "library" / "song.mp3"
    removal, _copy = _removed(service, song)

    def taken(*_args: Any, **_options: Any) -> None:
        song.write_bytes(b"another program's file")
        raise OSError(errno.ENOSPC, "No space left on device")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(duplicate_recycle, "_copy_verified", taken)
        (failed,) = _run(service, removal)["failed"]
    assert "recovery_required" not in failed and not _waiting(service)
    assert song.read_bytes() == b"another program's file"
    assert _restores(service)[-1].event_type == "FAILED"


def test_a_song_whose_record_is_gone_is_back_and_wants_a_scan(
    tmp_path: Path,
    service: AutomationService,
) -> None:
    song = tmp_path / "library" / "song.mp3"
    removal, _copy = _removed(service, song)

    def gone(*_args: Any, **_options: Any) -> None:
        raise duplicate_recycle.DuplicateRecycleError(
            "The restored file has no retained inventory record."
        )

    with pytest.MonkeyPatch.context() as patch:
        for module in (duplicate_recycle, interrupted_restores):
            patch.setattr(module, "project_restored_removal", gone)
        result = service.restore_duplicate(removal)
    assert f'Scan "{song.parent}"' in result["receipt"]["notice"]


@pytest.mark.parametrize("still", [False, True], ids=["once", "for long"])
def test_a_restore_with_playlists_is_finished_or_waits_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, still: bool
) -> None:
    from tests.unit.automation.test_v0910_restore_undo import make_library

    for library in make_library(tmp_path, monkeypatch):
        playlist = library.music / "Mix.m3u8"
        with_song = b"#EXTM3U\nDevice Copies/iPod-1/High Hopes.mp3\n"
        playlist.write_bytes(with_song)
        (removal,) = _removed_ids(library.remove())
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(removal_playlists, "publish_removal_playlists", _full)
            if still:
                patch.setattr(removal_playlists, "_project_recovered_removal", _full)
            result = _run(library.service, removal)
        assert library.removed.exists() and _restores(library.service)
        if still:
            (failed,) = result["failed"]
            assert failed["recovery_required"] and "Free some space" in failed["message"]
            (entry,) = _waiting(library.service)
            done = library.service.retry_file_recovery(entry.operation_ids[0])
            assert done["outcome"] == "committed"
        else:
            assert result["restored_count"] == 1
        assert not _waiting(library.service) and playlist.read_bytes() == with_song
        assert _status(library.service, library.removed) == "ok"
