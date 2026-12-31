"""0.9.10: a restored song has its line back in a playlist that BeatNeat changed again since, and
that change can still be undone. A song that one tool works on is left alone by the others."""

from __future__ import annotations

import threading
from collections.abc import Callable
from itertools import permutations
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.lossless_conversion_support import write_wav
from tests.unit.automation.repair_bench import Stopped
from tests.unit.automation.test_v0910_removal_lists import Library, _stop_at

from beatneat.application import format_conversion_transactions as conversions
from beatneat.application.song_turns import HELD, SONG_IN_USE
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.audio.lossless_codec import FfmpegCodec
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.playlists_left_words import playlists_left_words

type Undo = Callable[[], Any]
type Change = Callable[["Library", Path], Undo]


def rename(library: Library, song: Path) -> Undo:
    service = library.service
    service.update_settings({"naming_template": f"Low Tide/{song.stem} {{title}}.mp3"})
    plan = service.preview_filename_rename([song])
    assert plan["confirmation_id"], plan
    done = service.execute_filename_rename([song], confirmation_id=plan["confirmation_id"])
    return lambda: service.undo_filename_rename(done["operation_id"])


def convert(library: Library, *songs: Path) -> Undo:
    service = library.service
    request = {"scope": {"paths": list(map(str, songs))}, "location": "replace"}
    preview = service.invoke("library.convert_formats.preview", {"request": request})
    run = service.invoke(
        "library.convert_formats.execute", {"confirmation_id": preview["confirmation_id"]}
    )
    if run["status"] != "completed":
        run = service.get_operation_run(run["run_id"], wait_seconds=30)
    ids = [item["id"] for item in run["result"]["items"]]
    assert {item["state"] for item in run["result"]["items"]} == {"COMMITTED"}, run

    def undo() -> None:
        for each in reversed(ids):
            answer = service.invoke("library.convert_formats.undo", {"operation_id": each})
            assert answer["state"] == "UNDONE", answer

    return undo


def lossless(library: Library, *songs: Path) -> Undo:
    service = library.service
    preview = service.preview_lossless_conversion(list(songs))
    done = service.execute_lossless_conversion(
        list(songs), confirmation_id=preview["confirmation_id"]
    )
    assert {item["outcome"] for item in done["items"]} == {"converted"}, done
    ids = [item["operation_id"] for item in done["items"]]

    def undo() -> None:
        for each in reversed(ids):
            answer = service.invoke("library.convert_lossless.undo", {"operation_id": each})
            assert answer["outcome"] == "undone", answer

    return undo


def remove(library: Library, *songs: Path) -> Undo:
    done = library.remove(*songs)
    assert done["completed_count"] == len(songs)
    return lambda: library.restore(done)


CHANGES: dict[str, Change] = {
    "rename": rename,
    "convert": convert,
    "lossless": lossless,
    "remove": remove,
}


@pytest.fixture
def songs(tmp_path: Path) -> Any:
    made = Library(tmp_path, 4)
    wave = made.music / "Low Tide" / "wave.wav"
    write_wav(wave)
    for playlist in made.lists:
        text = playlist.read_text(encoding="utf-8").replace("02.mp3", "02.mp3\nLow Tide/wave.wav")
        playlist.write_bytes(text.encode())
    made.service.scan(roots=[made.music])
    made.wave = wave  # type: ignore[attr-defined]
    try:
        yield made
    finally:
        made.service.close()


def _changed(songs: Any, kind: str) -> Path:
    """The song that the other change takes: only a WAV can be converted here."""

    if kind in ("convert", "lossless") and not FfmpegCodec().availability().available:
        pytest.skip("FFmpeg and FFprobe are required for synthetic conversion.")
    path: Path = songs.wave if kind in ("convert", "lossless") else songs.songs[2]
    return path


def _own_lines(answer: dict[str, Any]) -> list[str]:
    """The playlists that another program had saved, by the answer of an Undo."""

    left = answer.get("playlists_left", [])
    assert {each["code"] for each in left} <= {"playlist_own_lines"}, left
    return [each["path"] for each in left]


def _no_dead_line(library: Library, *, copies: bool = False) -> None:
    for playlist in library.lists:
        lines = playlist.read_text(encoding="utf-8").splitlines()
        assert all((library.music / line).is_file() for line in lines if line[:1] != "#"), lines
    hidden = [name for name in library.files() if name.rpartition("/")[2].startswith(".")]
    assert copies or hidden == []


@pytest.mark.parametrize("first", ["restore", "undo"])
@pytest.mark.parametrize("kind", CHANGES)
def test_both_changes_go_back_in_either_order(songs: Any, kind: str, first: str) -> None:
    other = _changed(songs, kind)
    before = songs.files()
    removed = songs.remove(songs.songs[1])
    undo = CHANGES[kind](songs, other)
    if first == "undo":
        undo()
    else:
        restored = songs.restore(removed)
        assert "playlists_left" not in restored["restored"][0], restored
        for playlist in songs.lists:
            assert songs.named(playlist)[1] == "02.mp3"
        _no_dead_line(songs)
        undo()
    if first == "undo":
        songs.restore(removed)
    assert songs.files() == before


@pytest.mark.parametrize("orders", [*permutations(range(3))], ids=str)
def test_a_restore_between_several_changes(songs: Any, orders: tuple[int, ...]) -> None:
    """A rename before the removal, a rename, a removal and a second rename after it."""

    before = songs.files()
    undos = [rename(songs, songs.songs[3])]
    removed = songs.remove(songs.songs[0])
    undos.append(rename(songs, songs.songs[1]))
    undos.append(remove(songs, songs.songs[2]))
    assert "playlists_left" not in songs.restore(removed)["restored"][0]
    assert [songs.named(each)[0] for each in songs.lists] == ["01.mp3", "01.mp3"]
    _no_dead_line(songs)
    for undo in (undos[order] for order in orders):
        undo()
        _no_dead_line(songs)
    assert songs.files() == before


@pytest.mark.parametrize("when", ["before", "between", "after"])
def test_each_change_finds_its_lines_when_another_program_saved_the_playlist_too(
    songs: Any, when: str
) -> None:
    evening, night = songs.lists
    whole = [each.read_bytes() for each in songs.lists]
    removed = songs.remove(songs.songs[1])

    def saves() -> None:
        evening.write_bytes(evening.read_bytes() + b"# theirs\n")

    if when == "before":
        saves()
    undo = rename(songs, songs.songs[2])
    if when == "between":
        saves()
    (row,) = songs.restore(removed)["restored"]
    assert _own_lines(row) == ([str(evening)] if when != "after" else [])
    if when == "after":
        saves()
    assert _own_lines(undo()) == ([str(evening)] if when != "before" else [])
    assert [evening.read_bytes(), night.read_bytes()] == [whole[0] + b"# theirs\n", whole[1]]
    _no_dead_line(songs)


@pytest.mark.parametrize("neighbor", [True, False])
def test_a_song_whose_place_is_unknown_goes_beside_its_neighbor_and_the_answer_says_so(
    songs: Any, neighbor: bool
) -> None:
    evening, night = songs.lists
    removed = songs.remove(songs.songs[1])
    theirs = "#EXTM3U\nLow Tide/04.mp3\nLow Tide/01.mp3\nLow Tide/03.mp3\n"
    if not neighbor:
        theirs = "#EXTM3U\nOther.mp3\n"
    evening.write_bytes(theirs.encode())
    (row,) = songs.restore(removed)["restored"]
    (left,) = row["playlists_left"]
    assert left["path"] == str(evening)
    if neighbor:
        assert songs.named(evening) == ["04.mp3", "01.mp3", "02.mp3", "03.mp3"]
        assert left["code"] == "playlist_placed" and "beside its former neighbor" in left["message"]
    else:
        assert evening.read_bytes() == theirs.encode() and left["code"] == "playlist_changed"
    assert songs.named(night)[1] == "02.mp3"
    assert row["restored_playlist_paths"] == [
        str(each) for each in songs.lists if neighbor or each == night
    ]
    _no_dead_line(songs) if neighbor else None
    # Activity says the same.
    rows = songs.service.invoke("history.activity", {"limit": 20})["entries"]
    details = [
        songs.service.invoke("history.activity.detail", {"key": each["key"]}) for each in rows
    ]
    told = [track for each in details for track in each["tracks"] if track["path"] == str(evening)]
    assert [track["detail"] for track in told] == [left["message"]]


@pytest.mark.parametrize(
    "change", ["swapped", "added_before", "added_after", "neighbor", "sections", "comment"]
)
def test_ambiguous_copies_leave_the_playlist_intact_and_name_the_way_out(
    tmp_path: Path, monkeypatch: Any, change: str
) -> None:
    from tests.unit.automation.test_v0798a_duplicate_user_data import make_library

    for made in make_library(tmp_path, monkeypatch):
        playlist = made.music / "Mix.m3u8"
        keep = (
            f"#EXTINF:10,First\nx.mp3\n{made.kept}\ny.mp3\n".encode()
            if change == "swapped"
            else b""
        )
        source = made.removed.relative_to(made.music).as_posix()
        block = f"#EXTINF:10,Second\nx.mp3\n{source}\ny.mp3\n".encode()
        if change == "sections":
            block = f"# Friday\nx.mp3\n{source}\ny.mp3\n# Saturday\nx.mp3\ny.mp3\n".encode()
        playlist.write_bytes(keep + block)
        removed = made.remove()
        written = playlist.read_bytes()
        assert written.startswith(keep) and source.encode() not in written
        if change == "sections":
            substitute = written.splitlines()[2]
            edited = written.replace(substitute, b"c.mp3").removesuffix(b"y.mp3\n")
            edited += substitute + b"\ny.mp3\n"
        elif change == "comment":
            edited = written + b"# Mine\n"
        elif change == "neighbor":
            edited = written.replace(b"y.mp3", b"other.mp3")
        elif change == "swapped":
            edited = written[len(keep) :] + keep
        else:
            absolute = block.replace(source.encode(), str(made.kept).encode())
            edited = absolute + written if change == "added_after" else written + absolute
        playlist.write_bytes(edited)
        ids = [copy["operation_id"] for group in removed["groups"] for copy in group["removed"]]
        if change == "added_after":
            # Stop before the restore records its intent, then start again with a fresh preview.
            first = made.service.preview_recovery_restore(operation_ids=ids, synchronize_plex=False)
            with pytest.MonkeyPatch.context() as patch, pytest.raises(Stopped):
                _stop_at(patch, 1)
                made.service.execute_recovery_restore(
                    operation_ids=ids,
                    confirmation_id=first["confirmation_id"],
                    synchronize_plex=False,
                )
            assert not made.removed.exists() and playlist.read_bytes() == edited
        preview = made.service.invoke("library.recovery.restore.preview", {"operation_ids": ids})
        result = made.service.invoke(
            "library.recovery.restore.execute",
            {"operation_ids": ids, "confirmation_id": preview["confirmation_id"]},
        )
        assert made.removed.exists() and playlist.read_bytes() == edited
        (row,) = result["restored"]
        assert not row.get("restored_playlist_paths")
        (left,) = row["playlists_left"]
        assert left["path"] == str(playlist) and left["code"] == "playlist_changed"
        assert "changed since" in left["message"] and "kept copy" in left["message"]
        assert "playlist editor" in left["message"]
        for answer in (preview["restorable"][0], row):
            (notice,) = answer["playlists_left"]
            assert str(made.removed) in notice["message"]
            assert str(made.kept) in notice["message"]
            for language, phrase, copy in (
                ("en", "playlist editor", "kept copy"),
                ("de", "Wiedergabelisten-Editor", "behaltene Kopie"),
                ("fr", "éditeur de listes", "copie conservée"),
                ("es", "editor de listas", "copia conservada"),
            ):
                with using_catalog(load_catalog(language)):
                    words = playlists_left_words([answer])
                assert all(part in words for part in ("Mix.m3u8", "iPod-1", "Panic", phrase, copy))
        rows = made.service.invoke("history.activity", {"limit": 20})["entries"]
        details = [
            made.service.invoke("history.activity.detail", {"key": each["key"]}) for each in rows
        ]
        assert any(
            track["path"] == str(playlist) and track["detail"] == left["message"]
            for detail in details
            for track in detail["tracks"]
        )
        again = made.service.preview_recovery_restore(operation_ids=ids, synchronize_plex=False)
        assert again["restorable_count"] == 0 and again["confirmation_id"] is None
        assert playlist.read_bytes() == edited


@pytest.mark.parametrize("saved", [False, True], ids=["ours", "saved"])
def test_the_copy_that_stayed_was_renamed_since(
    tmp_path: Path, monkeypatch: Any, saved: bool
) -> None:
    from tests.unit.automation.test_v0798a_duplicate_user_data import make_library

    for made in make_library(tmp_path, monkeypatch):
        playlist = made.music / "Mix.m3u8"
        old = b"#EXTM3U\nDevice Copies/iPod-1/High Hopes.mp3\n"
        playlist.write_bytes(old)
        removed = made.remove()
        assert b"Main Library/Panic/High Hopes.mp3" in playlist.read_bytes()
        made.service.update_settings({"naming_template": "Main Library/Panic/{title} 1.mp3"})
        plan = made.service.preview_filename_rename([made.kept])
        renamed = made.service.execute_filename_rename(
            [made.kept], confirmation_id=plan["confirmation_id"]
        )
        assert b"High Hopes 1.mp3" in playlist.read_bytes()
        written = playlist.read_bytes()
        if saved:
            playlist.write_bytes(written + b"# theirs\n")
        operations = [copy["operation_id"] for g in removed["groups"] for copy in g["removed"]]
        preview = made.service.invoke(
            "library.recovery.restore.preview", {"operation_ids": operations}
        )
        result = made.service.invoke(
            "library.recovery.restore.execute",
            {"operation_ids": operations, "confirmation_id": preview["confirmation_id"]},
        )
        assert made.removed.exists()
        if saved:
            assert playlist.read_bytes() == written + b"# theirs\n"
            for row in (preview["restorable"][0], result["restored"][0]):
                (left,) = row["playlists_left"]
                assert left["path"] == str(playlist) and "kept copy" in left["message"]
        else:
            assert playlist.read_bytes() == old
        made.service.undo_filename_rename(renamed["operation_id"])
        expected = written.replace(b"High Hopes 1", b"High Hopes") + b"# theirs\n" if saved else old
        assert playlist.read_bytes() == expected and made.kept.exists()


@pytest.mark.parametrize("part", range(1, 5))
def test_a_rename_undo_stopped_at_any_step_after_a_restore(tmp_path: Path, part: int) -> None:
    library, stops = Library(tmp_path, 3), 0
    try:
        for step in range(part, 48, 4):
            before = library.files()
            removed = library.remove(library.songs[0])
            undo = rename(library, library.songs[1])
            library.restore(removed)
            between = library.files()
            with pytest.MonkeyPatch.context() as patch:
                _stop_at(patch, step)
                try:
                    undo()
                except Stopped:
                    stops += 1
                else:
                    break
            recover_media_transactions(library.service.session_factory)
            assert library.service.recovery_attention()["items"] == [], step
            # A Rename takes its copies away after its last entry (as before 0.9.10).
            finished = library.songs[1].exists()
            _no_dead_line(library, copies=finished)
            for copy in library.music.glob(".*.part") if finished else ():
                copy.unlink()
            library.service.scan(roots=[library.music])
            now = library.files()
            assert now in (before, between), step
            if now == between:
                undo()
                assert library.files() == before, step
        assert stops >= 3
    finally:
        library.service.close()


# -- one song, two tools --------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["convert", "lossless"])
def test_a_song_that_is_being_converted_is_not_removed(
    songs: Any, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    wave = _changed(songs, kind)
    before = songs.files()
    given = songs.confirmed(wave, songs.songs[0])
    results: list[Any] = []
    if kind == "convert":
        owner, name = conversions.FormatConversionTransactions, "stage_prepared"
    else:
        from beatneat.application.lossless_conversion import LosslessConversionService as owner

        name = "_convert_one_now"
    real = getattr(owner, name)

    def meanwhile(self: Any, *args: Any, **how: Any) -> Any:
        worker = threading.Thread(target=lambda: results.append(songs.execute(given)))
        worker.start()
        worker.join(60)
        return real(self, *args, **how)

    with monkeypatch.context() as patch:
        patch.setattr(owner, name, meanwhile)
        undo = CHANGES[kind](songs, wave)
    (result,) = results
    assert result["completed_count"] == 1  # the other song of that removal
    assert [(row["path"], row["message"]) for row in result["failed"]] == [(str(wave), SONG_IN_USE)]
    assert wave.with_suffix(".flac").exists() and not wave.exists()
    _no_dead_line(songs)
    undo()
    songs.restore(result)
    assert songs.files() == before and not HELD


@pytest.mark.parametrize("kind", ["convert", "lossless"])
def test_a_song_that_is_being_removed_is_not_converted(
    songs: Any, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    wave, service = _changed(songs, kind), songs.service
    before = songs.files()
    if kind == "convert":
        request = {"scope": {"paths": [str(wave)]}, "location": "replace"}
        plan = service.invoke("library.convert_formats.preview", {"request": request})
        confirmed = {"confirmation_id": plan["confirmation_id"]}

        def other() -> Any:
            return service.invoke("library.convert_formats.execute", confirmed)
    else:
        plan = service.preview_lossless_conversion([wave])

        def other() -> Any:
            return service.execute_lossless_conversion(
                [wave], confirmation_id=plan["confirmation_id"]
            )

    real, said = service._delete_library_file_now, []

    def meanwhile(*args: Any, **how: Any) -> Any:
        worker = threading.Thread(target=lambda: said.append(other()))
        worker.start()
        worker.join(60)
        return real(*args, **how)

    with monkeypatch.context() as patch:
        patch.setattr(service, "_delete_library_file_now", meanwhile)
        removed = songs.remove(wave)
    if kind == "convert" and said[0]["status"] != "completed":
        said[0] = service.get_operation_run(said[0]["run_id"], wait_seconds=30)
    assert SONG_IN_USE in str(said[0]) and removed["completed_count"] == 1
    assert not wave.exists() and not wave.with_suffix(".flac").exists()
    _no_dead_line(songs)
    recover_media_transactions(service.session_factory)
    assert not wave.exists()
    songs.restore(removed)
    assert songs.files() == before and not HELD


def test_a_song_that_is_being_removed_is_not_leveled(
    songs: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Before, both answered "done", the song was there again, and its removal had no way back."""

    if not FfmpegCodec().availability().available:
        pytest.skip("FFmpeg and FFprobe are needed for the synthetic loudness fixture")

    service, song = songs.service, songs.wave.with_name("wave.flac")
    long = songs.music.parent / "long.wav"
    write_wav(long, sample_count=88_200)
    FfmpegCodec().encode_flac(long, song, sample_bits=16, compression_level=5, comments={})
    service.scan(roots=[songs.music])
    before = songs.files()
    request = {"scope": {"paths": [str(song)]}}
    measured = service.invoke("library.leveling.measure", {"request": request})
    plan = service.invoke("library.leveling.preview", {"measurement_run_id": measured["run_id"]})
    assert plan["ready_count"] == 1, plan
    real, said = service._delete_library_file_now, []

    def meanwhile(*args: Any, **how: Any) -> Any:
        confirmed = {"confirmation_id": plan["confirmation_id"]}
        worker = threading.Thread(
            target=lambda: said.append(service.invoke("library.leveling.execute", confirmed))
        )
        worker.start()
        worker.join(60)
        return real(*args, **how)

    with monkeypatch.context() as patch:
        patch.setattr(service, "_delete_library_file_now", meanwhile)
        removed = songs.remove(song)
    (item,) = said[0]["result"]["items"]
    assert (item["state"], item["message"]) == ("FAILED", SONG_IN_USE)
    assert removed["completed_count"] == 1 and not song.exists()
    songs.restore(removed)
    assert songs.files() == before and not HELD
