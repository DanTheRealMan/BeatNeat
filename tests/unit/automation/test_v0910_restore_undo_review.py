"""0.9.10: the Undo of a restore when something else happened too.

Another song under the kept copy's name, a step that fails after the song left, two removals that
gave to one copy, a rating given after the restore, songs that must leave together, and Stop.
Synthetic audio, a temporary database and an in-process fake Plex; nothing real is contacted.
"""

from __future__ import annotations

import copy
import os
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta, tzinfo
from itertools import count
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3, TIT2, TPE1
from tests.unit.automation.test_v0745_plex_playlist_carry import Mapper
from tests.unit.automation.test_v0798a_duplicate_user_data import _Library, _mp3, make_library
from tests.unit.automation.test_v0910_restore_undo import (
    PREVIEW,
    _completed,
    _refused,
    _remove_all,
    _removed_ids,
    _restore,
    _state,
    _track_number,
    _undo,
    pair,
    tagged,
)

from beatneat.application.activity_feed import read_activity
from beatneat.application.plex_integration import PlexClient
from beatneat.application.transaction_recovery import recover_media_transactions
from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.automation.duplicate_copy_operations import DuplicateCopyOperations
from beatneat.automation.restore_undo import REFUSALS
from beatneat.automation.service import AutomationService
from beatneat.db import plex_repair_journal
from beatneat.db.repositories import InventoryRepository

__all__ = ["pair", "tagged"]  # fixtures shared with the Undo's own tests


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Library]:
    yield from make_library(tmp_path, monkeypatch)


def _preview(service: AutomationService, run_id: str) -> dict[str, Any]:
    return dict(service.invoke(PREVIEW, {"restore_run_id": run_id, "synchronize_plex": False}))


def _codes(preview: dict[str, Any]) -> list[str]:
    return [str(item["code"]) for item in preview["refused"]]


def _next_start(service: AutomationService) -> None:
    recover_media_transactions(service.session_factory)


def _playlist(library: _Library) -> Path:
    playlist = library.music / "Mix.m3u8"
    playlist.write_bytes(b"#EXTM3U\r\nDevice Copies/iPod-1/High Hopes.mp3\r\n")
    return playlist


def _another_song(path: Path) -> None:
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Cobalt Hill"]))
    tags.add(TPE1(encoding=3, text=["Marble Kite"]))
    path.unlink()
    tags.save(path, v2_version=3)
    audio = bytearray(mpeg_frames(layer=3, frames=900, kbps=128))
    audio[400:408] = b"DIFFEREN"
    with path.open("ab") as stream:
        stream.write(bytes(audio))


# -- the kept copy is proven to be the same recording ----------------------------------------------


@pytest.mark.parametrize("with_playlist", [True, False])
def test_another_song_under_the_kept_copys_name_refuses(
    library: _Library, with_playlist: bool
) -> None:
    playlist = _playlist(library) if with_playlist else None
    library.service.update_settings({"duplicate_copies_user_data_file_frames": "off"})
    restored = _restore(library.service, _removed_ids(library.remove()))
    _another_song(library.kept)
    library.service.scan(selected_files=[library.kept])
    after = _state(library)

    # The removal recorded the kept copy's audio only when it changed playlists. These synthetic
    # frames have no sound that would show another recording.
    assert _refused(library.service, str(restored["restore_run_id"])) == ["kept_copy_not_proven"]
    assert _state(library) == after and library.removed.exists()
    if playlist is not None:
        assert playlist.read_bytes() == b"#EXTM3U\r\nDevice Copies/iPod-1/High Hopes.mp3\r\n"


def test_a_kept_copy_overwritten_at_its_size_and_date_refuses(library: _Library) -> None:
    library.service.update_settings({"duplicate_copies_carry_user_data": "off"})
    restored = _restore(library.service, _removed_ids(library.remove()))
    found, data = library.kept.stat(), library.kept.read_bytes()
    library.kept.write_bytes(b"\0" * len(data))
    os.utime(library.kept, ns=(found.st_atime_ns, found.st_mtime_ns))

    assert _refused(library.service, str(restored["restore_run_id"])) == ["kept_copy_not_proven"]
    assert library.removed.exists()


def test_new_tags_on_the_kept_copy_do_not_stop_the_undo(library: _Library) -> None:
    library.service.update_settings({"duplicate_copies_carry_user_data": "off"})
    _playlist(library)
    restored = _restore(library.service, _removed_ids(library.remove()))
    tags = ID3(library.kept)
    tags.add(TIT2(encoding=3, text=["High Hopes (Remastered)"]))
    tags.save(library.kept, v2_version=3)
    library.service.scan(selected_files=[library.kept])

    assert _undo(library.service, str(restored["restore_run_id"]))["status"] == "completed"


def test_a_kept_copy_replaced_after_the_preview_keeps_the_song(library: _Library) -> None:
    library.service.update_settings({"duplicate_copies_carry_user_data": "off"})
    restored = _restore(library.service, _removed_ids(library.remove()))
    run_id = str(restored["restore_run_id"])
    preview = _preview(library.service, run_id)
    _another_song(library.kept)
    library.service.scan(selected_files=[library.kept])

    with pytest.raises(ValueError, match="can be undone now"):
        library.service.execute_recovery_restore_undo(
            restore_run_id=run_id, confirmation_id=str(preview["confirmation_id"])
        )
    assert library.removed.exists()


# -- a step fails after the song left --------------------------------------------------------------


def _fail(message: str) -> Any:
    def broken(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError(message)

    return broken


def _playlists_in_use(patch: pytest.MonkeyPatch) -> None:
    """Neither the change of the playlists nor the settling right after it gets through."""

    playlists = "beatneat.application.removal_playlists"
    patch.setattr(
        f"{playlists}.publish_removal_playlists", _fail("the playlist is open in another program")
    )
    patch.setattr(f"{playlists}._settled_now", lambda *_arguments: None)


@pytest.mark.parametrize("step", ["database", "playlist"])
def test_a_failure_after_the_song_left_keeps_everything_with_the_kept_copy(
    tagged: tuple[_Library, list[Path]], monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    library, companions = tagged
    service = library.service
    playlist = _playlist(library)
    removed = library.remove()
    before, playlist_before = _state(library), playlist.read_bytes()
    assert before["rating"] == 8.0 and before["plays"] == 7 and _track_number(library.kept) == 8
    preview = service.preview_recovery_restore(
        run_ids=[str(removed["run_id"])], synchronize_plex=False
    )
    restored = service.execute_recovery_restore(
        run_ids=[str(removed["run_id"])],
        confirmation_id=str(preview["confirmation_id"]),
        synchronize_plex=False,
    )
    run_id = str(restored["restore_run_id"])

    with monkeypatch.context() as patch:
        if step == "database":
            patch.setattr(
                InventoryRepository, "mark_source_unavailable", _fail("database is locked")
            )
        else:
            _playlists_in_use(patch)
        result = _undo(service, run_id)

    assert (result["status"], result["moved_count"], result["failed_count"]) == ("partial", 0, 0)
    (left,) = result["unfinished"]
    assert left["path"] == str(library.removed) and "next start" in left["message"]
    assert "keeps the ratings, plays and tags" in left["message"]
    assert not library.removed.exists()
    assert _state(library) == before  # nothing was taken from the only copy that holds it
    # Its companion files wait for the song's record, and the result says so.
    assert all(path.exists() for path in companions) and len(result["problems"]) == 2
    titles = [entry.title for entry in read_activity(service.session_factory).entries]
    assert "Undid the restore of 1 file" in titles
    assert _codes(_preview(service, run_id)) == ["move_unfinished"] * 1 + ["companion_in_use"] * 2

    _next_start(service)

    assert _state(library) == before and playlist.read_bytes() == playlist_before
    assert "already_undone" in _codes(_preview(service, run_id))
    newest = _completed(service, "library_delete")[-1]
    again = _restore(service, [str(newest["operation_id"])])
    assert _state(library)["plays"] == 0 and _track_number(library.kept) is None
    assert _undo(service, str(again["restore_run_id"]))["status"] == "completed"
    assert _state(library) == before


def _broken(library: _Library, monkeypatch: pytest.MonkeyPatch, step: str, run_id: str) -> Any:
    """An Undo whose removal fails after the song left: its record or its playlists."""

    with monkeypatch.context() as patch:
        if step == "database":
            patch.setattr(
                InventoryRepository, "mark_source_unavailable", _fail("database is locked")
            )
        else:
            _playlists_in_use(patch)
        result = _undo(library.service, run_id)
    (left,) = result["unfinished"]
    return left


@pytest.mark.parametrize("step", ["database", "playlist"])
def test_a_playlist_its_player_saved_first_does_not_stop_the_next_start(
    library: _Library, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    """The song's record is finished without that playlist, which stays as the player saved it."""

    service = library.service
    playlist, other = _playlist(library), library.music / "Second.m3u8"
    original = playlist.read_bytes()
    other.write_bytes(original)
    song = library.removed.read_bytes()
    restored = _restore(service, _removed_ids(library.remove()))
    run_id = str(restored["restore_run_id"])
    left = _broken(library, monkeypatch, step, run_id)
    saved = original + b"# saved by a player\r\n"
    playlist.write_bytes(saved)

    _next_start(service)

    preview = _preview(service, run_id)
    assert _codes(preview) == ["already_undone"]
    (refused,) = preview["refused"]
    assert str(playlist) in refused["message"] and str(other) not in refused["message"]
    assert playlist.read_bytes() == saved
    # The other playlist names the kept copy, and no file of the interrupted change is left.
    assert other.read_bytes() == b"#EXTM3U\r\nMain Library/Panic/High Hopes.mp3\r\n"
    assert list(library.music.glob("*.part")) == []
    finished = _completed(service, "library_delete")[-1]
    assert finished["playlists_left"] == [str(playlist)]
    assert Path(left["recovery_path"]).read_bytes() == song
    assert _state(library)["plays"] == 7 and not library.removed.exists()

    # The song can come back. The other playlist gets its line back, and the saved one stays.
    published = other.read_bytes()
    again = _restore(service, [left["operation_id"]])
    assert library.removed.read_bytes() == song
    assert (playlist.read_bytes(), other.read_bytes()) == (saved, original)
    assert _undo(service, str(again["restore_run_id"]))["status"] == "completed"
    assert playlist.read_bytes() == saved.replace(
        b"Device Copies/iPod-1/High Hopes.mp3", b"Main Library/Panic/High Hopes.mp3"
    )
    assert other.read_bytes() == published


@pytest.mark.parametrize("step", ["database", "playlist"])
def test_a_rescan_before_the_next_start_does_not_stop_it(
    library: _Library, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    service = library.service
    playlist = _playlist(library)
    restored = _restore(service, _removed_ids(library.remove()))
    _broken(library, monkeypatch, step, str(restored["restore_run_id"]))
    service.scan(roots=[library.music])

    _next_start(service)

    assert _codes(_preview(service, str(restored["restore_run_id"]))) == ["already_undone"]
    assert playlist.read_bytes().endswith(b"Main Library/Panic/High Hopes.mp3\r\n")


def test_when_a_restart_does_not_help_the_result_says_where_the_song_is(
    library: _Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = library.service
    _playlist(library)
    restored = _restore(service, _removed_ids(library.remove()))
    run_id = str(restored["restore_run_id"])
    left = _broken(library, monkeypatch, "playlist", run_id)
    place = left["recovery_path"]
    assert f'If a restart doesn\'t help, the song is here: "{place}"' in left["message"]
    # The playlist's new line would name a copy that is gone, so nothing may finish.
    library.kept.unlink()

    _next_start(service)

    (refused,) = _preview(service, run_id)["refused"]
    assert refused["code"] == "move_unfinished" and Path(place).is_file()
    assert f'the song is here: "{place}"' in refused["message"]


@pytest.mark.parametrize("cut_at", ["unscrobble_item", "_undo_carry"])
def test_a_restore_cut_short_while_it_took_the_ratings_back_has_no_undo(
    library: _Library, monkeypatch: pytest.MonkeyPatch, cut_at: str
) -> None:
    """The journal still calls the carry given, but Plex lost its rating already."""

    service = library.service
    operations = _removed_ids(library.remove())

    def power_cut(*_args: Any, **_kwargs: Any) -> Any:
        raise SystemExit("synthetic power cut")

    owner = PlexClient if cut_at == "unscrobble_item" else DuplicateCopyOperations
    with monkeypatch.context() as patch:
        patch.setattr(owner, cut_at, power_cut)
        with pytest.raises(SystemExit):
            _restore(service, operations)
    _next_start(service)
    assert library.removed.exists() and _state(library)["rating"] is None

    preview = service.preview_recovery_restore_undo(synchronize_plex=False)

    assert _codes(preview) == ["carry_unfinished"] and preview["confirmation_id"] is None


def test_after_an_unfinished_move_the_other_songs_wait(
    library: _Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = library.service
    service.update_settings({"duplicate_copies_carry_user_data": "off"})
    songs = []
    for name in ("Amber Road", "Cobalt Hill"):
        path = _mp3(library.music / "Main Library" / "Marble Kite" / f"{name}.mp3")
        songs.append(path)
    service.scan(selected_files=songs)
    preview = service.preview_library_delete(songs)
    deleted = service.execute_library_delete(
        songs, confirmation_id=str(preview["confirmation_id"]), rescan_plex=False
    )
    playlist = library.music / "Mix.m3u8"
    restored = _restore(service, [str(item["operation_id"]) for item in deleted["completed"]])
    playlist.write_text(
        "#EXTM3U\n" + "".join(f"Main Library/Marble Kite/{path.name}\n" for path in songs),
        encoding="utf-8",
    )
    run_id = str(restored["restore_run_id"])

    with monkeypatch.context() as patch:
        _playlists_in_use(patch)
        result = _undo(service, run_id)

    assert result["status"] == "partial" and result["unfinished_count"] == 1
    assert result["remaining_count"] == 1 and sum(path.exists() for path in songs) == 1
    _next_start(service)
    assert _undo(service, run_id)["status"] == "completed"
    assert not any(path.exists() for path in songs)
    assert playlist.read_text(encoding="utf-8") == "#EXTM3U\n"


def test_a_failed_activity_row_does_not_hide_the_result(
    library: _Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    restored = _restore(library.service, _removed_ids(library.remove()))
    with monkeypatch.context() as patch:
        patch.setattr(
            "beatneat.automation.restore_undo_run.record_summary", _fail("database is locked")
        )
        result = _undo(library.service, str(restored["restore_run_id"]))

    assert result["status"] == "completed" and result["moved_count"] == 1
    assert "database is locked" in result["problems"][0]


# -- the older Undo of the duplicates run ----------------------------------------------------------


@pytest.mark.parametrize("with_playlist", [True, False])
def test_the_older_duplicates_undo_skips_the_removal_that_came_back(
    library: _Library, with_playlist: bool
) -> None:
    service = library.service
    removed = library.remove()
    restored = _restore(service, _removed_ids(removed))
    playlist = _playlist(library) if with_playlist else None
    assert _undo(service, str(restored["restore_run_id"]))["status"] == "completed"
    assert _state(library)["plays"] == 7

    result = service.restore_duplicate_copies(str(removed["run_id"]))

    assert result["restored_count"] == 1 and result["failed"] == []
    (skipped,) = result["already_restored"]
    assert skipped["operation_id"] == _removed_ids(removed)[0]
    assert "undone" in [item["result"] for item in result["user_data_carry_undo"]]
    state = _state(library)
    assert (state["plays"], state["rating"]) == (0, None) and library.removed.exists()
    if playlist is not None:
        assert playlist.read_bytes() == b"#EXTM3U\r\nDevice Copies/iPod-1/High Hopes.mp3\r\n"


def test_the_older_undo_still_takes_the_tags_back_after_a_plain_restore(
    tagged: tuple[_Library, list[Path]],
) -> None:
    """A single file's restore takes nothing from the kept copy; the run's Undo still does."""

    library, _companions = tagged
    removed = library.remove()
    (operation,) = _removed_ids(removed)
    library.service.restore_duplicate(operation)
    assert _track_number(library.kept) == 8

    result = library.service.restore_duplicate_copies(str(removed["run_id"]))

    assert result["failed"] == [] and len(result["already_restored"]) == 1
    assert [item["status"] for item in result["metadata_carry_undo"]] == ["undone"]
    assert _track_number(library.kept) is None and _state(library)["plays"] == 0


# -- companion files -------------------------------------------------------------------------------


def test_the_undos_operation_ids_bring_the_companion_files_back_too(
    tagged: tuple[_Library, list[Path]],
) -> None:
    library, companions = tagged
    service = library.service
    removed = library.remove()
    preview = service.preview_recovery_restore(
        run_ids=[str(removed["run_id"])], synchronize_plex=False
    )
    restored = service.execute_recovery_restore(
        run_ids=[str(removed["run_id"])],
        confirmation_id=str(preview["confirmation_id"]),
        synchronize_plex=False,
    )

    result = _undo(service, str(restored["restore_run_id"]))

    assert not any(path.exists() for path in companions)
    assert result["operation_ids"] == result["undo"]["operation_ids"]
    assert len(result["operation_ids"]) == 3 and result["moved_count"] == 1
    _restore(service, result["undo"]["operation_ids"])
    assert library.removed.exists() and all(path.exists() for path in companions)


# -- what the listener did in Plex after the restore -----------------------------------------------


def test_a_newer_rating_and_plays_of_the_song_go_to_the_kept_copy(library: _Library) -> None:
    service = library.service
    restored = _restore(service, _removed_ids(library.remove()))
    own = _state(library)
    library.plex.set_user("104", userRating=10.0, viewCount=20, label=["Party", "Morning"])

    preview = _preview(service, str(restored["restore_run_id"]))
    (rating,) = preview["gives_back"]["ratings"]
    assert (rating["rating"], rating["plays"]) == (10.0, 20)
    assert rating["since_restore"] == [
        {
            "path": str(library.removed),
            "rating": 10.0,
            "plays": 13,
            "plex_tags": {"label": ["Morning"]},
        }
    ]
    result = _undo(service, str(restored["restore_run_id"]))

    assert result["status"] == "completed" and result["problems"] == []
    state = _state(library)
    assert (state["rating"], state["plays"]) == (10.0, 20)
    assert state["tags"]["label"] == ["Party", "Morning"]
    # The song's new record holds them, so a new round neither loses nor doubles them.
    again = _restore(service, result["undo"]["operation_ids"])
    assert _state(library) == {**own, "removed": library.removed.read_bytes()}
    assert _undo(service, str(again["restore_run_id"]))["status"] == "completed"
    assert _state(library) == state


def test_a_rating_change_after_the_preview_ends_the_confirmation(library: _Library) -> None:
    restored = _restore(library.service, _removed_ids(library.remove()))
    run_id = str(restored["restore_run_id"])
    preview = _preview(library.service, run_id)
    library.plex.set_user("104", viewCount=8)

    with pytest.raises(ValueError, match="changed since the preview"):
        library.service.execute_recovery_restore_undo(
            restore_run_id=run_id,
            confirmation_id=str(preview["confirmation_id"]),
            synchronize_plex=False,
        )
    assert library.removed.exists()


def _without_plex_data(library: _Library) -> None:
    """The song had no rating, plays or tags when it was removed."""

    library.service.update_settings({"duplicate_copies_user_data_file_frames": "off"})
    library.plex.user["104"] = {"tags": {}, "locked": set()}


def test_a_song_that_gave_nothing_before_gives_its_first_plays(library: _Library) -> None:
    service = library.service
    _without_plex_data(library)
    library.plex.set_user("101", userRating=6.0, viewCount=2)
    restored = _restore(service, _removed_ids(library.remove()))
    library.plex.set_user("104", viewCount=5, collection=["Road Trip"])

    result = _undo(service, str(restored["restore_run_id"]))

    assert result["status"] == "completed", result
    state = _state(library)
    assert (state["rating"], state["plays"]) == (6.0, 7)
    assert state["tags"] == {"collection": ["Road Trip"]}
    _restore(service, result["undo"]["operation_ids"])
    state = _state(library)
    assert (state["rating"], state["plays"], state["tags"]) == (6.0, 2, {})


@pytest.mark.parametrize("mode", ["carry_or_refuse", "carry_best_effort"])
def test_plays_that_cannot_go_to_the_kept_copy_need_the_saved_choice(
    library: _Library, mode: str
) -> None:
    service = library.service
    _without_plex_data(library)
    restored = _restore(service, _removed_ids(library.remove()))
    run_id = str(restored["restore_run_id"])
    library.plex.set_user("104", userRating=10.0, viewCount=5)
    library.plex.tracks.pop("101")  # Plex does not list the kept copy now
    service.update_settings({"duplicate_copies_carry_user_data": mode})

    preview = _preview(service, run_id)

    if mode == "carry_or_refuse":
        assert _codes(preview) == ["plex_data_stays"] and preview["confirmation_id"] is None
        message = preview["refused"][0]["message"]
        assert message.startswith(REFUSALS["plex_data_stays"])
        assert "rating 10, 5 plays" in message and library.removed.exists()
    else:
        (note,) = preview["notes"]
        assert "stays behind in Plex: rating 10, 5 plays" in note
        assert _undo(service, run_id)["status"] == "completed"


def test_a_song_is_not_undone_unseen_while_plex_is_away(library: _Library) -> None:
    service = library.service
    _without_plex_data(library)
    restored = _restore(service, _removed_ids(library.remove()))
    run_id = str(restored["restore_run_id"])
    library.plex.fail_reads = True

    assert _refused(service, run_id) == ["plex_not_checked"]
    service.update_settings({"duplicate_copies_carry_user_data": "carry_best_effort"})
    assert _undo(service, run_id)["status"] == "completed"


def test_the_rating_setting_still_decides_between_two_ratings(library: _Library) -> None:
    restored = _restore(library.service, _removed_ids(library.remove()))
    library.plex.set_user("101", userRating=4.0)
    library.plex.set_user("104", userRating=10.0)

    preview = _preview(library.service, str(restored["restore_run_id"]))
    assert any("stays behind in Plex: rating 10" in note for note in preview["notes"])
    _undo(library.service, str(restored["restore_run_id"]))

    assert _state(library)["rating"] == 4.0


def test_the_only_copys_plex_data_is_named(library: _Library) -> None:
    service = library.service
    preview = service.preview_library_delete([library.kept])
    deleted = service.execute_library_delete(
        [library.kept], confirmation_id=str(preview["confirmation_id"]), rescan_plex=False
    )
    restored = _restore(service, [str(deleted["completed"][0]["operation_id"])])
    library.plex.set_user("101", viewCount=1)

    (note,) = _preview(service, str(restored["restore_run_id"]))["notes"]

    assert "1 play" in note and "no other copy" in note


# -- several removals ------------------------------------------------------------------------------


def _chain(library: _Library) -> tuple[Path, list[str]]:
    """The first removal's kept copy gave way to a third copy; both removals' ids."""

    first = library.remove()
    third = _mp3(library.music / "Main Library" / "Archive" / "High Hopes.mp3")
    library.service.scan(selected_files=[third])
    library.plex.add_track("106", Mapper(library.music).to_plex(third))
    library.service.update_settings(
        {
            "duplicate_copies_location_priority": [
                str(library.music / "Main Library" / "Archive"),
                "*",
            ]
        }
    )
    second = _remove_all(library, [third, library.kept])
    return third, [*_removed_ids(second), *_removed_ids(first)]


def test_a_chain_of_kept_copies_is_undone_with_its_ratings(library: _Library) -> None:
    service = library.service
    third, operations = _chain(library)
    tagged_bytes, item = third.read_bytes(), copy.deepcopy(library.plex.user["106"])
    assert (item["userRating"], item["viewCount"]) == (8.0, 7)
    restored = _restore(service, operations)
    assert library.plex.user["106"]["viewCount"] == 0

    preview = _preview(service, str(restored["restore_run_id"]))
    assert preview["refused"] == [] and preview["undoable_count"] == 2
    result = _undo(service, str(restored["restore_run_id"]))

    assert result["status"] == "completed", result["failed"]
    assert not library.kept.exists() and not library.removed.exists()
    assert third.read_bytes() == tagged_bytes
    now = library.plex.user["106"]
    assert (now["userRating"], now["viewCount"], now["tags"]) == (8.0, 7, item["tags"])
    # And the whole round once more.
    again = _restore(service, result["undo"]["operation_ids"])
    assert library.plex.user["106"]["viewCount"] == 0 == library.plex.user["101"]["viewCount"]
    assert _undo(service, str(again["restore_run_id"]))["status"] == "completed"
    assert third.read_bytes() == tagged_bytes and library.plex.user["106"]["viewCount"] == 7


def test_in_a_chain_newer_plays_reach_the_copy_that_stays(library: _Library) -> None:
    third, operations = _chain(library)
    restored = _restore(library.service, operations)
    library.plex.set_user("104", viewCount=9)
    library.plex.set_user("101", viewCount=3)

    result = _undo(library.service, str(restored["restore_run_id"]))

    assert result["status"] == "completed" and result["problems"] == []
    assert library.plex.user["106"]["viewCount"] == 7 + 2 + 3 and third.exists()


def test_a_chain_stays_whole_when_its_first_song_must_stay(library: _Library) -> None:
    third, operations = _chain(library)
    restored = _restore(library.service, operations)
    library.removed.write_bytes(library.removed.read_bytes() + b"\0")

    assert sorted(_refused(library.service, str(restored["restore_run_id"]))) == [
        "belongs_together",
        "changed",
    ]
    assert third.exists() and library.kept.exists()


@pytest.mark.parametrize("with_frames", [False, True])
@pytest.mark.parametrize("back", [0, 1], ids=["stopped", "set_back"])
def test_two_removals_that_gave_to_one_copy_are_given_back_in_order(
    library: _Library, monkeypatch: pytest.MonkeyPatch, with_frames: bool, back: int
) -> None:
    """Also when the clock stands still between them, as the one of Windows does for 16 ms, or when
    it was set back: the journal knows which came first."""

    moment, readings = datetime.now(UTC), count()

    class Clock(datetime):
        @classmethod
        def now(cls, tz: tzinfo | None = None) -> datetime:  # type: ignore[override]
            return (moment - timedelta(milliseconds=back * next(readings))).astimezone(tz)

    monkeypatch.setattr(plex_repair_journal, "datetime", Clock)
    service = library.service
    frames = ID3(library.removed).getall("POPM") if with_frames else []
    for frame in frames:
        frame.count, frame.rating = 30, 128
    second = _mp3(library.music / "Device Copies" / "iPod-2" / "High Hopes.mp3", list(frames))
    first = library.remove()
    service.scan(selected_files=[second])
    library.plex.add_track("105", Mapper(library.music).to_plex(second))
    library.plex.set_user("105", viewCount=3, userRating=10.0)
    service.update_settings({"duplicate_copies_user_data_rating": "prefer_highest"})
    other = _remove_all(library, [library.kept, second])
    before = _state(library)
    assert (before["rating"], before["plays"]) == (10.0, 10)
    restored = _restore(service, [*_removed_ids(first), *_removed_ids(other)])
    assert (_state(library)["rating"], _state(library)["plays"]) == (None, 0)

    preview = _preview(service, str(restored["restore_run_id"]))
    assert preview["notes"] == [] and preview["undoable_count"] == 2
    writes = [item for item in preview["gives_back"]["tags"] if item["what"] == "rating_frames"]
    assert len(writes) == (2 if with_frames else 1)
    result = _undo(service, str(restored["restore_run_id"]))

    assert result["status"] == "completed", result["failed"]
    assert _state(library) == before
    again = _restore(service, result["undo"]["operation_ids"])
    assert (_state(library)["rating"], _state(library)["plays"]) == (None, 0)
    assert _undo(service, str(again["restore_run_id"]))["status"] == "completed"
    assert _state(library) == before


def test_the_newer_of_two_removals_can_be_undone_without_the_older(library: _Library) -> None:
    service = library.service
    second = _mp3(library.music / "Device Copies" / "iPod-2" / "High Hopes.mp3")
    first = library.remove()
    service.scan(selected_files=[second])
    library.plex.add_track("105", Mapper(library.music).to_plex(second))
    library.plex.set_user("105", viewCount=3, userRating=10.0)
    service.update_settings({"duplicate_copies_user_data_rating": "prefer_highest"})
    other = _remove_all(library, [library.kept, second])
    restored = _restore(service, [*_removed_ids(first), *_removed_ids(other)])
    library.removed.write_bytes(library.removed.read_bytes() + b"\0")

    preview = _preview(service, str(restored["restore_run_id"]))

    assert _codes(preview) == ["changed"] and preview["notes"] == []
    _undo(service, str(restored["restore_run_id"]))
    assert (_state(library)["rating"], _state(library)["plays"]) == (10.0, 3)


# -- together or not at all ------------------------------------------------------------------------


def _busy(library: _Library, patch: pytest.MonkeyPatch, stuck: Path) -> None:
    """``stuck`` can't be moved: another program holds it."""

    real = library.service._delete_library_file

    def refuse(source: Path, **options: Any) -> bool:
        if source == stuck:
            options["failed"].append(
                {"path": str(source), "message": "It is in use.", "operation_id": "0" * 32}
            )
            return True
        return bool(real(source, **options))

    patch.setattr(library.service, "_delete_library_file", refuse)


@pytest.mark.parametrize("stuck", [0, 1])
def test_songs_that_share_a_carry_all_stay_when_one_cannot_leave(
    pair: tuple[_Library, Path], monkeypatch: pytest.MonkeyPatch, stuck: int
) -> None:
    library, second = pair
    service = library.service
    playlist = library.music / "Mix.m3u8"
    lines = b"#EXTM3U\r\nDevice Copies/iPod-1/High Hopes.mp3\r\nDevice Copies/iPod-2/High Hopes.mp3"
    playlist.write_bytes(lines + b"\r\n")
    operations = _removed_ids(_remove_all(library, [library.kept, library.removed, second]))
    before, playlist_before = _state(library), playlist.read_bytes()
    restored = _restore(service, operations)
    run_id = str(restored["restore_run_id"])
    after, playlist_after = _state(library), playlist.read_bytes()
    order = [Path(str(item["path"])) for item in _preview(service, run_id)["undoable"]]

    with monkeypatch.context() as patch:
        _busy(library, patch, order[stuck])
        result = _undo(service, run_id)

    assert (result["status"], result["moved_count"], result["failed_count"]) == ("failed", 0, 2)
    messages = {str(item["path"]): item["message"] for item in result["failed"]}
    assert messages[str(order[stuck])] == "It is in use."
    assert messages[str(order[1 - stuck])] == REFUSALS["belongs_together"]
    assert result["problems"] == [] and result["gave_back"] == []
    assert _state(library) == after and second.exists() and playlist.read_bytes() == playlist_after
    # It is still this restore's to undo.
    done = _undo(service, run_id)
    assert done["status"] == "completed" and done["moved_count"] == 2, done
    assert _state(library) == before and playlist.read_bytes() == playlist_before
    _restore(service, done["undo"]["operation_ids"])
    assert _state(library) == after and playlist.read_bytes() == playlist_after


def test_a_song_that_cannot_be_put_back_leaves_the_ratings_with_the_kept_copy(
    pair: tuple[_Library, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    library, second = pair
    service = library.service
    operations = _removed_ids(_remove_all(library, [library.kept, library.removed, second]))
    before = _state(library)
    restored = _restore(service, operations)
    run_id = str(restored["restore_run_id"])
    order = [Path(str(item["path"])) for item in _preview(service, run_id)["undoable"]]

    with monkeypatch.context() as patch:
        _busy(library, patch, order[1])
        patch.setattr(service, "restore_duplicate", _fail("the recovery folder is away"))
        result = _undo(service, run_id)

    assert (result["status"], result["moved_count"], result["failed_count"]) == ("partial", 1, 1)
    assert any("recovery folder is away" in line for line in result["problems"])
    assert any("keeps the ratings, plays and tags" in line for line in result["problems"])
    assert (_state(library)["rating"], _state(library)["plays"]) == (8.0, 10)
    rest = _undo(service, run_id)
    assert rest["status"] == "completed" and _state(library) == before


def test_a_song_taken_away_meanwhile_leaves_the_ratings_with_the_kept_copy(
    library: _Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    operations = _removed_ids(library.remove())
    before = _state(library)
    restored = _restore(library.service, operations)
    real = library.service.preview_library_delete

    def vanish(*args: Any, **options: Any) -> Any:
        library.removed.unlink()
        return real(*args, **options)

    monkeypatch.setattr(library.service, "preview_library_delete", vanish)
    result = _undo(library.service, str(restored["restore_run_id"]))

    assert result["failed"][0]["message"] == REFUSALS["missing"]
    assert any("keeps the ratings, plays and tags" in line for line in result["problems"])
    assert _state(library) == before


# -- Stop ------------------------------------------------------------------------------------------


def test_stop_while_the_files_are_read_again_changes_nothing(library: _Library) -> None:
    restored = _restore(library.service, _removed_ids(library.remove()))
    run_id = str(restored["restore_run_id"])
    preview = _preview(library.service, run_id)
    after = _state(library)
    seen: list[tuple[int, int, str]] = []

    result = library.service.execute_recovery_restore_undo(
        restore_run_id=run_id,
        confirmation_id=str(preview["confirmation_id"]),
        synchronize_plex=False,
        is_cancelled=lambda: True,
        progress=lambda done, total, name: seen.append((done, total, name)),
    )

    assert (result["status"], result["moved_count"], result["remaining_count"]) == ("stopped", 0, 1)
    assert _state(library) == after and seen == []
    assert result["undo"]["available"] is False
    with pytest.raises(ValueError, match="stopped"):
        library.service.preview_recovery_restore_undo(
            restore_run_id=run_id, is_cancelled=lambda: True
        )
    assert _undo(library.service, run_id)["status"] == "completed"
