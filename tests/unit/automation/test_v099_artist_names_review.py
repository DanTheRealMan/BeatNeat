"""0.9.9: what Library > Artist names says and does when part of a run can't go as planned:
an Undo that stops half-way, playlists that can't be looked at, one locked playlist, a song in
many playlists, and playlists in an older encoding. Synthetic songs, names and playlists only.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from tests.unit.automation import test_v099_artist_names_playlists as base
from tests.unit.automation.test_v099_artist_names_playlists import Library

import beatneat.automation.artist_name_operations as operations
from beatneat.application import playlist_file_transactions
from beatneat.application.metadata_mutation import MetadataMutationError
from beatneat.application.playlist_file_updates import PlaylistEdit, plan_playlist_contents
from beatneat.application.plex_nfo_planning import read_sidecar_file
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.db.bulk_write_runs import BulkWriteRuns
from beatneat.db.repositories import RootRepository
from beatneat.domain.scope import ScanRoot
from beatneat.ui.playlist_file_confirmation import playlist_change_rows
from beatneat.ui.tool_catalog import ArtistNamesTool

make = base.make
_fresh = base._fresh


# -- an Undo that stops half-way ------------------------------------------------------------


def test_an_undo_that_stops_half_way_says_so_and_a_later_one_goes_on(
    make: Callable[..., Library], monkeypatch: pytest.MonkeyPatch
) -> None:
    """As the window writes it: no stop hook, and the run still needs several transactions."""

    monkeypatch.setattr(operations, "CHUNK_SIZE", 2)
    library = make(6)
    mix = library.playlist("Mix.m3u8", library.old)
    first = library.playlist("First.m3u8", library.old[:1])
    library.check()
    before = {path: path.read_bytes() for path in (mix, first)}
    result = library.write(library.preview(), is_cancelled=lambda: False)
    assert [chunk["file_count"] for chunk in result["chunks"]] == [2, 2, 2]
    # 0.9.10: an edited playlist stays, and its songs go back. An edited song still stays.
    written = library.new[0].read_bytes()
    library.new[0].write_bytes(written + b"mine")

    tool, service = ArtistNamesTool(), library.service
    outcome = tool.undo(service, result["operation_id"])
    assert outcome.keep_undo
    assert outcome.message.startswith("Undo restored 4 files. 2 files stay as they are now")
    assert library.new[0].name in outcome.message
    assert [line for line in outcome.lines if "not restored" in line] == [
        f"  not restored: {song}" for song in library.new[:2]
    ]
    assert [song.is_file() for song in library.new] == [True, True, False, False, False, False]
    assert library.right(mix) and library.right(first)

    undo = service.artist_name_journal(limit=1, kinds=["unify_undo"])["items"][0]
    assert undo["state"] == "COMPLETED"
    assert "2 files stay as the unification left them" in undo["message"]
    # The names of the songs that stay are still remembered.
    recorded = result["authority_recorded"]
    assert recorded and undo["details"]["authority_forgotten"] == 0

    # The song is still edited: the next Undo refuses with that reason, and changes nothing.
    with pytest.raises(Exception, match=re.escape(library.new[0].name)):
        library.undo(result)
    assert library.right(mix)

    library.new[0].write_bytes(written)
    rest = library.undo(result)
    assert rest["status"] == "completed" and rest["restored_count"] == 2
    assert rest["files_not_undone"] == [] and rest["authority_forgotten"] == recorded
    assert {path: path.read_bytes() for path in before} == before
    assert all(song.is_file() for song in library.old)
    with pytest.raises(ValueError, match="already undone"):
        library.undo(result)


def test_the_result_of_a_partial_undo_names_the_files_that_stay(
    make: Callable[..., Library], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(operations, "CHUNK_SIZE", 2)
    library = make(4)
    library.check()
    result = library.write(library.preview(), is_cancelled=lambda: False)
    library.new[0].write_bytes(library.new[0].read_bytes() + b"mine")

    undone = library.undo(result)
    assert undone["status"] == "partial" and library.new[0].name in undone["refusal"]
    assert undone["files_not_undone"] == [
        {"path": str(new), "original_path": str(old)}
        for new, old in zip(library.new[:2], library.old[:2], strict=True)
    ]
    assert undone["files_not_undone_count"] == 2
    assert undone["chunks_not_undone"] == [result["chunks"][0]["bulk_operation_id"]]


def test_a_run_whose_chunks_were_undone_one_by_one_still_forgets_its_names(
    make: Callable[..., Library], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(operations, "CHUNK_SIZE", 2)
    library = make(4)
    library.check()
    result = library.write(library.preview(), is_cancelled=lambda: False)
    for chunk in result["chunks"]:
        library.service.undo_bulk_review_apply(chunk["bulk_operation_id"])
    undone = library.undo(result)
    assert undone["restored_count"] == 0
    assert undone["authority_forgotten"] == result["authority_recorded"] > 0
    with pytest.raises(ValueError, match="already undone"):
        library.undo(result)


# -- playlists that can't be looked at ------------------------------------------------------


def test_playlists_in_a_folder_that_is_not_available_are_named(
    make: Callable[..., Library], tmp_path: Path
) -> None:
    library = make(2)
    other = tmp_path / "Other"
    other.mkdir()
    library.service.add_root(other)
    away = other / "Away.m3u8"
    away.write_text("".join(f"{song}\n" for song in library.old), encoding="utf-8")
    library.service.scan(roots=[library.root, other])

    def available(value: bool) -> None:
        with library.service.session_factory.begin() as session:
            RootRepository(session).upsert_root(ScanRoot(other, True), available=value)

    online = library.preview()
    assert online["playlist_line_count"] == 2 and "playlist_warning" not in online
    available(False)
    offline = library.preview()
    assert offline["playlist_line_count"] == 0
    assert offline["playlists_not_updated"] == [str(away)]
    assert "Away.m3u8 (Its library folder is not available now)" in offline["playlist_warning"]
    assert offline["confirmation_id"] != online["confirmation_id"]

    # The folder came back after the preview: the confirmation doesn't cover its lines.
    available(True)
    with pytest.raises(ValueError):
        library.write(offline)
    assert all(song.is_file() for song in library.old)
    available(False)
    assert library.write(library.preview())["file_count"] == 2


def test_a_playlist_that_was_moved_since_the_last_check_is_named(
    make: Callable[..., Library],
) -> None:
    library = make(2)
    mix = library.playlist("Mix.m3u8", library.old)
    library.check()
    (library.root / "Other lists").mkdir()
    moved = mix.rename(library.root / "Other lists" / "Moved.m3u8")
    preview = library.preview()
    assert preview["playlist_changes"] == [] and preview["playlists_not_updated"] == [str(mix)]
    assert "Mix.m3u8 (It is not where the last playlist check" in preview["playlist_warning"]
    assert library.write(preview)["file_count"] == 2
    library.check()  # its lines name the old places: Playlists to catch up has it
    listed: Any = library.service.invoke("library.playlists.catch_up.list", {})
    assert [item["path"] for item in listed["playlists"]] == [str(moved)]


def test_a_playlist_of_a_folder_that_left_the_library_is_named(
    make: Callable[..., Library], tmp_path: Path
) -> None:
    library = make(1)
    other = tmp_path / "Other"
    other.mkdir()
    library.service.add_root(other)
    left = other / "Left.m3u8"
    left.write_text(f"{library.old[0]}\n", encoding="utf-8")
    library.service.scan(roots=[library.root, other])
    library.service.remove_root(other)
    preview = library.preview()
    assert preview["playlists_not_updated"] == [str(left)]
    assert "no longer in the library" in preview["playlist_warning"]


# -- one playlist that can't be changed -----------------------------------------------------


@pytest.mark.parametrize("step", ["prepare", "publish"])
def test_a_locked_playlist_leaves_out_only_the_songs_it_names(
    make: Callable[..., Library], monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    library = make(9)
    locked = library.playlist("Locked.m3u8", library.old[:2])
    everything = library.playlist("Everything.m3u8", library.old[1:])
    library.check()
    preview = library.preview()
    before = locked.read_bytes()
    name = {"prepare": "require_playlist_original", "publish": "_retire"}[step]
    whole: Any = getattr(playlist_file_transactions, name)

    def in_use(subject: Any, *args: Any) -> Any:
        path = subject.path if step == "prepare" else subject.identity.path
        if path == locked:
            raise PermissionError(13, "Permission denied", str(path))
        return whole(subject, *args)

    monkeypatch.setattr(playlist_file_transactions, name, in_use)
    result = library.write(preview)
    assert result["status"] == "partial" and result["file_count"] == 7
    failed = {item["path"]: item["message"] for item in result["failed_files"]}
    assert set(failed) == {str(song) for song in library.old[:2]}
    assert all('playlist "Locked.m3u8"' in message for message in failed.values())
    assert not any("Everything" in message for message in failed.values())
    assert locked.read_bytes() == before and library.right(locked)
    assert library.right(everything)
    assert library.lines(everything) == [
        library.line(song) for song in (library.old[1], *library.new[2:])
    ]


# -- a change the program didn't get to record ------------------------------------------------


def test_an_undo_before_a_newer_unrecorded_change_says_which_one_goes_first(
    make: Callable[..., Library], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(operations, "CHUNK_SIZE", 2)
    library = make(4)
    mix = library.playlist("Mix.m3u8", library.old)
    before = mix.read_bytes()
    library.check()
    record = BulkWriteRuns.record

    def ends_before_the_second(self: BulkWriteRuns, **values: Any) -> None:
        if values["position"] == 1:
            raise base.Crash
        record(self, **values)

    with monkeypatch.context() as scoped:
        scoped.setattr(BulkWriteRuns, "record", ends_before_the_second)
        with pytest.raises(base.Crash):
            library.write(library.preview(), is_cancelled=lambda: False)
    recover_media_transactions(library.service.session_factory)
    assert library.right(mix) and all(song.is_file() for song in library.new)
    with library.service.session_factory() as session:
        chunks = list(
            session.scalars(
                text(
                    "SELECT operation_id FROM bulk_file_transaction_events "
                    "WHERE event_type = 'COMMITTED' ORDER BY sequence"
                )
            )
        )
    assert len(chunks) == 2
    with pytest.raises(MetadataMutationError, match=r"Undo the newer change .* first.*Mix\.m3u8"):
        library.service.undo_bulk_review_apply(chunks[0])
    assert library.right(mix)
    for chunk in reversed(chunks):
        library.service.undo_bulk_review_apply(chunk)
        assert library.right(mix)
    assert mix.read_bytes() == before


# -- an M3U file whose encoding only its letters show -------------------------------------------


@pytest.mark.parametrize("order", [(0, 1, 2), (2, 1, 0), (1, 0, 2)])
def test_a_playlist_keeps_its_encoding_when_its_last_special_letter_goes(
    make: Callable[..., Library], monkeypatch: pytest.MonkeyPatch, order: tuple[int, ...]
) -> None:
    """UTF-8 without a mark: only the look-alike slash in the songs' old names shows it. The
    first transaction takes the last one away."""

    monkeypatch.setattr(operations, "CHUNK_SIZE", 2)
    library = make(2)
    plain = [
        library._song(f"Band/Plain {number}.mp3", f"Song 10{number}", base.LOOKALIKE)
        for number in range(1, 5)
    ]
    mix = library.playlist("Mix.m3u", [*library.old, *plain])
    before = mix.read_bytes()
    assert not before.isascii()
    library.check()
    result = library.write(library.preview(), is_cancelled=lambda: False)
    assert result["status"] == "completed" and result["file_count"] == 6, result["failed_files"]
    assert mix.read_bytes().isascii() and library.right(mix)

    chunks = [chunk["bulk_operation_id"] for chunk in result["chunks"]]
    for position in order:
        library.service.undo_bulk_review_apply(chunks[position])
        assert library.right(mix)
    assert mix.read_bytes() == before


@pytest.mark.skipif(os.name != "nt", reason="only Windows writes an accent into a plain M3U file")
def test_a_playlist_without_special_letters_keeps_its_encoding_too(
    make: Callable[..., Library], monkeypatch: pytest.MonkeyPatch
) -> None:
    """New names with an accent: the file is read as the computer's own encoding before and
    after."""

    monkeypatch.setattr(operations, "CHUNK_SIZE", 2)
    monkeypatch.setattr("locale.getencoding", lambda: "cp1252")
    library = make(1)
    songs = [
        library._song(f"Band/Plain {number}.mp3", f"Se\u00f1or {number}", base.LOOKALIKE)
        for number in range(1, 6)
    ]
    mix = library.playlist("Mix.m3u", songs)
    before = mix.read_bytes()
    assert before.isascii()
    library.check()
    result = library.write(library.preview(), is_cancelled=lambda: False)
    assert result["status"] == "completed", result["failed_files"]
    assert "Se\u00f1or 4.mp3".encode("cp1252") in mix.read_bytes()
    chunks = [chunk["bulk_operation_id"] for chunk in result["chunks"]]
    assert len(chunks) == 3
    for chunk in chunks:
        library.service.undo_bulk_review_apply(chunk)
    assert mix.read_bytes() == before


def test_a_playlist_whose_new_names_would_read_as_others_is_named_and_stays(
    make: Callable[..., Library], monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.9.11: in this computer's encoding the bytes of the new name are right UTF-8, and every
    program would read them as another name."""

    monkeypatch.setattr("locale.getencoding", lambda: "cp1252")
    library = make(1)
    song = library._song("Band/Plain.mp3", "Se\u00c3\u00b1or", base.LOOKALIKE)
    lists = [library.playlist(name, [song]) for name in ("Mix.m3u", "Mix.m3u8")]
    before = lists[0].read_bytes()
    library.check()
    preview = library.preview()
    [problem] = preview["playlist_problems"]
    assert problem["path"] == str(lists[0])
    if os.name == "nt":  # elsewhere a plain file takes no such letter at all
        assert "Save it as M3U8 first." in problem["reason"]
    result = library.write(preview, is_cancelled=lambda: False)
    assert result["status"] == "completed", result["failed_files"]
    assert lists[0].read_bytes() == before and library.right(lists[1])


def test_the_journal_keeps_the_encoding_only_where_it_is_needed(tmp_path: Path) -> None:
    song, target = tmp_path / "Old.mp3", tmp_path / "New.mp3"
    path = tmp_path / "Mix.m3u"
    path.write_bytes(b"Old.mp3\n")
    snapshot, data = read_sidecar_file(path, maximum_bytes=100)
    base_content = (snapshot.identity.size_bytes, snapshot.identity.sha256_hex)

    def plan(**options: Any) -> PlaylistEdit:
        edit = plan_playlist_contents(
            tmp_path, snapshot, data, {song: target}, form=None, **options
        )
        assert edit is not None and PlaylistEdit.from_document(edit.document()) == edit
        return edit

    assert "encoding" not in plan().document()
    assert "encoding" not in plan(shared_base=base_content).document()
    kept = plan(shared_base=base_content, encoding="utf-8")
    assert kept.document()["encoding"] == "utf-8"
    for wrong in ("no-such-encoding", "utf-16-le", "../x", ""):
        with pytest.raises(ValueError):
            PlaylistEdit.from_document({**kept.document(), "encoding": wrong})
    with pytest.raises(ValueError):  # a playlist that no other transaction changes
        plan(encoding="utf-8")


# -- a song in many playlists, and many lines ---------------------------------------------------


def test_a_song_in_twelve_playlists_still_gets_its_new_name(make: Callable[..., Library]) -> None:
    """The guide and the API text name about 17. Longer paths leave room for fewer (14 with a song
    path of 213 characters), and a parallel run's temporary folder is long."""

    library = make(2, folder="Some Artist Name/1987 - Some Album Title (Remastered)")
    lists = [
        library.playlist(f"My favourite songs number {number:02}.m3u8", library.old[:1])
        for number in range(12)
    ]
    library.check()
    preview = library.preview()
    assert preview["rename_count"] == 2 and preview["playlist_line_count"] == 12
    assert library.write(preview)["file_count"] == 2
    assert all(map(library.right, lists))


def test_the_confirmation_says_how_many_lines_it_does_not_list(
    make: Callable[..., Library], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(operations, "MAX_LISTED_PLAYLIST_LINES", 5)
    library = make(4)
    for name in ("A.m3u8", "B.m3u8", "C.m3u8"):
        library.playlist(name, library.old)
    library.check()
    preview = library.preview()
    assert preview["playlist_line_count"] == 12
    rows = playlist_change_rows(preview)
    assert [(row.track, row.field, row.before) for row in rows[4:]] == [
        ("B.m3u8", "Playlist line 2", library.line(library.old[0])),
        ("B.m3u8", "Playlist lines", "and 3 more lines"),
        ("C.m3u8", "Playlist lines", "4 lines"),
    ]
    listed = sum(row.field.startswith("Playlist line ") for row in rows)
    assert listed == 5 and len(rows) == 7
