"""0.9.9: a Rename that ended before it recorded its prepared playlist copies goes back by itself.

Up to 0.9.8 any such copy left the album waiting for a person, though no song had moved and the
playlist was untouched. The copies are now proven against the verified backup, as for a song's
Apply. Synthetic songs only.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from tests.naming_fixtures import named_library
from tests.unit.automation.test_v098_whole_rename_playlists import (
    _albums,
    _expected,
    _library,
    _moves,
)
from tests.unit.automation.test_whole_rename import EXECUTE, _preview

from beatneat.application import playlist_file_transactions as transactions
from beatneat.application.transaction_recovery import recover_media_transactions


class Crash(BaseException):
    """The program ends here: nothing after it runs."""


def _ends_while_copying(
    monkeypatch: pytest.MonkeyPatch, *, whole: int, album: int, half: bool
) -> None:
    """The program ends in the ``album``-th playlist change, with ``whole`` copies done and,
    with ``half``, the next one cut off. Each change makes two copies."""

    write_new = transactions._write_new
    made = {"count": 0}
    last = (album - 1) * 2 + whole

    def write(path: Path, data: bytes, **kwargs: Any) -> Any:
        if path.suffix != ".part":
            return write_new(path, data, **kwargs)
        if half and made["count"] == last:
            path.write_bytes(data[: len(data) // 2])
            raise Crash
        written = write_new(path, data, **kwargs)
        made["count"] += 1
        if not half and made["count"] == last:
            raise Crash
        return written

    monkeypatch.setattr(transactions, "_write_new", write)


CUTS = pytest.mark.parametrize(
    ("whole", "half"),
    [(0, True), (1, False), (1, True), (2, False)],
    ids=["half", "one", "one_and_a_half", "both"],
)


@CUTS
@pytest.mark.parametrize("mode", ["apply", "undo"])
def test_the_album_goes_back_and_works_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str, whole: int, half: bool
) -> None:
    with named_library(tmp_path, playlist_files_follow_changes=True) as library:
        songs, playlist, lines = _library(library)
        service = library.service
        plan = _preview(service)
        first, second = (_moves(rows) for rows in _albums(service, plan["preview_id"]))
        with monkeypatch.context() as scoped:
            if mode == "undo":  # the first album, after the second one changed its own line
                service.invoke(EXECUTE, {"confirmation_id": plan["confirmation_id"]})
                done, _ = _albums(service, plan["preview_id"])
                _ends_while_copying(scoped, whole=whole, album=1, half=half)
                with pytest.raises(Crash):
                    service.undo_filename_rename(str(done[0]["operation_id"]))
            else:
                _ends_while_copying(scoped, whole=whole, album=2, half=half)
                with pytest.raises(Crash):
                    service.invoke(EXECUTE, {"confirmation_id": plan["confirmation_id"]})
        assert list(playlist.parent.glob("*.part"))
        recover_media_transactions(service.session_factory, collect_failures=True)
        assert service.recovery_attention()["items"] == []
        assert list(playlist.parent.iterdir()) == [playlist]
        expected = {**first, **second} if mode == "undo" else first
        assert playlist.read_bytes() == _expected(playlist, lines, expected)
        assert all(song.exists() == (song.resolve() not in expected) for song in songs)
        if mode == "undo":
            service.undo_filename_rename(str(done[0]["operation_id"]))
            expected = second
        else:
            service.invoke(EXECUTE, {"confirmation_id": _preview(service)["confirmation_id"]})
            expected = {**first, **second}
        assert playlist.read_bytes() == _expected(playlist, lines, expected)


@pytest.mark.parametrize("mode", ["another_file", "backup_changed"])
def test_a_copy_that_nothing_proves_still_waits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    with named_library(tmp_path, playlist_files_follow_changes=True) as library:
        songs, playlist, lines = _library(library)
        service = library.service
        plan = _preview(service)
        with monkeypatch.context() as scoped:
            _ends_while_copying(scoped, whole=2, album=1, half=False)
            with pytest.raises(Crash):
                service.invoke(EXECUTE, {"confirmation_id": plan["confirmation_id"]})
        copies = sorted(playlist.parent.glob("*.part"))
        if mode == "another_file":
            copies[0].write_bytes(b"#EXTM3U\r\nanother file\r\n")
        else:
            backups = [path for path in tmp_path.rglob("playlists/*") if path.is_file()]
            assert len(backups) == 1
            backups[0].write_bytes(b"#EXTM3U\r\nanother backup\r\n")
        held = {path: path.read_bytes() for path in copies}
        recover_media_transactions(service.session_factory, collect_failures=True)
        [item] = service.recovery_attention()["items"]
        assert item["category"] == "filename"
        assert {path: path.read_bytes() for path in copies} == held
        assert all(song.exists() for song in songs)
        assert playlist.read_bytes() == _expected(playlist, lines, {})
