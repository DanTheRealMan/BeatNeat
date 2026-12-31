"""0.9.10: a playlist that BeatNeat itself changed names other files than the playlist index knows.
The next removal or rename finds its new lines without a scan in between, also when the playlist is
in a folder of its own and when another program does it. Synthetic files, a temporary database."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.test_v0864_playlist_checks import _Clock, _Counted, _index, _library
from tests.unit.automation.test_v0910w_chosen_removal import Shelf
from tests.unit.automation.test_v0910w_chosen_removal import shelf as shelf  # the fixture

from beatneat.application import playlist_index as index_module
from beatneat.application.playlist_index import (
    PlaylistIndex,
    folder_key,
    forget_playlist_indexes,
    playlist_written,
)
from beatneat.domain.scope import ScanRoot


def _deep(shelf: Shelf, *lines: str) -> Path:
    playlist = shelf.music / "Lists" / "Deep.m3u8"
    playlist.parent.mkdir()
    playlist.write_text("\n".join(("#EXTM3U", *lines, "")), encoding="utf-8", newline="")
    shelf.service.scan(roots=[shelf.music])  # the index hears of the new playlist
    return playlist


def _lines(playlist: Path) -> list[str]:
    return playlist.read_text(encoding="utf-8").replace("\\", "/").splitlines()[1:]


def _remove(shelf: Shelf, path: Path) -> dict[str, Any]:
    plan = shelf.service.preview_library_delete([path])
    result = shelf.service.execute_library_delete([path], confirmation_id=plan["confirmation_id"])
    assert result["completed_count"] == 1, result
    return result


@pytest.mark.parametrize("restart", [False, True], ids=["same program", "after a restart"])
def test_a_second_removal_finds_the_line_the_first_one_wrote(shelf: Shelf, restart: bool) -> None:
    main, phone, _loose = shelf.of["Low Tide"]
    playlist = _deep(shelf, "../Phone/Low Tide.mp3", "Other.mp3")
    shelf.remove(shelf.chosen("Low Tide", stays=(0, 2)))
    assert not phone.exists()
    assert _lines(playlist) == ["../Main/Low Tide.mp3", "Other.mp3"]
    if restart:
        shelf.service.close()
        forget_playlist_indexes()
        shelf.service = shelf.open()

    _remove(shelf, main)
    assert _lines(playlist) == ["Other.mp3"]


def test_a_removal_after_an_undo_finds_the_line_that_came_back(shelf: Shelf) -> None:
    _main, phone, _loose = shelf.of["Harbor"]
    playlist = _deep(shelf, "../Phone/Harbor.mp3", "Other.mp3")
    result = shelf.remove(shelf.chosen("Harbor"))
    assert _lines(playlist) == ["../Main/Harbor.mp3", "Other.mp3"]
    assert shelf.undo(result)["failed_count"] == 0
    assert _lines(playlist) == ["../Phone/Harbor.mp3", "Other.mp3"]
    _remove(shelf, phone)
    assert _lines(playlist) == ["Other.mp3"]


def test_a_second_rename_finds_the_line_the_first_one_wrote(shelf: Shelf) -> None:
    path = shelf.of["Harbor"][0]
    playlist = _deep(shelf, "../Main/Harbor.mp3")
    for name in ("First", "Second", "Third"):
        shelf.service.update_settings(
            {"path_update_mode": "standardized", "naming_template": name + " - {title}.mp3"}
        )
        plan = shelf.service.preview_filename_rename([path])
        done = shelf.service.execute_filename_rename(
            [path], confirmation_id=str(plan["confirmation_id"])
        )
        path = Path(done["changes"][0]["target"])
        assert path.exists() and path.name == f"{name} - Harbor.mp3"
        assert _lines(playlist) == [os.path.relpath(path, playlist.parent).replace("\\", "/")]


# -- real second programs ------------------------------------------------------------------------

_PROGRAM = """\
import sys
from pathlib import Path

from beatneat.application import duplicate_recycle
from beatneat.automation import service as module
from beatneat.config import AppPaths

duplicate_recycle.is_network_path = module.is_network_path = lambda _path: True
app, what, given = sys.argv[1:]
service = module.AutomationService.open(AppPaths.from_base(Path(app)))
try:
    if what == "restore":
        service.restore_duplicate(given)
    else:
        path = Path(given)
        plan = service.preview_library_delete([path])
        done = service.execute_library_delete([path], confirmation_id=plan["confirmation_id"])
        assert done["completed_count"] == 1, done
finally:
    service.close()
"""


def _program(folder: Path, code: str, *arguments: object) -> None:
    """Run ``code`` as a program of its own that knows nothing but the files."""

    script = folder / "program.py"
    script.write_text(code, encoding="utf-8")
    done = subprocess.run(
        [sys.executable, str(script), *map(str, arguments)],
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert done.returncode == 0, (done.stdout, done.stderr)


def test_a_third_program_finds_the_line_that_a_second_one_put_back(shelf: Shelf) -> None:
    """The second one never searched for a playlist, so its index was not open."""

    main, phone, _loose = shelf.of["Harbor"]
    playlist = _deep(shelf, "../Phone/Harbor.mp3", "Other.mp3")
    result = shelf.remove(shelf.chosen("Harbor", stays=(0, 2)))
    assert _lines(playlist) == ["../Main/Harbor.mp3", "Other.mp3"]
    ((removed,),) = [group["removed"] for group in result["groups"]]
    assert shelf.service.preview_library_delete([main])["affected_playlist_paths"]
    shelf.service.update_settings({"plex_enabled": False})
    shelf.service.close()

    app = shelf.base / "app"
    _program(shelf.base, _PROGRAM, app, "restore", removed["operation_id"])
    assert _lines(playlist) == ["../Phone/Harbor.mp3", "Other.mp3"]
    _program(shelf.base, _PROGRAM, app, "delete", phone)
    assert not phone.exists() and _lines(playlist) == ["Other.mp3"]


_CHECK = """\
import sys
from pathlib import Path

from beatneat.application.playlist_index import PlaylistIndex, _Store, folder_key
from beatneat.domain.scope import ScanRoot

store, library, playlist, song = map(Path, sys.argv[1:])
playlist.write_text("../Artist 3/Album 0/New Song.mp3\\n", encoding="utf-8")
index = PlaylistIndex(_Store(store))
index._store.note_written(folder_key(str(playlist)), "the second program")
found = [*index.search((ScanRoot(library),), {song: None}, problems=[], targeted=True)]
index.close()
assert [path for _root, path in found] == [playlist], found
"""


def test_a_check_that_another_program_overtook_reads_the_index_again(tmp_path: Path) -> None:
    library, first = _library(tmp_path)
    second = library / "Artist 3" / "Album 0" / "New Song.mp3"
    playlist = library / "Artist 0" / "Deep.m3u8"
    _put(playlist, "../Artist 1/Album 2/Old Song.mp3")
    index = _index(tmp_path, _Counted(), _Clock())
    store = index._store
    assert store is not None
    try:
        assert _found(index, library, first) == ["Deep.m3u8"]
        ask, asked = index._stat, []

        def overtaken(path: str) -> Any:
            if not asked:
                asked.append(path)
                _program(tmp_path, _CHECK, store.path, library, playlist, second)
            return ask(path)

        index._stat = overtaken
        _found(index, library, first)
        assert asked and store.written() == {}
        assert _found(index, library, second) == ["Deep.m3u8"]
    finally:
        index.close()


# -- the index itself --------------------------------------------------------------------------


def _found(index: PlaylistIndex, library: Path, song: Path) -> list[str]:
    roots = (ScanRoot(library),)
    found = index.search(roots, {song: None}, problems=[], targeted=True)
    return [path.name for _root, path in found]


def _put(playlist: Path, line: str) -> None:
    """Write a playlist without a change of its size or its time: only the note can tell."""

    before = playlist.stat() if playlist.exists() else None
    playlist.write_text(line + "\n", encoding="utf-8")
    if before is not None:
        os.utime(playlist, ns=(before.st_atime_ns, before.st_mtime_ns))


def test_other_programs_and_an_index_opened_later_read_a_written_playlist_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library, first = _library(tmp_path)
    second = library / "Artist 3" / "Album 0" / "New Song.mp3"
    playlist = library / "Artist 0" / "Deep.m3u8"
    _put(playlist, "../Artist 1/Album 2/Old Song.mp3")
    clock, counted = _Clock(), _Counted()
    writer, other = _index(tmp_path, counted, clock), _index(tmp_path, counted, clock)
    monkeypatch.setitem(index_module._INDEXES, "this program", writer)
    try:
        assert _found(writer, library, first) == ["Deep.m3u8"]
        assert _found(other, library, second) == []
        clock.advance(3600)
        assert _found(other, library, first) == ["Deep.m3u8"]

        _put(playlist, "../Artist 3/Album 0/New Song.mp3")
        playlist_written(playlist)
        kept = dict(index_module._WRITTEN)
        index_module._WRITTEN.clear()  # another program knows only the cache file
        assert _found(other, library, second) == ["Deep.m3u8"]
        assert _found(other, library, first) == []
        index_module._WRITTEN.update(kept)
        assert _found(writer, library, second) == ["Deep.m3u8"]
        assert index_module._WRITTEN == {}

        counted.clear()
        assert _found(writer, library, second) == ["Deep.m3u8"]
        assert folder_key(str(playlist)) not in {folder_key(path) for path in counted.stats}
    finally:
        writer.close()
        other.close()
        index_module._WRITTEN.clear()


def test_a_written_playlist_of_a_folder_that_is_away_is_not_asked_for(tmp_path: Path) -> None:
    library, first = _library(tmp_path)
    away = tmp_path / "Away" / "Deep.m3u8"
    away.parent.mkdir()
    _put(away, "../Library/Artist 1/Album 2/Old Song.mp3")
    counted = _Counted()
    index = _index(tmp_path, counted, _Clock())
    try:
        both = (ScanRoot(library), ScanRoot(away.parent))
        assert [*index.search(both, {first: None}, problems=[], targeted=True)]
        playlist_written(away)
        counted.clear()
        assert _found(index, library, first) == []
        assert str(away) not in counted.stats
        assert [*index.search(both, {first: None}, problems=[], targeted=True)]
        assert str(away) in counted.stats and index_module._WRITTEN == {}
    finally:
        index.close()
        index_module._WRITTEN.clear()


def test_a_playlist_written_while_a_check_runs_is_read_again_by_the_next_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    library, first = _library(tmp_path)
    second = library / "Artist 3" / "Album 0" / "New Song.mp3"
    playlist = library / "Artist 0" / "Deep.m3u8"
    _put(playlist, "../Artist 1/Album 2/Old Song.mp3")
    index = _index(tmp_path, _Counted(), _Clock())
    monkeypatch.setitem(index_module._INDEXES, "this program", index)
    read = index._reader

    def written_after_it_was_read(path: str) -> Any:
        keys = read(path)
        _put(playlist, "../Artist 3/Album 0/New Song.mp3")
        playlist_written(playlist)
        return keys

    try:
        assert _found(index, library, first) == ["Deep.m3u8"]
        playlist_written(playlist)
        index._reader = written_after_it_was_read
        assert _found(index, library, first) == ["Deep.m3u8"]
        index._reader = read
        assert _found(index, library, second) == ["Deep.m3u8"]
        assert index_module._WRITTEN == {} and index._store is not None
        assert index._store.written() == {}
    finally:
        index.close()
        index_module._WRITTEN.clear()
