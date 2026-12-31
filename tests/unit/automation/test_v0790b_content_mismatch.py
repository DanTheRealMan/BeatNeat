"""0.7.90 (part B): files whose bytes are another format than their name says.

Example: six "Souled" files in Unfiled were MP4/AAC under ``.mp3`` names. The
scan read them as MP3s without an ID3 tag, the integrity audit called them damaged (no MPEG audio
header) and a write was refused at the end. Now the scan reads such a file with its real
container's reader, the integrity audit audits it as that container and reports
``extension_content_mismatch`` (attention, not damage), every writer refuses it with the rename
that makes it writable, and ``library.content_mismatch.audit`` lists every such file with the
extension its content needs. Synthetic files only (an ffmpeg-made AAC file when ffmpeg is
installed, a byte-built MP4 otherwise).
"""

from __future__ import annotations

import shutil
import subprocess  # nosec B404 - the test's own ffmpeg fixture
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from tests.unit.application.test_v0748_write_readiness import aac_mp4_bytes

from beatneat.application.write_readiness import identity_write_refusal
from beatneat.audio.media import content_mismatch, inspect_media, sniff_container
from beatneat.audio.synthetic_media import flac_bytes, write_mp2
from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths
from beatneat.domain.source_damage import classify_source_integrity

FFMPEG = shutil.which("ffmpeg")


def _aac(path: Path, *, title: str = "Souled Out", artist: str = "Souled") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if FFMPEG is None:
        path.write_bytes(aac_mp4_bytes())
        return path
    subprocess.run(  # nosec B603 - fixed arguments, a temporary output path
        [
            FFMPEG,
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=12",
            "-c:a",
            "aac",
            "-metadata",
            f"title={title}",
            "-metadata",
            f"artist={artist}",
            "-metadata",
            "album=Souled",
            "-f",
            "mp4",
            str(path),
        ],
        check=True,
    )
    return path


def test_correct_wave_names_are_not_their_own_rename_targets(tmp_path: Path) -> None:
    for name in ("One.wav", "Two.WAV", "Three.wave", "Four.mp3"):
        path = tmp_path / name
        path.write_bytes(b"RIFF\x04\x00\x00\x00WAVE")
        assert sniff_container(path) == "wav"
        mismatch = content_mismatch(path)
        if name.endswith(".mp3"):
            assert mismatch is not None and mismatch.suggested_suffix == ".wav"
        else:
            assert mismatch is None


def test_an_unreadable_target_folder_blocks_renaming_without_claiming_a_collision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from beatneat.automation import content_mismatch_operations as names

    if names.os.name != "nt":
        pytest.skip("Only Windows checks alternate spellings in the parent folder")
    source = tmp_path / "One.webm"

    def denied(_parent: Path) -> None:
        raise PermissionError

    with monkeypatch.context() as patch:
        patch.setattr(names.os, "scandir", denied)
        item = names._mka_entry(str(source))
        assert names.name_taken(source.with_suffix(".mka"))
    assert item["suggested_path_unchecked"] and "next_step" not in item


def test_the_first_bytes_name_the_container(tmp_path: Path) -> None:
    mp4 = tmp_path / "Souled - Out.mp3"
    mp4.write_bytes(aac_mp4_bytes())
    flac = tmp_path / "Lossless.mp3"
    flac.write_bytes(flac_bytes())
    tagged_flac = tmp_path / "Tagged.flac"
    tagged_flac.write_bytes(b"ID3\x03\x00\x00\x00\x00\x00\x0a" + bytes(10) + flac_bytes())
    mp3 = write_mp2(tmp_path / "Real.mp3", layer=3, tags={"title": "Real"})
    mp2 = write_mp2(tmp_path / "Layer3.mp2", layer=3, tags={"title": "Layer III"})
    renamed = tmp_path / "Not really.m4a"
    renamed.write_bytes(mp3.read_bytes())

    assert sniff_container(mp4) == "mp4"
    assert sniff_container(flac) == "flac"
    assert sniff_container(tagged_flac) == "flac"
    assert sniff_container(mp3) == "mpeg"
    assert sniff_container(tmp_path / "missing.mp3") is None

    mismatch = content_mismatch(mp4)
    assert mismatch is not None
    assert (mismatch.extension_format, mismatch.content, mismatch.suggested_suffix) == (
        "mp3",
        "mp4",
        ".m4a",
    )
    assert mismatch.readable_as is not None and mismatch.readable_as.key == "mp4"
    assert mismatch.suggested_path(mp4).name == "Souled - Out.m4a"
    assert "rename it to .m4a" in mismatch.message(mp4)
    flac_mismatch = content_mismatch(flac)
    assert flac_mismatch is not None and flac_mismatch.suggested_suffix == ".flac"
    assert content_mismatch(tagged_flac) is None
    assert content_mismatch(mp3) is None
    assert content_mismatch(mp2) is None  # MPEG audio in .mp2 is that format
    other_way = content_mismatch(renamed)
    assert other_way is not None and other_way.content == "mpeg"
    assert other_way.suggested_suffix == ".mp3" and other_way.readable_as is None


def test_the_scan_reads_the_real_container_and_writes_are_refused_with_the_rename(
    tmp_path: Path,
) -> None:
    source = _aac(tmp_path / "Unfiled" / "Souled - Souled Out.mp3")
    inspected = inspect_media(source)
    assert inspected.content_format == "mp4"
    assert inspected.status in {"ok", "no_tags"} if FFMPEG is None else inspected.status == "ok"
    if FFMPEG is not None:
        assert inspected.metadata.title == "Souled Out"
        assert inspected.metadata.artists == ("Souled",)
        assert (inspected.technical.duration_seconds or 0) > 10
    refusal = identity_write_refusal(source)
    assert refusal is not None and refusal.reason == "not_writable_codec_mismatch"
    assert "Rename it to .m4a" in refusal.message


@pytest.fixture
def library(tmp_path: Path) -> Iterator[tuple[AutomationService, Path, dict[str, Path]]]:
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    music = tmp_path / "Music"
    files = {
        "souled": _aac(music / "Unfiled" / "S" / "Souled - Souled Out.mp3"),
        "real": write_mp2(
            music / "Main Library" / "Act" / "01 Real.mp3",
            layer=3,
            tags={"title": "Real", "artist": "Act", "album": "Album"},
        ),
    }
    files["taken"] = _aac(music / "Unfiled" / "S" / "Souled - Taken.mp3", title="Taken")
    files["taken"].with_suffix(".m4a").write_bytes(b"already here")
    service.add_root(music)
    service.scan(roots=[music])
    try:
        yield service, music, files
    finally:
        service.close()


def test_the_audit_lists_each_mismatched_file_with_the_extension_it_needs(library: Any) -> None:
    service, music, files = library
    result = service.invoke("library.content_mismatch.audit", {})
    assert result["read_only"] is True and result["status"] == "completed"
    # The two .mp3 named MP4 files (the .m4a beside one is a supported name too: not MP4 bytes).
    assert result["counts"]["by_pair"] == {"mp3->mp4": 2}
    listed = {item["path"]: item for item in result["items"]}
    souled = listed[str(files["souled"])]
    assert souled["suggested_path"] == str(files["souled"].with_suffix(".m4a"))
    assert souled["suggested_path_exists"] is False and souled["writable"] is False
    assert listed[str(files["taken"])]["suggested_path_exists"] is True
    assert str(files["real"]) not in listed
    named = service.invoke(
        "library.content_mismatch.audit", {"paths": [str(files["real"])], "workers": 2}
    )
    assert named["counts"]["mismatched"] == 0 and named["scope"] == "paths"
    rooted = service.invoke(
        "library.content_mismatch.audit", {"roots": [str(music / "Main Library")], "limit": 1}
    )
    assert rooted["counts"]["files"] == 1 and rooted["count"] == 0
    with pytest.raises(ValueError, match="paths or roots"):
        service.invoke(
            "library.content_mismatch.audit",
            {"paths": [str(files["real"])], "roots": [str(music)]},
        )


def test_the_integrity_audit_reports_it_without_calling_it_damaged(library: Any) -> None:
    service, _music, files = library
    audited = service.integrity_audit([files["souled"]])
    item = audited["results"][0]
    codes = {finding["code"]: finding for finding in item["findings"]}
    assert codes["extension_content_mismatch"]["severity"] == "attention"
    assert "mpeg_header_missing" not in codes
    assert "rename it to .m4a" in codes["extension_content_mismatch"]["summary"]
    verdict = classify_source_integrity(item["state"], item["findings"])
    assert not verdict.damaged
    if FFMPEG is not None:
        assert item["state"] == "attention"
