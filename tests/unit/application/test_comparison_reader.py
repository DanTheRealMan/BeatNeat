"""Synthetic concurrent writes and comparison continuity (T1166 review)."""

import hashlib
import os
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from tests.unit.application import test_v0865_apply_safety as tags

from beatneat.application import comparison_reader as reader


@pytest.mark.parametrize("waiting", [False, True])
@pytest.mark.parametrize("writes", [1, 3])
def test_in_place_rewrite_with_restored_date_never_joins_two_songs(
    tmp_path, monkeypatch, waiting, writes
):
    path = tmp_path / "changing.mp3"
    originals = [bytes([97 + n]) * (3 * reader.CHUNK) for n in range(writes + 1)]
    path.write_bytes(originals[0])
    stamp = path.stat().st_mtime_ns
    replacements = []
    monkeypatch.setattr(reader, "POLL", 0.001)

    def busy():
        number = len(replacements) + 1
        if number <= writes and pace.count == number * reader.CHUNK:
            time.sleep(0.055)
            with path.open("r+b") as stream:
                stream.write(originals[number])
            os.utime(path, ns=(stamp, stamp))
            replacements.append(number)
            return waiting
        return False

    pace = reader.Pace(0, busy)
    read = reader.read_file(path, True, pace)
    assert len(replacements) == writes
    assert path.stat().st_mtime_ns == stamp
    if writes == 1:
        assert read.digest == read.audio == hashlib.sha256(originals[1]).digest()
        assert pace.count == reader.CHUNK + len(originals[1])
    else:
        assert (
            read.problem == "unstable" and read.exhausted and not read.digest and read.audio is None
        )
        assert pace.count == 3 * reader.CHUNK


@pytest.mark.skipif(os.name != "nt", reason="Windows change time comes from the handle.")
@pytest.mark.parametrize("unsupported", [False, True])
def test_change_time_unavailable_on_share_keeps_existing_checks(tmp_path, monkeypatch, unsupported):
    path = tmp_path / "share.mp3"
    raw = b"sound" * reader.CHUNK
    path.write_bytes(raw)

    def unavailable(fd):
        if unsupported:
            raise OSError("This share provides no change time")
        return 0

    monkeypatch.setattr(reader.filesystem_safety, "windows_file_change_time", unavailable)
    result = reader.read_file(path, True, reader.Pace(0, lambda: False))
    assert result.digest == result.audio == hashlib.sha256(raw).digest()


@pytest.mark.parametrize("action", ["apply", "rename", "replace"])
@pytest.mark.parametrize("waiting", [False, True])
def test_apply_folder_rename_and_replace_can_proceed_while_reading_or_waiting(
    tmp_path, action, waiting, monkeypatch
):
    store, plan, path = tags._in_place_manifest(tmp_path, "comparison")
    before = path.read_bytes()
    entered, release = Event(), Event()
    pace = reader.Pace(0, lambda: waiting and entered.is_set() and not release.is_set())
    ready = pace.ready

    def reach_chunk(count=0):
        if count and not entered.is_set():
            entered.set()
            if not waiting:
                assert release.wait(10)
        ready(count)

    monkeypatch.setattr(pace, "ready", reach_chunk)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(reader.read_file, path, True, pace)
        try:
            assert entered.wait(5)
            if waiting:
                until = time.monotonic() + 3
                while not pace.waiting and time.monotonic() < until:
                    time.sleep(0.01)
                assert pace.waiting
            if action == "apply":
                tags._apply(store, plan)
                assert path.read_bytes() != before
            elif action == "rename":
                renamed = path.parent.rename(tmp_path / "other album")
                assert (renamed / path.name).read_bytes() == before
            else:
                new = tmp_path / "replacement.mp3"
                new.write_bytes(b"another song")
                new.replace(path)
                assert path.read_bytes() == b"another song"
        finally:
            release.set()
        result = future.result(8)
    if waiting and action != "rename":
        assert not result.problem
        assert result.size == path.stat().st_size and pace.count > len(before)
    else:
        assert result.problem in {"unstable", "missing"}


@pytest.mark.parametrize("blocks", [1, 9])
def test_numbered_song_keeps_its_hash_and_position_across_repeated_waits(
    tmp_path, blocks, monkeypatch
):
    path = tmp_path / "song.mp3"
    data = bytes(range(256)) * (blocks * reader.CHUNK // 256)
    path.write_bytes(data)
    waits = set()

    def busy():
        if pace.count and pace.count not in waits and len(waits) < 12:
            waits.add(pace.count)
            return True
        return False

    monkeypatch.setattr(reader, "POLL", 0.001)
    pace = reader.Pace(0, busy)
    result = reader.read_file(path, True, pace)
    assert result.digest == hashlib.sha256(data).digest()
    assert result.audio == result.digest
    assert waits and pace.count == len(data)


def test_unnumbered_song_restarts_three_times_then_finishes_one_open_file(tmp_path, monkeypatch):
    path = tmp_path / "song.mp3"
    data = b"a" * (4 * reader.CHUNK)
    path.write_bytes(data)
    original = reader._identity
    monkeypatch.setattr(reader, "_identity", lambda stat: (stat.st_dev, 0, *original(stat)[2:]))
    monkeypatch.setattr(reader, "POLL", 0.001)
    waits = set()

    def busy():
        if pace.count and pace.count not in waits and len(waits) < 10:
            waits.add(pace.count)
            return True
        return False

    pace = reader.Pace(0, busy)
    result = reader.read_file(path, True, pace)
    assert result.digest == hashlib.sha256(data).digest()
    assert result.audio == result.digest
    assert pace.count == len(data) + 3 * reader.CHUNK


@pytest.mark.parametrize("same_song", [True, False])
def test_after_three_waits_apply_still_gets_just_its_own_unnumbered_song(
    tmp_path, monkeypatch, same_song
):
    store, plan, target = tags._in_place_manifest(tmp_path, "fourth-attempt")
    before = target.read_bytes()
    path = target if same_song else target.with_name("another song.mp3")
    if not same_song:
        path.write_bytes(before)
    identity = reader._identity
    monkeypatch.setattr(reader, "_identity", lambda stat: (stat.st_dev, 0, *identity(stat)[2:]))
    monkeypatch.setattr(reader, "POLL", 0.001)
    held, release = Event(), Event()
    waits = set()

    def busy():
        if not pace.count or pace.count in waits:
            return False
        waits.add(pace.count)
        if len(waits) == 4:
            held.set()
            assert release.wait(10)
        return True

    pace = reader.Pace(0, busy)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(reader.read_file, path, True, pace)
        try:
            assert held.wait(5)
            tags._apply(store, plan)
            assert target.read_bytes() != before
        finally:
            release.set()
        result = future.result(8)
    if same_song:
        assert result.problem == "unstable" and not result.exhausted
        assert not result.digest and result.audio is None
    else:
        assert result.digest == hashlib.sha256(before).digest()


def test_unnumbered_song_never_combines_halves_after_a_name_is_replaced(tmp_path, monkeypatch):
    path = tmp_path / "song.mp3"
    a, b = (letter * (4 * reader.CHUNK) for letter in (b"a", b"b"))
    path.write_bytes(a)
    original = reader._identity(path.stat())
    identity = (original[0], 0, *original[2:])
    monkeypatch.setattr(reader, "_identity", lambda stat: identity)

    def busy():
        if pace.count == reader.CHUNK and not swapped:
            path.rename(tmp_path / "earlier")
            path.write_bytes(b)
            swapped.append(True)
        return False

    swapped = []
    pace = reader.Pace(0, busy)
    result = reader.read_file(path, True, pace)
    assert swapped
    assert result.problem or result.digest in {hashlib.sha256(raw).digest() for raw in (a, b)}
