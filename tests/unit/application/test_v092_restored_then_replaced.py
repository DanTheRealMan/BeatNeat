"""What becomes of the recovery copy at the end of a restore.

It can be the last original: another program may save over the restored file at once. So the copy
goes only where a lasting file number proves that the restored file is still there. Otherwise it
stays, and the person learns where it is.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application import test_v0742_lossless_conversion_service as conversions
from tests.unit.application.test_duplicate_recycle import _record_current_path
from tests.unit.application.test_v0773_rename_onto_removed_copy import _restore_receipt
from tests.unit.application.test_v092_foreign_saves import share  # noqa: F401

from beatneat.application import duplicate_recycle, folder_art, lossless_conversion
from beatneat.db.engine import create_database, create_session_factory

_ORIGINAL, _EDITED = b"the original bytes", b"the edited version"


def _song(folder: Path) -> tuple[Path, Path, Callable[[], str | None]]:
    factory = create_session_factory(create_database(folder / "inventory.sqlite3"))
    song = folder / "library" / "song.mp3"
    song.parent.mkdir()
    song.write_bytes(_ORIGINAL)
    _record_current_path(factory, song)
    receipt = _restore_receipt(
        duplicate_recycle.RecoverableFileRemovalService(factory).remove(
            path=song, recovery_directory=folder / "recovery"
        )
    )
    assert receipt.recovery_path is not None
    service = duplicate_recycle.DuplicateRecycleService(factory)
    return song, receipt.recovery_path, lambda: service.restore(receipt).notice


def _picture(folder: Path) -> tuple[Path, Path, Callable[[], str | None]]:
    picture = folder / "library" / "cover.jpg"
    copy = folder / "recovery" / "folder-art" / "1" / "cover.jpg"
    for parent in (picture.parent, copy.parent):
        parent.mkdir(parents=True)
    copy.write_bytes(_ORIGINAL)
    receipt = {
        "destination": "managed_recovery",
        "path": str(picture),
        "recovery_path": str(copy),
        "sha256": hashlib.sha256(_ORIGINAL).hexdigest(),
        "size_bytes": len(_ORIGINAL),
    }

    def restore() -> str | None:
        notice = folder_art.FolderArtQuarantine.restore(receipt).get("notice")
        return None if notice is None else str(notice)

    return picture, copy, restore


def _lossless(folder: Path) -> tuple[Path, Path, Callable[[], str | None]]:
    harness = conversions.Harness(folder)
    song = harness.media / "song.wav"
    conversions.write_wav(song)
    service = harness.service()
    (item,) = conversions._convert(service, song)["items"]
    (copy,) = harness.recovery.rglob("song.wav")

    def undo() -> str | None:
        notice = service.undo(item["operation_id"]).get("notice")
        harness.engine.dispose()
        return None if notice is None else str(notice)

    return song, copy, undo


RESTORES: dict[str, tuple[Any, Callable[[Path], tuple[Path, Path, Callable[[], str | None]]]]] = {
    "song": (duplicate_recycle, _song),
    "folder picture": (folder_art, _picture),
    "lossless original": (lossless_conversion, _lossless),
}


@pytest.mark.parametrize("kind", list(RESTORES))
def test_the_recovery_copy_stays_if_the_restored_file_was_replaced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    module, prepare = RESTORES[kind]
    restored, copy, restore = prepare(tmp_path)
    original = copy.read_bytes()
    look = module._stable_identity

    def saved_right_after(path: Path) -> Any:
        found = look(path)
        if path == restored:
            times = restored.stat()
            edited = restored.with_name("edited.tmp")
            edited.write_bytes(_EDITED)
            os.utime(edited, ns=(times.st_atime_ns, times.st_mtime_ns))
            edited.replace(restored)
        return found

    monkeypatch.setattr(module, "_stable_identity", saved_right_after)
    notice = restore()
    assert restored.read_bytes() == _EDITED
    assert copy.read_bytes() == original
    assert notice is not None and "Another program changed" in notice
    assert f'"{restored}"' in notice and f'"{copy}"' in notice


@pytest.mark.parametrize("kind", list(RESTORES))
def test_an_undisturbed_restore_needs_no_notice(tmp_path: Path, kind: str) -> None:
    _module, prepare = RESTORES[kind]
    restored, copy, restore = prepare(tmp_path)
    original = copy.read_bytes()
    assert restore() is None
    assert restored.read_bytes() == original and not copy.exists()


@pytest.mark.parametrize("kind", list(RESTORES))
def test_without_a_lasting_number_the_copy_always_stays(
    tmp_path: Path,
    share: pytest.MonkeyPatch,  # noqa: F811
    kind: str,
) -> None:
    _module, prepare = RESTORES[kind]
    restored, copy, restore = prepare(tmp_path)
    original = copy.read_bytes()
    notice = restore()
    assert restored.read_bytes() == copy.read_bytes() == original
    assert notice is not None and "can't prove" in notice and f'"{copy}"' in notice


@pytest.mark.skipif(os.name != "nt", reason="Only Windows refuses to remove an open file.")
@pytest.mark.parametrize("kind", list(RESTORES))
def test_a_copy_that_is_in_use_is_named(tmp_path: Path, kind: str) -> None:
    _module, prepare = RESTORES[kind]
    restored, copy, restore = prepare(tmp_path)
    original = copy.read_bytes()
    with copy.open("rb"):
        assert restore() == f'BeatNeat keeps the recovery copy at "{copy}".'
    assert restored.read_bytes() == copy.read_bytes() == original


@pytest.mark.parametrize("replaced", [False, True])
def test_a_second_try_of_a_conversion_undo_says_where_the_original_is(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, replaced: bool
) -> None:
    """The original came back, then the FLAC was busy. Nothing looked at the original again."""
    harness = conversions.Harness(tmp_path)
    song = harness.media / "song.wav"
    conversions.write_wav(song)
    original, service = song.read_bytes(), harness.service()
    (item,) = conversions._convert(service, song)["items"]
    (copy,) = harness.recovery.rglob("song.wav")

    def busy(**_options: Any) -> None:
        raise PermissionError("song.flac is open in a player")

    with monkeypatch.context() as patch:
        patch.setattr(lossless_conversion, "_move_to_managed_recovery", busy)
        with pytest.raises(ValueError, match="open in a player"):
            service.undo(item["operation_id"])
    assert song.read_bytes() == original
    if replaced:
        song.write_bytes(_EDITED)
    result = service.undo(item["operation_id"])
    message = harness.store.events(item["operation_id"])[-1].message
    harness.engine.dispose()
    assert copy.read_bytes() == original and f'"{copy}"' in result["notice"]
    assert result["notice"] in message and "original is back" not in message
    assert ("Another program changed" in message) == replaced


def test_activity_says_the_same_as_the_result(
    tmp_path: Path,
    share: pytest.MonkeyPatch,  # noqa: F811
) -> None:
    harness = conversions.Harness(tmp_path)
    song = harness.media / "song.wav"
    conversions.write_wav(song)
    service = harness.service()
    (item,) = conversions._convert(service, song)["items"]
    notice = service.undo(item["operation_id"])["notice"]
    assert "can't prove" in notice
    assert notice in harness.store.events(item["operation_id"])[-1].message
    harness.engine.dispose()
