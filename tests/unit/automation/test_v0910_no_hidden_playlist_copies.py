"""0.9.10: a removal or restore that broke off leaves no hidden copy of BeatNeat beside a
playlist, also when a person saved the playlist meanwhile and that version stays. Synthetic files
and a temporary database."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from beatneat.application import playlist_file_transactions, removal_playlists
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.automation.service import AutomationService
from beatneat.db.duplicate_recovery_repository import DuplicateRecoveryEventStore


class ProcessStopped(BaseException):
    pass


def _stop(*_args: object, **_options: object) -> None:
    raise ProcessStopped


# Where BeatNeat ends: with both copies prepared, with the playlist's place empty for an instant,
# or with the new playlist in place and only the old one's copy left.
MOMENTS = {
    "before": (removal_playlists, "publish_playlist_swap"),
    "between": (playlist_file_transactions, "_publish_and_verify"),
    "after": (removal_playlists, "require_playlist_publication"),
}


@dataclass
class Song:
    service: AutomationService
    source: Path
    playlist: Path
    before: bytes

    @property
    def store(self) -> DuplicateRecoveryEventStore:
        return DuplicateRecoveryEventStore(self.service.session_factory)

    def hidden(self) -> list[Path]:
        return [path for path in self.source.parent.rglob("*") if path.suffix == ".part"]

    def remove(self) -> str:
        plan = self.service.preview_library_delete([self.source])
        done = self.service.execute_library_delete(
            [self.source], confirmation_id=plan["confirmation_id"]
        )
        return str(done["completed"][0]["operation_id"])

    def break_off(self, monkeypatch: pytest.MonkeyPatch, step: str, moment: str) -> str:
        """The operation that this start of BeatNeat did not finish."""

        operation = self.remove() if step == "undo" else ""
        act: Callable[[], Any] = (
            (lambda: self.service.restore_duplicate(operation)) if operation else self.remove
        )
        with monkeypatch.context() as scoped:
            scoped.setattr(*MOMENTS[moment], _stop)
            with pytest.raises(ProcessStopped):
                act()
        (pending,) = self.store.pending_playlist_changes()
        assert self.hidden()
        return pending.operation_id

    def next_start(self) -> None:
        recover_media_transactions(self.service.session_factory)


@pytest.fixture
def song(tmp_path: Path) -> Iterator[Song]:
    seed = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-hidden-playlist-copies")
    playlist = seed.source_path.with_name("Local.m3u8")
    before = f"{seed.source_path.name}\r\nOther.mp3\r\n".encode()
    playlist.write_bytes(before)
    service = AutomationService.open(seed.app_paths)
    try:
        yield Song(service, seed.source_path, playlist, before)
    finally:
        service.close()


@pytest.mark.parametrize("person", [False, True], ids=["nobody", "a person saved it"])
@pytest.mark.parametrize("moment", MOMENTS)
@pytest.mark.parametrize("step", ["removal", "undo"])
def test_the_next_start_leaves_no_hidden_copy(
    song: Song, monkeypatch: pytest.MonkeyPatch, step: str, moment: str, person: bool
) -> None:
    operation = song.break_off(monkeypatch, step, moment)
    saved = b"Other.mp3\r\nAnother.mp3\r\n"
    if person:
        song.playlist.write_bytes(saved)

    song.next_start()

    assert song.hidden() == []
    assert song.store.pending_playlist_changes() == ()
    last = song.store.load_operation(operation)[-1]
    assert last.event_type == "COMPLETED"
    if person:
        assert song.playlist.read_bytes() == saved
        assert last.payload["details"]["playlists_left"] == [str(song.playlist)]
    else:
        assert song.playlist.read_bytes() == (song.before if step == "undo" else b"Other.mp3\r\n")


def _held(monkeypatch: pytest.MonkeyPatch, times: int) -> list[Path]:
    """Another program has the copy of the old playlist open for so many tries."""

    discard = playlist_file_transactions._discard_exact_stage
    asked: list[Path] = []

    def refuse(staged: Any, operation_id: str) -> None:
        path = staged.identity.path
        if "playlist-prior" in path.name:
            asked.append(path)
            if len(asked) <= times:
                raise PermissionError(13, "in use", str(path))
        discard(staged, operation_id)

    monkeypatch.setattr(playlist_file_transactions, "_discard_exact_stage", refuse)
    monkeypatch.setattr(playlist_file_transactions, "_HELD_PAUSES", (0.0, 0.0, 0.0))
    return asked


@pytest.mark.parametrize("step", ["removal", "undo"])
def test_a_copy_that_is_held_for_a_moment_goes_too(
    song: Song, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    operation = song.break_off(monkeypatch, step, "after")
    saved = b"Another.mp3\r\n"
    song.playlist.write_bytes(saved)
    asked = _held(monkeypatch, times=2)
    song.next_start()
    assert len(asked) == 3 and song.hidden() == []
    assert song.store.load_operation(operation)[-1].event_type == "COMPLETED"
    assert song.playlist.read_bytes() == saved


def test_a_copy_that_stays_held_goes_at_the_next_start(
    song: Song, monkeypatch: pytest.MonkeyPatch
) -> None:
    operation = song.break_off(monkeypatch, "removal", "after")
    saved = b"Another.mp3\r\n"
    song.playlist.write_bytes(saved)
    with monkeypatch.context() as scoped:
        _held(scoped, times=9)
        song.next_start()
    assert len(song.hidden()) == 1
    assert [each.operation_id for each in song.store.pending_playlist_changes()] == [operation]

    song.next_start()

    assert song.hidden() == [] and song.store.pending_playlist_changes() == ()
    assert song.playlist.read_bytes() == saved


def test_a_copy_that_somebody_changed_stays_and_the_other_one_goes(
    song: Song, monkeypatch: pytest.MonkeyPatch
) -> None:
    song.break_off(monkeypatch, "removal", "before")
    song.playlist.write_bytes(b"Another.mp3\r\n")
    (new,) = [path for path in song.hidden() if "playlist-next" in path.name]
    new.write_bytes(b"not BeatNeat's any more")
    song.next_start()
    assert song.hidden() == [new] and song.store.pending_playlist_changes() == ()


def test_a_playlist_saved_while_the_undo_waited_for_it_is_named(
    song: Song, monkeypatch: pytest.MonkeyPatch
) -> None:
    operation = song.remove()
    saved = b"Another.mp3\r\n"

    def held(*_args: object) -> None:
        song.playlist.write_bytes(saved)
        raise PermissionError(13, "in use", str(song.playlist))

    monkeypatch.setattr(removal_playlists, "publish_playlist_swap", held)
    result = song.service.restore_duplicate(operation)
    assert song.source.exists() and song.playlist.read_bytes() == saved
    assert result["restored_playlist_paths"] == []
    (left,) = result["playlists_left"]
    assert (left["path"], left["code"]) == (str(song.playlist), "playlist_changed")
    assert song.hidden() == [] and song.store.pending_playlist_changes() == ()
