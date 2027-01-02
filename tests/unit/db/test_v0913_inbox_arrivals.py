"""The songs of the Inbox folders: what counts as new, and pages of a long list."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DatabaseError

from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.inbox_repository import InboxRepository
from beatneat.db.models import AppSettingModel
from beatneat.domain.inbox import ArrivalState, ArrivedSong, inbox_key


@pytest.fixture
def sessions(tmp_path: Path) -> SessionFactory:
    return create_session_factory(create_database(tmp_path / "test.sqlite"))


def _song(folder: Path, name: str, size: int = 10, time_ns: int = 20) -> ArrivedSong:
    return ArrivedSong(folder / name, folder, size, time_ns)


def test_a_known_song_keeps_its_step(sessions: SessionFactory, tmp_path: Path) -> None:
    folder = tmp_path / "Inbox"
    song = _song(folder, "a.flac")
    with sessions.begin() as session:
        songs = InboxRepository(session)
        assert songs.add([song, _song(folder, "b.flac")]) == 2
        songs.move_on(song.path, "name", "waits", "not_sure", "run-1")
        assert songs.add([song]) == 0
        (kept,), total = songs.page(folder, "waits")
        assert (kept.step, kept.reason, kept.run_id, total) == ("name", "not_sure", "run-1", 1)
        assert songs.today(folder) == 2
        assert songs.counts(folder) == {("name", "waits"): 1, ("landed", "arriving"): 1}


def test_a_file_that_still_grows_counts_once(sessions: SessionFactory, tmp_path: Path) -> None:
    folder = tmp_path / "Inbox"
    with sessions.begin() as session:
        songs = InboxRepository(session)
        assert [songs.add([_song(folder, "a.flac", size)]) for size in (1, 2, 3)] == [1, 0, 0]
        assert songs.page(folder)[0][0].size_bytes == 3
        assert songs.today(folder) == 1


@pytest.mark.parametrize("state", ("undone", "filed", "left", "waits"))
def test_a_song_that_is_done_is_not_picked_up_again(
    sessions: SessionFactory, tmp_path: Path, state: ArrivalState
) -> None:
    folder = tmp_path / "Inbox"
    song = _song(folder, "a.flac")
    with sessions.begin() as session:
        songs = InboxRepository(session)
        songs.add([song])
        # BeatNeat wrote tags: the song is given with its new size and time.
        written = replace(song, size_bytes=99, modified_time_ns=100)
        if state == "undone":
            songs.undone([written])
        else:
            songs.move_on(written, "playlist", state, run_id="run-1")
        assert songs.add([written]) == 0
        assert songs.page(folder)[0][0].state == state
        # Another program changed it: it starts again.
        assert songs.add([_song(folder, "a.flac", 100, 101)]) == 1
        newest = songs.page(folder)[0][0]
        assert (newest.step, newest.state, newest.run_id) == ("landed", "arriving", "")


def test_a_song_in_work_is_never_started_again(sessions: SessionFactory, tmp_path: Path) -> None:
    folder = tmp_path / "Inbox"
    song = _song(folder, "a.flac")
    with sessions.begin() as session:
        songs = InboxRepository(session)
        songs.add([song])
        songs.move_on(song.path, "write", "working", run_id="run-1")
        assert songs.add([_song(folder, "a.flac", 11, 21)]) == 0
        assert songs.page(folder)[0][0].step == "write"


def test_the_same_name_can_arrive_again(sessions: SessionFactory, tmp_path: Path) -> None:
    folder, library = tmp_path / "Inbox", tmp_path / "Music" / "One.flac"
    song = _song(folder, "Track 01.flac")
    with sessions.begin() as session:
        songs = InboxRepository(session)
        songs.add([song])
        songs.move_on(song.path, "tell", "filed", run_id="run-1", library_path=library)
        first = songs.page(folder)[0][0]
        assert first.library_path == library
        assert songs.add([_song(folder, "Track 01.flac", 12, 22)]) == 1
        # The first one still waits for its playlist. Its own number finds it.
        songs.move_on(first, "playlist", "filed", run_id="run-1")
        second, first = songs.page(folder)[0]
        assert (second.step, second.state) == ("landed", "arriving")
        assert (first.step, first.library_path) == ("playlist", library)
        assert songs.today(folder) == 2


def test_undo_of_an_older_song_of_the_same_name(sessions: SessionFactory, tmp_path: Path) -> None:
    folder, library = tmp_path / "Inbox", tmp_path / "Music"
    with sessions.begin() as session:
        songs = InboxRepository(session)
        for run in ("run-1", "run-2"):
            songs.add([_song(folder, "Track 01.flac")])
            newest = songs.page(folder)[0][0]
            place = library / f"{run}.flac"
            songs.move_on(newest, "playlist", "filed", run_id=run, library_path=place)
        (first,) = songs.of_run("run-1")
        songs.undone([replace(first, size_bytes=11)])
        (first,), (second,) = songs.of_run("run-1"), songs.of_run("run-2")
        assert (first.state, second.state) == ("undone", "filed")
        assert second.library_path == library / "run-2.flac"
        # The song that is back stays alone as long as nobody changes it.
        assert songs.add([_song(folder, "Track 01.flac", 11)]) == 0
        assert songs.add([_song(folder, "Track 01.flac", 12)]) == 1
        assert songs.of_run("run-1") == ()


def test_the_database_fixes_no_list_of_steps(sessions: SessionFactory, tmp_path: Path) -> None:
    """A later step needs no new table. This version reads it, and never saves one itself."""

    folder = tmp_path / "Inbox"
    with sessions.begin() as session:
        songs = InboxRepository(session)
        songs.add([_song(folder, "a.mp3")])
        session.execute(text("UPDATE inbox_arrivals SET step='your_scripts'"))
        assert songs.page(folder)[0][0].step == "your_scripts"
        assert songs.counts(folder) == {("your_scripts", "arriving"): 1}
    for wrong in ("", "Your scripts", "x" * 65):
        with pytest.raises(DatabaseError), sessions.begin() as session:
            session.execute(text("UPDATE inbox_arrivals SET step=:step"), {"step": wrong})


def test_an_unknown_song_and_a_wrong_step_are_refused(
    sessions: SessionFactory, tmp_path: Path
) -> None:
    song = _song(tmp_path, "a.flac")
    with sessions.begin() as session:
        songs = InboxRepository(session)
        with pytest.raises(ValueError, match="list of the Inbox"):
            songs.move_on(song.path, "read", "working")
        with pytest.raises(ValueError, match="list of the Inbox"):
            songs.undone([song])
        with pytest.raises(ValueError, match="step"):
            songs.move_on(song.path, "eat", "working")  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="bounds"):
            songs.page(limit=0)


def test_today_begins_at_midnight_here(sessions: SessionFactory, tmp_path: Path) -> None:
    noon = datetime.now().astimezone().replace(hour=12, minute=0)
    with sessions.begin() as session:
        songs = InboxRepository(session)
        songs.add([_song(tmp_path, "old.flac")], now=noon - timedelta(hours=13))
        songs.add([_song(tmp_path, "new.flac")], now=noon - timedelta(hours=11))
        assert songs.today(tmp_path, now=noon.astimezone(UTC)) == 1
        # What the person knew when the permission was given isn't counted again.
        given = noon - timedelta(hours=11)
        assert songs.today(tmp_path, now=noon, since=given - timedelta(minutes=1)) == 1
        assert songs.today(tmp_path, now=noon, since=given) == 0
        assert songs.today(tmp_path, now=noon, since=noon - timedelta(days=2)) == 1


@pytest.mark.parametrize("state", ("filed", "removed_as_copy"))
def test_the_very_same_file_can_arrive_again(
    sessions: SessionFactory, tmp_path: Path, state: ArrivalState
) -> None:
    """The first one left the folder, so a file in its place is another one, same date or not."""

    folder = tmp_path / "Inbox"
    song = _song(folder, "a.flac")
    with sessions.begin() as session:
        songs = InboxRepository(session)
        songs.add([song])
        place = tmp_path / "Music" / "a.flac" if state == "filed" else None
        songs.move_on(song.path, "file", state, run_id="run-1", library_path=place)
        assert songs.add([song]) == 1
        assert [item.state for item in songs.page(folder)[0]] == ["arriving", state]


def test_filed_today_uses_the_filing_date_and_only_still_filed_songs(sessions, tmp_path):
    from datetime import datetime, timedelta

    now = datetime.now().astimezone()
    before = now - timedelta(days=1)
    with sessions.begin() as session:
        repo = InboxRepository(session)
        songs = [_song(tmp_path, f"{number}.flac") for number in range(3)]
        repo.add(songs, now=before)
        repo.move_on(songs[0].path, "file", "filed", "", "old", now=before)
        repo.move_on(songs[1].path, "file", "filed", "", "new", now=now)
        repo.move_on(songs[2].path, "file", "waits", "copy", "new", now=now)
        assert repo.filed_today(tmp_path, now=now) == 1
        assert repo.today(tmp_path, now=now) == 0


def test_home_counts_only_waits_in_current_inbox_folders(sessions, tmp_path):
    from beatneat.application.home_overview import read_home_overview
    from beatneat.config import UserSettings
    from beatneat.db.settings_repository import UserSettingsRepository

    with sessions.begin() as session:
        UserSettingsRepository(session).save(UserSettings(intake_folders=[str(tmp_path)]))
        repo = InboxRepository(session)
        songs = [_song(tmp_path, "One.flac"), _song(tmp_path / "Other", "Two.flac")]
        repo.add(songs)
        for song in songs:
            repo.move_on(song.path, "name", "waits", "not_sure", "run")
    assert read_home_overview(sessions, with_changes=False).intake_count == 1


def test_the_operations_of_a_run_come_from_its_own_saved_songs(
    sessions: SessionFactory, tmp_path: Path
) -> None:
    folder = tmp_path / "Inbox"
    names = ("good", "back", "broken", "odd", "foreign", "new")
    now = datetime.now(UTC)
    with sessions.begin() as session:
        songs = InboxRepository(session)
        songs.add([replace(_song(folder, f"{name}.mp3"), run_id="run-1") for name in names[:-1]])
        songs.add([_song(folder, "new.mp3")])
        lines = {row.path.stem: row for row in songs.page(folder)[0]}

        def saved(name: str, **changes: object) -> None:
            song = lines[name]
            document = {"run_id": "run-1", "original": str(song.path), "line": song.id, **changes}
            key = inbox_key("song", song.path, "run-1")
            session.add(AppSettingModel(key=key, value=json.dumps(document), updated_at=now))

        write = {"operation_id": "w", "removal": "", "header": None, "size": 7}
        done = {"write": write, "file": {"operation_id": "f", "removal": "r"}, "tell": {"x": "no"}}
        done["playlist"] = {"additions": ["a", 3]}
        saved("good", done=done, programmes={"plex": "p"}, taken_back=[])
        saved("back", done={}, taken_back=["b", None])
        saved("odd", done="?", programmes=[1], taken_back=5)
        saved("foreign", done=done, line=lines["good"].id)
        broken = inbox_key("song", lines["broken"].path, "run-1")
        session.add(AppSettingModel(key=broken, value="{", updated_at=now))
        session.flush()
        found = sorted(InboxRepository(session).operations(100))
        assert found == [
            ("run-1", [], []),
            ("run-1", [], ["b"]),
            ("run-1", ["w", "f", "r", "p", "a"], []),
        ]
        assert not list(InboxRepository(session).operations(1))  # only the newest, which is new
