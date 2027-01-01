"""Trimming a song's start and end, end to end on a sandboxed service with generated music:
preview, execute, Undo, the refusals, the runs that pause and go on, and what the other parts of
BeatNeat see. ``test_v0910_audio_trim_recovery`` stops the program at every point."""

from __future__ import annotations

import hashlib
import io
import json
import struct
import threading
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3, TIT2, TLEN
from tests.unit.audio import duration_header_fixtures as dh
from tests.unit.audio import trim_fixtures as fx
from tests.unit.automation import audio_trim_support as support
from tests.unit.automation.audio_trim_support import Library

from beatneat.application import audio_trim as trim_preview
from beatneat.audio.fingerprint import ChromaprintAdapter
from beatneat.automation import audio_repair_operations as repairs
from beatneat.automation import audio_trim_operations as trim_operations
from beatneat.db.repositories import InventoryRepository

pytestmark = pytest.mark.skipif(not dh.has_lame(), reason="ffmpeg with libmp3lame is missing")
library = support.library
fingerprints = support.fingerprints


def test_preview_execute_and_undo(library: Library) -> None:
    service, song = library
    original = song.read_bytes()
    before = support.measure(service, song)
    request = support.request(song)
    sound, _ = fx.pcm(song)

    preview = support.preview(service, request)
    (item,) = preview["items"]
    assert item["status"] == "ready", item
    assert song.read_bytes() == original and preview["media_changed"] is False
    assert item["message"] == (
        "Removes 0.68 s at the start (maybe the previous song) and 0.45 s at the end (silence). "
        "The song goes from 0:04.0 to 0:02.9."
    )
    assert item["removed"]["start_seconds"] == 0.68 and item["removed"]["end_seconds"] == 0.454
    assert (item["length_before_seconds"], item["length_after_seconds"]) == (4.0, 2.866)
    assert [change["name"] for change in item["plan"]["tag_changes"]] == [
        "Loudness values (ReplayGain)",
        "iTunes Sound Check value",
    ]
    assert item["header_ignored"]["old_audio_before_ms"] <= 26.2
    assert preview["recovery_capacity"]["allowed"] is True
    assert preview["removed_seconds"] == pytest.approx(1.134)

    result = support.execute(service, request)
    (outcome,) = result["results"]
    assert outcome["state"] == "REPAIRED", outcome
    assert outcome["details"]["samples_identical"] is True
    assert fx.pcm(song) == (fx.samples(sound, 2, 30_000, request["keep_to"]), "")
    recovered = Path(outcome["recovery_path"])
    assert recovered.read_bytes() == original and recovered.parents[2].name == "backups"
    tags = ID3(song)
    assert tags["POPM:player@example.com"].rating == 196
    assert tags["POPM:player@example.com"].count == 12
    assert tags["TXXX:FMPS_Rating"].text == ["0.8"]
    assert "TXXX:replaygain_track_gain" not in tags

    # The Library follows: the same row, the new length and fingerprint, no stale measurement.
    after = support.record(service, song)
    assert after.id == before.id and after.size_bytes == song.stat().st_size
    assert after.duration_seconds == pytest.approx(2.866, abs=0.07)
    assert after.fingerprint == f"FP-{hashlib.sha256(song.read_bytes()).hexdigest()[:12]}"
    findings = json.loads(after.audio_integrity_findings)
    assert [finding["code"] for finding in findings] == ["very_short_audio"]
    assert not support.measured(service, before.id)

    # Plex keeps its item (the path stays) and only reads the new length.
    assert result["next_step"]["operation"] == "plex.check.resync"
    assert result["next_step"]["arguments"] == {"paths": [str(song)]}
    assert result["undo"] == {
        "operation": "audio.trim.undo",
        "arguments": {"run_id": result["run_id"]},
    }
    undone = service.invoke("audio.trim.undo", {"run_id": result["run_id"]})
    assert undone["results"][0]["state"] == "UNDONE" and undone["undone_count"] == 1
    assert song.read_bytes() == original
    back = support.record(service, song)
    assert back.id == before.id and back.duration_seconds == before.duration_seconds
    assert back.fingerprint == f"FP-{hashlib.sha256(original).hexdigest()[:12]}"
    # The trimmed file is kept too.
    assert Path(undone["results"][0]["repaired_recovery_path"]).is_file()


def test_plex_is_never_written_to(library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    """Ratings, plays and playlist entries hang on Plex's own item, which hangs on the path. The
    trim and its Undo keep the path and the Library row, and ask Plex for nothing."""

    from beatneat.application.plex_integration import PlexClient

    service, song = library
    asked: list[str] = []

    def asking(_self: object, *_args: object, **_kwargs: object) -> None:
        asked.append("Plex")
        raise AssertionError("A trim asked Plex.")

    monkeypatch.setattr(PlexClient, "__init__", asking)
    row = support.record(service, song).id
    result = support.execute(service, support.request(song))
    assert result["repaired_count"] == 1
    assert service.invoke("audio.trim.undo", {"run_id": result["run_id"]})["undone_count"] == 1
    assert asked == [] and support.names(song.parent) == ["Song.mp3"]
    assert support.record(service, song).id == row


def test_a_fingerprint_that_fails_is_dropped(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, song = library
    with service.session_factory.begin() as session:
        InventoryRepository(session).project_repaired_audio_facts(
            path=song,
            duration_seconds=4.0,
            header_duration_seconds=None,
            bitrate=None,
            sample_rate=support.RATE,
            channels=2,
            fingerprint="OF-THE-OLD-AUDIO",
            fingerprint_duration_seconds=4.0,
        )

    def fails(_self: object, _path: Path) -> object:
        raise RuntimeError("fpcalc is not installed")

    monkeypatch.setattr(ChromaprintAdapter, "fingerprint", fails)
    result = support.execute(service, support.request(song))
    assert result["results"][0]["registration"]["fingerprint_link"] == "none"
    record = support.record(service, song)
    assert record.fingerprint is None and record.fingerprint_state.value == "not_started"


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("Song.flac", ("-c:a", "flac", "-sample_fmt", "s16")),
        ("Song.wav", ("-c:a", "pcm_s16le", "-bitexact")),
        ("Song.aiff", ("-c:a", "pcm_s16be", "-bitexact")),
    ],
)
def test_lossless_files(tmp_path: Path, name: str, arguments: tuple[str, ...]) -> None:
    song = tmp_path / "Music" / name
    song.parent.mkdir()
    song.write_bytes(fx.encoded(song.suffix, arguments))
    service = support.open_library(tmp_path)
    try:
        original, sound = song.read_bytes(), fx.pcm_exact(song, "s16le")
        request = {
            **support.request(song),
            "keep_to": 120_000,
            "total_samples": len(sound) // 4,
        }
        result = support.execute(service, request)
        assert result["repaired_count"] == 1, result
        assert fx.pcm_exact(song, "s16le") == fx.samples(sound, 2, 30_000, 120_000, 2)
        assert support.record(service, song).duration_seconds == pytest.approx(
            90_000 / support.RATE, abs=0.01
        )
        service.invoke("audio.trim.undo", {"operation_id": result["results"][0]["repair_id"]})
        assert song.read_bytes() == original
    finally:
        service.close()


def test_what_is_not_trimmed_and_why(library: Library) -> None:
    service, song = library
    request = support.request(song)

    def only(changed: dict[str, Any]) -> dict[str, Any]:
        preview = support.preview(service, changed)
        assert preview["confirmation_id"] is None and not preview["executable"]
        return dict(preview["items"][0])

    whole = {
        **request,
        "keep_from": 0,
        "keep_to": request["total_samples"],
        "start_reason": None,
        "end_reason": None,
    }
    assert (only(whole)["status"], only(whole)["reason"]) == ("not_needed", "nothing_to_trim")
    changed = only({**request, "modified_time_ns": request["modified_time_ns"] + 1})
    assert changed["reason"] == "changed_since_plan" and "changed" in changed["error"]
    longer = only({**request, "total_samples": 999_999, "keep_to": 900_000})
    assert longer["reason"] == "plan_mismatch"
    lyrics = song.with_suffix(".LRC")
    lyrics.write_text("[00:01.00]a line\n", encoding="utf-16")
    found = only(request)
    assert found["reason"] == "timed_sidecar" and "Song.LRC" in found["error"]
    end_only = {**request, "keep_from": 0, "start_reason": None}
    assert support.preview(service, end_only)["items"][0]["status"] == "ready"
    lyrics.unlink()
    sheet = song.parent / "Album.cue"
    sheet.write_text('FILE "SONG.MP3" MP3\n  TRACK 01 AUDIO\n', encoding="utf-8")
    assert "Album.cue" in only(end_only)["error"]
    # A sheet made before the song became an MP3 still means this song.
    sheet.write_text('FILE "Song.wav" WAVE\n  TRACK 01 AUDIO\n', encoding="utf-8")
    assert "Album.cue" in only(end_only)["error"]
    sheet.write_text("not a cue sheet", encoding="utf-8")
    assert "could not be read" in only(end_only)["error"]
    sheet.write_text('FILE "Another.mp3" MP3\n', encoding="utf-8")
    assert support.preview(service, request)["items"][0]["status"] == "ready"
    sheet = sheet.rename(song.with_suffix(".cue"))
    assert "Song.cue" in only(end_only)["error"]
    sheet.unlink()
    service.update_settings({"backup_directory": None})
    assert only(request)["error"] == "Choose a backup folder in Settings first."

    with pytest.raises(ValueError, match="distinct"):
        support.preview(service, request, end_only)
    with pytest.raises(ValueError, match="at least one song"):
        support.preview(service)
    with pytest.raises(ValueError, match="trim"):
        support.preview(service, {**request, "keep_from": 0})


def test_a_song_that_left_the_library_is_left_out_and_the_others_go_on(library: Library) -> None:
    """0.9.10: one song that was renamed or moved since its check stopped the whole trim."""

    service, song = library
    request = support.request(song)
    gone = {**request, "path": str(song.with_name("Renamed since.mp3"))}
    preview = support.preview(service, gone, request)
    assert preview["items"][0] == {
        "path": gone["path"],
        "kind": "edge_trim",
        "status": "refused",
        "reason": "not_in_library",
        "error": "The file is no longer in the Library.",
    }
    assert preview["items"][1]["status"] == "ready"
    result = support.execute(service, gone, request)
    assert [(done["path"], done["state"]) for done in result["results"]] == [
        (str(song), "REPAIRED")
    ]


def test_no_room_for_the_copy(library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    service, song = library

    class Usage:
        free = 1_000_000

    monkeypatch.setattr(trim_preview.shutil, "disk_usage", lambda _path: Usage)
    (item,) = support.preview(service, support.request(song))["items"]
    assert item["reason"] == "no_space" and "1 MB" in item["error"]


def test_an_old_confirmation_changes_nothing(library: Library) -> None:
    service, song = library
    original = song.read_bytes()
    request = support.request(song)
    confirmation = support.preview(service, request)["confirmation_id"]
    other = {**request, "keep_from": 31_000}
    with pytest.raises(ValueError, match="confirmation does not match"):
        service.invoke("audio.trim.execute", {"requests": [other], "confirmation_id": confirmation})
    assert song.read_bytes() == original


def test_undo_takes_trims_only(library: Library) -> None:
    service, song = library
    with pytest.raises(ValueError, match="Name repair_ids"):
        service.invoke("audio.trim.undo", {})
    with pytest.raises(ValueError, match="has no record of this change"):
        service.invoke("audio.trim.undo", {"run_id": "0" * 32})
    plain = song.with_name("Headerless.mp3")
    plain.write_bytes(dh.vbr_frames())
    service.scan(selected_files=[plain])
    preview = service.preview_duration_header_repair([plain])
    repaired = service.execute_duration_header_repair(
        [plain], confirmation_id=preview["confirmation_id"]
    )
    with pytest.raises(ValueError, match="has no record of this change"):
        service.invoke("audio.trim.undo", {"run_id": repaired["run_id"]})
    # Activity's Undo of any lossless repair takes a trim too.
    original = song.read_bytes()
    trimmed = support.execute(service, support.request(song))["results"][0]
    undone = service.undo_lossless_repairs(repair_ids=[trimmed["repair_id"]])
    assert undone["results"][0]["state"] == "UNDONE" and song.read_bytes() == original


def test_activity_and_history_tell_it(library: Library) -> None:
    from beatneat.application.activity_feed import _lossless_repair_entries
    from beatneat.db.media_server_receipts import media_changes_for_operation

    service, song = library
    trimmed = support.execute(service, support.request(song))["results"][0]
    (entry,) = _lossless_repair_entries(service.session_factory)
    assert entry.title == "Trimmed a song's start or end"
    assert entry.detail == (
        "Song.mp3 · Removed 0.68 s at the start (maybe the previous song) and 0.45 s at the end "
        "(silence)"
    )
    assert entry.undo_operation == "audio.lossless_repairs.undo"
    changes = media_changes_for_operation(service.session_factory, trimmed["repair_id"])
    assert [(Path(path), action) for path, action in changes] == [(song, "modified")]
    service.invoke("audio.trim.undo", {"repair_ids": [trimmed["repair_id"]]})
    (entry,) = _lossless_repair_entries(service.session_factory)
    assert entry.title == "Undid the trim of a song" and entry.undo_operation is None


def test_a_later_write_is_never_undone_by_accident(library: Library) -> None:
    from beatneat.application.activity_feed import _lossless_repair_entries
    from beatneat.automation.repair_recovery import recover_repairs

    service, song = library
    original = song.read_bytes()
    trimmed = support.execute(service, support.request(song))["results"][0]
    after_trim = song.read_bytes()
    tags = ID3(song)
    tags.add(TIT2(encoding=3, text=["Another title"]))
    tags.save(song)
    changed = song.read_bytes()
    undone = service.invoke("audio.trim.undo", {"repair_ids": [trimmed["repair_id"]]})
    assert undone["results"][0]["state"] == "UNDO_FAILED"
    assert "changed after" in undone["results"][0]["error"]
    assert song.read_bytes() == changed
    # The next start does not try it again by itself, but the person can.
    assert recover_repairs(service.session_factory) == 0
    (entry,) = _lossless_repair_entries(service.session_factory)
    assert entry.undo_operation == "audio.lossless_repairs.undo"
    song.write_bytes(after_trim)
    undone = service.undo_lossless_repairs(repair_ids=[str(entry.undo_operation_id)])
    assert undone["results"][0]["state"] == "UNDONE" and song.read_bytes() == original


def test_a_file_that_changes_while_it_is_trimmed_stays(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, song = library
    stage = trim_preview.stage_trim

    def changing(path: Path, staged: Path, *args: Any, **kwargs: Any) -> dict[str, Any]:
        made = stage(path, staged, *args, **kwargs)
        path.write_bytes(path.read_bytes() + dh.id3v1())
        return made

    monkeypatch.setattr(trim_preview, "stage_trim", changing)
    result = support.execute(service, support.request(song))
    assert result["repaired_count"] == 0 and result["results"][0]["state"] == "FAILED"
    assert song.read_bytes().endswith(dh.id3v1())
    assert support.names(song.parent) == ["Song.mp3"]


def _wav_with_list(path: Path, kind: bytes) -> None:
    """A WAV whose LIST chunk has the type ``kind``, with a tag the trim must change."""

    tag = ID3()
    tag.add(TIT2(encoding=3, text=["Title"]))
    tag.add(TLEN(encoding=0, text=["3000"]))
    stream = io.BytesIO()
    tag.save(stream, v2_version=3)
    data = fx.encoded(".wav", ("-c:a", "pcm_s16le", "-bitexact"), seconds=3.0)
    for name, body in ((b"LIST", kind + b"abcd"), (b"id3 ", stream.getvalue())):
        data += name + len(body).to_bytes(4, "little") + body + bytes(len(body) & 1)
    path.write_bytes(data[:4] + (len(data) - 8).to_bytes(4, "little") + data[8:])


def test_one_odd_file_is_only_its_own_refusal(library: Library) -> None:
    service, song = library
    future = song.with_name("Future.mp3")
    future.write_bytes(b"ID3\x05\x00\x00\x00\x00\x00\x0a" + bytes(10) + fx.mp3("-q:a", "2"))
    odd = song.with_name("Odd.wav")
    _wav_with_list(odd, b"\xe9\xe8xx")
    service.scan(selected_files=[future, odd])
    wav = {**support.request(song), "path": str(odd), "total_samples": 132_300, "keep_to": 132_300}
    wav.update(end_reason=None, size_bytes=odd.stat().st_size)
    wav.update(modified_time_ns=odd.stat().st_mtime_ns)
    requests = [support.request(future), wav, support.request(song)]
    untouched = (future.read_bytes(), odd.read_bytes())
    found = support.preview(service, *requests)["items"]
    assert [item["status"] for item in found] == ["refused", "refused", "ready"]
    assert [item["reason"] for item in found[:2]] == ["tags_unreadable"] * 2
    assert found[0]["error"] == "The file's tags cannot be read safely: ID3v2.5 not supported."
    assert found[1]["error"] == (
        "The file's tags cannot be read safely: a part of them is damaged or of an unknown kind."
    )
    assert support.execute(service, *requests)["repaired_count"] == 1
    assert (future.read_bytes(), odd.read_bytes()) == untouched


def test_an_unexpected_error_ends_one_song_and_not_the_batch(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, song = library
    second = support.write_song(song.parent, "Second.mp3", quality="5")
    service.scan(selected_files=[second])
    original = song.read_bytes()
    stage = trim_preview.stage_trim

    def odd(path: Path, staged: Path, *args: Any, **kwargs: Any) -> dict[str, Any]:
        if path == song:
            staged.write_bytes(b"part of a song")
            raise struct.error("a surprise in one file")
        return stage(path, staged, *args, **kwargs)

    monkeypatch.setattr(trim_preview, "stage_trim", odd)
    result = support.execute(service, support.request(song), support.request(second))
    assert [found["state"] for found in result["results"]] == ["FAILED", "REPAIRED"]
    assert song.read_bytes() == original
    assert support.names(song.parent) == ["Second.mp3", "Song.mp3"]


def test_a_run_says_how_each_song_ended(library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    service, refused = library
    fails, trimmed = (
        support.write_song(refused.parent, name, quality=quality)
        for name, quality in (("Fails.mp3", "5"), ("Trimmed.mp3", "6"))
    )
    service.scan(selected_files=[fails, trimmed])
    requests = [support.request(song) for song in (refused, fails, trimmed)]
    requests[0]["size_bytes"] += 1  # changed since the cut was planned
    stage = trim_preview.stage_trim

    def failing(path: Path, *args: Any, **kwargs: Any) -> dict[str, Any]:
        if path == fails:
            raise trim_preview.AudioTrimError("The new file is wrong.", code="samples_differ")
        return stage(path, *args, **kwargs)

    monkeypatch.setattr(trim_preview, "stage_trim", failing)
    service.operation_runs.serve()
    confirmation = support.preview(service, *requests)["confirmation_id"]
    run = service.submit_operation_run(
        "audio.trim.execute", {"requests": requests, "confirmation_id": confirmation}
    )
    for _ in range(10):  # each wait ends with a change of the status
        ended = service.get_operation_run(run["run_id"], wait_seconds=30)
        if ended["status"] not in {"queued", "running"}:
            break
    assert ended["status"] == "completed", ended
    items = ended["items"]
    assert [(Path(item["item"]).name, item["state"], item["outcome"]) for item in items] == [
        ("Song.mp3", "skipped", "refused"),
        ("Fails.mp3", "failed", "failed"),
        ("Trimmed.mp3", "completed", "repaired"),
    ]
    assert items[0]["detail"]["reason"] == "changed_since_plan"
    assert "changed since the cut was planned" in items[0]["detail"]["message"]
    assert items[1]["detail"]["message"] == "The new file is wrong."


def test_a_song_with_an_open_operation_is_only_its_own_refusal(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, song = library
    other = support.write_song(song.parent, "Other.mp3", quality="5")
    service.scan(selected_files=[other])

    def guard(_factory: object, paths: tuple[Path, ...], *_: object) -> None:
        if song in paths:
            raise ValueError("An interrupted rename of this file is still open.")

    monkeypatch.setattr(trim_operations, "guard_rename_paths", guard)
    found = support.preview(service, support.request(song), support.request(other))["items"]
    assert [item["status"] for item in found] == ["refused", "ready"]
    assert (found[0]["reason"], found[0]["error"]) == (
        "open_operation",
        "An interrupted rename of this file is still open.",
    )


def test_a_run_pauses_between_songs_and_goes_on(
    library: Library, monkeypatch: pytest.MonkeyPatch
) -> None:
    service, first = library
    second = support.write_song(first.parent, "Second.mp3", quality="5")
    service.scan(selected_files=[second])
    requests = [support.request(first), support.request(second)]
    untouched = second.read_bytes()
    began, release = threading.Event(), threading.Event()
    one = repairs.AudioRepairOperations.repair_one

    def slowly(self: Any, *args: Any, **kwargs: Any) -> dict[str, Any]:
        began.set()
        assert release.wait(60)
        return one(self, *args, **kwargs)

    monkeypatch.setattr(repairs.AudioRepairOperations, "repair_one", slowly)
    service.operation_runs.serve()
    confirmation = support.preview(service, *requests)["confirmation_id"]
    run = service.submit_operation_run(
        "audio.trim.execute", {"requests": requests, "confirmation_id": confirmation}
    )
    run_id = run["run_id"]
    assert run["controls"]["stops"] == "between_items"
    assert began.wait(60)
    service.pause_operation_run(run_id)
    release.set()
    service.operation_runs.wait(run_id, 60)
    paused = service.get_operation_run(run_id)
    assert paused["status"] == "paused", paused
    assert paused["result"]["counts"] == {"REPAIRED": 1, "not_started": 1}
    assert second.read_bytes() == untouched
    trimmed = first.read_bytes()

    # Continue: the same cuts are previewed again; the finished song is left as it is.
    again = support.preview(service, *requests)
    assert [item["status"] for item in again["items"]] == ["not_needed", "ready"]
    assert again["items"][0]["reason"] == "already_trimmed"
    service.resume_operation_run(run_id, arguments={"confirmation_id": again["confirmation_id"]})
    service.operation_runs.wait(run_id, 60)
    finished = service.get_operation_run(run_id)
    assert finished["status"] == "completed", finished
    assert finished["result"]["counts"] == {"REPAIRED": 1}
    assert first.read_bytes() == trimmed and second.read_bytes() != untouched


def test_a_long_path_with_other_letters(tmp_path: Path) -> None:
    from beatneat.platform_paths import managed_path

    folder = tmp_path / "Music" / ("Künstler альбом " + "x" * 90) / ("y" * 100)
    managed_path(folder).mkdir(parents=True)
    song = folder / ("Titel (ändern) " + "z" * 80 + ".mp3")
    managed_path(song).write_bytes(support.tagged(fx.mp3("-q:a", "2")))
    service = support.open_library(tmp_path)
    try:
        original = managed_path(song).read_bytes()
        (found,) = support.records(service)
        request = {**support.request(managed_path(song)), "path": str(found.path)}
        result = support.execute(service, request)
        assert result["repaired_count"] == 1, json.dumps(result)[:800]
        assert managed_path(song).read_bytes() != original
        service.invoke("audio.trim.undo", {"run_id": result["run_id"]})
        assert managed_path(song).read_bytes() == original
    finally:
        service.close()


@pytest.mark.allow_loopback
def test_the_http_routes(library: Library) -> None:
    from fastapi.testclient import TestClient

    from beatneat.automation.api import create_api_app

    service, song = library
    original, request = song.read_bytes(), support.request(song)
    headers = {"Authorization": "Bearer test-token"}
    with TestClient(create_api_app(service, api_token="test-token")) as client:

        def post(route: str, body: dict[str, Any], expected: int = 200) -> Any:
            answer = client.post(f"/v1/audio/trim/{route}", json=body, headers=headers)
            assert answer.status_code == expected, answer.text
            return answer.json()

        preview = post("preview", {"requests": [request]})
        assert preview["ready_count"] == 1
        executed = post(
            "execute", {"requests": [request], "confirmation_id": preview["confirmation_id"]}
        )
        assert executed["repaired_count"] == 1 and song.read_bytes() != original
        assert post("undo", {"run_id": executed["run_id"]})["undone_count"] == 1
        assert song.read_bytes() == original
        post("preview", {"requests": [{**request, "keep_from": 0}]}, 400)
        post("preview", {"requests": [{**request, "surprise": 1}]}, 422)
        post("preview", {"requests": []}, 422)


def test_the_catalog_and_the_run_rules() -> None:
    from beatneat.automation.runs import RUN_SPECS, _items_of
    from beatneat.automation.service import _CAPABILITIES

    catalog = {item.name: item for item in _CAPABILITIES}
    assert not catalog["audio.trim.preview"].mutates_media
    assert catalog["audio.trim.execute"].confirmation == "preview_id"
    assert catalog["audio.trim.undo"].confirmation == "operation_id"
    spec = RUN_SPECS["audio.trim.execute"]
    assert (spec.stop, spec.resume) == ("between_items", "all_new_confirmation")
    items = _items_of(spec, {"requests": [{"path": "a.mp3"}, {"path": "b.mp3"}]})
    assert items == ["a.mp3", "b.mp3"]
