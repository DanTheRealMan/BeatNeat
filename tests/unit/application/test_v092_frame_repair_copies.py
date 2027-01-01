"""The final frame repair and its Undo, while another program saves over the song.

The repair's receipt keeps only the trimmed bytes. So the original is there while one file has the
original bytes, or while one has the repaired bytes. A copy beside the song goes only while a
lasting file number proves the song, or while the original's verified backup stays. Without such a
number the backup always stays, also under "Database history only".
"""

from __future__ import annotations

import errno
import os
from collections.abc import Iterator
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application import test_v0711_truncated_frame_repair as songs
from tests.unit.application.test_v092_foreign_saves import share  # noqa: F401

from beatneat.application import filesystem_safety
from beatneat.application import frame_trim_receipts as receipts
from beatneat.application import truncated_frame_repair as trim
from beatneat.automation.service import _FullAutoExpectedOutcome
from beatneat.db.audio_repair_repository import AudioRepairRepository

_ORIGINAL = songs._mp3()
_REPAIRED = songs._FRAME * 400 + songs._ID3V1
_FOREIGN = b"another program's version"
_SETTINGS = ("database_history", "full_file")


@pytest.fixture(autouse=True)
def system_says_what_it_can(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every other test is told that files can be held here. That is true on Windows only."""
    monkeypatch.setattr(filesystem_safety, "files_can_be_held", lambda: os.name == "nt")


def _digest(data: bytes) -> str:
    return sha256(data).hexdigest()


class _OtherProgram:
    """Saves its version over the song right before BeatNeat removes one of its own copies."""

    def __init__(self, song: Path, patch: pytest.MonkeyPatch) -> None:
        self.song, self.asked, self.saved = song, False, False
        unlink = Path.unlink

        def unlinked(path: Path, *args: Any, **options: Any) -> None:
            self._before(path)
            unlink(path, *args, **options)

        patch.setattr(Path, "unlink", unlinked)
        if os.name == "nt":
            remove = filesystem_safety._open_shared_delete_descriptor

            def opened(path: Path) -> int:
                self._before(path)
                return remove(path)

            patch.setattr(filesystem_safety, "_open_shared_delete_descriptor", opened)
            return
        from beatneat.application import recovery_retirement

        take = recovery_retirement._take

        def taken(source: Any, *rest: Any) -> Any:
            self._before(Path(source.name))
            return take(source, *rest)

        patch.setattr(recovery_retirement, "_take", taken)

    def _before(self, copy: Path) -> None:
        if self.asked or copy.name in {self.song.name + ".new", self.song.name + ".old"}:
            return
        if copy == self.song or (copy.is_absolute() and not copy.exists()):
            return
        self.asked = True
        new, old = (self.song.with_name(self.song.name + end) for end in (".new", ".old"))
        new.write_bytes(_FOREIGN)
        try:
            os.rename(self.song, old)
        except PermissionError:  # BeatNeat holds the song, and the drive enforces it
            os.unlink(new)
            return
        os.rename(new, self.song)
        os.unlink(old)
        self.saved = True


def _copies(root: Path) -> dict[bytes, list[Path]]:
    found: dict[bytes, list[Path]] = {_ORIGINAL: [], _REPAIRED: []}
    for path in root.rglob("*"):
        if path.is_file() and path.stat().st_size in {len(_ORIGINAL), len(_REPAIRED)}:
            found.get(path.read_bytes(), []).append(path)
    return found


def _repair(service: Any, song: Path) -> str:
    assert service._full_auto_repair_truncated_frame_before_write(song) is not None
    (receipt,) = songs._receipts(service, song)
    return str(receipt.operation_id)


@pytest.fixture(params=["drive", "share"])
def place(request: pytest.FixtureRequest) -> Iterator[str]:
    """An ordinary drive, or a share that lets others replace an open file."""
    if request.param == "share":
        patch = request.getfixturevalue("share")
        if os.name == "nt":
            patch.setattr(trim, "open_denying_changes", lambda path: os.open(path, os.O_RDONLY))
    yield request.param


@pytest.mark.parametrize("setting", _SETTINGS)
def test_undo_keeps_the_repaired_copy_until_the_last_look(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, place: str, setting: str
) -> None:
    service, song = songs._service_with_truncated_source(tmp_path, "repair", setting)
    with closing(service):
        operation = _repair(service, song)
        with monkeypatch.context() as patch:
            other = _OtherProgram(song, patch)
            try:
                result, problem = service.undo_truncated_frame_repair(operation), ""
            except RuntimeError as error:
                problem = str(error)
        assert other.asked
        if not other.saved:
            assert not problem and song.read_bytes() == _ORIGINAL
            return
        assert song.read_bytes() == _FOREIGN
        if not _copies(song.parent)[_REPAIRED]:
            # The original's backup stays anyway. So the hidden copy of the repaired song could go.
            (receipt,) = songs._receipts(service, song)
            assert receipt.backup_path in _copies(tmp_path)[_ORIGINAL]
            assert f'"{receipt.backup_path}"' in (problem or result["notice"])
            return
        (kept,) = _copies(song.parent)[_REPAIRED]
        assert str(kept) in problem
        # The person moves that version away and asks again.
        song.rename(song.with_name("theirs.mp3"))
        service.undo_truncated_frame_repair(operation)
        assert song.read_bytes() == _ORIGINAL


@pytest.mark.parametrize("setting", _SETTINGS)
@pytest.mark.parametrize("step", ["repair", "undo"])
def test_an_original_stays_whenever_the_other_program_saves(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, place: str, setting: str, step: str
) -> None:
    """The same question at each copy that BeatNeat removes, not only at the first one."""
    for turn in range(8):
        folder = tmp_path / str(turn)
        folder.mkdir()
        service, song = songs._service_with_truncated_source(folder, "repair", setting)
        with closing(service), monkeypatch.context() as patch:
            operation = "" if step == "repair" else _repair(service, song)
            other = _OtherProgram(song, patch)
            before, left = other._before, [turn]

            def later(copy: Path, _before: Any = before, _left: list[int] = left) -> None:
                if _left[0]:
                    _left[0] -= 1
                else:
                    _before(copy)

            patch.setattr(other, "_before", later)
            try:
                if step == "repair":
                    _repair(service, song)
                else:
                    service.undo_truncated_frame_repair(operation)
            except (RuntimeError, _FullAutoExpectedOutcome):
                assert other.saved
        found = _copies(folder)
        assert found[_ORIGINAL] or found[_REPAIRED], f"nothing is left after copy {turn}"
        if not other.asked:
            return
    pytest.fail("More copies than expected")


@pytest.fixture
def numberless(share: pytest.MonkeyPatch) -> pytest.MonkeyPatch:  # noqa: F811
    if os.name == "nt":
        share.setattr(trim, "open_denying_changes", lambda path: os.open(path, os.O_RDONLY))
    return share


def test_without_a_lasting_number_the_backup_stays_and_is_named(
    tmp_path: Path, numberless: pytest.MonkeyPatch
) -> None:
    service, song = songs._service_with_truncated_source(tmp_path, "repair", "database_history")
    with closing(service):
        item = service._repair_truncated_frame(song)
        (receipt,) = songs._receipts(service, song)
        backup = receipt.backup_path
        assert backup is not None and backup.read_bytes() == _ORIGINAL
        assert item["undo_available"]
        # Asking again at each start would not change this drive.
        assert not receipt.projection_pending
        # Linux and macOS keep the copy beside the song, too.
        beside = trim.moved_aside(song, receipt.operation_id)
        both = [backup] if os.name == "nt" else [backup, beside]
        found = _copies(tmp_path)
        assert sorted(found[_ORIGINAL]) == sorted(both) and found[_REPAIRED] == [song]
        result = service.undo_truncated_frame_repair(receipt.operation_id)
        assert f'"{backup}"' in result["notice"]
        found = _copies(tmp_path)
        assert sorted(found[_ORIGINAL]) == sorted([*both, song]) and not found[_REPAIRED]
        (row,) = [
            entry
            for entry in service.activity_rows()["entries"]
            if entry["journal"] == "audio_repair"
        ]
        assert str(backup) in row["detail"]


def test_new_trims_keep_the_whole_original_with_database_history(tmp_path: Path) -> None:
    service, song = songs._service_with_truncated_source(tmp_path, "repair", "database_history")
    try:
        original = song.read_bytes()
        operation = _repair(service, song)
        assert service._frame_receipt(operation).backup_path.read_bytes() == original
        service.undo_truncated_frame_repair(operation)
        assert song.read_bytes() == original
    finally:
        service.close()


def test_undo_of_an_older_repair_makes_the_missing_backup_first(
    tmp_path: Path, numberless: pytest.MonkeyPatch
) -> None:
    """Before 0.9.2 the backup went after the repair. Then only the trimmed bytes are left."""
    service, song = songs._service_with_truncated_source(tmp_path, "repair", "database_history")
    with closing(service):
        operation = _repair(service, song)
        (receipt,) = songs._receipts(service, song)
        receipt.backup_path.unlink()
        receipt.backup_path.parent.rmdir()
        with service.session_factory.begin() as session:
            AudioRepairRepository(session).clear_backup(operation)
        result = service.undo_truncated_frame_repair(operation)
        assert result["restored_from"] == "trimmed_bytes" and song.read_bytes() == _ORIGINAL
        (receipt,) = songs._receipts(service, song)
        assert receipt.backup_path.read_bytes() == _ORIGINAL
        assert f'"{receipt.backup_path}"' in result["notice"]


@pytest.mark.skipif(os.name != "nt", reason="Other systems never let this copy go.")
@pytest.mark.parametrize("last", ["copy beside the song", "backup"])
def test_the_last_copy_stays_if_the_song_goes_after_its_proof(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, last: str
) -> None:
    """A program on the server is not bound by the hold. The lasting number shows its save."""
    import _winapi
    import msvcrt

    def held(path: Path) -> int:
        handle = _winapi.CreateFile(str(path), _winapi.GENERIC_READ, 7, 0, 3, 0, 0)
        return msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)

    setting = "full_file" if last != "backup" else "database_history"
    service, song = songs._service_with_truncated_source(tmp_path, "repair", setting)
    prove, release, saved = trim.proven_identity, receipts.release_committed_backup, []

    def save(copy: Path) -> None:
        saved.append(copy)
        song.rename(song.with_name("before.mp3"))
        song.write_bytes(_FOREIGN)

    def read(path: Path, digest: str) -> Any:
        found = prove(path, digest)
        if last != "backup" and path.name == "original" and not saved:
            save(path)
        return found

    def removed(backup: Path, root: Path, **options: Any) -> Any:
        if last == "backup":
            save(backup)
        return release(backup, root, **options)

    monkeypatch.setattr(trim, "open_denying_changes", held)
    monkeypatch.setattr(trim, "proven_identity", read)
    monkeypatch.setattr(receipts, "release_committed_backup", removed)
    with closing(service):
        operation = _repair(service, song)
        if last == "backup":
            # Both settings now keep the backup until Undo.
            service.undo_truncated_frame_repair(operation)
    (copy,) = saved
    assert song.read_bytes() == _FOREIGN and copy.read_bytes() == _ORIGINAL


def _stopped(folder: Path, *, undo: bool, at_name: bytes | None) -> tuple[Path, Path, Path]:
    """What a stop can leave: the song, the copy in the hidden folder and the prepared file."""
    song = folder / "song.mp3"
    if at_name is not None:
        song.write_bytes(at_name)
    token = trim.undo_token("1" * 32) if undo else "1" * 32
    aside = trim.retired_trim_folder(song, token) / "original"
    aside.parent.mkdir()
    prepared = trim.restored_copy_path(song, token) if undo else trim.staged_trim_path(song, token)
    return song, aside, prepared


def _settle(song: Path, *, undo: bool) -> trim.PendingTrimResolution:
    common: dict[str, Any] = {
        "operation_id": "1" * 32,
        "before_sha256": _digest(_ORIGINAL),
        "after_sha256": _digest(_REPAIRED),
        "backup_path": None,
        "put_back_from_copies": True,
    }
    if undo:
        return trim.resolve_pending_undo(song, **common)
    return trim.resolve_pending_trim(
        song, **common, removed_offset=400 * 417, removed_data=songs._FRAME[:150]
    )


@pytest.mark.parametrize("disturbed", [False, True])
@pytest.mark.parametrize(
    "state", ["undone", "undo not begun", "undo put back", "repair not begun", "repair put back"]
)
def test_settling_after_a_stop_keeps_the_last_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, place: str, state: str, disturbed: bool
) -> None:
    undo = state.startswith("undo")
    at_name = {"undone": _ORIGINAL, "undo not begun": _REPAIRED, "repair not begun": _ORIGINAL}
    song, aside, prepared = _stopped(tmp_path, undo=undo, at_name=at_name.get(state))
    if state in {"undone", "repair not begun"}:
        aside.write_bytes(_REPAIRED if undo else _ORIGINAL)
    else:
        prepared.write_bytes(_ORIGINAL if undo else _REPAIRED)
    with monkeypatch.context() as patch:
        other = _OtherProgram(song, patch) if disturbed else None
        settled = _settle(song, undo=undo)
    found = _copies(tmp_path)
    extra = [path for path in found[_ORIGINAL] + found[_REPAIRED] if path != song]
    if other is None or not other.saved:
        assert song.read_bytes() == (_REPAIRED if state == "undo not begun" else _ORIGINAL)
        # There is no backup here. So the share keeps the copy, too.
        assert len(extra) == (place == "share")
    else:
        assert len(extra) == 1
    assert all(str(path) in settled.message for path in extra), (settled, extra)


@pytest.mark.skipif(os.name != "nt", reason="Only Windows refuses to remove a file that is open")
def test_undo_says_where_a_copy_had_to_stay(tmp_path: Path) -> None:
    service, song = songs._service_with_truncated_source(tmp_path, "repair", "database_history")
    with closing(service), pytest.MonkeyPatch.context() as patch:
        operation = _repair(service, song)
        # Simulate an older receipt with only the trimmed bytes.
        backup = service._frame_receipt(operation).backup_path
        backup.unlink()
        with service.session_factory.begin() as session:
            AudioRepairRepository(session).projected(operation, backup_path=None)
        # Another program has the restored song open for writing. So it can't be held.
        attempt = filesystem_safety.open_for_change

        def in_use(path: Path, **options: Any) -> int:
            if path == song:
                raise PermissionError(errno.EACCES, "in use", str(path), 32)
            return attempt(path, **options)

        patch.setattr(filesystem_safety, "open_for_change", in_use)
        patch.setattr(trim.time, "sleep", lambda _seconds: None)
        result = service.undo_truncated_frame_repair(operation)
        assert song.read_bytes() == _ORIGINAL
        (kept,) = _copies(song.parent)[_REPAIRED]
        assert f'"{kept}"' in result["notice"] and "open in another program" in result["notice"]
