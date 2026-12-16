"""0.7.97 part B, ruling dj: MPEG Layer II audio under an
.mp3 name (Marty Stuart "High On A Mountain Top") is detected and converted to
a real MPEG-1 Layer III MP3 (tags and cover carried over, length and decoding verified, the
original kept in managed recovery, journaled and undoable), or renamed to .mp2 when it cannot be
converted. Generated samples only (ffmpeg -c:a mp2, or hand-made Layer II frames)."""

from __future__ import annotations

import io
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import APIC, ID3, TALB, TIT2, TPE1, TXXX
from PIL import Image

from beatneat.audio import mp2_conversion
from beatneat.audio.media import content_mismatch
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings

FFMPEG = shutil.which("ffmpeg")


def _has_lame() -> bool:
    if FFMPEG is None:
        return False
    listing = subprocess.run(
        [FFMPEG, "-hide_banner", "-encoders"], capture_output=True, check=False, timeout=60
    )
    return b"libmp3lame" in listing.stdout


needs_lame = pytest.mark.skipif(not _has_lame(), reason="ffmpeg with libmp3lame is not installed")


def _cover() -> bytes:
    data = io.BytesIO()
    Image.new("RGB", (48, 48), (180, 40, 40)).save(data, "PNG")
    return data.getvalue()


def _tag(path: Path) -> None:
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["High On A Mountain Top"]))
    tags.add(TPE1(encoding=3, text=["Marty Stuart"]))
    tags.add(TALB(encoding=3, text=["Hillbilly Rock"]))
    tags.add(TXXX(encoding=3, desc="MusicBrainz Artist Id", text=["c7d6fe5b-0c4e-4f0e-9a1e"]))
    tags.add(APIC(encoding=3, mime="image/png", type=3, desc="", data=_cover()))
    tags.save(path, v2_version=3)


def _generated_mp2(path: Path, *, seconds: float = 3.3) -> Path:
    """A real MPEG-1 Layer II stream (ffmpeg's mp2 encoder) under an .mp3 name, tagged."""

    assert FFMPEG is not None
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = path.with_suffix(".tmp.mp2")
    subprocess.run(
        [
            FFMPEG,
            "-nostdin",
            "-hide_banner",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={seconds}:sample_rate=48000",
            "-ac",
            "2",
            "-c:a",
            "mp2",
            "-b:a",
            "192k",
            "-f",
            "mp2",
            str(raw),
        ],
        check=True,
        timeout=120,
    )
    raw.rename(path)
    _tag(path)
    return path


def _handmade_mp2(path: Path, frames: int = 40) -> Path:
    """MPEG-1 Layer II frame headers (192 kbps, 48 kHz, 576-byte frames) without ffmpeg."""

    path.parent.mkdir(parents=True, exist_ok=True)
    frame = b"\xff\xfd\xa4\x04" + bytes(572)
    path.write_bytes(frame * frames)
    _tag(path)
    return path


def _service(tmp_path: Path, files: list[Path], **settings: Any) -> AutomationService:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    library = tmp_path / "Music"
    (tmp_path / "backups").mkdir()
    service.add_root(library)
    service.scan(roots=[library])
    service.update_settings({"backup_directory": str(tmp_path / "backups"), **settings})
    return service


def test_layer_ii_under_mp3_is_detected_but_mp3_layer_iii_is_not(tmp_path: Path) -> None:
    song = _handmade_mp2(tmp_path / "Music" / "Marty Stuart - High On A Mountain Top.mp3")
    facts = mp2_conversion.mpeg_stream_facts(song)
    assert facts is not None
    assert (facts.version, facts.layer, facts.sample_rate, facts.bitrate_kbps) == (
        "1",
        2,
        48000,
        192,
    )
    mismatch = content_mismatch(song)
    assert mismatch is not None
    assert (mismatch.content, mismatch.suggested_suffix) == ("mpeg_layer_2", ".mp2")
    assert "Preview converting it to MP3" in mismatch.message(song)
    # The same bytes under .mp2 are fine (MP2 holds Layer II or III).
    mp2 = song.with_suffix(".mp2")
    shutil.copyfile(song, mp2)
    assert content_mismatch(mp2) is None
    # A Layer III .mp3 claims nothing.
    layer3 = tmp_path / "real.mp3"
    layer3.write_bytes(b"\xff\xfb\x90\x64" + bytes(413) + b"\xff\xfb\x90\x64" + bytes(413))
    assert content_mismatch(layer3) is None


def test_the_bitrate_choices() -> None:
    facts = mp2_conversion.MpegStreamFacts("1", 2, 48000, "stereo", 192, 0)
    assert mp2_conversion.layer3_bitrate("cbr_320", facts)[0] == ["-b:a", "320k"]
    assert mp2_conversion.layer3_bitrate("match_source", facts)[0] == ["-b:a", "192k"]
    odd = mp2_conversion.MpegStreamFacts("1", 2, 48000, "stereo", 384, 0)
    assert mp2_conversion.layer3_bitrate("match_source", odd)[0] == ["-b:a", "320k"]
    lsf = mp2_conversion.MpegStreamFacts("2", 2, 24000, "mono", 64, 0)
    assert mp2_conversion.layer3_bitrate("cbr_320", lsf)[0] == ["-b:a", "160k"]
    assert mp2_conversion.layer3_bitrate("vbr_v0", facts)[0] == ["-q:a", "0"]
    assert UserSettings().mp2_in_mp3_container == "convert_to_mp3"
    assert UserSettings().mp2_conversion_bitrate == "cbr_320"


def test_the_content_mismatch_audit_lists_it_with_the_next_step(tmp_path: Path) -> None:
    song = _handmade_mp2(tmp_path / "Music" / "Marty Stuart - High On A Mountain Top.mp3")
    service = _service(tmp_path, [song])
    try:
        audit = service.invoke("library.content_mismatch.audit", {"paths": [str(song)]})
        integrity = service.integrity_audit([song])
    finally:
        service.close()

    # The integrity audit names the mismatch and audits the frames as MP2 (Layer II or III).
    codes = {finding["code"] for item in integrity["results"] for finding in item["findings"]}
    assert "extension_content_mismatch" in codes and "mpeg_header_missing" not in codes

    assert audit["counts"]["by_pair"] == {"mp3->mpeg_layer_2": 1}
    (item,) = audit["items"]
    assert item["next_step"] == {
        "operation": "library.mp2_in_mp3.preview",
        "arguments": {"paths": [str(song)]},
    }


@needs_lame
def test_convert_keeps_tags_cover_and_length_and_undo_restores_the_original(
    tmp_path: Path,
) -> None:
    song = _generated_mp2(tmp_path / "Music" / "Marty Stuart - High On A Mountain Top.mp3")
    original = song.read_bytes()
    service = _service(tmp_path, [song])
    try:
        preview = service.invoke("library.mp2_in_mp3.preview", {"paths": [str(song)]})
        result = service.invoke(
            "library.mp2_in_mp3.execute",
            {"paths": [str(song)], "confirmation_id": preview["confirmation_id"]},
        )
        converted = song.read_bytes()
        facts = mp2_conversion.mpeg_stream_facts(song)
        tags = ID3(song)
        journal = service.invoke("library.mp2_in_mp3.journal", {"run_id": result["run_id"]})
        with service.session_factory() as session:
            from beatneat.db.repositories import InventoryRepository

            record = InventoryRepository(session).get_by_path(song)
        undone = service.invoke("library.mp2_in_mp3.undo", {"run_id": result["run_id"]})
        restored = song.read_bytes()
    finally:
        service.close()

    (item,) = preview["items"]
    assert item["status"] == "ready" and item["action"] == "convert"
    assert item["layer3"]["bitrate_kbps"] == 320 and item["tags"]["covers"] == 1
    (outcome,) = result["results"]
    assert outcome["state"] == "CONVERTED", outcome
    verification = outcome["verification"]
    assert verification["verified"] is True
    assert verification["difference_ms"] <= 50
    assert verification["checks"]["tags_equal"] is True
    assert facts is not None and facts.layer == 3 and facts.bitrate_kbps == 320
    assert str(tags["TIT2"].text[0]) == "High On A Mountain Top"
    assert tags.getall("APIC")[0].data == _cover()
    assert converted != original
    recovery = Path(outcome["recovery_path"])
    assert recovery.read_bytes() == original  # the original is kept, never deleted
    assert "mp2-conversion-recovery" in recovery.parts
    assert record is not None and record.size_bytes == len(converted)
    assert outcome["registration"]["scan"] == "done"
    (entry,) = journal["entries"]
    assert entry["state"] == "CONVERTED"
    assert undone["results"][0]["state"] == "UNDONE"
    assert restored == original
    assert Path(undone["results"][0]["mp3_recovery_path"]).read_bytes() == converted


def test_no_encoder_falls_back_to_the_rename_and_undo_renames_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    song = _handmade_mp2(tmp_path / "Music" / "Marty Stuart - High On A Mountain Top.mp3")
    original = song.read_bytes()
    monkeypatch.setattr(mp2_conversion, "encoder_available", lambda _ffmpeg: False)
    service = _service(tmp_path, [song])
    try:
        preview = service.invoke("library.mp2_in_mp3.preview", {"paths": [str(song)]})
        result = service.invoke(
            "library.mp2_in_mp3.execute",
            {"paths": [str(song)], "confirmation_id": preview["confirmation_id"]},
        )
        renamed = song.with_suffix(".mp2")
        moved = renamed.exists() and not song.exists()
        undone = service.invoke(
            "library.mp2_in_mp3.undo", {"conversion_ids": [result["results"][0]["conversion_id"]]}
        )
    finally:
        service.close()

    (item,) = preview["items"]
    assert item["action"] == "rename" and item["fallback_reason"] == "no_encoder"
    (outcome,) = result["results"]
    assert outcome["state"] == "RENAMED" and outcome["fallback_reason"] == "no_encoder"
    assert moved
    assert undone["results"][0]["state"] == "UNDONE"
    assert song.read_bytes() == original and not renamed.exists()


def test_a_conversion_that_fails_its_checks_falls_back_to_the_rename(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    song = _handmade_mp2(tmp_path / "Music" / "A.mp3")
    monkeypatch.setattr(mp2_conversion, "encoder_available", lambda _ffmpeg: True)

    def broken(*_args: Any, **_kwargs: Any) -> Any:
        raise mp2_conversion.ConversionError("did not decode", code="decode_failed")

    monkeypatch.setattr(mp2_conversion, "convert_to_layer3", broken)
    service = _service(tmp_path, [song])
    try:
        preview = service.preview_mp2_in_mp3([song])
        result = service.execute_mp2_in_mp3([song], confirmation_id=str(preview["confirmation_id"]))
        journal = service.mp2_in_mp3_journal(run_id=result["run_id"])
    finally:
        service.close()

    assert preview["items"][0]["action"] == "convert"
    (outcome,) = result["results"]
    assert outcome["state"] == "RENAMED" and outcome["fallback_reason"] == "decode_failed"
    (entry,) = journal["entries"]
    assert entry["state"] == "RENAMED"
    assert entry["outcome"]["conversion"]["error"] == "did not decode"
    assert song.with_suffix(".mp2").exists()


def test_report_lists_only_and_a_changed_file_refuses(tmp_path: Path) -> None:
    song = _handmade_mp2(tmp_path / "Music" / "A.mp3")
    other = _handmade_mp2(tmp_path / "Music" / "B.mp3")
    service = _service(tmp_path, [song, other], mp2_in_mp3_container="report")
    try:
        report = service.preview_mp2_in_mp3([song])
        service.update_settings({"mp2_in_mp3_container": "rename_to_mp2"})
        preview = service.preview_mp2_in_mp3([other])
        with other.open("ab") as stream:
            stream.write(b"\x00")
        with pytest.raises(ValueError, match="confirmation"):
            service.execute_mp2_in_mp3([other], confirmation_id=str(preview["confirmation_id"]))
    finally:
        service.close()

    assert report["items"][0]["status"] == "report" and report["executable"] is False
    assert preview["items"][0]["action"] == "rename"
    assert song.exists() and other.exists()


def test_an_mp3_layer_iii_file_is_skipped(tmp_path: Path) -> None:
    layer3 = tmp_path / "Music" / "real.mp3"
    layer3.parent.mkdir(parents=True)
    layer3.write_bytes((b"\xff\xfb\x90\x64" + bytes(413)) * 8)
    service = _service(tmp_path, [layer3])
    try:
        preview = service.preview_mp2_in_mp3([layer3])
    finally:
        service.close()

    assert preview["items"][0]["status"] == "skipped"
    assert preview["items"][0]["reason"] == "not_layer_2"
    assert preview["confirmation_id"] is None
