"""Lossless audio repairs (0.8.x, part D), end to end on a sandboxed service with generated files:
the duration header (D1), the FLAC repair (D2) and the audio from a backup copy (D3), each through
its preview, execute (journaled STARTED -> STAGED -> ORIGINAL_RECOVERED -> REPAIRED, the original
in managed recovery) and Undo; the v8 audit's repairable ``duration_header_wrong`` finding; and Full
Auto's ``duration_header_handling``."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from tests.unit.audio import duration_header_fixtures as fx

from beatneat.application.audio_integrity import AUDIT_VERSION, audit_version_current
from beatneat.audio import decoded_audio
from beatneat.audio import mpeg_header_repair as mhr
from beatneat.automation.audio_repair_operations import RECOVERY_NAMESPACE
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.db.repositories import InventoryRepository
from beatneat.domain.source_damage import classify_source_integrity

needs_lame = pytest.mark.skipif(not fx.has_lame(), reason="ffmpeg with libmp3lame is not installed")
needs_ffmpeg = pytest.mark.skipif(not fx.has_ffmpeg(), reason="ffmpeg is not installed")
HEADER_FINDING = [
    {
        "code": "duration_header_wrong",
        "severity": "fail",
        "summary": "The file's header gives a playing time of 2.0 s; its frames play 4.0 s.",
    }
]


def _service(tmp_path: Path, **settings: Any) -> AutomationService:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    library = tmp_path / "Music"
    (tmp_path / "backups").mkdir()
    service.add_root(library)
    service.scan(roots=[library])
    service.update_settings({"backup_directory": str(tmp_path / "backups"), **settings})
    return service


def _record(service: AutomationService, path: Path) -> Any:
    with service.session_factory() as session:
        record = InventoryRepository(session).get_by_path(path)
    assert record is not None
    return record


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
            checked_at=datetime(2026, 11, 16, tzinfo=UTC),
        )


def _states(service: AutomationService, run_id: str) -> list[str]:
    journal = service.lossless_repairs_journal(run_id=run_id)
    return [entry["state"] for entry in journal["entries"]]


@needs_ffmpeg
@pytest.mark.parametrize("repair", ["VBRI", "CRC"])
def test_vbri_and_crc_repair_with_recovery_and_exact_undo(tmp_path: Path, repair: str) -> None:
    healthy, damaged = fx.protected_cbr() if repair == "CRC" else (None, fx.vbri_stream())
    tag, trailer = fx.tag_bytes(), fx.id3v1()
    original = tag + damaged + trailer
    song = fx.write(tmp_path / "Music" / "generated.mp3", original)
    service = _service(tmp_path)
    try:
        preview = service.preview_duration_header_repair([song])
        (item,) = preview["items"]
        assert item["status"] == "ready", item
        if repair == "CRC":
            assert item["plan"]["mpeg_checksums_repaired"] == 1
            assert service._audio_repairs().repair_duration_header_before_write(song)["status"] == (
                "not_needed"
            )
        else:
            assert item["plan"]["header"] == "VBRI"
        assert song.read_bytes() == original
        result = service.execute_duration_header_repair(
            [song], confirmation_id=str(preview["confirmation_id"])
        )
        (outcome,) = result["results"]
        assert outcome["state"] == "REPAIRED", outcome
        assert outcome["details"]["pcm_identical"] is True
        if healthy is not None:
            assert outcome["details"]["decode_after"]["clean"] is True
            assert song.read_bytes() == tag + healthy + trailer
        assert Path(str(outcome["recovery_path"])).read_bytes() == original
        assert service.preview_duration_header_repair([song])["items"][0]["status"] == "not_needed"
        undo = service.undo_lossless_repairs(run_id=str(result["run_id"]))
        assert undo["results"][0]["state"] == "UNDONE"
        assert song.read_bytes() == original
    finally:
        service.close()


@needs_ffmpeg
@pytest.mark.parametrize(
    ("failed_decode", "reason"),
    [(False, "source_decode_failed"), (True, "checksum_decode_failed")],
)
def test_crc_repair_needs_clean_source_and_checksum_checked_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failed_decode: bool, reason: str
) -> None:
    _healthy, damaged = fx.protected_cbr()
    original = fx.tag_bytes() + damaged + fx.id3v1()
    song = fx.write(tmp_path / "Music" / "generated.mp3", original)
    decode = decoded_audio.decode_audio
    modes: list[bool] = []

    def simulate_decode(path: Path, **kwargs: Any) -> decoded_audio.DecodedAudio:
        strict = bool(kwargs.get("require_valid_frame_checksums"))
        modes.append(strict)
        result = decode(path, **kwargs)
        return replace(result, error_lines=1) if strict is failed_decode else result

    monkeypatch.setattr(decoded_audio, "decode_audio", simulate_decode)
    service = _service(tmp_path)
    try:
        preview = service.preview_duration_header_repair([song])
        assert preview["executable"]
        result = service.execute_duration_header_repair(
            [song], confirmation_id=str(preview["confirmation_id"])
        )
        (outcome,) = result["results"]
        assert (outcome["state"], outcome["code"]) == ("FAILED", reason)
        assert modes == ([False, True] if failed_decode else [False])
        assert song.read_bytes() == original
    finally:
        service.close()


@needs_lame
def test_duration_header_preview_execute_and_undo(tmp_path: Path) -> None:
    song = fx.no_header_mp3(tmp_path / "Music" / "Guess Who" / "The Guess Who - Bus Rider.mp3")
    original = song.read_bytes()
    service = _service(tmp_path)
    try:
        record_id = _record(service, song).id
        preview = service.preview_duration_header_repair([song])
        (item,) = preview["items"]
        assert item["status"] == "ready" and "vbr_header_missing" in item["problems"]
        assert item["plan"]["action"] == "inserted"
        assert preview["settings"] == {"duration_header_handling": "repair"}
        result = service.execute_duration_header_repair(
            [song], confirmation_id=str(preview["confirmation_id"])
        )
        repaired = song.read_bytes()
        record = _record(service, song)
        (outcome,) = result["results"]
        states = _states(service, str(result["run_id"]))
        recovered = Path(str(outcome["recovery_path"]))
        undo = service.undo_lossless_repairs(run_id=str(result["run_id"]))
        restored = song.read_bytes()
        again = _record(service, song)
    finally:
        service.close()

    assert outcome["state"] == "REPAIRED", outcome
    assert outcome["details"]["pcm_identical"] is True
    decoded = outcome["details"]
    assert decoded["decode_before"]["sha256"] == decoded["decode_after"]["sha256"]
    assert states == ["REPAIRED"]
    assert recovered.read_bytes() == original
    assert RECOVERY_NAMESPACE in recovered.parts
    assert repaired != original and fx.decode(song)[0] == fx.decode(recovered)[0]
    assert record.id == record_id and record.header_duration_seconds is None
    assert outcome["registration"]["inventory"] == "projected"
    assert result["undo"] == {
        "operation": "audio.lossless_repairs.undo",
        "arguments": {"run_id": result["run_id"]},
    }
    assert undo["results"][0]["state"] == "UNDONE" and restored == original
    assert again.id == record_id


@needs_lame
@pytest.mark.parametrize(
    "problem", ["leading_junk", "vbr_header_bytes_wrong", "vbr_header_frames_wrong"]
)
def test_detected_mp3_stream_defects_use_verified_repair_and_undo(
    tmp_path: Path, problem: str
) -> None:
    leading_junk = problem == "leading_junk"
    frames = fx.cbr_frames() if leading_junk else fx.vbr_frames()
    layout = mhr.read_layout(frames)
    assert layout is not None
    rebuilt = mhr.rebuild(frames, layout)
    stream_bytes = rebuilt.header_bytes
    prefix = b"stray bytes" if leading_junk else b""
    header = b""
    if problem == "vbr_header_bytes_wrong":
        header = fx.xing_frame(frames, frame_count=None, byte_count=stream_bytes - 1000)
    elif problem == "vbr_header_frames_wrong":
        header = fx.xing_frame(frames, frame_count=layout.frame_count - 3, byte_count=None)
    original = fx.tag_bytes() + prefix + header + frames + fx.id3v1()
    song = fx.write(tmp_path / "Music" / "generated.mp3", original)
    service = _service(tmp_path)
    try:
        preview = service.preview_duration_header_repair([song])
        (item,) = preview["items"]
        assert item["status"] == "ready" and item["problems"] == [problem], item
        assert song.read_bytes() == original
        result = service.execute_duration_header_repair(
            [song], confirmation_id=str(preview["confirmation_id"])
        )
        (outcome,) = result["results"]
        assert outcome["state"] == "REPAIRED", repr(outcome)
        assert outcome["details"]["pcm_identical"] is True
        decoded = outcome["details"]
        assert decoded["decode_before"]["sha256"] == decoded["decode_after"]["sha256"]
        assert Path(str(outcome["recovery_path"])).read_bytes() == original
        fixed = mhr.read_layout(song.read_bytes())
        assert fixed is not None and fixed.vbr is not None
        assert fixed.leading_junk == 0
        assert fixed.vbr.frames == layout.frame_count
        assert fixed.vbr.byte_count == stream_bytes
        assert service.preview_duration_header_repair([song])["items"][0]["status"] == "not_needed"
        undo = service.undo_lossless_repairs(run_id=str(result["run_id"]))
        assert undo["results"][0]["state"] == "UNDONE"
        assert song.read_bytes() == original
    finally:
        service.close()


@needs_lame
def test_junk_removal_leaves_the_original_if_decoded_audio_changes(tmp_path: Path) -> None:
    frames = fx.vbr_frames()
    header = fx.xing_frame(frames, frame_count=None, byte_count=None)
    original = fx.tag_bytes() + b"stray bytes" + header + frames
    song = fx.write(tmp_path / "Music" / "generated.mp3", original)
    service = _service(tmp_path)
    try:
        preview = service.preview_duration_header_repair([song])
        assert preview["items"][0]["problems"] == ["leading_junk"]
        result = service.execute_duration_header_repair(
            [song], confirmation_id=str(preview["confirmation_id"])
        )
        (outcome,) = result["results"]
        assert outcome["state"] == "FAILED" and outcome["code"] == "pcm_changed", repr(outcome)
        assert song.read_bytes() == original
    finally:
        service.close()


@needs_lame
def test_duration_header_preview_says_what_it_leaves(tmp_path: Path) -> None:
    music = tmp_path / "Music"
    cut = fx.cut_short_mp3(music / "cut.mp3")
    fixed = fx.no_header_mp3(music / "fixed.mp3")
    flac = fx.write(music / "a.flac", fx.flac_with_tags())
    service = _service(tmp_path)
    try:
        first = service.preview_duration_header_repair([fixed])
        service.execute_duration_header_repair(
            [fixed], confirmation_id=str(first["confirmation_id"])
        )
        preview = service.preview_duration_header_repair([cut, fixed, flac])
        stale = service.preview_duration_header_repair([cut])
    finally:
        service.close()

    by_name = {Path(item["path"]).name: item for item in preview["items"]}
    assert by_name["cut.mp3"]["status"] == "refused"
    assert by_name["cut.mp3"]["reason"] == "header_claims_longer_stream"
    assert by_name["fixed.mp3"]["status"] == "not_needed"
    assert by_name["a.flac"]["status"] == "skipped"
    assert preview["confirmation_id"] is None and preview["executable"] is False
    assert stale["executable"] is False


@needs_lame
def test_a_stale_confirmation_is_refused(tmp_path: Path) -> None:
    song = fx.leftover_mp3(tmp_path / "Music" / "Kinks" / "The Kinks - Lola (live).mp3")
    service = _service(tmp_path)
    try:
        preview = service.preview_duration_header_repair([song])
        song.write_bytes(song.read_bytes() + b"\x00")
        with pytest.raises(ValueError, match="confirmation"):
            service.execute_duration_header_repair(
                [song], confirmation_id=str(preview["confirmation_id"])
            )
    finally:
        service.close()


@needs_ffmpeg
def test_flac_metadata_repair_execute_and_undo(tmp_path: Path) -> None:
    track = fx.stray_padding_flac(
        tmp_path / "Music" / "John Coltrane" / "01. Part I- Acknowledgement.flac"
    )
    original = track.read_bytes()
    service = _service(tmp_path)
    try:
        preview = service.preview_flac_rebuild([track])
        (item,) = preview["items"]
        result = service.execute_flac_rebuild(
            [track], confirmation_id=str(preview["confirmation_id"])
        )
        repaired = track.read_bytes()
        undo = service.undo_lossless_repairs(run_id=str(result["run_id"]))
    finally:
        service.close()

    assert item["status"] == "ready" and item["plan"]["method"] == "metadata_block_repair"
    assert item["plan"]["dropped_samples"] == 0
    assert "nothing is re-encoded" in item["plan"]["message"]
    (outcome,) = result["results"]
    assert outcome["state"] == "REPAIRED", outcome
    assert outcome["details"]["method"] == "metadata_block_repair"
    assert len(repaired) == len(original) and repaired != original
    assert undo["results"][0]["state"] == "UNDONE" and track.read_bytes() == original


@needs_lame
def test_audio_from_a_backup_copy_keeps_the_library_tags(tmp_path: Path) -> None:
    frames = fx.vbr_frames()
    layout = mhr.read_layout(frames)
    assert layout is not None
    cut = layout.frame_offsets[len(layout.frame_offsets) // 2]
    # A frame cut short in the middle of the stream, then bytes that are no audio.
    damaged = frames[:cut] + frames[cut : cut + 120] + b"U" * 400 + frames[cut:]
    song = fx.write(
        tmp_path / "Music" / "Guess Who" / "The Guess Who - American Woman.mp3",
        fx.tag_bytes() + damaged + fx.id3v1(),
    )
    copy = fx.write(
        tmp_path / "Mirror" / "Guess Who" / "The Guess Who - American Woman.mp3",
        fx.tag_bytes(tlen="12345") + frames,
    )
    original = song.read_bytes()
    if fx.decode(song)[1] == 0:
        pytest.skip("this ffmpeg decodes the damage without an error line")
    service = _service(
        tmp_path,
        genre_restore_mirror_roots=[f"{tmp_path / 'Music'}={tmp_path / 'Mirror'}"],
    )
    try:
        preview = service.preview_backup_replacement([song])
        (item,) = preview["items"]
        assert item["status"] == "ready", item
        result = service.execute_backup_replacement(
            [song], confirmation_id=str(preview["confirmation_id"])
        )
        replaced = song.read_bytes()
        undo = service.undo_lossless_repairs(run_id=str(result["run_id"]))
    finally:
        service.close()

    assert item["plan"]["copy"] == str(copy) and item["plan"]["match"] == "same_path"
    assert item["plan"]["errors_after"] < item["plan"]["errors_before"]
    (outcome,) = result["results"]
    assert outcome["state"] == "REPAIRED", outcome
    assert replaced == fx.tag_bytes() + frames + fx.id3v1()
    assert copy.read_bytes() == fx.tag_bytes(tlen="12345") + frames
    assert undo["results"][0]["state"] == "UNDONE" and song.read_bytes() == original


@needs_lame
def test_no_mirror_folders_means_nothing_to_offer(tmp_path: Path) -> None:
    song = fx.no_header_mp3(tmp_path / "Music" / "a.mp3")
    service = _service(tmp_path)
    try:
        preview = service.preview_backup_replacement([song])
    finally:
        service.close()
    assert preview["items"][0]["reason"] == "no_mirror_folders"
    assert "backup mirror folders" in preview["note"]


@needs_lame
def test_the_audit_reports_a_wrong_header_as_repairable(tmp_path: Path) -> None:
    # 24 s: read at 32 kb/s it claims about a minute (more than the 10 s tolerance).
    song = fx.leftover_mp3(tmp_path / "Music" / "The Kinks - Do It Again.mp3", seconds=24.0)
    service = _service(tmp_path)
    try:
        service.integrity_audit([song])
        before = _record(service, song)
        preview = service.preview_duration_header_repair([song])
        service.execute_duration_header_repair(
            [song], confirmation_id=str(preview["confirmation_id"])
        )
        after = _record(service, song)
    finally:
        service.close()

    codes = {item["code"]: item for item in json.loads(before.audio_integrity_findings)}
    assert "duration_header_wrong" in codes and codes["duration_header_wrong"]["severity"] == "fail"
    assert "Repair duration header" in codes["duration_header_wrong"]["summary"]
    damage = classify_source_integrity(
        before.audio_integrity_state, before.audio_integrity_findings
    )
    assert damage.classification == "repairable" and not damage.damaged
    assert "duration_header_wrong" not in str(after.audio_integrity_findings or "")
    assert after.audio_integrity_state in {"pass", "attention"}


def test_older_audits_of_a_wrong_header_are_audited_again() -> None:
    findings = json.dumps([{"code": "fingerprint_duration_mismatch", "severity": "fail"}])
    assert not audit_version_current("media-structural-v7", None, findings=findings)
    assert not audit_version_current("media-structural-v7", 126.9, duration_seconds=177.3)
    assert audit_version_current("media-structural-v7", None, findings="[]")
    assert audit_version_current(AUDIT_VERSION, 126.9, duration_seconds=177.3, findings=findings)


@needs_lame
def test_full_auto_repairs_a_wrong_header_just_before_a_write(tmp_path: Path) -> None:
    song = fx.zero_frames_mp3(tmp_path / "Music" / "Dave Matthews Band - Satellite.mp3")
    original = song.read_bytes()
    service = _service(tmp_path)
    try:
        _store_audit(service, song, HEADER_FINDING)
        accepted = service._full_auto_source_health_outcome(song)
        repaired = service._full_auto_repair_duration_header_before_write(song)
        after = song.read_bytes()
        again = service._full_auto_repair_duration_header_before_write(song)
    finally:
        service.close()

    assert accepted is None
    assert repaired is not None
    repair_id, change = repaired
    assert len(repair_id) == 32 and change.before_size == len(original)
    assert change.after_size == len(after) and after != original
    assert again is None


@needs_lame
@pytest.mark.parametrize("handling", ["skip", "write_as_is"])
def test_full_auto_follows_duration_header_handling(tmp_path: Path, handling: str) -> None:
    song = fx.zero_frames_mp3(tmp_path / "Music" / "Dave Matthews Band - Satellite.mp3")
    original = song.read_bytes()
    service = _service(tmp_path, duration_header_handling=handling)
    try:
        _store_audit(service, song, HEADER_FINDING)
        gate = service._full_auto_source_health_outcome(song)
        repaired = service._full_auto_repair_duration_header_before_write(song)
    finally:
        service.close()

    assert repaired is None and song.read_bytes() == original
    if handling == "skip":
        assert gate is not None and gate["outcome"] == "source_recovery_required"
        assert "Repair duration header" in gate["message"] and "repairable" in gate["message"]
        assert gate["classification"]["repairs"] == ["audio.repair_duration_header.preview"]
    else:
        assert gate is None


@needs_lame
@pytest.mark.allow_loopback
def test_the_http_routes_and_mcp_tools_reach_the_operations(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient

    from beatneat.automation.api import create_api_app
    from beatneat.automation.service import _CAPABILITIES

    song = fx.zero_bytes_mp3(tmp_path / "Music" / "Vinegar Joe - Never Met A Dog.mp3")
    service = _service(tmp_path)
    headers = {"Authorization": "Bearer test-token"}
    try:
        with TestClient(create_api_app(service, api_token="test-token")) as client:
            preview = client.post(
                "/v1/audio/repair-duration-header/preview",
                json={"paths": [str(song)]},
                headers=headers,
            )
            assert preview.status_code == 200, preview.text
            confirmation = preview.json()["confirmation_id"]
            executed = client.post(
                "/v1/audio/repair-duration-header/execute",
                json={"paths": [str(song)], "confirmation_id": confirmation},
                headers=headers,
            )
            assert executed.status_code == 200, executed.text
            (result,) = executed.json()["results"]
            journal = client.post(
                "/v1/audio/lossless-repairs/journal", json={}, headers=headers
            ).json()
            undone = client.post(
                "/v1/audio/lossless-repairs/undo",
                json={"operation_id": result["repair_id"]},
                headers=headers,
            )
            assert undone.status_code == 200, undone.text
    finally:
        service.close()

    catalog = {item.name: item for item in _CAPABILITIES}
    for name in ("repair_duration_header", "rebuild_flac", "replace_from_backup"):
        assert not catalog[f"audio.{name}.preview"].mutates_media
        assert catalog[f"audio.{name}.execute"].confirmation == "preview_id"
    assert catalog["audio.lossless_repairs.undo"].confirmation == "operation_id"
    assert result["state"] == "REPAIRED"
    assert journal["entries"][0]["started"]["kind"] == "duration_header"
    assert undone.json()["results"][0]["state"] == "UNDONE"
