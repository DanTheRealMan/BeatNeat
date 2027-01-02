"""The Inbox only checks files in the selected folder."""

import os
import sys
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from beatneat.application import full_screen, inbox_arrivals
from beatneat.domain.inbox import InboxChoices

CHOICES = InboxChoices(settle_minutes=2)


def test_album_waits_for_the_last_old_dated_part_and_growth(tmp_path):
    album = tmp_path / "Album"
    album.mkdir()
    first = album / "One.mp3"
    first.write_bytes(b"a")
    os.utime(first, (100, 100))
    now = datetime.now(UTC)
    assert not inbox_arrivals.albums(tmp_path, CHOICES, now)
    later = now + timedelta(minutes=3)
    (row,) = inbox_arrivals.albums(tmp_path, CHOICES, later)
    assert [song.path for song in row.songs] == [first]
    assert row.wait_for_rest(2, CHOICES, later)
    assert not row.wait_for_rest(2, CHOICES, later + timedelta(hours=1))
    first.write_bytes(b"ab")
    assert not inbox_arrivals.albums(tmp_path, CHOICES, datetime.now(UTC))
    second = album / "Two.flac"
    second.write_bytes(b"bc")
    (row,) = inbox_arrivals.albums(tmp_path, CHOICES, later)
    assert not row.wait_for_rest(2, CHOICES, later)
    assert [song.size_bytes for song in row.songs] == [2, 2]


@pytest.mark.parametrize("name", ["Next.part", "file.crdownload", "song.mp3", "empty.txt"])
def test_unfinished_neighbor_defers_whole_album(tmp_path, name):
    album = tmp_path / "Album"
    album.mkdir()
    (album / "One.mp3").write_bytes(b"a")
    (album / name).write_bytes(b"x" if name.endswith(("part", "crdownload")) else b"")
    now = datetime.now(UTC)
    found = inbox_arrivals.arrivals(tmp_path, CHOICES, now + timedelta(hours=1))
    assert not found.ready and "One.mp3" in {song.path.name for song in found.waiting}
    # Whoever began this doesn't go on. After a day the album goes on without it.
    (row,) = inbox_arrivals.albums(tmp_path, CHOICES, now + timedelta(hours=25))
    assert [song.path.name for song in row.songs] == ["One.mp3"]


def test_a_file_that_grows_with_an_old_date_is_not_taken(tmp_path):
    """Some programs set the old date first. Only the change time shows that they still copy."""

    album = tmp_path / "Album"
    album.mkdir()
    song = album / "One.mp3"
    song.write_bytes(b"a")
    for path in (song, album):
        os.utime(path, (100, 100))
    now = datetime.now(UTC)
    found = inbox_arrivals.arrivals(tmp_path, CHOICES, now)
    assert not found.ready and [row.reason for row in found.waiting] == ["arriving"]
    assert inbox_arrivals.albums(tmp_path, CHOICES, now + timedelta(minutes=3))


def test_songs_beside_each_other_in_the_inbox_wait_for_themselves(tmp_path):
    """Or one that arrives every few minutes would keep all of them waiting for ever."""

    now = datetime.now(UTC)
    for name, minutes in (("Old.mp3", 60), ("New.mp3", 0)):
        (tmp_path / name).write_bytes(b"a")
        moment = (now - timedelta(minutes=minutes)).timestamp()
        os.utime(tmp_path / name, (moment, moment))
    (tmp_path / "Next.part").write_bytes(b"x")
    (tmp_path / "Empty.mp3").write_bytes(b"")
    later = now + timedelta(minutes=3)
    os.utime(tmp_path / "New.mp3", (later.timestamp(), later.timestamp()))
    found = inbox_arrivals.arrivals(tmp_path, CHOICES, later + timedelta(minutes=1))
    assert [song.path.name for album in found.ready for song in album.songs] == ["Old.mp3"]
    assert {song.path.name: song.reason for song in found.waiting} == {
        "New.mp3": "arriving",
        "Empty.mp3": "empty",
    }


def test_a_time_in_the_future_ends_when_the_file_stays_the_same(tmp_path):
    song = tmp_path / "One.mp3"
    song.write_bytes(b"a")
    ahead = (datetime.now(UTC) + timedelta(days=400)).timestamp()
    os.utime(song, (ahead, ahead))
    now = datetime.now(UTC) + timedelta(minutes=5)
    first = inbox_arrivals.arrivals(tmp_path, CHOICES, now)
    assert not first.ready and [row.reason for row in first.waiting] == ["arriving"]
    seen = {row.path: replace(row, changed_at=now) for row in first.waiting}
    soon = inbox_arrivals.arrivals(tmp_path, CHOICES, now + timedelta(minutes=1), seen=seen)
    assert not soon.ready
    later = inbox_arrivals.arrivals(tmp_path, CHOICES, now + timedelta(minutes=3), seen=seen)
    assert [row.path for album in later.ready for row in album.songs] == [song]


def test_songs_of_an_inbox_folder_inside_this_one_are_left_to_it(tmp_path):
    for name in ("Album", "Inner"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "One.mp3").write_bytes(b"a")
        (tmp_path / name / "Box.zip").write_bytes(b"a")
    later = datetime.now(UTC) + timedelta(minutes=6)
    found = inbox_arrivals.arrivals(tmp_path, CHOICES, later, inner=[tmp_path / "Inner"])
    assert [album.folder.name for album in found.ready] == ["Album"]
    assert [row.path.parent.name for row in found.left] == ["Album"]


def test_open_neighbor_and_leftovers(tmp_path, monkeypatch):
    album = tmp_path / "Album"
    album.mkdir()
    for name in ("song.mp3", "back.jpg", "book.pdf", "Box.zip", "Clip.mp4", "Note.txt"):
        (album / name).write_bytes(b"a")
    later = datetime.now(UTC) + timedelta(minutes=6)
    assert {item.path.name: item.kind for item in inbox_arrivals.left_in(tmp_path)} == {
        "Box.zip": "archive",
        "Clip.mp4": "video",
        "Note.txt": "other",
    }
    if sys.platform == "win32":
        with (album / "back.jpg").open("rb"):
            assert not inbox_arrivals.albums(tmp_path, CHOICES, later)
    assert len(inbox_arrivals.albums(tmp_path, CHOICES, later)) == 1
    monkeypatch.setattr(inbox_arrivals, "_free", lambda path: path.name != "song.mp3")
    assert not inbox_arrivals.albums(tmp_path, CHOICES, later)


def test_missing_share_does_not_look_empty(tmp_path):
    with pytest.raises(OSError):
        inbox_arrivals.albums(tmp_path / "Away", CHOICES, datetime.now(UTC))


def test_only_a_visible_app_across_a_monitor_counts(monkeypatch):
    monkeypatch.setattr(full_screen.sys, "platform", "linux")
    assert not full_screen.app_fills_screen()
    assert full_screen.covers((-1920, 0, 0, 1080), (-1920, 0, 0, 1080))
    assert not full_screen.covers((0, 0, 1920, 1030), (0, 0, 1920, 1080))
