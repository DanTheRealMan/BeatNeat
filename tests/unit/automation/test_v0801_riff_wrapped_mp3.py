"""0.8.1: for example "Scorpians - Rock You Like A Hurricane.mp3" is an MPEG
Layer III stream in a RIFF/WAVE container with an ID3v2 tag before the RIFF header; ffmpeg refuses
it and Full Auto holds it source_recovery_required. ``library.riff_wrapped_mp3`` lists such damaged
sources, previews the lossless remux into a plain MP3 (bound to the file's bytes) and executes it
journaled (STARTED -> STAGED -> ORIGINAL_RECOVERED -> REPAIRED), the original kept byte-verified in
managed recovery, and undoable. Generated samples in temporary folders only."""

from __future__ import annotations

import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3
from tests.unit.audio import riff_fixtures as rf

from beatneat.application.audio_integrity import AUDIT_VERSION
from beatneat.audio import riff_mp3
from beatneat.audio.media import sniff_container
from beatneat.automation import riff_wrapped_mp3_operations as operations
from beatneat.automation.riff_wrapped_mp3_operations import RiffWrappedMp3Operations
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.repositories import InventoryRepository

needs_lame = pytest.mark.skipif(not rf.has_lame(), reason="ffmpeg with libmp3lame is not installed")
SONG = "Scorpians - Rock You Like A Hurricane.mp3"
REAL_VERIFY = riff_mp3.verify_remux
# What a damaged-source row holds (the fresh audit of the synthetic file finds the mismatch only).
RIFF_DAMAGE = [
    {
        "code": "extension_content_mismatch",
        "severity": "attention",
        "summary": "The file holds a RIFF WAVE file under a .mp3 name.",
    },
    {
        "code": "parser_failed",
        "severity": "fail",
        "summary": "The audio parser could not validate this file.",
    },
]


def _store_audit(service: AutomationService, path: Path, findings: list[dict[str, str]]) -> None:
    with service.session_factory.begin() as session:
        repository = InventoryRepository(session)
        record = repository.get_by_path(path)
        assert record is not None
        assert repository.save_audio_integrity_if_current(
            inventory_record_id=record.id,
            expected_size_bytes=record.size_bytes,
            expected_modified_time_ns=record.modified_time_ns,
            state="fail",
            summary=f"Fail · {len(findings)} audit finding(s)",
            findings_document=json.dumps(findings, separators=(",", ":"), sort_keys=True),
            audit_version=AUDIT_VERSION,
            checked_at=datetime(2026, 11, 5, tzinfo=UTC),
        )


def _service(tmp_path: Path, damaged: list[Path], **settings: Any) -> AutomationService:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    library = tmp_path / "Music"
    (tmp_path / "backups").mkdir()
    service.add_root(library)
    service.scan(roots=[library])
    service.update_settings({"backup_directory": str(tmp_path / "backups"), **settings})
    for path in damaged:
        _store_audit(service, path, RIFF_DAMAGE)
    return service


def _production_file(folder: Path, frames: bytes) -> Path:
    return rf.write_riff_mp3(folder / SONG, frames, leading_tag=True, id3v1=True)


def test_candidates_list_the_riff_wrapped_damaged_sources(tmp_path: Path) -> None:
    music = tmp_path / "Music"
    song = _production_file(music / "Scorpions", rf.synthetic_frames(80))
    pcm = music / "Zappa" / "03 A Whiter Shade of Pale.mp3"  # after the song, by path
    pcm.parent.mkdir(parents=True)
    pcm.write_bytes(rf.pcm_wav())
    good = music / "Good" / "01 Fine.mp3"
    good.parent.mkdir(parents=True)
    good.write_bytes(rf.synthetic_frames(40))
    service = _service(tmp_path, [song])
    try:
        service.integrity_audit([pcm, good])
        damaged = service.list_damaged_sources()
        listed = RiffWrappedMp3Operations(service).candidates()
        first = RiffWrappedMp3Operations(service).candidates(limit=1)
        later = RiffWrappedMp3Operations(service).candidates(offset=1)
    finally:
        service.close()

    containers = {Path(item["path"]).name: item["container"] for item in damaged["items"]}
    assert containers == {SONG: "wav", "03 A Whiter Shade of Pale.mp3": "wav"}
    assert listed["damaged_total"] == 2 and listed["examined"] == 2
    (item,) = listed["items"]
    assert item["path"] == str(song) and item["repairable"] is True
    assert item["offer"] == {
        "operation": "library.riff_wrapped_mp3.preview",
        "arguments": {"paths": [str(song)]},
    }
    assert listed["offer"]["arguments"]["paths"] == [str(song)]
    assert item["layout"]["container"] == "riff_wave"
    assert item["layout"]["riff"]["format_tag"] == "0x0055"
    assert item["layout"]["carried_id3v2"] == "before_riff"
    assert item["frame_count"] == 80
    assert item["tags"]["id3v2"]["covers"] == 1 and item["tags"]["id3v1"] is True
    assert isinstance(item["damage_summary"], str) and item["damage_summary"]
    assert listed["media_changed"] is False and listed["next_offset"] is None
    # Paged through the damaged sources by path: the song first, the PCM WAV after it.
    assert (first["count"], first["examined"], first["next_offset"]) == (1, 1, 1)
    assert (later["count"], later["examined"], later["next_offset"]) == (0, 1, None)


@needs_lame
def test_preview_execute_and_undo_end_to_end(tmp_path: Path) -> None:
    frames = rf.lame_frames(tmp_path / "make", seconds=3.3)
    song = _production_file(tmp_path / "Music" / "Scorpions", frames)
    original = song.read_bytes()
    service = _service(tmp_path, [song])
    riff = RiffWrappedMp3Operations(service)
    try:
        preview = riff.preview([song])
        result = riff.execute([song], confirmation_id=str(preview["confirmation_id"]))
        repaired = song.read_bytes()
        container = sniff_container(song)
        title = str(ID3(song)["TIT2"].text[0])
        assert rf.FFMPEG is not None
        decoded = subprocess.run(
            [rf.FFMPEG, "-nostdin", "-v", "error", "-i", str(song), "-f", "null", "-"],
            capture_output=True,
            check=False,
            timeout=120,
        )
        listing = sorted(path.name for path in song.parent.iterdir())
        journal = riff.journal(run_id=result["run_id"])
        with service.session_factory() as session:
            record = InventoryRepository(session).get_by_path(song)
        after = riff.candidates()
        undone = riff.undo(run_id=result["run_id"])
        restored = song.read_bytes()
        final = riff.journal(run_id=result["run_id"])
    finally:
        service.close()

    (item,) = preview["items"]
    assert item["status"] == "ready" and item["action"] == "remux"
    assert item["frame_count"] > 100 and item["tags"]["id3v2"]["covers"] == 1
    assert preview["executable"] and preview["recovery_folder"].endswith("riff-mp3-repair-recovery")
    (outcome,) = result["results"]
    assert outcome["state"] == "REPAIRED", outcome
    assert result["media_changed"] is True
    assert result["next_step"]["operation"] == "plex.check.resync"
    verification = outcome["verification"]
    assert verification["verified"] is True and all(verification["checks"].values())
    assert verification["frames"]["staged"] == item["frame_count"]
    # A plain MP3 now: the original tag, the frames byte for byte, the ID3v1 tag.
    tag_size = item["layout"]["leading_id3v2"]["size"]
    assert repaired == original[:tag_size] + frames + original[-128:]
    assert container == "mpeg" and title == rf.TITLE
    assert decoded.returncode == 0 and not decoded.stderr.strip()  # plays as a plain MP3
    # The original is kept, byte-verified, in managed recovery.
    recovery = Path(outcome["recovery_path"])
    assert recovery.read_bytes() == original
    assert "riff-mp3-repair-recovery" in recovery.parts
    assert record is not None and record.size_bytes == len(repaired)
    assert outcome["registration"]["scan"] == "done"
    assert outcome["registration"]["integrity_audit"] == "done"
    assert listing == [SONG]  # no hidden staging copy is left beside the file
    (entry,) = journal["entries"]
    assert entry["state"] == "REPAIRED" and entry["event_count"] == 4
    assert entry["started"]["sha256"] == item["sha256"]
    assert journal["interrupted"] == []
    # The fresh audit no longer calls it damaged, so it is no candidate any more.
    assert after["count"] == 0
    (back,) = undone["results"]
    assert back["state"] == "UNDONE"
    assert restored == original
    assert Path(back["mp3_recovery_path"]).read_bytes() == repaired
    assert final["entries"][0]["state"] == "UNDONE"


def test_a_file_changed_after_the_preview_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(RiffWrappedMp3Operations, "_ffmpeg", lambda _self: "ffmpeg")
    song = _production_file(tmp_path / "Music", rf.synthetic_frames(60))
    service = _service(tmp_path, [song])
    riff = RiffWrappedMp3Operations(service)
    try:
        preview = riff.preview([song])
        with song.open("ab") as stream:
            stream.write(b"\x00")
        changed = song.read_bytes()
        with pytest.raises(ValueError, match="confirmation"):
            riff.execute([song], confirmation_id=str(preview["confirmation_id"]))
        journal = riff.journal()
    finally:
        service.close()

    assert preview["items"][0]["status"] == "ready"
    assert song.read_bytes() == changed and journal["count"] == 0


def test_a_change_between_the_preview_check_and_the_remux_fails_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(RiffWrappedMp3Operations, "_ffmpeg", lambda _self: "ffmpeg")
    song = _production_file(tmp_path / "Music", rf.synthetic_frames(60))
    original = song.read_bytes()
    service = _service(tmp_path, [song])
    riff = RiffWrappedMp3Operations(service)
    monkeypatch.setattr(operations, "_unchanged", lambda _path, _item: False)
    try:
        preview = riff.preview([song])
        result = riff.execute([song], confirmation_id=str(preview["confirmation_id"]))
        journal = riff.journal(run_id=result["run_id"])
    finally:
        service.close()

    (outcome,) = result["results"]
    assert outcome["state"] == "FAILED" and outcome["code"] == "source_changed"
    assert journal["entries"][0]["state"] == "FAILED"
    assert song.read_bytes() == original
    assert sorted(path.name for path in song.parent.iterdir()) == [SONG]


def test_a_failed_check_changes_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(RiffWrappedMp3Operations, "_ffmpeg", lambda _self: "ffmpeg")
    song = _production_file(tmp_path / "Music", rf.synthetic_frames(60))
    original = song.read_bytes()

    def unverified(_ffmpeg: Any, layout: Any, result: Any) -> dict[str, Any]:
        report = REAL_VERIFY(None, layout, result)
        assert report["checks"]["decodes_cleanly"] is False
        return report

    monkeypatch.setattr(riff_mp3, "verify_remux", unverified)
    service = _service(tmp_path, [song])
    riff = RiffWrappedMp3Operations(service)
    try:
        preview = riff.preview([song])
        result = riff.execute([song], confirmation_id=str(preview["confirmation_id"]))
        journal = riff.journal(run_id=result["run_id"])
    finally:
        service.close()

    (outcome,) = result["results"]
    assert outcome["state"] == "FAILED" and outcome["code"] == "verification_failed"
    assert "decodes_cleanly" in outcome["error"]
    (entry,) = journal["entries"]
    assert entry["state"] == "FAILED" and entry["event_count"] == 2
    assert song.read_bytes() == original
    assert sorted(path.name for path in song.parent.iterdir()) == [SONG]
    assert not (tmp_path / "backups" / "riff-mp3-repair-recovery").exists()
    assert result["media_changed"] is False


def test_a_promotion_failure_restores_the_original(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(RiffWrappedMp3Operations, "_ffmpeg", lambda _self: "ffmpeg")
    song = _production_file(tmp_path / "Music", rf.synthetic_frames(60))
    original = song.read_bytes()

    def verified(_ffmpeg: Any, layout: Any, result: Any) -> dict[str, Any]:
        report = REAL_VERIFY(None, layout, result)
        report["checks"]["decodes_cleanly"] = True
        report["checks"]["decoded_duration_within_tolerance"] = True
        report["verified"] = all(report["checks"].values())
        return report

    def refused(_source: Any, _target: Any) -> None:
        raise OSError("the share refused the rename")

    monkeypatch.setattr(riff_mp3, "verify_remux", verified)
    service = _service(tmp_path, [song])
    riff = RiffWrappedMp3Operations(service)
    try:
        preview = riff.preview([song])
        with monkeypatch.context() as patch:
            patch.setattr(operations, "_publish_without_replace", refused)
            result = riff.execute([song], confirmation_id=str(preview["confirmation_id"]))
        journal = riff.journal(run_id=result["run_id"])
    finally:
        service.close()

    (outcome,) = result["results"]
    assert outcome["state"] == "FAILED" and outcome["restored"] is True
    assert song.read_bytes() == original
    assert Path(outcome["recovery_path"]).read_bytes() == original  # kept in recovery too
    assert sorted(path.name for path in song.parent.iterdir()) == [SONG]
    (entry,) = journal["entries"]
    assert entry["state"] == "FAILED" and entry["event_count"] == 4


@pytest.mark.parametrize("after_promotion", [False, True], ids=["before", "after"])
def test_a_late_path_occupant_is_preserved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, after_promotion: bool
) -> None:
    monkeypatch.setattr(RiffWrappedMp3Operations, "_ffmpeg", lambda _self: "ffmpeg")
    song = _production_file(tmp_path / "Music", rf.synthetic_frames(60))
    original = song.read_bytes()
    occupant = b"independent file at the original path"
    incoming = tmp_path / "new-arrival.mp3"
    incoming.write_bytes(occupant)
    move_to_recovery = operations._move_to_managed_recovery
    capture = operations.capture_source_identity
    original_digest = capture(song).sha256_hex

    def verified(_ffmpeg: Any, layout: Any, result: Any) -> dict[str, Any]:
        report = REAL_VERIFY(None, layout, result)
        report["checks"]["decodes_cleanly"] = True
        report["checks"]["decoded_duration_within_tolerance"] = True
        report["verified"] = all(report["checks"].values())
        return report

    def move_and_reoccupy(**options: Any) -> tuple[Path, str]:
        recovery = move_to_recovery(**options)
        incoming.replace(song)
        return recovery

    def capture_and_reoccupy(path: Path) -> Any:
        identity = capture(path)
        if path == song and identity.sha256_hex != original_digest and incoming.exists():
            incoming.replace(song)
            return capture(path)
        return identity

    monkeypatch.setattr(riff_mp3, "verify_remux", verified)
    if after_promotion:
        monkeypatch.setattr(operations, "capture_source_identity", capture_and_reoccupy)
    else:
        monkeypatch.setattr(operations, "_move_to_managed_recovery", move_and_reoccupy)
    service = _service(tmp_path, [song])
    riff = RiffWrappedMp3Operations(service)
    try:
        preview = riff.preview([song])
        result = riff.execute([song], confirmation_id=str(preview["confirmation_id"]))
        journal = riff.journal(run_id=result["run_id"])
    finally:
        service.close()

    assert song.read_bytes() == occupant
    (outcome,) = result["results"]
    assert outcome["state"] == "ORIGINAL_RECOVERED" and outcome["restored"] is False
    assert Path(outcome["recovery_path"]).read_bytes() == original
    (entry,) = journal["entries"]
    # 0.8.63: the original stays in recovery and the entry open for Undo (no terminal FAILED).
    # 0.8.64: a second ORIGINAL_RECOVERED says why (another file holds the name).
    assert entry["state"] == "ORIGINAL_RECOVERED" and entry["event_count"] == 4
    assert "another file holds the name" in entry["message"]


def test_off_lists_without_an_offer_and_the_preview_reports(tmp_path: Path) -> None:
    song = _production_file(tmp_path / "Music", rf.synthetic_frames(60))
    service = _service(tmp_path, [song], riff_wrapped_mp3_repair="off")
    riff = RiffWrappedMp3Operations(service)
    try:
        listed = riff.candidates()
        preview = riff.preview([song])
    finally:
        service.close()

    assert UserSettings().riff_wrapped_mp3_repair == "offer"
    assert listed["count"] == 1 and listed["offered_count"] == 0
    assert listed["items"][0]["offer"] is None and listed["offer"] is None
    assert listed["settings"] == {"riff_wrapped_mp3_repair": "off"}
    (item,) = preview["items"]
    assert item["status"] == "report"
    assert item["reason"] == "The setting for MP3 inside a WAVE container is off."
    assert preview["executable"] is False and preview["confirmation_id"] is None


def test_other_files_are_skipped_and_no_ffmpeg_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(RiffWrappedMp3Operations, "_ffmpeg", lambda _self: None)
    music = tmp_path / "Music"
    song = _production_file(music, rf.synthetic_frames(60))
    plain = music / "plain.mp3"
    plain.write_bytes(rf.synthetic_frames(40))
    pcm = music / "pcm.mp3"
    pcm.write_bytes(rf.pcm_wav())
    service = _service(tmp_path, [])
    riff = RiffWrappedMp3Operations(service)
    try:
        preview = riff.preview([song, plain, pcm])
        with pytest.raises(ValueError, match="1-256"):
            riff.preview([])
        with pytest.raises(ValueError, match="repair_ids or a run_id"):
            riff.undo()
    finally:
        service.close()

    by_name = {Path(item["path"]).name: item for item in preview["items"]}
    assert by_name[SONG]["status"] == "refused"
    assert by_name[SONG]["reason"] == "ffmpeg_unavailable"
    assert by_name["plain.mp3"]["reason"] == "not_riff_wrapped_mpeg"
    assert by_name["pcm.mp3"]["reason"] == "not_riff_wrapped_mpeg"
    assert by_name["pcm.mp3"]["container"] == "wav"
    assert preview["executable"] is False


class _Crash(BaseException):
    """The process stopping between two steps (not an error the repair handles)."""


def test_an_interrupted_repair_is_undone_from_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(RiffWrappedMp3Operations, "_ffmpeg", lambda _self: "ffmpeg")
    song = _production_file(tmp_path / "Music", rf.synthetic_frames(60))
    original = song.read_bytes()

    def verified(_ffmpeg: Any, layout: Any, result: Any) -> dict[str, Any]:
        report = REAL_VERIFY(None, layout, result)
        report["checks"]["decodes_cleanly"] = True
        report["checks"]["decoded_duration_within_tolerance"] = True
        report["verified"] = all(report["checks"].values())
        return report

    def crash(_source: Any, _target: Any) -> None:
        raise _Crash

    monkeypatch.setattr(riff_mp3, "verify_remux", verified)
    service = _service(tmp_path, [song])
    riff = RiffWrappedMp3Operations(service)
    try:
        preview = riff.preview([song])
        with monkeypatch.context() as patch, pytest.raises(_Crash):
            patch.setattr(operations, "_publish_without_replace", crash)
            riff.execute([song], confirmation_id=str(preview["confirmation_id"]))
        interrupted = riff.journal()
        left_beside = sorted(path.name for path in song.parent.iterdir())
        undone = riff.undo(repair_ids=interrupted["interrupted"])
        final = riff.journal()
    finally:
        service.close()

    (entry,) = interrupted["entries"]
    assert entry["state"] == "ORIGINAL_RECOVERED"
    assert interrupted["interrupted"] == [entry["id"]]
    assert len(left_beside) == 1 and left_beside[0].endswith(".stage.mp3")  # the staged copy
    (back,) = undone["results"]
    assert back["state"] == "UNDONE", back
    assert song.read_bytes() == original
    assert Path(back["staged_recovery_path"]).exists()  # parked in recovery, never deleted
    assert sorted(path.name for path in song.parent.iterdir()) == [SONG]
    assert final["entries"][0]["state"] == "UNDONE" and final["interrupted"] == []
