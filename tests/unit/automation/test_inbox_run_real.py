"""The Inbox run on a real made-up library: the real service, permission, arrivals and journal.

Only the two parts that aren't built yet are left out: the comparison of copies and the move.
"""

from __future__ import annotations

import contextlib
import os
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from mutagen import MutagenError
from mutagen.id3 import ID3
from sqlalchemy import select
from tests.naming_fixtures import NamedLibrary, named_library
from tests.unit.automation.test_v0782_full_auto_plan import _CANONICAL, _NoArtwork
from tests.unit.automation.test_v0930_release_folders import researched

from beatneat.application import filename_rename, move_folders
from beatneat.application.filename_rename import FilenameRenameService
from beatneat.application.inbox_rules import InboxRules
from beatneat.automation import inbox_run as run
from beatneat.automation import service as automation_module
from beatneat.automation.full_auto_plan import FullAutoPlanner
from beatneat.db.inbox_repository import InboxRepository
from beatneat.db.models import IdentificationCandidateModel, InventoryRecordModel
from beatneat.domain.inbox import ArrivedSong, InboxGrant

ALBUM = "7a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"


_actual_compare = run._compare


class World:
    """One Inbox folder that may write, and a service that knows an answer for every song."""

    def __init__(self, library: NamedLibrary, base: Path) -> None:
        self.service, self.music, self.base = library.service, library.root, base
        self.inbox = base / "Inbox"
        self.inbox.mkdir()
        self.new = NamedLibrary(library.service, self.inbox)
        self.now = datetime.now(UTC) + timedelta(hours=1)
        self.year = "1969"
        self.doubt: set[str] = set()  # titles without a sure answer
        self.asked: list[Path] = []  # every song that was looked up
        self.service.derived_writes_gate = lambda: True
        self.service.update_settings(
            {
                "intake_folders": [str(self.inbox)],
                "plex_sync_mode": "manual",
                "full_auto_processing_enabled": True,
                "online_lookup_enabled": True,
            }
        )
        self.rules = InboxRules(self.service.session_factory)
        self.choose(tempo_key=False, mood=False, move=False, playlist=None, repair=False)
        self.choose(check_schedule="every_15_minutes")
        self.give()

    def choose(self, *, folder: Path | None = None, **choices: object) -> None:
        change = self.rules.change(folder or self.inbox, choices, in_window=True)
        assert change.folder.permission != "given" or not change.asks

    def give(self, folder: Path | None = None) -> InboxGrant:
        shown = self.rules.preview_permission(folder or self.inbox)
        assert shown.problem is None
        self.rules.give_permission(folder or self.inbox, shown.confirmation_id)
        grant = self.rules.grant(folder or self.inbox)
        assert grant is not None
        return grant

    def song(self, place: str = "Coastlines/01 - Song 1.mp3", number: int = 1) -> Path:
        return self.new.song(place, title=f"Song {number}", track=number, scan=False)

    def album(self, songs: int, folder: str = "Coastlines") -> list[Path]:
        return [self.song(f"{folder}/{n:02d} - Song {n}.mp3", n) for n in range(1, songs + 1)]

    def look_up(self, paths: list[Path], **_: Any) -> dict[str, Any]:
        """What the music sources would say: the same song, with a year."""

        for path in paths:
            self.asked.append(path)
            with contextlib.suppress(MutagenError):  # nobody can read a damaged one
                ID3(path)
                researched(
                    self.new, path, approve=False, secondary=(), duration=0.7, year=self.year
                )
        with self.service.session_factory.begin() as session:
            for row in session.scalars(select(InventoryRecordModel)):
                row.provider_lookup_state = "completed"
                if row.review_state != "approved" and row.candidate_count:
                    row.review_state = "required"
            for candidate in session.scalars(select(IdentificationCandidateModel)):
                if candidate.status not in {"selected", "applied"}:
                    candidate.provider = "musicbrainz-deep-research"
                    candidate.release_group_id = ALBUM
                    sure = 0.4 if candidate.title in self.doubt else 0.98
                    candidate.recording_confidence_score = candidate.confidence_score = sure
                    candidate.query_summary = _CANONICAL
        return {"requested": len(paths)}

    def check(self, minutes: float = 0, **options: Any) -> dict[str, Any]:
        self.now += timedelta(minutes=minutes)
        return run.tick(self.service, now=self.now, **options)

    def stop_after(self, step: str) -> None:
        """The program ends right after this step was saved."""

        def ends(done: int, total: int, name: str) -> None:
            if name == step:
                raise InterruptedError

        with pytest.raises(InterruptedError):
            self.check(checkpoint=ends)

    def rows(self, folder: Path | None = None) -> list[ArrivedSong]:
        with self.service.session_factory() as session:
            return list(InboxRepository(session).page(folder or self.inbox, limit=1_000)[0])

    def row(self, path: Path) -> ArrivedSong:
        return next(row for row in self.rows() if row.path == path)

    def reason(self) -> str:
        return str(run.status(self.service)["folders"][0]["reason"])


def year(path: Path) -> str | None:
    tag = ID3(path).get("TDRC")
    return None if tag is None else str(tag)


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[World]:
    monkeypatch.setattr(run, "app_fills_screen", lambda: False)
    monkeypatch.setattr(run, "_compare", lambda context: None)
    monkeypatch.setattr(
        automation_module, "create_artwork_discovery_service", lambda *_a, **_k: _NoArtwork()
    )
    # ``look_up`` stands for all sources, so nothing else is due.
    monkeypatch.setattr(FullAutoPlanner, "_research_due", lambda *_: {})
    with named_library(tmp_path, path_update_mode="keep_current") as library:
        made = World(library, tmp_path)
        monkeypatch.setattr(library.service, "process_library", made.look_up)
        yield made


def test_saved_names_and_questions_follow_a_real_move(world: World) -> None:
    world.rules.withdraw_permission(world.inbox)
    world.choose(move=True, destination=str(world.music))
    world.give()
    first, second = world.album(2)
    world.doubt.add("Song 2")
    progress = []

    def look(_done: int, _total: int, step: str) -> None:
        if step == "file":
            progress.append(run.live_progress())

    world.check(checkpoint=look)
    assert progress[-1]["filed"] == 1 and progress[-1]["waits"] == 1
    moved = world.row(first).library_path
    assert moved and moved.is_relative_to(world.music) and moved.exists() and not first.exists()
    assert world.row(second).state == "waits"
    # A later delivery and a changed proposal must not rewrite what this run saw.
    world.new.song("Coastlines/01 - Song 1.mp3", title="Another song", scan=False)
    with world.service.session_factory.begin() as session:
        for candidate in session.scalars(select(IdentificationCandidateModel)):
            candidate.title = "Proposed title"
    page = run.arrivals_list(world.service)["items"]
    history = run.arrivals_list(world.service, by_run=True)["items"][0]["songs"]
    for items in (page, history):
        filed, waits = sorted(items, key=lambda item: item["path"])
        assert filed["library_path"] == str(moved)
        assert filed["title"] == "Song 1" and waits["title"] == "Song 2"
        assert waits["artist"] == "The Alders" and waits["album"] == "Coastlines"
        assert waits["message"] == "The sources could not confirm this song."
        assert waits["answer"] == "choose"
    assert page[0]["album_filed"] == 1 and page[0]["album_total"] == 2
    waiting = run.arrivals_list(world.service, state="waits", limit=1)["items"][0]
    assert waiting["album_filed"] == 1 and waiting["album_total"] == 2


def test_no_answer_is_distinct_from_an_unfinished_search(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = world.song()
    ID3(path).delete(path)

    def no_matches(*args: Any, **kwargs: Any) -> dict[str, Any]:
        with world.service.session_factory.begin() as session:
            for record in session.scalars(select(InventoryRecordModel)):
                record.provider_lookup_state = "no_match"
        return {}

    monkeypatch.setattr(world.service, "process_library", no_matches)
    monkeypatch.setattr(
        world.service,
        "plan_full_auto",
        lambda *_a, **_k: {
            "items": [{"path": str(path), "tier": "none", "requires_attention": True}]
        },
    )
    world.check()
    item = run.arrivals_list(world.service)["items"][0]
    assert item["message"] == "No source knows this song."
    assert item["answer"] == "name" and item["untagged"] and not item.get("title")


def test_copy_question_keeps_the_compared_path_separate_from_the_destination(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.unit.application.test_v0913_inbox_copies_moves import Copies

    world.rules.withdraw_permission(world.inbox)
    world.choose(copies="ask")
    world.give()
    old = NamedLibrary(world.service, world.music).song("First.mp3", title="Song 1")
    new = world.song()
    read = run._read

    def together(context: run.Context) -> None:
        read(context)
        Copies(world).same_sound(old, new)

    monkeypatch.setattr(run, "_read", together)
    monkeypatch.setattr(run, "_compare", _actual_compare)
    world.check()
    item = run.arrivals_list(world.service)["items"][0]
    assert item["reason"] == "copy" and item["library_path"] is None
    assert item["compare_path"] == str(old) and item["answer"] == "compare"
    assert item["message"] == "You already have this song. Both are equally good."
    assert old.exists() and new.exists()


@pytest.mark.parametrize(
    ("reason", "expected"),
    [
        (
            "proposal_names_another_version",
            "The proposed version differs from the one in the file.",
        ),
        ("proposal_names_another_act", "The proposed artist differs from the artist in the file."),
        ("proposal_without_release", "The sources could not confirm the album."),
    ],
)
def test_review_uses_the_saved_hold_even_after_a_new_search(
    world: World, monkeypatch: pytest.MonkeyPatch, reason: str, expected: str
) -> None:
    path = world.song()
    monkeypatch.setattr(
        world.service,
        "plan_full_auto",
        lambda *_a, **_k: {
            "items": [{"path": str(path), "hold": {"reason": reason}, "requires_attention": True}]
        },
    )
    world.check()
    assert run.arrivals_list(world.service)["items"][0]["message"] == expected


def test_new_songs_get_their_year_and_undo_gives_back_every_byte(world: World) -> None:
    songs = world.album(3)
    before = {song: song.read_bytes() for song in songs}
    assert world.check()["status"] == "checked"
    assert {song: world.row(song).state for song in songs} == dict.fromkeys(songs, "filed")
    assert [year(song) for song in songs] == ["1969"] * 3
    # The next checks leave them alone.
    after = {song: song.read_bytes() for song in songs}
    for _ in range(3):
        world.check(60)
    assert {song: song.read_bytes() for song in songs} == after
    assert len(world.asked) == 3
    shown = run.undo_preview(world.service, run_id=world.row(songs[0]).run_id)
    assert shown["status"] == "ready"
    done = run.undo_execute(world.service, confirmation_id=shown["confirmation_id"])
    assert (done["status"], done["count"]) == ("undone", 3)
    assert {song: song.read_bytes() for song in songs} == before
    world.check(60)
    assert {world.row(song).state for song in songs} == {"undone"}
    assert {song: song.read_bytes() for song in songs} == before


@pytest.mark.parametrize("unmounted", [False, True], ids=["missing", "unmounted"])
def test_songs_wait_while_the_library_is_away_and_then_go_on(
    world: World, monkeypatch: pytest.MonkeyPatch, unmounted: bool
) -> None:
    """Its drive goes away in the middle of a check. ``unmounted``: an empty folder stays."""

    world.rules.withdraw_permission(world.inbox)
    world.choose(move=True, destination=str(world.music))
    world.give()
    here = NamedLibrary(world.service, world.music).song("Ann Example/Lake.mp3", title="Lake")
    songs = world.album(2)
    kept = world.base / "the drive"
    move, device = FilenameRenameService._move_member, move_folders._device

    def leave() -> None:
        world.music.rename(kept)
        if unmounted:
            world.music.mkdir()

    def come_back() -> None:
        if unmounted:
            world.music.rmdir()
        kept.rename(world.music)

    def away(member: Any, **options: Any) -> None:
        if not kept.exists():
            leave()
        move(member, **options)

    def other(folder: Path) -> int | None:
        found = device(folder)
        return -1 if found is not None and kept.exists() and folder == world.music else found

    monkeypatch.setattr(move_folders, "_device", other)
    with monkeypatch.context() as patch:
        patch.setattr(FilenameRenameService, "_move_member", staticmethod(away))
        world.check()
    for _ in range(2):
        assert all(song.is_file() for song in songs)
        assert {(row.state, row.reason) for row in world.rows()} == {("waits", "away")}
        assert unmounted is world.music.exists()
        assert not unmounted or not any(world.music.iterdir())
        world.check(60)

    come_back()
    world.check(60)
    assert {row.state for row in world.rows()} == {"filed"}
    assert not any(song.exists() for song in songs)
    assert here.exists() and len([path for path in world.music.rglob("*") if path.is_file()]) == 3

    leave()
    shown = run.undo_preview(world.service, run_id=world.rows()[0].run_id)
    assert (shown["status"], {line["message"] for line in shown["left"]}) == (
        "changed",
        {move_folders.AWAY},
    )
    come_back()
    shown = run.undo_preview(world.service, run_id=world.rows()[0].run_id)
    assert run.undo_execute(world.service, confirmation_id=shown["confirmation_id"])["count"] == 2
    assert all(song.is_file() for song in songs)


def test_a_move_that_waits_for_the_library_is_settled_without_the_permission_too(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.rules.withdraw_permission(world.inbox)
    world.choose(move=True, destination=str(world.music))
    world.give()
    (song,) = world.album(1)
    kept, copy = world.base / "the drive", filename_rename._verified_copy

    def cut(*paths: Any, **options: Any) -> None:
        copy(*paths, **options)
        if options.get("for_move"):
            world.music.rename(kept)

    with monkeypatch.context() as patch:
        patch.setattr(filename_rename, "_verified_copy", cut)
        world.check()
    world.check(60)
    assert (world.row(song).state, world.row(song).reason) == ("waits", "away")
    assert not world.music.exists() and [path for path in kept.rglob("*") if path.is_file()]

    world.rules.withdraw_permission(world.inbox)
    kept.rename(world.music)
    world.check(60)
    assert song.exists() and not [path for path in world.music.rglob("*") if path.is_file()]
    assert world.row(song).state == "waits" and world.row(song).reason != "away"
    world.give()
    world.check(60)
    assert world.row(song).state == "filed" and not song.exists()


def test_the_same_name_once_more_is_a_new_song(world: World) -> None:
    song = world.song()
    world.check()
    assert year(song) == "1969"
    song.unlink()
    world.check(60)
    world.song(number=2)
    world.check(60)
    assert (year(song), world.row(song).state) == ("1969", "filed")
    assert len(world.rows()) == 2


def test_a_song_put_back_as_it_was_is_not_lost_after_the_first_copy(world: World) -> None:
    """Newest first: an older line of the same place must never decide."""

    song = world.song()
    first = song.read_bytes()
    world.check()
    os.utime(song, ns=(1, song.stat().st_mtime_ns + 10**9))
    song.write_bytes(first)
    world.check(60)
    world.check(60)
    assert world.row(song).state == "filed"
    assert year(song) == "1969"
    # Undo of the first run doesn't touch the second song, though its bytes are the same.
    newer, older = (row.run_id for row in world.rows())
    shown = run.undo_preview(world.service, run_id=older)
    assert (shown["status"], shown["left"][0]["reason"]) == ("changed", "changed")
    assert run.undo_preview(world.service, run_id=newer)["status"] == "ready"


def test_a_choice_switched_off_after_a_stop_is_not_written(world: World) -> None:
    song = world.song()
    before = song.read_bytes()
    world.stop_after("measure")
    world.choose(tags=False)
    world.check(20)
    assert song.read_bytes() == before


def test_a_field_protected_after_a_stop_is_not_written(world: World) -> None:
    """Less is allowed now, so the permission stays; the plan from before it must not."""

    song = world.song()
    before = song.read_bytes()
    world.stop_after("measure")
    world.service.update_settings({"field_policy_date": "never_change"})
    world.check(20)
    assert song.read_bytes() == before


def test_one_waiting_song_does_not_stop_the_folder(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = world.song("One/01 - Song 1.mp3", 1)
    world.stop_after("measure")
    world.choose(loudness="off")
    world.choose(playlist="Party")
    second = world.song("Two/02 - Song 2.mp3", 2)
    before = [song.read_bytes() for song in (first, second)]
    world.check(20)
    # A missing program affects the entire folder, including the interrupted song.
    assert [song.read_bytes() for song in (first, second)] == before
    assert [world.row(song).reason for song in (first, second)] == ["playlist_program"] * 2
    world.choose(playlist="")

    def first_waits(context: run.Context) -> None:
        if first in context.paths:
            raise run.Wait("playlist_retry")

    monkeypatch.setattr(run, "_playlist", first_waits)
    world.check(20)
    assert [year(first), year(second)] == ["1969", "1969"]
    assert world.row(first).reason == "playlist_retry"
    assert world.row(second).state == "filed"
    assert world.reason() == ""


def test_a_song_written_and_then_waiting_keeps_its_place(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """BeatNeat changed the file itself: that is no new song."""

    song = world.song()

    def wait(context: run.Context) -> None:
        raise run.Wait("playlist_retry")

    monkeypatch.setattr(run, "_playlist", wait)
    world.check()
    row = world.row(song)
    assert (row.state, row.reason, year(song)) == ("waits", "playlist_retry", "1969")
    world.check(20)
    again = world.row(song)
    assert (again.id, again.run_id, again.step) == (row.id, row.run_id, row.step)
    assert len(world.asked) == 1
    monkeypatch.setattr(run, "_playlist", lambda context: None)
    world.check(20)
    assert world.row(song).state == "filed"
    assert run.undo_preview(world.service, run_id=row.run_id)["status"] == "ready"


def test_a_folder_inside_a_folder_has_its_own_songs(world: World) -> None:
    inner = world.inbox / "Inner"
    inner.mkdir()
    world.service.update_settings({"intake_folders": [str(world.inbox), str(inner)]})
    outside = world.song("Outer/01 - Song 1.mp3", 1)
    inside = world.song("Inner/Album/02 - Song 2.mp3", 2)
    before = inside.read_bytes()
    world.check()
    # Nobody allowed anything in the inner folder.
    assert inside.read_bytes() == before
    assert year(outside) == "1969"
    assert [row.path for row in world.rows()] == [outside]
    assert [(row.path, row.reason) for row in world.rows(inner)] == [(inside, "prepared")]
    world.choose(folder=inner, tempo_key=False, mood=False, move=False, playlist=None)
    world.choose(folder=inner, check_schedule="every_15_minutes")
    world.give(inner)
    world.check(20)
    assert year(inside) == "1969"


def test_a_prepared_song_is_read_once(world: World) -> None:
    world.rules.withdraw_permission(world.inbox)
    song = world.song()
    before = song.read_bytes()
    plans: list[int] = []
    plan = world.service.plan_full_auto

    def count(paths: Any, **options: Any) -> Any:
        plans.append(len(paths))
        return plan(paths, **options)

    world.service.plan_full_auto = count  # type: ignore[method-assign]
    for _ in range(4):
        world.check(20)
    assert world.row(song).reason == "prepared"
    assert len(plans) == 1 and song.read_bytes() == before
    world.give()
    world.check(20)
    assert year(song) == "1969"


@pytest.mark.parametrize("allowed", (True, False))
def test_the_folder_needs_no_setting_of_full_auto(world: World, allowed: bool) -> None:
    """It is off in a new library. The permission of the folder is its own."""

    world.service.update_settings({"full_auto_processing_enabled": False})
    if not allowed:
        world.rules.withdraw_permission(world.inbox)
    song = world.song()
    world.check()
    row = world.row(song)
    assert (row.state, row.reason) == (("filed", "") if allowed else ("waits", "prepared"))
    assert year(song) == ("1969" if allowed else None)


def test_without_online_lookup_the_folder_only_prepares(world: World) -> None:
    song = world.song()
    before = song.read_bytes()
    world.service.update_settings({"online_lookup_enabled": False})
    world.check()
    assert (world.row(song).reason, world.reason()) == ("offline", "offline")
    assert song.read_bytes() == before
    world.service.update_settings({"online_lookup_enabled": True})
    world.check(20)
    assert year(song) == "1969"


def test_a_damaged_song_is_named_as_damaged(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    _, bad = world.album(2)
    bad.write_bytes(b"ID3" + b"\0" * 2_000)
    world.check()
    row = world.row(bad)
    assert (row.state, row.reason) == ("waits", "damaged"), row
    listed = run.arrivals_list(world.service, state="waits")["items"]
    assert [item["message"] for item in listed if item["path"] == str(bad)] == [
        "This file is damaged. BeatNeat left it as it is."
    ]


def test_a_song_that_is_right_already_does_not_ask(world: World) -> None:
    song = world.new.song(
        "Coastlines/01 - Song 1.mp3", title="Song 1", track=1, year="1969", scan=False
    )
    before = song.read_bytes()
    world.check()
    assert (world.row(song).state, song.read_bytes()) == ("filed", before)


def test_a_song_the_person_decided_goes_on(world: World) -> None:
    song = world.song()
    world.doubt.add("Song 1")
    world.check()
    row = world.row(song)
    assert (row.state, row.reason) == ("waits", "review")
    item = world.service._review_queue_item(song)
    assert item is not None
    world.service.approve(song, item.top_candidate_id)
    run.answered(world.service, [row], now=world.now)
    world.check(20)
    assert (world.row(song).state, year(song)) == ("filed", "1969")


def test_one_changed_song_does_not_keep_the_others_from_undo(world: World) -> None:
    songs = world.album(3)
    before = {song: song.read_bytes() for song in songs}
    world.check()
    songs[1].write_bytes(songs[1].read_bytes() + b"mine")
    mine = songs[1].read_bytes()
    number = world.row(songs[0]).run_id
    shown = run.undo_preview(world.service, run_id=number)
    done = run.undo_execute(world.service, confirmation_id=shown["confirmation_id"])
    assert (done["status"], done["count"]) == ("partial", 2)
    assert [(item["path"], item["reason"]) for item in done["left"]] == [(str(songs[1]), "changed")]
    assert [song.read_bytes() for song in songs] == [before[songs[0]], mine, before[songs[2]]]
    # The person puts the song back as BeatNeat left it: now it can go back too.
    songs[1].write_bytes(mine[:-4])
    shown = run.undo_preview(world.service, run_id=number)
    done = run.undo_execute(world.service, confirmation_id=shown["confirmation_id"])
    assert (done["status"], done["count"]) == ("undone", 1)
    assert {song: song.read_bytes() for song in songs} == before


@pytest.mark.parametrize("when", ("before", "after"))
def test_a_stop_inside_a_write_is_settled_at_the_next_check(
    world: World, monkeypatch: pytest.MonkeyPatch, when: str
) -> None:
    """The journal knows whether the song was written: exactly once, and it goes on."""

    song = world.song()
    write: Callable[..., Any] = run._apply_tags

    def ends(context: run.Context, plan: Any) -> Any:
        if when == "after":
            write(context, plan)
        raise SystemExit

    monkeypatch.setattr(run, "_apply_tags", ends)
    with pytest.raises(SystemExit):
        world.check()
    monkeypatch.setattr(run, "_apply_tags", write)
    before = song.read_bytes()
    world.check(20)
    assert (world.row(song).state, year(song)) == ("filed", "1969")
    assert (song.read_bytes() == before) is (when == "after")
    number = world.row(song).run_id
    assert run.undo_preview(world.service, run_id=number)["status"] == "ready"


def test_a_clock_that_was_wrong_does_not_stop_the_checks(world: World) -> None:
    right = world.now
    world.now = right + timedelta(days=900)
    world.check()
    world.now = right
    song = world.song()
    world.check(20)
    assert year(song) == "1969"


def test_a_song_from_the_future_is_taken(world: World) -> None:
    song = world.song()
    later = int((world.now + timedelta(days=700)).timestamp() * 1e9)
    os.utime(song, ns=(later, later))
    world.check()
    world.check(20)
    assert year(song) == "1969"


def test_an_empty_file_is_named_and_holds_nobody(world: World) -> None:
    song = world.song()
    empty = song.with_name("02 - Song 2.mp3")
    empty.write_bytes(b"")
    world.check()
    world.check(60 * 24)
    assert year(song) == "1969"
    assert world.row(empty).reason == "empty"


def test_more_loose_songs_than_one_run_takes(world: World) -> None:
    world.service.update_settings({"intake_run_songs": 25})
    for number in range(1, 31):
        world.song(f"{number:02d} - Song {number}.mp3", number)
    world.check()
    states = [(row.state, row.reason) for row in world.rows()]
    assert states == [("filed", "")] * 30
    assert len({row.run_id for row in world.rows()}) == 2


def test_an_error_in_one_folder_leaves_the_others_alone(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    second = world.base / "Second"
    second.mkdir()
    world.service.update_settings({"intake_folders": [str(world.inbox), str(second)]})
    world.choose(
        folder=second,
        tempo_key=False,
        mood=False,
        move=False,
        playlist=None,
        repair=False,
    )
    world.give(second)
    other = NamedLibrary(world.service, second).song(
        "Two/01 - Song 1.mp3", title="Song 1", track=1, scan=False
    )
    read = run.arrivals

    def arrivals(folder: Path, *rest: Any, **options: Any) -> Any:
        if folder == world.inbox:
            raise TypeError("made up")
        return read(folder, *rest, **options)

    monkeypatch.setattr(run, "arrivals", arrivals)
    assert world.check()["status"] == "incomplete"
    assert year(other) == "1969"
    assert world.reason() == "failed"


def test_a_song_that_can_not_be_read_holds_no_other_folder(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    bad, good = world.song("Bad/01 - Song 1.mp3"), world.song("Good/02 - Song 2.mp3", 2)
    scan = world.service.scan

    def fails(*, selected_files: list[Path], **options: Any) -> Any:
        if bad in selected_files:
            raise OSError("made up")  # so the song never gets into the library's list
        return scan(selected_files=selected_files, **options)

    monkeypatch.setattr(world.service, "scan", fails)
    world.check()
    assert (world.row(bad).state, world.row(bad).reason) == ("waits", "failed")
    assert year(good) == "1969"


def test_less_allowed_in_the_middle_of_a_run_counts_for_the_next_song(world: World) -> None:
    songs = world.album(3)

    def protect(done: int, total: int, step: str) -> None:
        if step == "write" and done == 0 and year(songs[0]):
            world.service.update_settings({"field_policy_date": "never_change"})

    world.check(checkpoint=protect)
    assert [year(song) for song in songs] == ["1969", None, None]
    world.check(1)
    assert [year(song) for song in songs] == ["1969", None, None]
    assert {world.row(song).state for song in songs} == {"filed"}


def test_a_worker_without_the_permission_writes_nothing(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The grant of a run doesn't reach other threads. The journal must not take that for a tool
    that the person uses by hand."""

    from contextlib import nullcontext

    song = world.song()
    before = song.read_bytes()
    monkeypatch.setattr(run, "running", lambda grant: nullcontext())
    world.check()
    assert song.read_bytes() == before
    assert world.reason() == "permission"


def test_the_permission_of_a_folder_covers_no_song_of_the_library(world: World) -> None:
    from beatneat.application.inbox_rules import running

    library = NamedLibrary(world.service, world.music)
    song = library.song("Coastlines/01 - Song 1.mp3", title="Song 1")
    candidate = researched(library, song, secondary=(), duration=0.7)
    before = song.read_bytes()
    with running(world.rules.grant(world.inbox)), pytest.raises(RuntimeError) as refused:
        library.apply(song, candidate)
    assert run._refused(refused.value) and song.read_bytes() == before


def test_the_permission_of_a_folder_repairs_no_song_of_the_library(world: World) -> None:
    from tests.unit.automation.test_v0861_repair_on_apply import _truncated

    from beatneat.application.inbox_rules import running

    world.rules.change(world.inbox, {"repair": True}, in_window=True)
    grant = world.give()
    song = NamedLibrary(world.service, world.music).song(
        "Coastlines/01 - Song 1.mp3", title="Song 1"
    )
    song.write_bytes(_truncated(song.read_bytes()))
    world.service.scan(selected_files=[song])
    before = song.read_bytes()
    shown = world.service.preview_truncated_frame_repair([song])
    assert shown["repairable_count"] == 1
    with running(grant), contextlib.suppress(RuntimeError, ValueError):
        world.service.execute_truncated_frame_repair([song], shown["preview_id"])
    assert song.read_bytes() == before
    # By hand, without a folder's permission, the same repair goes through.
    shown = world.service.preview_truncated_frame_repair([song])
    world.service.execute_truncated_frame_repair([song], shown["preview_id"])
    assert song.read_bytes() != before


def test_a_song_that_gets_a_cover_waits(world: World) -> None:
    """The run writes no covers yet. With them switched on, the person writes these songs."""

    world.service.update_settings({"embed_artwork": True})
    if world.rules.grant(world.inbox) is None:
        world.give()
    song = world.song()
    before = song.read_bytes()
    world.check()
    assert (world.row(song).state, world.row(song).reason) == ("waits", "cover")
    assert song.read_bytes() == before


def test_the_decision_in_review_is_noticed(world: World) -> None:
    """Whoever approves a waiting song in Review doesn't have to tell the Inbox as well."""

    song = world.song()
    world.doubt.add("Song 1")
    world.check()
    item = world.service._review_queue_item(song)
    assert item is not None
    world.check(20)
    assert (world.row(song).state, year(song)) == ("waits", None)
    world.service.approve(song, item.top_candidate_id)
    world.check(20)
    assert (world.row(song).state, year(song)) == ("filed", "1969")


def test_a_song_that_the_person_took_away_is_forgotten(world: World) -> None:
    song = world.song()
    world.doubt.add("Song 1")
    world.check()
    assert world.row(song).reason == "review"
    song.unlink()
    world.check(20)
    assert world.rows() == []


def test_undo_goes_on_after_a_stop(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    songs = world.album(3)
    before = [song.read_bytes() for song in songs]
    world.check()
    number = world.row(songs[0]).run_id
    undo = world.service.undo_review_apply
    seen: list[str] = []

    def ends(operation: str, **options: Any) -> Any:
        result = undo(operation, **options)
        seen.append(operation)
        if len(seen) == 2:
            raise SystemExit
        return result

    monkeypatch.setattr(world.service, "undo_review_apply", ends)
    shown = run.undo_preview(world.service, run_id=number)
    with pytest.raises(SystemExit):
        run.undo_execute(world.service, confirmation_id=shown["confirmation_id"])
    world.check(20)  # a check in between picks none of them up
    # The last song goes back first.
    assert [world.row(song).state for song in songs] == ["waits", "waits", "undone"]
    assert world.row(songs[1]).reason == "undo"
    shown = run.undo_preview(world.service, run_id=number)
    done = run.undo_execute(world.service, confirmation_id=shown["confirmation_id"])
    assert (done["status"], done["count"]) == ("undone", 2)
    assert [song.read_bytes() for song in songs] == before
    assert len(seen) == len(set(seen)) == 3
    assert run.undo_preview(world.service, run_id=number)["status"] == "empty"


def test_undo_after_the_folder_left_the_list(world: World) -> None:
    song = world.song()
    before = song.read_bytes()
    world.check()
    number = world.row(song).run_id
    world.service.update_settings({"intake_folders": []})
    shown = run.undo_preview(world.service, run_id=number)
    done = run.undo_execute(world.service, confirmation_id=shown["confirmation_id"])
    assert (done["status"], song.read_bytes()) == ("undone", before)


def test_undo_waits_while_the_folder_is_checked(world: World) -> None:
    song = world.song()
    world.check()
    shown = run.undo_preview(world.service, run_id=world.row(song).run_id)
    world.song("Next/02 - Song 2.mp3", 2)
    answers = []

    def undo(done: int, total: int, step: str) -> None:
        answers.append(
            run.undo_execute(world.service, confirmation_id=shown["confirmation_id"])["status"]
        )

    world.check(20, checkpoint=undo)
    assert set(answers) == {"busy"}


@pytest.mark.parametrize("stop", ("none", "before", "after"))
def test_a_faulty_ending_is_repaired_once_and_comes_back_with_undo(
    world: World, monkeypatch: pytest.MonkeyPatch, stop: str
) -> None:
    from tests.unit.automation.test_v0861_repair_on_apply import _truncated

    from beatneat.application.truncated_frame_repair import locate_truncated_final_frame

    world.rules.change(world.inbox, {"repair": True}, in_window=True)
    assert world.give().choices.repair
    song = world.song()
    song.write_bytes(_truncated(song.read_bytes()))
    before = song.read_bytes()
    assert locate_truncated_final_frame(before) is not None
    if stop != "none":
        repair = run._fix

        def ends(context: run.Context, plan: Any) -> Any:
            if stop == "after":
                repair(context, plan)
            raise SystemExit

        monkeypatch.setattr(run, "_fix", ends)
        with pytest.raises(SystemExit):
            world.check()
        monkeypatch.setattr(run, "_fix", repair)
    world.check(20)
    row = world.row(song)
    assert (row.state, row.reason, year(song)) == ("filed", "", "1969")
    assert locate_truncated_final_frame(song.read_bytes()) is None
    shown = run.undo_preview(world.service, run_id=row.run_id)
    done = run.undo_execute(world.service, confirmation_id=shown["confirmation_id"])
    assert (done["status"], song.read_bytes()) == ("undone", before)


def test_a_new_number_keeps_the_total(world: World) -> None:
    """A number and its total are one value in the file."""

    from mutagen.id3 import TRCK

    song = world.song()
    tags = ID3(song)
    tags.add(TRCK(encoding=3, text=["1/12"]))
    tags.save(song)
    plan = world.service.plan_full_auto

    def other(paths: Any, **options: Any) -> Any:
        found = plan(paths, **options)
        found["items"][0]["fields"]["write"] = {"track_number": {"planned": 3}}
        return found

    world.service.plan_full_auto = other  # type: ignore[method-assign]
    world.choose(album_wait_minutes=0)
    world.check()
    assert world.row(song).state == "filed"
    assert str(ID3(song)["TRCK"]) == "3/12"


def test_pause_ends_the_reading_of_new_songs(world: World) -> None:
    song = world.song()
    look_up = world.look_up

    def paused(paths: list[Path], *, is_cancelled: Callable[[], bool], **_: Any) -> Any:
        run.pause(world.service, world.inbox)
        deadline = time.monotonic() + 5
        while not is_cancelled():
            assert time.monotonic() < deadline
        return {"cancelled": True}

    world.service.process_library = paused  # type: ignore[method-assign,assignment]
    world.check()
    assert world.reason() == "person"
    world.service.process_library = look_up  # type: ignore[method-assign,assignment]
    run.resume(world.service, world.inbox)
    world.check(1)
    assert year(song) == "1969"


def test_too_many_songs_go_on_after_the_person_allowed_it_again(world: World) -> None:
    from sqlalchemy import text

    world.choose(daily_limit=250)
    song = world.song()
    before = song.read_bytes()
    with world.service.session_factory.begin() as session:
        others = [ArrivedSong(world.inbox / f"{n}.mp3", world.inbox, 1, 1) for n in range(251)]
        InboxRepository(session).add(others)
        session.execute(text("UPDATE inbox_arrivals SET state='filed', landed=landed+5"))
    world.check()
    assert (world.row(song).reason, song.read_bytes()) == ("daily_limit", before)
    world.check(60 * 24)
    assert (world.row(song).reason, song.read_bytes()) == ("daily_limit", before)
    with world.service.session_factory.begin() as session:
        session.execute(text("UPDATE inbox_arrivals SET landed=landed-60"))
    world.give()
    world.check(20)
    assert (world.row(song).state, year(song)) == ("filed", "1969")


def into_a_file(world: World) -> Path:
    """The folder also adds its songs to a playlist file. Gives the place of that file."""

    lists = world.base / "Lists"
    lists.mkdir()
    choices = {"playlist_programs": ["playlist_file"], "playlist_folder": str(lists)}
    world.rules.change(world.inbox, {**choices, "playlist": "New songs"}, in_window=True)
    world.give()
    return lists / "New songs.m3u8"


def listed(playlist: Path) -> list[str]:
    lines = playlist.read_text("utf-8").splitlines() if playlist.exists() else []
    return [Path(line).name for line in lines if line and not line.startswith("#")]


def take_back(world: World, song: Path) -> Any:
    shown = run.undo_preview(world.service, run_id=world.row(song).run_id)
    return run.undo_execute(world.service, confirmation_id=shown["confirmation_id"])


@pytest.mark.parametrize("move", [False, True])
def test_everything_groups_the_inbox_writes_and_addition_with_run_undo(
    world: World, move: bool
) -> None:
    from beatneat.application.activity_feed import find_entry, read_activity, read_activity_detail

    if move:
        world.rules.withdraw_permission(world.inbox)
        world.choose(move=True, destination=str(world.music))
    into_a_file(world)
    songs = world.album(3)
    world.check()
    key = world.row(songs[0]).run_id
    feed = read_activity(world.service.session_factory, offset=0)
    entries = [e for e in feed.entries if e.writes_files or e.journal == "inbox"]
    assert len(entries) == 1, [(e.source, e.journal, e.operation_ids) for e in entries]
    row = entries[0]
    assert row.journal == "inbox" and row.count == 3
    assert find_entry(world.service.session_factory, row.key) == row
    assert row.undo_operation == "library.intake.undo.preview" and row.undo_operation_id == key
    assert len(row.operation_ids) >= (7 if move else 4)
    detail = read_activity_detail(world.service.session_factory, row)
    assert {song.name for song in songs} <= {Path(t.path).name for t in detail.tracks if t.path}
    assert len(detail.tracks) >= 4
    assert read_activity(world.service.session_factory, limit=1, offset=0).total == feed.total


@pytest.mark.parametrize("after_preview", [False, True])
def test_a_changed_song_keeps_its_playlist_line(world: World, after_preview: bool) -> None:
    playlist = into_a_file(world)
    first, second = world.album(2)
    original = first.read_bytes()
    world.check()
    assert listed(playlist) == [first.name, second.name]
    number = world.row(first).run_id
    if after_preview:
        shown = run.undo_preview(world.service, run_id=number)
        saved = playlist.read_bytes()
        written = first.read_bytes()
    mine = second.read_bytes() + b"mine"
    second.write_bytes(mine)
    if after_preview:
        # A different set of playlist entries needs its own exact preview.
        refused = run.undo_execute(world.service, confirmation_id=shown["confirmation_id"])
        assert refused["status"] == "blocked"
        assert playlist.read_bytes() == saved and first.read_bytes() == written
    shown = run.undo_preview(world.service, run_id=number)
    assert shown["playlist_left"] == [str(second)]
    done = run.undo_execute(world.service, confirmation_id=shown["confirmation_id"])
    assert (done["status"], done["count"]) == ("partial", 1)
    assert first.read_bytes() == original and second.read_bytes() == mine
    assert listed(playlist) == [second.name]


def test_every_run_adds_to_the_same_playlist(world: World) -> None:
    playlist = into_a_file(world)
    first = world.album(2)
    world.check()
    assert listed(playlist) == [song.name for song in first]
    second = world.song("Next/03 - Song 3.mp3", 3)
    world.check(20)
    assert {row.state for row in world.rows()} == {"filed"}
    assert listed(playlist) == [*(song.name for song in first), second.name]
    done = take_back(world, second)
    assert (done["status"], done["count"], "message" in done) == ("undone", 1, False)
    assert listed(playlist) == [song.name for song in first]
    third = world.song("Later/04 - Song 4.mp3", 4)
    world.check(20)
    assert world.row(third).state == "filed"
    assert listed(playlist) == [*(song.name for song in first), third.name]


def test_a_playlist_begins_anew_after_undo_took_its_file_away(world: World) -> None:
    playlist = into_a_file(world)
    first = world.album(2)
    world.check()
    done = take_back(world, first[0])
    assert (done["status"], done["count"], "message" in done) == ("undone", 2, False)
    assert not playlist.exists()
    later = world.song("Later/04 - Song 4.mp3", 4)
    world.check(20)
    assert world.row(later).state == "filed"
    assert listed(playlist) == [later.name]


@pytest.mark.parametrize("by", ("a later run", "the person", "the person, away"))
def test_a_playlist_changed_since_keeps_no_song_from_undo(world: World, by: str) -> None:
    playlist = into_a_file(world)
    song = world.song()
    as_it_came = song.read_bytes()
    world.check()
    assert listed(playlist) == [song.name]
    if by == "a later run":
        world.song("Next/03 - Song 3.mp3", 3)
        world.check(20)
    elif by == "the person":
        playlist.write_text("#EXTM3U\nOther.mp3\n", "utf-8")
    else:
        playlist.unlink()
    lies = playlist.read_bytes() if playlist.exists() else b""
    done = take_back(world, song)
    assert (done["status"], done["count"]) == ("undone", 1)
    if by == "a later run":
        assert listed(playlist) == ["03 - Song 3.mp3"]
        assert song.read_bytes() == as_it_came
        return
    assert done["message"]
    assert song.read_bytes() == as_it_came
    assert (playlist.read_bytes() if playlist.exists() else b"") == lies


@pytest.mark.parametrize("when", ("before", "after"))
def test_a_stop_at_the_playlist_adds_each_song_once(
    world: World, monkeypatch: pytest.MonkeyPatch, when: str
) -> None:
    playlist = into_a_file(world)
    songs = world.album(2)
    invoke = world.service.invoke

    def ends(operation: str, arguments: Any, **options: Any) -> Any:
        if operation != "playlists.songs.add.execute":
            return invoke(operation, arguments, **options)
        if when == "after":
            invoke(operation, arguments, **options)
        raise SystemExit

    monkeypatch.setattr(world.service, "invoke", ends)
    with pytest.raises(SystemExit):
        world.check()
    monkeypatch.setattr(world.service, "invoke", invoke)
    for _ in range(3):
        world.check(20)
    assert {world.row(song).state for song in songs} == {"filed"}
    assert listed(playlist) == [song.name for song in songs]
    later = world.song("Next/03 - Song 3.mp3", 3)
    world.check(20)
    assert world.row(later).state == "filed"
    assert listed(playlist) == [*(song.name for song in songs), later.name]


def test_playlist_undo_keeps_other_lines_and_names_ambiguous_entries(world: World) -> None:
    playlist = into_a_file(world)
    first, second = world.album(2)
    world.check()
    before = playlist.read_bytes()
    last = before.splitlines(keepends=True)[-1]
    other = b"# note\r\nOther.mp3\r\n"
    playlist.write_bytes(before + last + other)
    result = take_back(world, first)
    assert result["status"] == "undone"
    assert listed(playlist) == [second.name, second.name, "Other.mp3"]
    assert playlist.read_bytes().endswith(other)
    assert result["playlist_left"] == [str(second)]
    assert result["message"] == (
        "The playlist changed. BeatNeat left any entries it could not identify."
    )


def test_two_arrivals_of_the_same_recording_are_compared(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.unit.application.test_v0913_inbox_copies_moves import Copies

    def checked(context: run.Context) -> None:
        try:
            _actual_compare(context)
        except run.Wait:
            raise
        except Exception as exc:
            pytest.fail(str(exc))

    monkeypatch.setattr(run, "_compare", checked)
    first, second = world.album(2)

    def read(context: run.Context) -> None:
        run._remember(context.service, context.paths)
        context.service.scan(selected_files=context.paths)
        world.look_up(context.paths)
        Copies(world).same_sound(first, second)

    monkeypatch.setattr(run, "_read", read)
    world.check()
    assert {world.row(first).state, world.row(second).state} == {"filed", "waits"}
    assert "copy" in {world.row(first).reason, world.row(second).reason}


def test_daily_confirmation_is_exact_and_one_run(world, monkeypatch):
    monkeypatch.setattr(run, "_too_many", lambda *_: True)
    songs = world.album(3)
    before = [song.read_bytes() for song in songs]
    world.check()
    s = world.service
    assert world.reason() == "daily_limit"
    preview = run.filing_preview(s, world.inbox)
    assert preview and [Path(item["path"]) for item in preview.items] == songs
    assert [song.read_bytes() for song in songs] == before
    later = world.song("Later/Extra.mp3", 9)
    assert run.file_confirmed(s, preview)["status"] == "checked"
    assert run.file_confirmed(s, preview)["status"] == "stale"
    assert [year(song) for song in songs] == ["1969"] * 3 and year(later) is None
    rows = s.invoke("library.intake.arrivals.list", {"by_run": True})
    assert rows["total"] == 1 and len(rows["items"]) == 1
    result = rows["items"][0]
    assert result["states"] == {"filed": 3} and len(result["songs"]) == 3
    shown = run.undo_preview(s, run_id=result["run_id"])
    assert run.undo_execute(s, confirmation_id=shown["confirmation_id"])["count"] == 3
    assert [song.read_bytes() for song in songs] == before


@pytest.mark.parametrize("edit", ["song", "rules", "pause", "permission"])
def test_daily_confirmation_refuses_a_stale_preview(world, monkeypatch, edit):
    monkeypatch.setattr(run, "_too_many", lambda *_: True)
    songs = world.album(2)
    world.check()
    preview = run.filing_preview(world.service, world.inbox)
    assert preview
    if edit == "song":
        songs[-1].write_bytes(b"changed")
    if edit == "rules":
        world.choose(tags=False)
    if edit == "pause":
        run.pause(world.service, world.inbox)
    if edit == "permission":
        world.rules.withdraw_permission(world.inbox)
    before = [song.read_bytes() for song in songs]
    assert run.file_confirmed(world.service, preview)["status"] != "checked"
    assert [song.read_bytes() for song in songs] == before


def test_runs_and_changes_minutes_apart_keep_their_own_row_and_undo(world: World) -> None:
    """Two short checks and a name the person changes in between are three rows in Everything."""
    from beatneat.application.activity_feed import find_entry, read_activity

    service = world.service
    world.rules.withdraw_permission(world.inbox)
    world.choose(move=True, destination=str(world.music))
    service.update_settings({"path_update_mode": "standardized"})
    world.give()

    def arrives(number: int) -> Path:
        # Right already, so BeatNeat only files it: one filename entry in the journal.
        return world.new.song(
            f"Coastlines/{number:02d} - Song {number}.mp3",
            title=f"Song {number}",
            track=number,
            year="1969",
            scan=False,
        )

    mine = NamedLibrary(service, world.music).song("Mine/wrong name.mp3", title="Mine", track=3)
    first = arrives(1)
    world.check()
    plan = service.preview_filename_rename([mine])
    renamed = service.execute_filename_rename([mine], confirmation_id=plan["confirmation_id"])
    assert len(renamed["changes"]) == 1 and not mine.exists()
    second = arrives(2)
    world.check(20)  # due by the schedule; the journal's own times are seconds apart
    runs = [world.row(song).run_id for song in (first, second)]
    assert runs[0] != runs[1]

    def rows(view: str = "everything") -> list[Any]:
        feed = read_activity(service.session_factory, activity_filter=view)
        return [e for e in feed.entries if e.writes_files or e.journal == "inbox"]

    shown = rows()
    inbox = {e.undo_operation_id: e for e in shown if e.journal == "inbox"}
    assert set(inbox) == set(runs) and {e.count for e in inbox.values()} == {1}
    assert all(e.undo_operation == "library.intake.undo.preview" for e in inbox.values())
    (own,) = [e for e in shown if e.journal != "inbox"]
    assert own.count == 1 and own.outcome == "done"
    # The same rows in the other view, so a row opened there is found again.
    assert all(len(e.operation_ids) == 1 for e in rows("file_changes"))
    for entry in (*shown, *rows("file_changes")):
        assert find_entry(service.session_factory, entry.key) == entry
    # One run comes back. The other one and the person's change keep their rows.
    assert take_back(world, first)["status"] == "undone"
    left = rows()
    assert [e.undo_operation_id for e in left if e.journal == "inbox"] == [runs[1]]
    assert next(e for e in left if e.key == own.key).outcome == "done"
    # Once nothing newer stands in the way, the person's own rename offers its Undo.
    assert take_back(world, second)["status"] == "undone"
    last = next(e for e in rows() if e.key == own.key)
    assert (last.undo_operation, last.undo_operation_id) == (
        "library.rename.undo",
        own.operation_ids[0],
    )


def test_a_run_keeps_its_row_and_undo_when_one_of_its_songs_came_back(world: World) -> None:
    from beatneat.application.activity_feed import find_entry, read_activity

    service = world.service
    world.rules.withdraw_permission(world.inbox)
    world.choose(move=True, destination=str(world.music))
    world.give()
    # Right already, so BeatNeat only files them: three names changed within a second.
    songs = [
        world.new.song(
            f"Coastlines/{number:02d} - Song {number}.mp3",
            title=f"Song {number}",
            track=number,
            year="1969",
            scan=False,
        )
        for number in (1, 2, 3)
    ]
    world.check()
    (run_id,) = {world.row(song).run_id for song in songs}

    def comes_back(song: Path) -> None:
        plan = run.undo_preview(service, run_id=run_id, song=song)
        done = run.undo_execute(service, confirmation_id=plan["confirmation_id"])
        assert (done["status"], done["count"]) == ("undone", 1) and song.exists()

    def rows() -> list[Any]:
        found = read_activity(service.session_factory, activity_filter="everything").entries
        assert all(find_entry(service.session_factory, entry.key) == entry for entry in found)
        return [entry for entry in found if entry.writes_files or entry.journal == "inbox"]

    (whole,) = rows()
    assert (whole.journal, whole.count, whole.undo_operation_id) == ("inbox", 3, run_id)
    # The middle one comes back: a row of its own. The others stay together, with their Undo.
    comes_back(songs[1])
    still, back = sorted(rows(), key=lambda entry: entry.journal != "inbox")
    assert (still.journal, still.count, still.undo_operation_id) == ("inbox", 2, run_id)
    assert (back.count, back.outcome, back.undo_operation) == (1, "undone", None)
    # So does the rest of the run: one row says that all of it is back.
    comes_back(songs[0])
    comes_back(songs[2])
    assert [(entry.count, entry.outcome) for entry in rows()] == [(3, "undone")]
