"""0.8.37 part RP: Replace from backup acts on what the Full decode check finds.

A FLAC whose samples no longer match the MD5 signature in its STREAMINFO decodes without a single
error, so a copy that decodes as cleanly was never "cleaner" and Replace from backup refused it
(``not_cleaner``). A copy that matches its own signature now replaces it, under the file's tags.
Generated files only (ffmpeg); skipped where ffmpeg is not installed.
"""

from __future__ import annotations

import shutil
import subprocess  # nosec B404
from pathlib import Path

import pytest
from mutagen.flac import FLAC

from beatneat.automation.service import AutomationService
from beatneat.config import AppPaths

FFMPEG = shutil.which("ffmpeg")
needs_ffmpeg = pytest.mark.skipif(FFMPEG is None, reason="ffmpeg is not installed")
# "fLaC", the STREAMINFO block header, then 18 bytes before the 16-byte MD5 signature.
MD5_OFFSET = 4 + 4 + 18


def _flac(path: Path) -> Path:
    assert FFMPEG is not None
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(  # nosec B603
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
            "anoisesrc=d=4:c=pink:r=44100:a=0.3",
            "-ac",
            "2",
            str(path),
        ],
        check=True,
        capture_output=True,
    )
    return path


@needs_ffmpeg
def test_a_flac_with_an_md5_mismatch_takes_a_matching_copy(tmp_path: Path) -> None:
    song = _flac(tmp_path / "Music" / "Artist" / "Album" / "01 Title.flac")
    copy = tmp_path / "Mirror" / "Artist" / "Album" / "01 Title.flac"
    copy.parent.mkdir(parents=True)
    shutil.copyfile(song, copy)
    tags = FLAC(song)
    tags["title"] = "Title"
    tags.save()
    data = bytearray(song.read_bytes())
    assert data[:4] == b"fLaC"
    data[MD5_OFFSET : MD5_OFFSET + 16] = bytes(range(16))
    song.write_bytes(bytes(data))
    service = AutomationService.open(AppPaths.from_base(tmp_path / "app"))
    try:
        service.add_root(tmp_path / "Music")
        service.scan(roots=[tmp_path / "Music"])
        (tmp_path / "backups").mkdir()
        service.update_settings(
            {
                "backup_directory": str(tmp_path / "backups"),
                "genre_restore_mirror_roots": [f"{tmp_path / 'Music'}={tmp_path / 'Mirror'}"],
            }
        )
        check = service.check_decodes([song])
        assert check["results"][0]["status"] == "damaged"
        assert check["results"][0]["next_step"]["operation"] == "audio.replace_from_backup.preview"
        preview = service.preview_backup_replacement([song])
        (item,) = preview["items"]
        assert item["status"] == "ready", item
        assert item["library_md5"] == "mismatch" and item["plan"]["md5_before"] == "mismatch"
        assert item["copies"][0]["md5"] == "match"
        result = service.execute_backup_replacement(
            [song], confirmation_id=str(preview["confirmation_id"])
        )
        (outcome,) = result["results"]
        assert outcome["state"] == "REPAIRED", outcome
        assert FLAC(song)["title"] == ["Title"]  # the file's own tags
        again = service.check_decodes([song], reverify=True)
        assert again["results"][0]["status"] == "verified"
    finally:
        service.close()
