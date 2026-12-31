"""0.9.10: a song that fails its own checksum is refused by name; its file stays as it is.

Format conversion as the program runs it, on made-up songs. (Audio leveling asks FFmpeg for the
checksums already when it measures.)"""

from __future__ import annotations

import random
from contextlib import closing
from pathlib import Path

import pytest
from tests.unit.application.lossless_conversion_support import write_wav

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.lossless_codec import FfmpegCodec, run_streaming
from beatneat.automation.service import AutomationService


def _run(ffmpeg: str, *arguments: str) -> bool:
    run = run_streaming(
        [ffmpeg, "-nostdin", "-v", "error", *arguments],
        timeout=60,
        on_stdout=None,
        is_cancelled=None,
    )
    return run.returncode == 0 and not run.stderr


def _songs(folder: Path) -> tuple[Path, Path]:
    """A whole FLAC, and one with a wrong byte that ffmpeg decodes without a word."""

    ffmpeg = FfmpegCodec().availability().ffmpeg
    if ffmpeg is None:
        pytest.skip("FFmpeg and FFprobe are required for synthetic conversion.")
    folder.mkdir()
    whole, wrong = folder / "1 Whole.flac", folder / "2 Wrong.flac"
    sound = folder / "sound.wav"
    write_wav(sound, sample_count=44_100 * 6)
    assert _run(ffmpeg, "-i", str(sound), "-af", "volume=0.3", str(whole))
    sound.unlink()
    data = whole.read_bytes()
    for seed in range(300):
        changed = bytearray(data)
        changed[random.Random(seed).randrange(len(data) // 4, len(data) * 3 // 4)] ^= 0x55
        wrong.write_bytes(changed)
        if _run(ffmpeg, "-i", str(wrong), "-f", "null", "-"):
            return whole, wrong
    raise AssertionError("No quiet damage was found.")


def test_the_damaged_song_is_named_and_the_others_go_on(tmp_path: Path) -> None:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-proof")
    whole, wrong = _songs(seeded.media_directory / "Tapes")
    before = wrong.read_bytes()
    wanted = {"scope": {"paths": [str(whole), str(wrong)]}, "target": "alac"}
    tool = "library.convert_formats"
    with closing(AutomationService.open(seeded.app_paths)) as service:
        service.scan(roots=[whole.parent])
        preview = service.invoke(f"{tool}.preview", {"request": {**wanted, "location": "replace"}})
        assert preview["ready_count"] == 1, preview
        assert preview["items"][1]["reason"] == "This file is damaged. Try Repair files first."
        started = service.invoke(f"{tool}.execute", {"confirmation_id": preview["confirmation_id"]})
        done = service.get_operation_run(started["run_id"], wait_seconds=60)
        (first,) = done["result"]["items"]
    assert first["state"] == "COMMITTED", first
    assert wrong.read_bytes() == before
    assert sorted(whole.parent.iterdir()) == [whole.with_suffix(".m4a"), wrong]


def test_only_an_unavailable_tool_suggests_settings(tmp_path: Path) -> None:
    """A song that fpcalc can't judge is no reason to hold it: its wave decides."""

    from unittest.mock import Mock

    from beatneat.audio.fingerprint import (
        FingerprintDecodeError,
        FingerprintGenerationError,
        FingerprintToolMissing,
    )
    from beatneat.audio.format_conversion_codec import FormatConversionCodec
    from beatneat.domain.format_conversion import ConversionPlanningError

    adapter = Mock()
    codec = FormatConversionCodec(codec=Mock(), fingerprints=adapter)
    plan = Mock(verification="duration_and_fingerprint")
    adapter.require_program.side_effect = FingerprintToolMissing("no tool")
    with pytest.raises(ConversionPlanningError, match="Check fpcalc in Settings"):
        codec.check_fingerprint(plan)
    adapter.require_program.side_effect = None
    codec.check_fingerprint(plan)
    for fault in (FingerprintDecodeError("bad frames"), FingerprintGenerationError("timeout")):
        adapter.fingerprint.side_effect = fault
        assert codec._fingerprint(tmp_path / "Day.mp3") is None
