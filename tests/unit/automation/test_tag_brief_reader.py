"""A brief Windows reader must not cost a song its confirmed tag edit or Undo."""

import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Event
from time import sleep

import pytest
from tests.unit.automation.test_release_fill_batches import apply, preview
from tests.unit.automation.test_release_fill_batches import finished as finished
from tests.unit.automation.test_release_fill_interruptions import held_song
from tests.unit.automation.test_review_letters import EXECUTE, PREVIEW
from tests.unit.automation.test_review_letters import researched as researched
from tests.unit.automation.test_review_letters import two_songs as two_songs

from beatneat.automation import tag_editor_batches as batches

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows file sharing")


@contextmanager
def brief_reader(path, mode, seconds):
    started = Event()

    def read():
        with held_song(path, mode):
            started.set()
            sleep(seconds)

    with ThreadPoolExecutor(max_workers=1) as pool:
        held = pool.submit(read)
        try:
            assert started.wait(5)
            yield
        finally:
            held.result(timeout=5)


@pytest.mark.parametrize(("mode", "seconds"), [("exclusive", 0.1), ("share_read", 1.0)])
def test_a_brief_reader_during_fill_undo_restores_all_four_songs(
    finished, monkeypatch, mode, seconds
):
    service, tracks, _, _ = finished
    songs = [Path(track["path"]) for track in tracks]
    before = [path.read_bytes() for path in songs]
    result = apply(service, preview(service, whole_library=True))
    check = batches._require_available_fill_target
    checked = []

    def probe(path):
        checked.append(path)
        if len(checked) == 4:
            with brief_reader(path, mode, seconds):
                check(path)
        else:
            check(path)

    monkeypatch.setattr(batches, "_require_available_fill_target", probe)
    undo = service.invoke(batches.TAG_UNDO, {"operation_id": result["operation_id"]})
    assert len(checked) == 4
    assert undo["restored_count"] == 4, undo.get("left_out")
    assert [path.read_bytes() for path in songs] == before


@pytest.mark.parametrize("mode", ["exclusive", "share_read_write"])
def test_a_brief_reader_before_fill_does_not_drop_a_song(finished, mode):
    service, tracks, _, _ = finished
    plan = preview(service, tracks=tracks[:1])
    song = Path(tracks[0]["path"])
    original = song.read_bytes()
    with brief_reader(song, mode, 1.0):
        result = apply(service, plan)
    assert result["written"] == 1, result["left_out"]
    assert song.read_bytes() != original


@pytest.mark.parametrize("mode", ["exclusive", "share_read_write"])
def test_a_brief_reader_before_letter_repair_does_not_drop_a_song(two_songs, mode):
    service, paths, songs = two_songs
    plan = service.invoke(PREVIEW, {"songs": songs[:1]})
    original = paths[0].read_bytes()
    with brief_reader(paths[0], mode, 1.0):
        service.invoke(EXECUTE, {"confirmation_id": plan["confirmation_id"]})
    assert paths[0].read_bytes() != original


def test_undo_does_not_trust_the_song_after_waiting(finished, monkeypatch):
    from beatneat.application import filesystem_safety

    service, tracks, _, _ = finished
    target = Path(tracks[2]["path"])
    result = apply(service, preview(service, whole_library=True))
    current = target.read_bytes()
    modified = current[:-1] + bytes([current[-1] ^ 1])
    when = target.stat().st_mtime_ns
    original = filesystem_safety.open_for_change
    calls = []

    def occupied(path, **kwargs):
        if path == target:
            calls.append(path)
            if len(calls) == 1:
                target.write_bytes(modified)
                os.utime(target, ns=(when, when))
                error = PermissionError("temporarily shared")
                error.winerror = 32
                raise error
        return original(path, **kwargs)

    monkeypatch.setattr(filesystem_safety, "open_for_change", occupied)
    undo = service.invoke(batches.TAG_UNDO, {"operation_id": result["operation_id"]})
    assert len(calls) >= 2
    assert undo["status"] == "partial" and undo["restored_count"] == 3
    assert undo["left_out"][0]["path"] == str(target)
    assert target.read_bytes() == modified
