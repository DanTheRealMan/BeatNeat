"""Use synthetic playlist paths to verify exact review and Undo."""

from hashlib import sha256
from os import name as os_name
from pathlib import Path

import pytest

from beatneat.application.companion_files import CompanionFileError
from beatneat.application.playlist_file_updates import plan_listed_playlists
from beatneat.application.playlist_recipe_files import (
    PlaylistFilePlan,
    PlaylistFileTransactions,
    playlist_file_bytes,
)
from beatneat.application.removal_playlists import require_no_pending_managed_playlist_edits
from beatneat.db.engine import create_database, create_session_factory


def test_playlist_file_stays_relative_and_never_touches_audio(tmp_path: Path) -> None:
    library = tmp_path / "Library"
    folder = library / "Lists"
    folder.mkdir(parents=True)
    songs = library / "Artist"
    songs.mkdir()
    first, second = songs / "Café.mp3", songs / "Demo.mp3"
    for track in (first, second):
        track.write_bytes(b"synthetic track")
    target = folder / "Evening.m3u"
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    receipts = PlaylistFileTransactions(factory)
    original = playlist_file_bytes(target, library, [first, second])
    next_bytes = playlist_file_bytes(target, library, [second, first])
    assert original == "#EXTM3U\n../Artist/Café.mp3\n../Artist/Demo.mp3\n".encode()

    def plan(content: bytes) -> PlaylistFilePlan:
        return receipts.plan("a" * 32, "b" * 64, target, library, tmp_path / "Recovery", content)

    target.write_bytes(original)
    with pytest.raises(CompanionFileError, match="Choose another file name"):
        plan(next_bytes)
    target.unlink()

    create = plan(original)
    preview = receipts.preview(create, replace_existing=False)
    assert not target.exists()
    saved = receipts.execute(create, preview.operation_id, data=original)
    assert saved.phase == "COMMITTED" and target.read_bytes() == original

    updated = plan(next_bytes)
    later = receipts.preview(updated, replace_existing=True)
    receipts.execute(updated, later.operation_id, data=next_bytes)
    assert target.read_bytes() == next_bytes
    receipts.undo(later.operation_id)
    assert target.read_bytes() == original
    assert plan(next_bytes).sha256 == sha256(next_bytes).hexdigest()
    target.write_bytes(b"# Changed externally\n")
    with pytest.raises(CompanionFileError, match="changed after the write"):
        receipts.undo(saved.operation_id)
    assert target.read_bytes() == b"# Changed externally\n"
    with pytest.raises(CompanionFileError, match="Choose another file name"):
        plan(next_bytes)
    assert first.read_bytes() == second.read_bytes() == b"synthetic track"

    with pytest.raises(CompanionFileError, match="same mapped"):
        playlist_file_bytes(target, library, [tmp_path / "Other Library" / "Other.mp3"])


def test_an_open_playlist_rule_write_blocks_an_edit_from_a_song_move(tmp_path: Path) -> None:
    library = tmp_path / "Music"
    library.mkdir()
    track = library / "Old.mp3"
    track.write_bytes(b"synthetic song")
    first = library / "First.m3u"
    second = library / "Second.m3u"
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    try:
        receipts = PlaylistFileTransactions(factory)
        data = playlist_file_bytes(first, library, [track])
        plan = receipts.plan("a" * 32, "b" * 64, first, library, tmp_path / "Backup", data)
        preview = receipts.preview(plan, replace_existing=False)
        saved = receipts.execute(plan, preview.operation_id, data=data)
        # The rule's Undo stopped before retiring the playlist. A move still sees the song.
        receipts.store.advance(saved, "UNDO_INTENT")
        second.write_bytes(data)
        change = {track: library / "New.mp3"}
        held = plan_listed_playlists([(library, first)], change)
        other = plan_listed_playlists([(library, second)], change)
        assert held.edits and other.edits
        with pytest.raises(CompanionFileError, match=r"First.m3u.*open"):
            require_no_pending_managed_playlist_edits(held.edits, factory)
        require_no_pending_managed_playlist_edits(other.edits, factory)
        assert receipts.recover_pending() == 1
        require_no_pending_managed_playlist_edits(held.edits, factory)
        assert first.read_bytes() == second.read_bytes() == data
    finally:
        factory.kw["bind"].dispose()


@pytest.mark.skipif(os_name != "nt", reason="Windows reinterprets these paths")
@pytest.mark.parametrize("name", ["Song.mp3:Hidden.m3u", "CON.m3u", "Alias.m3u "])
def test_playlist_plan_rejects_windows_streams_and_aliases(tmp_path: Path, name: str) -> None:
    root = tmp_path / "Music"
    with pytest.raises(CompanionFileError, match="exact destination"):
        PlaylistFilePlan(
            "a" * 32, "b" * 64, root / name, root, tmp_path / "Backup", 8, "c" * 64, None
        )
