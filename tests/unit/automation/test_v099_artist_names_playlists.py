"""0.9.9: Library > Artist names keeps the lines of local playlists (M3U, M3U8) right.

The preview names the playlists and the lines it changes, from the last playlist check and
without listing a folder. The write changes only the lines of songs it renames, in each
transaction of the run, and an Undo puts back only its own lines. Synthetic songs, names and
playlists only.
"""

from __future__ import annotations

import json
import threading
import time
from codecs import BOM_UTF8, BOM_UTF16_LE
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.unit.automation.test_kodi_playlist_files import _kodi_playlist, _use_kodi
from tests.unit.automation.test_kodi_playlist_files import _line as _kodi_line
from tests.unit.automation.test_v0746_artist_names import write_mp3

import beatneat.application.metadata_mutation as metadata_mutation
import beatneat.automation.artist_name_operations as operations
from beatneat.application import playlist_file_transactions, playlist_file_updates
from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.application.mutation_plan import deserialize_mutation_manifest
from beatneat.application.playlist_index import PlaylistIndex, playlist_index_for
from beatneat.application.run_playlists import RunPlaylists
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.audio.id3_writer import CodecMismatchError
from beatneat.audio.media import inspect_media
from beatneat.automation.artist_name_operations import (
    ArtistNameOperations,
    invalidate_artist_name_model_cache,
)
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.bulk_write_runs import BulkWriteRuns
from beatneat.db.file_transaction_repository import FileTransactionEventStore

LOOKALIKE = "North\u2044South"
BAND = "k:northsouth"


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    invalidate_artist_name_model_cache()
    monkeypatch.setattr(ArtistNameOperations, "verify_delays_seconds", (0.0, 0.0))


class Library:
    """Songs of one band whose name is written with a look-alike slash, and their playlists."""

    def __init__(self, base: Path, songs: int, folder: str = "Band") -> None:
        self.root = base / "Music"
        self.backups = base / "backups"
        self.lists = self.root / "Lists"
        self.lists.mkdir(parents=True)
        self.backups.mkdir()
        self.old = [
            self._song(
                f"{folder}/{LOOKALIKE} - Song {number:03}.mp3", f"Song {number:03}", LOOKALIKE
            )
            for number in range(1, songs + 1)
        ]
        self.new = [
            path.with_name(path.name.replace(LOOKALIKE, "North_South")) for path in self.old
        ]
        self.other = self._song("Else/Pale Lantern - Calm.mp3", "Calm", "Pale Lantern")
        self.service = AutomationService.open(AppPaths.from_base(base / "app"))
        self.service.add_root(self.root)
        self.service.update_settings(
            {
                "backup_directory": str(self.backups),
                "path_update_mode": "standardized",
                "naming_template": "{artist} - {title}.mp3",
            }
        )

    def _song(self, relative: str, title: str, artist: str) -> Path:
        return write_mp3(
            self.root / relative, title=title, artist=artist, album_artist=artist, album="Tides"
        )

    def playlist(
        self,
        name: str,
        songs: list[Path],
        *,
        bom: bytes = b"",
        encoding: str = "utf-8",
        ending: str = "\n",
    ) -> Path:
        path = self.lists / name
        lines = ["#EXTM3U", *(self.line(song) for song in songs), "# the end"]
        path.write_bytes(bom + "".join(line + ending for line in lines).encode(encoding))
        return path

    def line(self, song: Path) -> str:
        return f"../{song.relative_to(self.root).as_posix()}"

    def check(self) -> None:
        self.service.scan(roots=[self.root])

    def preview(self) -> dict[str, Any]:
        return self.service.preview_artist_name_unify(identity_ids=[BAND])

    def write(self, preview: dict[str, Any], **options: Any) -> dict[str, Any]:
        return self.service.execute_artist_name_unify(
            confirmation_id=preview["confirmation_id"], identity_ids=[BAND], **options
        )

    def undo(self, result: dict[str, Any]) -> dict[str, Any]:
        return self.service.undo_artist_name_unify(result["operation_id"])

    def lines(self, playlist: Path) -> list[str]:
        text = playlist.read_text(encoding="utf-8")
        return [line for line in text.splitlines() if not line.startswith("#")]

    def right(self, playlist: Path) -> bool:
        """Every line of the playlist names a file that is there."""

        return all((playlist.parent / line).resolve().is_file() for line in self.lines(playlist))


@pytest.fixture
def make(tmp_path: Path) -> Iterator[Callable[..., Library]]:
    opened: list[Library] = []

    def build(songs: int = 3, **options: Any) -> Library:
        library = Library(tmp_path, songs, **options)
        opened.append(library)
        return library

    yield build
    for library in opened:
        library.service.close()


def _stop_after(chunks: int) -> Callable[[], bool]:
    asked = iter(range(1_000))
    return lambda: next(asked) >= chunks


def test_the_preview_names_the_lines_and_the_write_changes_them(
    make: Callable[..., Library], monkeypatch: pytest.MonkeyPatch
) -> None:
    library = make()
    mix = library.playlist("Mix.m3u8", [library.old[0], library.other, library.old[2]])
    calm = library.playlist("Calm.m3u8", [library.other])
    before = {path: path.read_bytes() for path in (mix, calm)}
    library.check()

    def no_walk(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("the preview listed the library's folders")

    monkeypatch.setattr(playlist_file_updates, "plan_playlist_review", no_walk)
    monkeypatch.setattr(PlaylistIndex, "search", no_walk)
    preview = library.preview()

    assert preview["rename_count"] == 3 and preview["playlists_checked"]
    assert preview["playlist_changes"] == [
        {
            "path": str(mix),
            "line_count": 2,
            "lines": [
                {
                    "line": number,
                    "before": library.line(library.old[song]),
                    "after": library.line(library.new[song]),
                }
                for number, song in ((2, 0), (4, 2))
            ],
        }
    ]
    assert preview["playlist_count"] == 1 and preview["playlist_line_count"] == 2
    assert "playlist_warning" not in preview and preview["playlists_not_updated"] == []
    assert {path: path.read_bytes() for path in before} == before

    result = library.write(preview)
    assert result["status"] == "completed" and result["file_count"] == 3
    assert result["playlists_updated"] == [str(mix)]
    assert library.lines(mix) == [
        library.line(song) for song in (library.new[0], library.other, library.new[2])
    ]
    assert library.right(mix) and calm.read_bytes() == before[calm]

    undone = library.undo(result)
    assert undone["restored_count"] == 3
    assert {path: path.read_bytes() for path in before} == before and library.right(mix)


@pytest.mark.parametrize("order", [(0, 1, 2), (1, 2, 0), (2, 1, 0)])
def test_a_stopped_run_leaves_right_playlists_and_each_undo_puts_back_its_own_lines(
    make: Callable[..., Library], monkeypatch: pytest.MonkeyPatch, order: tuple[int, ...]
) -> None:
    monkeypatch.setattr(operations, "CHUNK_SIZE", 2)
    library = make(8)
    mix = library.playlist("Mix.m3u8", [*library.old, library.other, library.old[0]])
    before = mix.read_bytes()
    library.check()
    preview = library.preview()
    result = library.write(preview, is_cancelled=_stop_after(3))

    assert result["cancelled"] and result["file_count"] == 6
    assert [chunk["file_count"] for chunk in result["chunks"]] == [2, 2, 2]
    here = [*library.new[:6], *library.old[6:]]
    assert library.lines(mix) == [
        library.line(song) for song in (*here, library.other, library.new[0])
    ]
    assert library.right(mix)

    chunks = [str(chunk["bulk_operation_id"]) for chunk in result["chunks"]]
    for position in order:
        library.service.undo_bulk_review_apply(chunks[position])
        for index in (2 * position, 2 * position + 1):
            here[index] = library.old[index]
        assert library.lines(mix) == [
            library.line(song) for song in (*here, library.other, here[0])
        ]
        assert library.right(mix)
    assert mix.read_bytes() == before


@pytest.mark.parametrize(
    ("name", "bom", "encoding", "ending"),
    [
        ("Mix.m3u", BOM_UTF16_LE, "utf-16-le", "\r\n"),
        ("Mix.m3u", BOM_UTF8, "utf-8", "\r"),
        ("Mix.m3u8", b"", "utf-8", "\r\n"),
    ],
)
def test_every_other_byte_of_a_playlist_stays(
    make: Callable[..., Library], name: str, bom: bytes, encoding: str, ending: str
) -> None:
    library = make(2)
    mix = library.playlist(
        name, [*library.old, library.other], bom=bom, encoding=encoding, ending=ending
    )
    before = mix.read_bytes()
    library.check()
    result = library.write(library.preview())
    old, new = (text.encode(encoding) for text in (LOOKALIKE, "North_South"))
    assert before.count(old) == 2 and mix.read_bytes() == before.replace(old, new)
    library.undo(result)
    assert mix.read_bytes() == before


def test_a_playlist_edited_after_the_preview_stops_the_write(make: Callable[..., Library]) -> None:
    library = make(2)
    mix = library.playlist("Mix.m3u8", library.old)
    library.check()
    preview = library.preview()
    edited = mix.read_bytes() + b"# added by hand\n"
    mix.write_bytes(edited)
    with pytest.raises(ValueError, match="a local playlist"):
        library.write(preview)
    assert mix.read_bytes() == edited and all(song.is_file() for song in library.old)
    # The next preview reads the playlist again.
    assert library.write(library.preview())["playlists_updated"] == [str(mix)]
    assert mix.read_bytes().endswith(b"# added by hand\n") and library.right(mix)


def test_a_playlist_edited_during_the_run_keeps_its_songs_where_they_are(
    make: Callable[..., Library], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(operations, "CHUNK_SIZE", 2)
    library = make(6)
    mix = library.playlist("Mix.m3u8", library.old[:3])
    late = library.playlist("Late.m3u8", library.old[4:])
    library.check()
    preview = library.preview()
    asked = iter(range(100))
    edited: list[bytes] = []

    def edit_between_chunks() -> bool:
        if next(asked) == 1:
            mix.write_bytes(mix.read_bytes().replace(b"# the end", b"# mine"))
            edited.append(mix.read_bytes())
        return False

    result = library.write(preview, is_cancelled=edit_between_chunks)
    # Song 3 is the only one left in the edited playlist; song 4 is in none.
    (failed,) = result["failed_files"]
    assert failed["path"] == str(library.old[2]) and failed["reason"] == "playlist_changed"
    assert "Mix.m3u8" in failed["message"] and "Preview again" in failed["message"]
    assert result["status"] == "partial" and result["file_count"] == 5
    assert library.old[2].is_file() and mix.read_bytes() == edited[0]
    assert library.right(mix) and library.right(late)
    assert result["playlists_updated"] == [str(late), str(mix)]


def test_a_song_that_fails_keeps_its_line(
    make: Callable[..., Library], monkeypatch: pytest.MonkeyPatch
) -> None:
    library = make(4)
    mix = library.playlist("Mix.m3u8", library.old)
    before = mix.read_bytes()
    library.check()
    preview = library.preview()
    stage = metadata_mutation.stage_id3_copy

    def refuse_one(source: Any, destination: Any, values: Any, **kwargs: Any) -> Path:
        if values.title == "Song 004":
            raise CodecMismatchError("The source is not a verified MPEG Layer III stream.")
        return stage(source, destination, values, **kwargs)

    monkeypatch.setattr(metadata_mutation, "stage_id3_copy", refuse_one)
    result = library.write(preview)
    assert result["status"] == "partial" and result["file_count"] == 3
    assert library.lines(mix) == [library.line(song) for song in (*library.new[:3], library.old[3])]
    assert library.right(mix)
    library.undo(result)
    assert mix.read_bytes() == before


def test_a_playlist_that_cannot_be_written_leaves_out_only_the_songs_it_names(
    make: Callable[..., Library], monkeypatch: pytest.MonkeyPatch
) -> None:
    library = make(9)
    locked = library.playlist("Locked.m3u8", library.old[:7])
    mix = library.playlist("Mix.m3u8", [library.old[0], *library.old[7:]])
    before = locked.read_bytes()
    library.check()
    preview = library.preview()
    publish = playlist_file_transactions.publish_playlist_swap

    def refuse(swap: Any, operation_id: str) -> None:
        if swap.edit.path == locked:
            raise MetadataMutationError("The playlist is in use.")
        publish(swap, operation_id)

    monkeypatch.setattr(playlist_file_transactions, "publish_playlist_swap", refuse)
    result = library.write(preview)
    assert result["status"] == "partial" and result["file_count"] == 2
    assert {item["path"] for item in result["failed_files"]} == {
        str(song) for song in library.old[:7]
    }
    assert locked.read_bytes() == before and all(song.is_file() for song in library.old[:7])
    assert library.lines(mix) == [library.line(song) for song in (library.old[0], *library.new[7:])]


@pytest.mark.parametrize("named", [True, False])
def test_the_undo_keeps_an_outside_edit_of_a_playlist(
    make: Callable[..., Library], monkeypatch: pytest.MonkeyPatch, named: bool
) -> None:
    """0.9.10: it puts back its own lines there. One without any of them stays, and is named."""

    monkeypatch.setattr(operations, "CHUNK_SIZE", 2)
    library = make(4)
    mix = library.playlist("Mix.m3u8", library.old)
    other = library.playlist("Other.m3u8", library.old)
    before = other.read_bytes()
    library.check()
    result = library.write(library.preview(), is_cancelled=lambda: False)
    edited = mix.read_bytes().replace(b"# the end", b"# mine")
    if not named:
        edited = b"#EXTM3U\nAnother.mp3\n"
    mix.write_bytes(edited)
    undone = library.undo(result)
    assert undone["restored_count"] == 4 and undone["status"] == "completed"
    assert all(song.is_file() for song in library.old)
    assert other.read_bytes() == before
    if named:
        assert mix.read_bytes() == before.replace(b"# the end", b"# mine") != before
        (left,) = undone["playlists_left"]
        assert (left["path"], left["code"]) == (str(mix), "playlist_own_lines")
        return
    assert mix.read_bytes() == edited
    # Every part of the run leaves it. The result names it once.
    assert [each["path"] for each in undone["playlists_left"]] == [str(mix)]
    undo = library.service.artist_name_journal(limit=1, kinds=["unify_undo"])["items"][0]
    assert "Mix.m3u8" in undo["message"]


class Crash(BaseException):
    """The program ends."""


def _undo_and_crash(
    library: Library, monkeypatch: pytest.MonkeyPatch, cut: str, undo: Callable[[], object]
) -> None:
    """The program ends in the middle of ``undo``: with the new playlist only prepared, with the
    old one taken away, with the new one in place, or with the song's new name gone too."""

    module: Any = playlist_file_transactions
    name = {
        "staged": "prepare_review_playlist_swaps",
        "taken_away": "_publish_and_verify",
        "published": "publish_playlist_swap",
        "song_gone": "append",
    }[cut]
    if cut == "song_gone":
        module = FileTransactionEventStore
    whole = getattr(module, name)

    def then_crash(*args: Any, **kwargs: Any) -> Any:
        if cut == "taken_away":
            raise Crash
        if cut == "song_gone":
            if kwargs["event_type"] == "FILESYSTEM_COMMITTED":
                raise Crash
            return whole(*args, **kwargs)
        whole(*args, **kwargs)
        raise Crash

    with monkeypatch.context() as scoped:
        scoped.setattr(module, name, then_crash)
        with pytest.raises(Crash):
            undo()
    recover_media_transactions(library.service.session_factory)
    assert not library.service.recovery_attention()["items"]


@pytest.mark.parametrize("cut", ["staged", "taken_away", "published", "song_gone"])
def test_an_interrupted_undo_of_shared_lines_is_finished_at_the_next_start(
    make: Callable[..., Library], monkeypatch: pytest.MonkeyPatch, cut: str
) -> None:
    monkeypatch.setattr(operations, "CHUNK_SIZE", 2)
    library = make(4)
    mix = library.playlist("Mix.m3u8", library.old)
    library.check()
    result = library.write(library.preview(), is_cancelled=lambda: False)
    first = str(result["chunks"][0]["bulk_operation_id"])
    _undo_and_crash(
        library, monkeypatch, cut, lambda: library.service.undo_bulk_review_apply(first)
    )
    assert library.lines(mix) == [
        library.line(song) for song in (*library.old[:2], *library.new[2:])
    ]
    assert library.right(mix)
    assert [path.name for path in library.lists.iterdir()] == ["Mix.m3u8"]


@pytest.mark.parametrize("cut", ["staged", "taken_away", "published", "song_gone"])
def test_an_interrupted_undo_of_one_song_leaves_a_right_playlist(
    make: Callable[..., Library], monkeypatch: pytest.MonkeyPatch, cut: str
) -> None:
    monkeypatch.setattr(operations, "CHUNK_SIZE", 2)
    library = make(3)
    mix = library.playlist("Mix.m3u8", library.old)
    before = mix.read_bytes()
    library.check()
    result = library.write(library.preview(), is_cancelled=lambda: False)
    pair, alone = result["chunks"]
    assert alone["bulk_operation_id"] is None
    library.service.undo_bulk_review_apply(str(pair["bulk_operation_id"]))
    song = result["file_operation_ids"][2]
    _undo_and_crash(library, monkeypatch, cut, lambda: library.service.undo_review_apply(song))
    assert library.right(mix)
    if library.new[2].is_file():  # the interrupted Undo was put back; it works again
        library.service.undo_review_apply(song)
    assert mix.read_bytes() == before and library.old[2].is_file()
    assert [path.name for path in library.lists.iterdir()] == ["Mix.m3u8"]


def test_a_large_playlist_is_written_in_transactions_that_fit_the_journal(
    make: Callable[..., Library], monkeypatch: pytest.MonkeyPatch
) -> None:
    """No stop hook: the run still needs more than one transaction. The estimate that splits it
    is never below what the journal then holds."""

    library = make(90, folder="Größe/Ein sehr langer Name für den Ordner öäü ßßß")
    mix = library.playlist("Mix.m3u8", library.old)
    thirds = [library.playlist(f"Third {n}.m3u8", library.old[n::3]) for n in range(3)]
    before = {path: path.read_bytes() for path in (mix, *thirds)}
    library.check()
    groups: list[list[Any]] = []
    estimates: dict[Path, Any] = {}
    split = RunPlaylists.split

    def seen(self: RunPlaylists, files: Any, size: int) -> list[list[Any]]:
        chunks = split(self, files, size)
        groups.extend(chunks)
        for chunk in chunks:
            for index, song in enumerate(chunk):
                estimates[song.path] = self._journal(self._group(chunk[:index]), song)
        return chunks

    monkeypatch.setattr(RunPlaylists, "split", seen)
    result = library.write(library.preview())
    assert result["file_count"] == 90 and len(result["chunks"]) > 1
    assert [len(group) for group in groups] == [chunk["file_count"] for chunk in result["chunks"]]
    assert all(map(library.right, before))
    assert library.lines(mix)[89] == library.line(library.new[89])

    assert library.undo(result)["restored_count"] == 90
    store = FileTransactionEventStore(library.service.session_factory)
    runs = BulkWriteRuns(library.service.session_factory)
    checked = 0
    for chunk in result["chunks"]:
        for member in runs.member_operations([str(chunk["bulk_operation_id"])]):
            applied = store.load_transaction(member)
            manifest = deserialize_mutation_manifest(str(applied[-1].payload["manifest_document"]))
            if not manifest.playlist_edits:
                continue
            estimate = estimates[manifest.source.path]
            (undo,) = store.undo_heads(member)
            for event in (*applied, *store.load_transaction(undo.operation_id)):
                checked += 1
                assert len(json.dumps(event.payload["manifest_document"])) <= estimate.manifest
                assert len(json.dumps(event.payload)) <= estimate.manifest + estimate.event
    assert checked >= 2 * 3 * len(groups)
    assert {path: path.read_bytes() for path in before} == before


def test_the_tools_undo_also_puts_back_a_last_song_written_on_its_own(
    make: Callable[..., Library], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(operations, "CHUNK_SIZE", 2)
    library = make(3)
    mix = library.playlist("Mix.m3u8", library.old)
    before = mix.read_bytes()
    library.check()
    result = library.write(library.preview(), is_cancelled=lambda: False)
    assert [chunk["file_count"] for chunk in result["chunks"]] == [2, 1]
    undone = library.undo(result)
    assert undone["restored_count"] == 3 and undone["chunks_not_undone"] == []
    assert mix.read_bytes() == before and all(song.is_file() for song in library.old)


def test_a_change_to_a_playlist_keeps_its_backups(make: Callable[..., Library]) -> None:
    library = make(2)
    library.service.update_settings({"backup_strategy": "database_history"})
    mix = library.playlist("Mix.m3u8", library.old[:1])
    before = mix.read_bytes()
    library.check()
    result = library.write(library.preview())
    assert library.right(mix)
    assert library.undo(result)["restored_count"] == 2
    assert mix.read_bytes() == before


def test_kodis_playlists_follow_too(make: Callable[..., Library], tmp_path: Path) -> None:
    library = make(2)
    folder = tmp_path / "Kodi" / "playlists" / "music"
    folder.mkdir(parents=True)
    evening = folder / "Evening.m3u"
    before = _kodi_playlist(*(_kodi_line(library.root, song) for song in library.old)).encode()
    evening.write_bytes(before)
    _use_kodi(library.service, library.root, folder)
    library.check()
    # Kodi's folder is read without the playlist index.
    library.service.update_settings({"playlist_index_enabled": False})
    preview = library.preview()
    assert [item["path"] for item in preview["playlist_changes"]] == [str(evening)]
    result = library.write(preview)
    assert (
        evening.read_bytes()
        == _kodi_playlist(*(_kodi_line(library.root, song) for song in library.new)).encode()
    )
    library.undo(result)
    assert evening.read_bytes() == before


def test_a_playlist_that_cannot_be_changed_is_named_and_the_songs_are_still_written(
    make: Callable[..., Library],
) -> None:
    library = make(2)
    mix = library.playlist("Mix.m3u8", library.old)
    web = library.lists / "Web.m3u8"
    web.write_text(f"#EXTM3U\n{library.old[0].as_uri()}\n", encoding="utf-8")
    before = web.read_bytes()
    library.check()
    preview = library.preview()
    assert [item["path"] for item in preview["playlist_changes"]] == [str(mix)]
    assert preview["playlists_not_updated"] == [str(web)]
    assert "1 local playlist can't be updated" in preview["playlist_warning"]
    assert "Web.m3u8" in preview["playlist_warning"]
    result = library.write(preview)
    assert result["status"] == "completed" and library.right(mix) and web.read_bytes() == before


def test_a_song_in_too_many_playlists_keeps_its_name_and_gets_its_tags(
    make: Callable[..., Library],
) -> None:
    library = make(3)
    lists = [library.playlist(f"Mix {number:02}.m3u8", library.old[:2]) for number in range(66)]
    only = library.playlist("Only.m3u8", library.old[2:])
    before = {path: path.read_bytes() for path in (*lists, only)}
    library.check()
    preview = library.preview()
    assert preview["refused"] == [] and preview["rename_count"] == 1
    files = {item["path"]: item for item in preview["files"]}
    for song in library.old[:2]:
        assert files[str(song)]["name_kept_for_playlists"] == 66
        assert files[str(song)]["target_path"] == str(song)
    assert files[str(library.old[2])]["name_kept_for_playlists"] is None
    assert "2 songs get their new tags but not a new file name" in preview["playlist_warning"]
    assert f"{library.old[0].name} (66 playlists)" in preview["playlist_warning"]
    assert [item["path"] for item in preview["playlist_changes"]] == [str(only)]
    result = library.write(preview)
    assert result["file_count"] == 3 and library.right(only)
    assert {path: path.read_bytes() for path in lists} == {path: before[path] for path in lists}
    assert all(song.is_file() for song in library.old[:2])
    for song in (*library.old[:2], library.new[2]):
        assert inspect_media(song).metadata.artists == ("North/South",)
    assert library.undo(result)["restored_count"] == 3
    assert {path: path.read_bytes() for path in before} == before


def test_a_second_change_before_the_next_playlist_check_finds_the_playlists(
    make: Callable[..., Library],
) -> None:
    library = make(2)
    mix = library.playlist("Mix.m3u8", [*library.old, library.other])
    library.check()
    before = mix.read_bytes()
    first = library.write(library.preview())
    first_bytes = mix.read_bytes()
    # The playlist check still knows the names of before the first change.
    library.service.set_artist_name_override("North South", identity_id=BAND)
    second = library.preview()
    assert second["rename_count"] == 2 and second["playlist_line_count"] == 2
    result = library.write(second)
    assert library.right(mix) and "North South" in mix.read_text(encoding="utf-8")
    library.undo(result)
    assert mix.read_bytes() == first_bytes
    library.undo(first)
    assert mix.read_bytes() == before


def test_with_the_setting_off_the_preview_says_which_lines_stop_working(
    make: Callable[..., Library],
) -> None:
    library = make(2)
    mix = library.playlist("Mix.m3u8", library.old)
    before = mix.read_bytes()
    library.check()
    library.service.update_settings({"playlist_files_follow_changes": False})
    preview = library.preview()
    assert preview["playlist_changes"] == [] and not preview["playlists_checked"]
    assert preview["playlists_not_updated"] == [str(mix)]
    assert "1 local playlist names songs this moves: Mix.m3u8" in preview["playlist_warning"]
    assert "stop working" in preview["playlist_warning"]
    library.write(preview)
    assert mix.read_bytes() == before


def test_a_playlist_added_since_the_last_check_is_listed_after_the_next_one(
    make: Callable[..., Library],
) -> None:
    library = make(2)
    library.check()
    late = library.playlist("Late.m3u8", library.old)
    preview = library.preview()
    assert preview["playlist_changes"] == [] and "playlist_warning" not in preview
    library.write(preview)
    assert not library.right(late)
    library.check()
    listed = library.service.invoke("library.playlists.catch_up.list", {})
    assert str(late) in json.dumps(listed, ensure_ascii=False).replace("\\\\", "\\")


def test_a_confirmed_change_waits_for_a_running_playlist_check(
    make: Callable[..., Library], monkeypatch: pytest.MonkeyPatch
) -> None:
    library = make(2)
    mix = library.playlist("Mix.m3u8", library.old)
    library.check()
    preview = library.preview()
    index = playlist_index_for(library.service.session_factory)
    held = index._lock
    monkeypatch.setattr(operations, "PLAYLIST_WAIT_SECONDS", 0.05)
    with held:
        busy = library.preview()
        assert busy["playlist_warning"] == operations.PLAYLISTS_BUSY
        with pytest.raises(ValueError, match="A playlist check is running"):
            library.write(preview)
    assert all(song.is_file() for song in library.old)
    monkeypatch.setattr(operations, "PLAYLIST_WAIT_SECONDS", 30.0)
    held.acquire()

    def finish() -> None:
        # What a background check does: it steps aside once a write waits for the index.
        while not index.should_yield():
            time.sleep(0.01)
        held.release()

    check = threading.Thread(target=finish)
    check.start()
    try:
        assert library.write(preview)["playlists_updated"] == [str(mix)]
    finally:
        check.join(60)
    assert library.right(mix)
