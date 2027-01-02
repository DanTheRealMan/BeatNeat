"""What a person decided, and the cover of an album, survive a stop or an Undo in the Inbox."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3
from tests.unit.automation import test_inbox_run_real as real
from tests.unit.automation import test_inbox_undo_playlists as playlists

from beatneat.application.metadata_mutation import MetadataMutationExecutor
from beatneat.automation import inbox_run as run
from beatneat.automation.playlist_add_programs import Plex
from beatneat.db.review_repository import IdentificationReviewRepository, ReviewDecisionTarget

world, server = real.world, playlists.server


def _stop_before_the_write(world: real.World, monkeypatch: pytest.MonkeyPatch) -> None:
    with monkeypatch.context() as patch:

        def away(*_: Any, **__: Any) -> Any:
            raise OSError("The drive went away.")

        patch.setattr(MetadataMutationExecutor, "apply", away)
        world.check(20)


def _approved(world: real.World, song: Path, candidate: str) -> Any:
    with world.service.session_factory() as session:
        return IdentificationReviewRepository(session).get_approved_decision(song, candidate)


def test_an_inbox_write_that_never_began_leaves_the_approval_usable(
    world: real.World, monkeypatch: pytest.MonkeyPatch
) -> None:
    song = world.song()
    world.doubt.add("Song 1")
    world.check()
    item = world.service._review_queue_item(song)
    assert item is not None
    candidate = item.top_candidate_id
    world.service.approve(song, candidate)
    mine = _approved(world, song, candidate)
    _stop_before_the_write(world, monkeypatch)
    assert real.year(song) is None
    assert _approved(world, song, candidate) == mine
    with world.service.session_factory.begin() as session:
        review = IdentificationReviewRepository(session)
        target = ReviewDecisionTarget(song, candidate)
        assert review.get_approved_decisions([target]) == {candidate: mine}
        assert not review.approval_replaced(mine.id)
        # Apply of an older plan renews what the person approved, never the Inbox's own row.
        review.renew_approved_candidates((target,))
        renewed = review.get_approved_decision(song, candidate)
        assert renewed is not None
        assert (renewed.proposed_album, renewed.proposed_date) == (
            mine.proposed_album,
            mine.proposed_date,
        )


def test_the_next_check_writes_the_values_that_the_person_typed(
    world: real.World, monkeypatch: pytest.MonkeyPatch
) -> None:
    song = world.song()
    world.doubt.add("Song 1")
    world.check()
    world.service.approve_values(
        song,
        title="Typed title",
        artist="Typed artist",
        album="Typed album",
        date="2001",
        evidence_note="The sleeve says so.",
    )
    # An approved song isn't looked up again.
    monkeypatch.setattr(world.service, "process_library", lambda *_a, **_k: {"requested": 0})
    _stop_before_the_write(world, monkeypatch)
    run.answered(world.service, [world.row(song)], now=world.now)
    world.check(20)
    assert world.row(song).state == "filed"
    tags = ID3(song)
    assert [str(tags[name]) for name in ("TIT2", "TPE1", "TALB", "TDRC")] == [
        "Typed title",
        "Typed artist",
        "Typed album",
        "2001",
    ]


@pytest.mark.parametrize("case", ["before the question", "after the question", "one song"])
def test_undo_leaves_the_cover_with_a_song_that_stays(world: real.World, case: str) -> None:
    world.service.update_settings({"path_update_mode": "standardized"})
    world.rules.withdraw_permission(world.inbox)
    world.choose(move=True, destination=str(world.music))
    world.give()
    songs = [world.song("Day/01.mp3", 1), world.song("Night/02.mp3", 2)]
    if case == "one song":
        songs = world.album(3)
    cover = songs[0].with_name("cover.jpg")
    cover.write_bytes(b"album picture")
    world.check()
    number = world.row(songs[0]).run_id
    filed = [world.row(song).library_path for song in songs]
    assert all(filed) and len({place.parent for place in filed if place}) == 1
    picture = filed[0].parent / cover.name
    assert picture.exists() and not cover.exists()
    # The song that took the cover along, and one that stays in the library.
    brought, stays = (-1, 0) if case == "one song" else (0, 1)
    if case == "before the question":
        filed[stays].write_bytes(filed[stays].read_bytes() + b"edited")
    only = {"song": songs[brought]} if case == "one song" else {}
    plan = run.undo_preview(world.service, run_id=number, **only)
    if case == "after the question":
        filed[stays].write_bytes(filed[stays].read_bytes() + b"edited")
        plan = run.undo_execute(world.service, confirmation_id=plan["confirmation_id"])
    assert plan["status"] == "changed"
    held = next(item for item in plan["left"] if item["path"] == str(filed[brought]))
    assert held["reason"] == "whole_album" and held["message"]
    assert picture.exists() and filed[brought].exists() and filed[stays].exists()


def test_undo_of_a_whole_album_still_brings_its_cover_back(world: real.World) -> None:
    world.service.update_settings({"path_update_mode": "standardized"})
    world.rules.withdraw_permission(world.inbox)
    world.choose(move=True, destination=str(world.music))
    world.give()
    songs = world.album(3)
    cover = songs[0].with_name("cover.jpg")
    cover.write_bytes(b"album picture")
    world.check()
    plan = run.undo_preview(world.service, run_id=world.row(songs[0]).run_id)
    done = run.undo_execute(world.service, confirmation_id=plan["confirmation_id"])
    assert (done["status"], done["count"]) == ("undone", 3)
    assert cover.read_bytes() == b"album picture" and all(song.exists() for song in songs)


@pytest.mark.parametrize("program", ["playlist_file", "plex"])
def test_a_song_held_for_its_cover_keeps_its_place_in_the_playlist(
    world: real.World, server: Any, monkeypatch: pytest.MonkeyPatch, program: str
) -> None:
    world.service.update_settings({"path_update_mode": "standardized"})
    world.rules.withdraw_permission(world.inbox)
    world.choose(move=True, destination=str(world.music))
    if program == "plex":
        append = Plex.append

        def one_by_one(to: Plex, key: str, items: list[str]) -> None:
            for item in items:  # The server of the tests takes one song at a time.
                append(to, key, [item])

        monkeypatch.setattr(Plex, "append", one_by_one)
        world.choose(playlist="Starlight", playlist_programs=["plex"], playlist_ids=[["plex", "7"]])
        world.give()
    else:
        playlist = real.into_a_file(world)
    songs = world.album(3)
    cover = songs[0].with_name("cover.jpg")
    cover.write_bytes(b"album picture")
    world.check()
    number = world.row(songs[0]).run_id
    filed = [world.row(song).library_path or song for song in songs]
    if program == "plex":
        settings = world.service._configured_plex()[0]
        monkeypatch.setattr(world.service, "_settings", lambda: settings)

    def listed() -> list[Any]:
        return list(server.keys("7")) if program == "plex" else real.listed(playlist)

    full = listed()
    assert len(full) == 3
    edited, going, held = filed  # The last song took the cover along.
    asked = run.undo_preview(world.service, run_id=number)
    edited.write_bytes(edited.read_bytes() + b"edited")
    # Somebody edited a song after the question: nothing goes, and both songs are named.
    refused = run.undo_execute(world.service, confirmation_id=asked["confirmation_id"])
    assert refused["status"] == "changed"
    assert {item["path"] for item in refused["left"]} == {str(edited), str(held)}
    assert listed() == full and all(path.exists() for path in filed)
    asked = run.undo_preview(world.service, run_id=number)
    assert {item["path"]: item["reason"] for item in asked["left"]} == {
        str(edited): "changed",
        str(held): "whole_album",
    }
    assert sorted(asked["playlist_left"]) == sorted([str(edited), str(held)])
    done = run.undo_execute(world.service, confirmation_id=asked["confirmation_id"])
    assert (done["status"], done["count"]) == ("partial", 1)
    assert listed() == [full[0], full[2]]
    assert held.with_name("cover.jpg").exists() and not going.exists()
    # A song that isn't there any more needs no cover. What stays in the playlist is named.
    edited.unlink()
    asked = run.undo_preview(world.service, run_id=number)
    assert [item["path"] for item in asked["items"]] == [str(held)]
    assert [item["path"] for item in asked["playlist_entries"]] == [str(held)]
    done = run.undo_execute(world.service, confirmation_id=asked["confirmation_id"])
    assert done["count"] == 1 and songs[2].exists()
    assert cover.read_bytes() == b"album picture"


def test_the_last_song_of_an_album_goes_back_with_its_cover(world: real.World) -> None:
    world.service.update_settings({"path_update_mode": "standardized"})
    world.rules.withdraw_permission(world.inbox)
    world.choose(move=True, destination=str(world.music))
    world.give()
    songs = world.album(3)
    cover = songs[0].with_name("cover.jpg")
    cover.write_bytes(b"album picture")
    world.check()
    number = world.row(songs[0]).run_id
    for song in songs:
        assert not cover.exists()
        plan = run.undo_preview(world.service, run_id=number, song=song)
        done = run.undo_execute(world.service, confirmation_id=plan["confirmation_id"])
        assert (done["status"], done["left"]) == ("undone", []) and song.exists()
    assert cover.read_bytes() == b"album picture"
