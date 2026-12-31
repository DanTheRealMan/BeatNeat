"""Fresh, read-only comparisons over a synthetic Library."""

from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from threading import Event

import pytest
from sqlalchemy import text

from beatneat.application import library_manifest as manifest
from beatneat.application.file_checks import FileCheckMemory, identity_of
from beatneat.application.manifest_check import check_folder
from beatneat.automation.service import AutomationService
from beatneat.db.repositories import InventoryRepository, RootRepository
from beatneat.domain.scope import ScanRoot
from beatneat.platform_paths import AppPaths


@pytest.fixture
def library(tmp_path):
    paths = AppPaths(tmp_path, tmp_path / "cache", tmp_path / "logs", tmp_path / "test.sqlite")
    service = AutomationService.open(paths)
    with service.session_factory.begin() as session:
        for name in ("Music", "Other"):
            folder = tmp_path / name
            folder.mkdir()
            RootRepository(session).upsert_root(ScanRoot(folder, recursive=True), available=True)
    try:
        yield service
    finally:
        service.close()


def song(service, name="song.mp3", *, data=b"music", folder="Music"):
    path = service.paths.data_dir / folder / name
    path.write_bytes(data)
    with service.session_factory.begin() as session:
        InventoryRepository(session).upsert_discovered_file(
            path=path, size_bytes=len(data), modified_time_ns=path.stat().st_mtime_ns, status="ok"
        )
    return path


def replace(path, data):
    before = path.stat()
    path.write_bytes(data)
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))


def engine(service):
    from beatneat.automation.changed_files import ChangedFiles

    return ChangedFiles(service)


def test_the_preview_says_when_the_latest_record_and_check_were_made(library):
    path = song(library)
    song(library, "other.mp3", folder="Other")
    check = engine(library)
    folder = str(path.parent)
    empty = check.preview(folder=folder)
    assert empty["recorded_at"] is None and empty["checked_at"] is None
    check.run(folder=folder, remember=True)
    first = check.preview(folder=folder)
    assert first["recorded_at"] and first["checked_at"] >= first["recorded_at"]
    # A later comparison leaves the record as it is.
    check.run(folder=folder, remember=True)
    second = check.preview(folder=folder)
    assert second["recorded_at"] == first["recorded_at"]
    assert second["checked_at"] > first["checked_at"]
    assert check.preview(folder=str(path.parents[1] / "Other"))["checked_at"] is None


def test_a_fresh_read_finds_a_same_size_same_date_change_without_replacing_the_record(library):
    song(library, "other.mp3", folder="Other")
    path = song(library)
    check = engine(library)
    options = dict(folder=str(path.parent))
    preview = check.preview(**options)
    assert preview["total"] == 1 and preview["bytes"] == 5
    assert preview["speed"] == "gentle" and preview["hours"] is None
    assert preview["whole"] == preview["audio_only"] == 0
    assert check.run(**options)["counts"] == {"uncovered": 1}
    assert check.run(**options, remember=True)["counts"] == {"remembered": 1}
    assert check.preview(**options)["whole"] == 1
    assert check.run(**options)["counts"] == {"same": 1}
    replace(path, b"other")
    for first in (False, True):
        run = check.run(**options, remember=first)
        assert run["counts"] == {"different": 1}
        assert (
            run["next_step"]
            == "Compare with a backup copy of this file before you replace anything."
        )
    (result,) = check.results(**options)["items"]
    assert result["path"] == str(path) and result["source"] == "This page"
    assert result["result"] == "Changed by itself"
    assert result["recorded_at"] and result["checked_at"]
    assert path.read_bytes() == b"other"
    replace(path, b"music")
    assert check.run(**options)["counts"] == {"same": 1}


def test_a_normal_save_needs_a_new_record_and_the_exact_agreement(library):
    # This fixture has no usable sound layout. A different audio payload
    # in a known container requires the more explicit warning instead.
    path = song(library, "unrecognized.wav")
    check = engine(library)
    check.run(remember=True)
    path.write_bytes(b"another size")
    assert check.run(remember=True)["counts"] == {"saved": 1}
    (prior,) = check.results()["items"]
    assert prior["result"] == "Saved since then. The sound was not compared."
    assert (prior["recorded_size"], prior["size"]) == (5, 12)
    replace(path, b"another word")
    with pytest.raises(ValueError, match="changed"):
        check.run(accept=prior["accept"])
    assert check.run()["counts"] == {"saved": 1}
    (latest,) = check.results()["items"]
    assert check.run(accept=latest["accept"])["counts"] == {"accepted": 1}
    with pytest.raises(ValueError):
        check.run(accept=latest["accept"])
    assert check.run()["counts"] == {"same": 1}
    assert path.read_bytes() == b"another word"


def test_explicit_folder_only_paging_and_missing_files(library):
    files = [song(library, f"track{i}.mp3") for i in range(5)]
    check = engine(library)
    with pytest.raises(ValueError):
        check.preview(folder=str(files[0].parent.parent))
    with pytest.raises(ValueError):
        check.run(folder=str(files[0]))
    for bad in (dict(speed="unlimited"), dict(hours=-1), dict(hours=True), dict(remember="yes")):
        with pytest.raises(ValueError):
            check.run(**bad)
    check.run(remember=True)
    files[1].unlink()
    replace(files[-1], b"other")
    assert check.run()["counts"] == {"different": 1, "missing": 1, "same": 3}
    summary = check.preview()
    assert summary["groups"] == {
        "needs_look": 2,
        "sound_not_compared": 0,
        "saved_since": 0,
        "unchanged": 3,
        "could_not_read": 0,
        "everything": 5,
    }
    assert summary["counts"] == {"different": 1, "missing": 1, "same": 3}
    assert [item["outcome"] for item in check.results(outcome="needs_look")["items"]] == [
        "different",
        "missing",
    ]
    assert check.results(outcome="could_not_read")["items"] == []
    assert check.results(outcome="saved_since")["items"] == []
    assert len(check.results(outcome="unchanged")["items"]) == 3
    assert len(check.results(outcome="everything")["items"]) == 5
    first = check.results(limit=2)
    assert [x["outcome"] for x in first["items"]] == ["different", "missing"]
    rest = check.results(after=first["next"], limit=3)
    assert len(rest["items"]) == 3 and rest["next"] is None
    assert {x["path"] for x in first["items"] + rest["items"]} == {str(p) for p in files}


def keep_manifest(service, path, *, digest=None, complete=True):
    folder = check_folder(service.paths.data_dir)
    folder.mkdir(parents=True, exist_ok=True)
    rows = [
        dict(
            kind=manifest.MANIFEST_KIND,
            version=manifest.MANIFEST_VERSION,
            created_at="2024-02-03T05:06:07+00:00",
            roots=[str(path.parent)],
        ),
        manifest.ManifestEntry(
            str(path.parent),
            path.name,
            path.stat().st_size,
            path.stat().st_mtime_ns,
            digest or hashlib.sha256(path.read_bytes()).hexdigest(),
        ).document(),
        dict(kind="summary", complete=complete, files=1),
    ]
    output = folder / f"check-{path.stem}.jsonl"
    output.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf8")
    return output


def test_dated_evidence_uses_only_completed_manifests_and_compatible_readers(library):
    files = [song(library, f"track{i}.mp3") for i in range(7)]
    checks = FileCheckMemory(library.session_factory, may_store=True)
    for index in (0, 1, 2, 4, 5, 6):
        kind = "audio_payload" if index in {1, 6} else "file_sha256"
        key = "digest" if kind == "audio_payload" else "whole"
        digest = hashlib.sha256(b"music").hexdigest() if index != 5 else "bad"
        assert checks.remember(
            str(files[index]), kind, {key: digest}, identity_of(str(files[index]))
        )
    checks.flush()
    with library.session_factory.begin() as session:
        session.execute(
            text(
                "UPDATE file_check_memory SET check_version=9 "
                "WHERE normalized_path LIKE '%track2.mp3'"
            )
        )
    keep_manifest(library, files[3])
    keep_manifest(library, files[4], digest="c" * 64)
    keep_manifest(library, files[5], complete=False)
    for path in files[:6]:
        replace(path, b"other")
    check = engine(library)
    report = check.run()
    assert report["counts"] == {
        "different": 2,
        "sound": 1,
        "uncovered": 2,
        "audio_same": 1,
        "conflict": 1,
    }
    assert check.preview()["audio_only"] == 2
    rows = {Path(item["path"]).name: item for item in check.results()["items"]}
    assert rows["track0.mp3"]["source"] == "Duplicates"
    assert rows["track1.mp3"]["result"] == "The sound differs"
    assert rows["track3.mp3"]["recorded_at"].startswith("2024-02-03")
    assert rows["track3.mp3"]["source"] == "Manifest check"
    assert check.run(remember=True)["counts"]["sound"] == 1


def test_stop_and_continue_after_reopening_do_not_repeat_finished_files(library):
    for i in range(5):
        song(library, f"{i}.mp3")
    saved = []
    positions = []
    first = engine(library).run(
        remember=True,
        progress=lambda n, total, message: positions.append(n),
        is_cancelled=lambda: bool(positions and positions[-1] >= 2),
        save_checkpoint=saved.append,
    )
    assert first["cancelled"] and saved[-1]["done"] == 2
    assert first["processed"] == 2 and first["total"] == 5
    last = engine(library).run(remember=True, checkpoint=saved[-1])
    assert last["counts"] == {"remembered": 5}
    assert last["processed"] == last["total"] == 5
    assert last["bytes_read"] == 25


def test_slow_storage_does_not_hold_the_writer_or_skip_the_unfinished_file(library, monkeypatch):
    from beatneat.application import comparison_reader as reader

    path = song(library)
    original = reader.read_file
    release = Event()

    def slow(*args, **kwargs):
        release.wait(5)
        return original(*args, **kwargs)

    monkeypatch.setattr(reader, "STALL_SECONDS", 0.08)
    monkeypatch.setattr(reader, "read_file", slow)
    start = time.monotonic()
    try:
        saved = []
        result = engine(library).run(remember=True, save_checkpoint=saved.append)
        assert result["paused"] and result["stop_reason"] == "share_unavailable"
        assert result["processed"] == 0 and time.monotonic() - start < 3
        # Continue cannot start a second reader while Windows still owns
        # the old blocked call, and must not turn the pause into a failure.
        retry = engine(library).run(
            remember=True, checkpoint=saved[-1], save_checkpoint=saved.append
        )
        assert retry["paused"] and retry["stop_reason"] == "read_again"
        assert saved[0]["after"] == saved[1]["after"] == 0
        with library.session_factory.begin() as session:
            assert session.scalar(text("SELECT count(*) FROM file_comparisons")) == 0
        assert path.read_bytes() == b"music"
    finally:
        release.set()


def test_waiting_for_another_job_can_be_paused_and_the_timer_is_per_session(library, monkeypatch):
    from beatneat.audio import playback

    song(library)
    check = engine(library)
    assert not playback.is_playing()
    monkeypatch.setattr(playback, "is_playing", lambda: True)
    saved = []
    result = check.run(remember=True, hours=0.00005, save_checkpoint=saved.append)
    assert result["paused"] and result["stop_reason"] == "session_limit"
    assert result["processed"] == 0
    monkeypatch.setattr(playback, "is_playing", lambda: False)
    assert check.run(remember=True, checkpoint=saved[-1])["processed"] == 1
    with library.activity.track("library.scan", transport="test"):
        result = check.run(hours=0.00005)
        assert result["paused"] and result["processed"] == 0
    library.desktop_writes_running = lambda: True
    try:
        assert check.run(hours=0.00005)["processed"] == 0
    finally:
        library.desktop_writes_running = None


def test_an_actual_journaled_write_proves_the_replacement(tmp_path):
    from tests.unit.automation.test_v0736_written_twin_full_auto import _seed, _write_twin

    seed, service = _seed(tmp_path, "comparison")
    try:
        check = engine(service)
        assert check.run(remember=True)["counts"]["remembered"] >= 1
        _write_twin(service, seed)
        after = seed.source_path.read_bytes()
        assert check.run()["counts"]["written"] == 1
        assert check.run()["counts"]["same"] >= 1
        replace(seed.source_path, bytes([after[0] ^ 1]) + after[1:])
        assert check.run()["counts"]["different"] == 1
    finally:
        service.close()


def test_moving_a_track_does_not_give_the_new_path_the_old_record(library):
    from beatneat.db.inventory_scope import normalize_path

    path = song(library)
    check = engine(library)
    check.run(remember=True)
    moved = path.with_name("new.mp3")
    path.rename(moved)
    with library.session_factory.begin() as session:
        session.execute(
            text("UPDATE inventory_records SET path=:name,normalized_path=:key"),
            dict(name=str(moved), key=normalize_path(moved)),
        )
    assert check.results()["items"] == []
    assert check.preview()["whole"] == 0
    assert check.run()["counts"] == {"uncovered": 1}


def test_time_change_alone_matches_and_unreadable_files_keep_evidence(library, monkeypatch):
    from beatneat.application import comparison_reader as reader

    path = song(library)
    check = engine(library)
    check.run(remember=True)
    old = path.stat().st_mtime_ns
    os.utime(path, ns=(old, old + 2_000_000_000))
    assert check.run()["counts"] == {"same": 1}
    with monkeypatch.context() as patch:
        patch.setattr(reader, "read_file", lambda *args: reader.Read(problem="unreadable"))
        assert check.run(remember=True)["counts"] == {"unreadable": 1}
    os.utime(path, ns=(old, old))
    assert check.run()["counts"] == {"same": 1}


def test_an_interrupted_file_is_read_again_from_its_first_byte(library, monkeypatch):
    from beatneat.application import comparison_reader as reader
    from beatneat.automation.changed_files import SPEEDS

    path = song(library, data=b"a" * (8 * reader.CHUNK))
    check = engine(library)
    saved = []
    with monkeypatch.context() as patch:
        patch.setitem(SPEEDS, "gentle", reader.CHUNK)
        paused = check.run(remember=True, hours=0.00005, save_checkpoint=saved.append)
    assert paused["paused"] and paused["processed"] == 0
    assert paused["bytes_read"] == reader.CHUNK
    replace(path, b"b" * path.stat().st_size)
    resumed = check.run(remember=True, checkpoint=saved[-1])
    assert resumed["counts"] == {"remembered": 1}
    assert resumed["bytes_read"] == reader.CHUNK + path.stat().st_size
    assert check.run()["counts"] == {"same": 1}


def test_non_mp3_audio_evidence_and_bad_saved_hashes(library):
    import wave

    from beatneat.audio.media import media_audio_payload_digest

    path = library.paths.data_dir / "Music" / "clip.wav"
    with wave.open(str(path), "wb") as stream:
        stream.setnchannels(1)
        stream.setsampwidth(2)
        stream.setframerate(8000)
        stream.writeframes(bytes(1024))
    song(library, path.name, data=path.read_bytes())
    digest = media_audio_payload_digest(path)
    checks = FileCheckMemory(library.session_factory, may_store=True)
    assert checks.remember(
        str(path), "audio_payload", {"digest": digest.hex()}, identity_of(str(path))
    )
    checks.flush()
    check = engine(library)
    assert check.preview()["audio_only"] == 1
    assert check.run()["counts"] == {"audio_same": 1}
    replace(path, path.read_bytes()[:-1] + b"b")
    assert check.run()["counts"] == {"sound": 1}


def test_when_a_share_goes_away_do_not_count_all_its_files_as_missing(library, monkeypatch):
    from beatneat.application import volume_reachability as volumes

    path = song(library)
    path.unlink()
    monkeypatch.setattr(volumes, "unreachable_failure", lambda *args, **kwargs: True)
    result = engine(library).run(remember=True)
    assert result["paused"] and result["stop_reason"] == "share_unavailable"
    assert result["processed"] == 0


@pytest.mark.parametrize("rate", [30_000_000, 100_000_000])
def test_windows_timer_ticks_do_not_make_the_two_speeds_identical(monkeypatch, rate):
    from types import SimpleNamespace

    from beatneat.application import comparison_reader as reader

    now = 0.0

    def sleep(seconds):
        nonlocal now
        now += max(seconds, 1 / 64)

    monkeypatch.setattr(reader, "time", SimpleNamespace(monotonic=lambda: now, sleep=sleep))
    pace = reader.Pace(rate, lambda: False)
    # A low-priority Windows reader can have every tiny wait rounded up to a full tick.
    monkeypatch.setattr(pace.stop, "wait", lambda delay: sleep(max(delay, 1 / 64)))
    for _ in range(1024):
        pace.ready(reader.CHUNK)
    assert pace.count / now == pytest.approx(rate, rel=0.01)
    # A long pause does not buy a burst on resume.
    now += 120
    before = now
    for _ in range(10):
        pace.ready(reader.CHUNK)
    assert now - before >= 8.9 * reader.CHUNK / rate


def test_disconnect_during_second_file_pauses_and_retries_only_that_file(library, monkeypatch):
    import errno

    from beatneat.application import comparison_reader as reader

    paths = [song(library, f"{i}.mp3", data=b"a" * (reader.CHUNK * 2)) for i in range(3)]
    check = engine(library)
    check.run(remember=True)
    saved = []
    original = reader.Pace.ready

    def disconnect(self, count=0):
        original(self, count)
        if count and self.count > paths[0].stat().st_size:
            raise OSError(errno.ENETDOWN, "synthetic drive disconnected")

    with monkeypatch.context() as patch:
        patch.setattr(reader.Pace, "ready", disconnect)
        result = check.run(save_checkpoint=saved.append)
    assert result["paused"] and result["stop_reason"] == "share_unavailable"
    assert result["processed"] == 1 and result["counts"] == {"same": 1}
    assert check.results(outcome="missing")["items"] == []
    replace(paths[1], b"b" * paths[1].stat().st_size)
    reads = []
    read = reader.read_file

    def record(path, *args):
        reads.append(path)
        return read(path, *args)

    monkeypatch.setattr(reader, "read_file", record)
    assert check.run(checkpoint=saved[-1])["counts"] == {"same": 2, "different": 1}
    assert reads == paths[1:]


def test_writer_appending_during_the_read_never_sets_a_new_record(library, monkeypatch):
    from beatneat.application import comparison_reader as reader

    data = b"X" * (3 * reader.CHUNK)
    path = song(library, data=data)
    check = engine(library)
    check.run(remember=True)
    prior = check.results()["items"][0]["recorded_at"]
    original = reader.Pace.ready

    def append(self, count=0):
        original(self, count)
        if count and self.count == count:
            with path.open("ab") as writer:
                writer.write(b"more")

    with monkeypatch.context() as patch:
        patch.setattr(reader.Pace, "ready", append)
        run = check.run(remember=True)
        assert run["changed_during"] == 1
        assert run["counts"] == {"sound_saved": 1}
    assert check.results()["items"][0]["recorded_at"] == prior
    assert path.read_bytes() == data + b"more"
    assert check.run()["counts"] == {"sound_saved": 1}


@pytest.mark.skipif(os.name != "nt", reason="Windows shared handles and byte range locking")
def test_open_writer_or_lock_on_a_synthetic_file_cannot_establish_a_record(library):
    import msvcrt

    path = song(library)
    check = engine(library)
    with path.open("r+b") as writer:
        writer.write(b"X")
        writer.flush()
        assert check.run(remember=True)["counts"] == {"unreadable": 1}
        assert check.preview()["whole"] == 0
    with path.open("rb") as lock:
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        try:
            assert check.run(remember=True)["counts"] == {"unreadable": 1}
            assert check.preview()["whole"] == 0
        finally:
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
    assert check.run(remember=True)["counts"] == {"remembered": 1}
    assert path.read_bytes() == b"Xusic"


def test_only_disk_or_writing_work_pauses_a_check_without_querying_run_history(
    library, monkeypatch
):
    song(library)
    check = engine(library)
    registry = library.activity

    def forbid():
        pytest.fail("A single chunk should never fetch or serialize all the previous run details.")

    monkeypatch.setattr(registry, "snapshot", forbid)
    for operation in ("library.scan", "library.decode_verify.check", "library.fingerprint"):
        with registry.track(operation, transport="test"):
            assert check._busy()
    with registry.track("review.apply.execute", transport="test", effect="writes media"):
        assert check._busy()
    for operation in (
        "library.changed_files.run",
        "library.changed_files.preview",
        "library.changed_files.results",
        "operations.runs.get",
        "library.inventory.list",
    ):
        with registry.track(operation, transport="test"):
            assert not check._busy()


def test_tools_badge_counts_saved_records_and_completed_comparison_runs(library):
    from tests.unit.application.test_t1090_badges import _NOW, _run

    from beatneat.application.tool_states import read_tool_states

    def badge():
        return read_tool_states(library.session_factory, now=_NOW)["changed_files"]

    assert badge().text == "No saved result"
    assert "keeps no record" not in badge().tooltip
    song(library)
    engine(library).run(remember=True)
    assert badge().text == "Saved results"
    _run(library.session_factory, 8, "completed", "library.changed_files.run")
    _run(library.session_factory, 3, "failed", "library.changed_files.run")
    assert badge().text == "Last run · 8 min ago"


def test_a_check_of_one_folder_or_a_decision_is_no_run_of_the_tool(library):
    from tests.unit.application.test_t1090_badges import _NOW, _run

    from beatneat.application.tool_states import read_tool_states

    operation = "library.changed_files.run"

    def badge():
        return read_tool_states(library.session_factory, now=_NOW)["changed_files"].text

    def asked(minutes, **arguments):
        _run(library.session_factory, minutes, "completed", operation, **arguments)

    asked(50, folder="C:/Music", speed="fast")
    assert badge() == "No saved result"
    asked(40, folder=None, speed="fast")
    assert badge() == "Last run · 40 min ago"
    # What came later was about a part: the last check of everything stays.
    asked(30, folder="C:/Music")
    asked(20, accept="saved-1")
    asked(10, selected=["1-1"], give_up=True)
    assert badge() == "Last run · 40 min ago"
