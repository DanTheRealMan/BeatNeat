"""0.7.98 part B: zero-length and unsupported audio, damaged sources' real container,
and the Library manifest with its verification.

Example: 259 audio files were 0 bytes in M:\\Music and
in all three backups (208 .flac, 47 .shn, 4 .wav; an old copy failure nothing verified). The .shn
and .wav files were never in the inventory and the 208 empty FLACs sat as inventory errors that
nothing presented as lost audio; RIFF/WAVE files stored under .mp3 (A Whiter Shade of Pale)
were listed without their real container. Synthetic files in temporary folders only.
"""

from __future__ import annotations

import json
import shutil
import struct
from pathlib import Path
from typing import Any

import pytest

from beatneat.application import library_manifest
from beatneat.audio.synthetic_media import mpeg_frames
from beatneat.audio.unsupported_audio import sniff_bytes
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths, UserSettings
from beatneat.db.repositories import InventoryRepository


def _wav_bytes(seconds: float = 0.2) -> bytes:
    frames = int(8_000 * seconds)
    data = b"\x00\x01" * frames
    header = b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVE"
    header += b"fmt " + struct.pack("<IHHIIHH", 16, 1, 1, 8_000, 16_000, 2, 16)
    return header + b"data" + struct.pack("<I", len(data)) + data


def _library(root: Path) -> dict[str, Path]:
    show = root / "Bootlegs" / "sci2002-03-25"
    album = root / "Albums" / "A Night in San Francisco"
    yes = root / "Albums" / "Yes - Fragile 5.1"
    for folder in (show, album, yes):
        folder.mkdir(parents=True)
    files = {
        "good": album / "01 Into the Mystic.mp3",
        "empty_flac": album / "02 Brown Eyed Girl.flac",
        "empty_shn": show / "sci2002-03-25d1t02.shn",
        "empty_wav": show / "sci2002-03-25d1t03.wav",
        "real_wav": show / "sci2002-03-25d1t04.wav",
        "empty_tta": yes / "01 Roundabout.tta",
        "iso": yes / "Fragile.iso",
        "hidden": show / ".sci2002-03-25d1t05.shn",
        "riff_mp3": album / "03 A Whiter Shade of Pale.mp3",
        "text": show / "sci2002-03-25.md5",
    }
    files["good"].write_bytes(mpeg_frames(layer=3, frames=60))
    for key in ("empty_flac", "empty_shn", "empty_wav", "empty_tta"):
        files[key].write_bytes(b"")
    files["real_wav"].write_bytes(_wav_bytes())
    files["iso"].write_bytes(b"\x00" * 2048 + b"\x01CD001")
    files["hidden"].write_bytes(b"ajkg" + bytes(100))
    files["riff_mp3"].write_bytes(_wav_bytes())
    files["text"].write_text("d41d8cd98f00b204e9800998ecf8427e  sci2002-03-25d1t02.shn\n")
    return files


def _service(tmp_path: Path, **settings: Any) -> tuple[AutomationService, Path, dict[str, Path]]:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    if settings:
        service.update_settings(settings)
    root = tmp_path / "Music"
    files = _library(root)
    service.add_root(root)
    return service, root, files


def test_the_scan_lists_unsupported_audio_and_records_lost_audio(tmp_path: Path) -> None:
    service, root, files = _service(tmp_path)
    try:
        scan = service.scan(roots=[root])
        listed = service.invoke("library.unsupported_audio.list", {})
        empty_only = service.invoke("library.unsupported_audio.list", {"zero_length_only": True})
        audit = service.integrity_audit([files["riff_mp3"]])
        damaged = service.invoke("review.damaged_sources.list", {})
        with service.session_factory() as session:
            assert InventoryRepository(session).get_by_path(files["real_wav"]) is not None
        moved = tmp_path / "parked.iso"
        shutil.move(str(files["iso"]), moved)
        service.scan(roots=[root])
        after = service.invoke("library.unsupported_audio.list", {"statuses": ["present", "gone"]})
    finally:
        service.close()

    assert scan["unsupported_audio"] == 3 and scan["unsupported_zero_length"] == 2
    assert scan["zero_length_recorded"] == 2
    by_name = {Path(item["path"]).name: item for item in listed["items"]}
    assert set(by_name) == {
        "sci2002-03-25d1t02.shn",
        "01 Roundabout.tta",
        "Fragile.iso",
    }
    assert by_name["sci2002-03-25d1t02.shn"]["lost_audio"] is True
    assert by_name["sci2002-03-25d1t02.shn"]["format"] == "Shorten (lossless)"
    assert "Restore the file from a backup" in by_name["sci2002-03-25d1t02.shn"]["next_step"]
    assert by_name["Fragile.iso"]["content"] == "unknown"
    assert by_name["Fragile.iso"]["lost_audio"] is False
    assert listed["zero_length"] == 2 and listed["by_suffix"][".shn"]["files"] == 1
    assert empty_only["total"] == 2
    # The scan records empty native files as lost audio and identifies the RIFF/WAVE under .mp3.
    items = {Path(item["path"]).name: item for item in damaged["items"]}
    assert items["sci2002-03-25d1t03.wav"]["lost_audio"] is True
    flac = items["02 Brown Eyed Girl.flac"]
    assert flac["lost_audio"] is True and flac["container"] == "empty"
    assert "zero_length" in flac["damage_codes"]
    assert "Restore the file from a backup" in flac["guidance"]
    # The WAV reader can now verify the audio despite the incorrect extension.
    assert files["riff_mp3"].name not in items
    (riff,) = audit["results"]
    assert riff["state"] == "attention"
    (mismatch,) = [f for f in riff["findings"] if f["code"] == "extension_content_mismatch"]
    assert mismatch["severity"] == "attention"
    assert "RIFF WAVE" in mismatch["summary"] and "rename it to .wav" in mismatch["summary"]
    assert damaged["unsupported_lost_audio"]["count"] == 2
    gone = {Path(item["path"]).name: item["status"] for item in after["items"]}
    assert gone["Fragile.iso"] == "gone"
    assert gone["sci2002-03-25d1t02.shn"] == "present"


def test_skip_and_on_audit_keep_the_0797_scan(tmp_path: Path) -> None:
    service, root, _files = _service(
        tmp_path,
        scan_unsupported_audio="skip",
        zero_length_audio_report="on_audit",
        damaged_source_container="off",
    )
    try:
        scan = service.scan(roots=[root])
        listed = service.invoke("library.unsupported_audio.list", {})
        damaged = service.invoke("review.damaged_sources.list", {})
    finally:
        service.close()

    assert scan["unsupported_audio"] == 0 and scan["zero_length_recorded"] == 0
    assert listed["total"] == 0 and "list unsupported audio is off" in listed["note"]
    assert damaged["total"] == 0


def test_the_integrity_audit_reports_zero_length_for_every_extension(tmp_path: Path) -> None:
    service, root, files = _service(tmp_path, zero_length_audio_report="on_audit")
    try:
        service.scan(roots=[root])
        audit = service.integrity_audit([files["empty_flac"]])
    finally:
        service.close()

    (result,) = audit["items"] if "items" in audit else audit["results"]
    codes = [finding["code"] for finding in result["findings"]]
    assert codes == ["zero_length"]


def test_sniffing() -> None:
    assert sniff_bytes(b"") == "empty"
    assert sniff_bytes(b"ajkg\x02") == "shn"
    assert sniff_bytes(_wav_bytes()) == "wav"
    assert sniff_bytes(b"FRM8" + bytes(8) + b"DSD ") == "dsd_dff"
    assert sniff_bytes(b"DSD " + bytes(20)) == "dsd_dsf"
    assert sniff_bytes(bytes(64)) == "zeros"
    assert UserSettings().scan_unsupported_audio == "list"
    assert UserSettings().zero_length_audio_report == "at_scan"
    assert UserSettings().damaged_source_container == "read_container"


def _fake_ffmpeg(path: str) -> str:
    """A stand-in ffmpeg that answers MD5 of the file's bytes after the 44-byte WAVE header."""

    del path
    return "ffmpeg"


def test_the_manifest_exports_and_verifies_a_backup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hashlib

    def decoded(ffmpeg: str, path: Path) -> tuple[str | None, str | None]:
        del ffmpeg
        data = path.read_bytes()
        return (hashlib.md5(data[44:], usedforsecurity=False).hexdigest(), None)

    monkeypatch.setattr(library_manifest, "decoded_md5", decoded)
    monkeypatch.setattr(
        "beatneat.audio.quality_analysis.resolve_ffmpeg", lambda configured: "ffmpeg"
    )
    service, root, files = _service(tmp_path)
    backup = tmp_path / "Backup"
    try:
        exported = service.invoke("library.manifest.export", {})
        shutil.copytree(root, backup)
        clean = service.invoke(
            "library.manifest.verify",
            {"manifest_path": exported["path"], "against_root": str(backup)},
        )
        # The 2021 failure: a copy left files empty, another lost one, a tag changed.
        (backup / "Bootlegs" / "sci2002-03-25" / "sci2002-03-25d1t04.wav").write_bytes(b"")
        (backup / "Albums" / "A Night in San Francisco" / "01 Into the Mystic.mp3").unlink()
        text = backup / "Bootlegs" / "sci2002-03-25" / "sci2002-03-25.md5"
        text.write_text(text.read_text().replace("d41d", "e41d"))
        broken = service.invoke(
            "library.manifest.verify",
            {"manifest_path": exported["path"], "against_root": str(backup)},
        )
        sizes = service.invoke(
            "library.manifest.verify",
            {"manifest_path": exported["path"], "against_root": str(backup), "depth": "sizes"},
        )
        with pytest.raises(ValueError, match="inside the library root"):
            service.export_library_manifest(output_path=root / "manifest.jsonl")
        audio_only = service.export_library_manifest(
            output_path=tmp_path / "audio.jsonl", scope="audio_only", decoded_md5="off"
        )
    finally:
        service.close()

    manifest = Path(exported["path"])
    lines = [json.loads(line) for line in manifest.read_text(encoding="utf-8").splitlines()]
    assert lines[0]["kind"] == "mp3-cleaner-library-manifest" and lines[-1]["complete"] is True
    entries = {line["relative"]: line for line in lines if line.get("kind") == "file"}
    wav = entries["Bootlegs/sci2002-03-25/sci2002-03-25d1t04.wav"]
    assert len(wav["sha256"]) == 64 and len(wav["decoded_md5"]) == 32
    assert "Bootlegs/sci2002-03-25/.sci2002-03-25d1t05.shn" not in entries
    assert "Bootlegs/sci2002-03-25/sci2002-03-25.md5" in entries
    assert exported["zero_length"] == 4 and exported["files"] == 9
    assert clean["ok"] is True and clean["counts"] == {"ok": 9}
    assert broken["counts"] == {"missing": 1, "ok": 6, "sha256_mismatch": 1, "zero_length": 1}
    assert sizes["counts"] == {"missing": 1, "ok": 7, "zero_length": 1}
    assert audio_only["files"] == 8 and audio_only["decoded_md5"] == 0
    assert not (tmp_path / "audio.jsonl.partial").exists()
    assert files["good"].exists()


def test_a_stopped_export_continues_from_its_partial_file(tmp_path: Path) -> None:
    root = tmp_path / "Music"
    _library(root)
    output = tmp_path / "m.jsonl"
    calls = {"count": 0}

    def stop_after_three() -> bool:
        calls["count"] += 1
        return calls["count"] > 6

    first = library_manifest.export_manifest(
        [root],
        output,
        scope="all_files",
        decode_lossless=False,
        ffmpeg=None,
        is_cancelled=stop_after_three,
    )
    second = library_manifest.export_manifest(
        [root], output, scope="all_files", decode_lossless=False, ffmpeg=None
    )
    assert first["cancelled"] is True and first["path"].endswith(".partial")
    assert second["complete"] is True and second["resumed"] is True
    assert second["files"] == 9 and output.exists()
    assert not output.with_name("m.jsonl.partial").exists()
    with pytest.raises(ValueError, match="never replaces"):
        library_manifest.export_manifest(
            [root], output, scope="all_files", decode_lossless=False, ffmpeg=None
        )
