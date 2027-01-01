"""0.9.11: before a playlist is replaced, BeatNeat reads its new bytes as it reads any playlist.
Made-up songs and temporary folders."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

import pytest

from beatneat.application import playlist_file_transactions as transactions
from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.application.playlist_file_transactions import (
    PlaylistSwaps,
    align_playlist_swap,
    discard_prepared_playlist_swaps,
    playlist_backup,
    prepare_playlist_swaps,
)
from beatneat.application.playlist_file_updates import (
    PlaylistEdit,
    plan_listed_playlists,
    plan_playlist_contents,
)
from beatneat.application.playlist_recipe_files import playlist_file_bytes
from beatneat.application.plex_nfo_planning import read_sidecar_file
from beatneat.domain import playlist_files
from beatneat.domain.playlist_files import PlaylistEntryChange, local_playlist_entries

OPERATION = "a" * 32


@pytest.fixture(autouse=True)
def western_letters(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(playlist_files.locale, "getencoding", lambda: "cp1252")


@pytest.fixture
def music(tmp_path: Path) -> Path:
    folder = tmp_path / "Music"
    folder.mkdir()
    return folder


def _edit(
    playlist: Path, changes: Mapping[Path, Path | None], encoding: str | None = None
) -> PlaylistEdit:
    """As an earlier version planned it: without reading the new bytes again."""

    snapshot, data = read_sidecar_file(playlist, maximum_bytes=10_000)
    shared = None if encoding is None else (len(data), hashlib.sha256(data).hexdigest())
    edit = plan_playlist_contents(
        playlist.parent,
        snapshot,
        data,
        changes,
        form=None,
        report_unsupported=False,
        shared_base=shared,
        encoding=encoding,
    )
    if edit is None:
        raise AssertionError("The playlist names the changed file.")
    return edit


def _finish(swaps: PlaylistSwaps) -> None:
    for swap in swaps:
        align_playlist_swap(swap, OPERATION, commit=True)
    discard_prepared_playlist_swaps(swaps, OPERATION)


def test_the_preview_names_an_m3u_that_would_name_other_files(music: Path) -> None:
    playlist = music / "Drive.m3u"
    playlist.write_bytes("Ã©.mp3\r\nö.mp3\r\n".encode("cp1252"))
    review = plan_listed_playlists([(music, playlist)], {music / "ö.mp3": music / "o.mp3"})
    assert review.edits == ()
    assert [problem.path for problem in review.problems] == [playlist]
    assert "Save it as M3U8 first." in review.problems[0].reason


def test_no_playlist_is_replaced_by_one_that_names_other_files(music: Path, tmp_path: Path) -> None:
    playlist, recovery = music / "Drive.m3u", tmp_path / "Recovery"
    before = "Ã©.mp3\r\nö.mp3\r\n".encode("cp1252")
    playlist.write_bytes(before)
    changes: dict[Path, Path | None] = {music / "ö.mp3": music / "o.mp3"}
    edit = _edit(playlist, changes)
    with pytest.raises(MetadataMutationError, match=r"Drive.m3u.*M3U8"):
        prepare_playlist_swaps((edit,), changes, recovery, OPERATION, undo=False)
    assert playlist.read_bytes() == before and list(music.iterdir()) == [playlist]
    assert not recovery.exists()

    # The Undo of one that an earlier version wrote still gives back every byte.
    backup = playlist_backup(recovery, edit)
    backup.parent.mkdir(parents=True)
    backup.write_bytes(before)
    playlist.write_bytes("Ã©.mp3\r\no.mp3\r\n".encode("cp1252"))
    _finish(prepare_playlist_swaps((edit,), {}, recovery, OPERATION, undo=True))
    assert playlist.read_bytes() == before and list(music.iterdir()) == [playlist]


def test_the_writer_compares_every_song_with_the_preview(music: Path, tmp_path: Path) -> None:
    """Bytes that lose another song never take the playlist's place, wherever they come from."""

    playlist = music / "Drive.m3u8"
    playlist.write_bytes(b"a.mp3\nb.mp3\nc.mp3\n")
    changes: dict[Path, Path | None] = {music / "a.mp3": music / "x.mp3"}
    edit = _edit(playlist, changes)
    wrong = b"x.mp3\nc.mp3\n"
    lost = replace(edit, updated_size=len(wrong), updated_sha256=hashlib.sha256(wrong).hexdigest())
    backup = playlist_backup(tmp_path / "Recovery", lost)
    with pytest.raises(ValueError, match="read again"):
        transactions.prepare_playlist_swap(lost, OPERATION, data=wrong, backup=backup)
    assert list(music.iterdir()) == [playlist] and not backup.exists()


def test_an_undo_of_one_song_of_a_run_leaves_a_list_it_would_change_otherwise(
    music: Path, tmp_path: Path
) -> None:
    playlist, recovery = music / "Drive.m3u", tmp_path / "Recovery"
    before = "Ã©.mp3\r\nü.mp3\r\n".encode("cp1252")
    playlist.write_bytes(before)
    changes: dict[Path, Path | None] = {music / "Ã©.mp3": music / "e.mp3"}
    edit = _edit(playlist, changes, "cp1252")
    _finish(prepare_playlist_swaps((edit,), changes, recovery, OPERATION, undo=False))
    assert playlist.read_bytes() == "e.mp3\r\nü.mp3\r\n".encode("cp1252")
    # Another song of the run, and with it the last letter that says how to read the file.
    others = (PlaylistEntryChange(2, "ü.mp3", "u.mp3"),)
    playlist.write_bytes(b"e.mp3\r\nu.mp3\r\n")
    undo = prepare_playlist_swaps(
        (edit,), {}, recovery, OPERATION, undo=True, shared_lines=lambda *_a, **_k: others
    )
    assert undo == () and [left.path for left in undo.left] == [playlist]
    assert playlist.read_bytes() == b"e.mp3\r\nu.mp3\r\n" and list(music.iterdir()) == [playlist]
    # With that letter in the file, this song gets its line back.
    playlist.write_bytes("e.mp3\r\nü.mp3\r\n".encode("cp1252"))
    _finish(prepare_playlist_swaps((edit,), {}, recovery, OPERATION, undo=True))
    assert playlist.read_bytes() == before


def test_a_saved_rule_names_a_song_that_begins_like_a_comment(music: Path) -> None:
    songs = [music / name for name in ("#1.mp3", " #2.mp3", "\u2003#3.mp3", " 4.mp3")]
    for song in songs:
        song.write_bytes(b"song")
    if not songs[2].name.isprintable():
        songs.pop(2)
    target = music / "Evening.m3u"
    data = playlist_file_bytes(target, music, songs)
    assert [entry.path for entry in local_playlist_entries(target, data)[1]] == songs
