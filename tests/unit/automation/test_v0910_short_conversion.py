"""0.9.10: songs of a second, steady tones and pure tones of 4 kHz were never converted: there is no
fingerprint for them, or their averages were 0. A lossless file is now compared sample by sample.
For a lossy one the wave decides where the fingerprint can't.

Format conversion as the program runs it, on made-up songs."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest
from tests.unit.audio.test_v0910_conversion_proof import _convert as _convert_file
from tests.unit.audio.test_v0910_conversion_proof import _tune, _wav
from tests.unit.automation.test_v0910_loud_conversion import _convert, _ffmpeg, _plan

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.fingerprint import ChromaprintAdapter
from beatneat.audio.format_conversion_verification import ConversionVerificationError
from beatneat.automation.service import AutomationService
from beatneat.domain.format_conversion import ConversionOptions, ConversionTarget

LOSSLESS = [target for target in ConversionTarget if target.lossless]
LOSSY = [target for target in ConversionTarget if not target.lossless]
TONES = {
    "steady": "0.5*sin(2*PI*440*t)",
    "4 kHz": "0.5*sin(2*PI*4000*t)",
    "quieter 4 kHz": "0.4*sin(2*PI*4000*t)",
    "clicks": "0.9*lt(mod(t,0.5),0.0005)",
    "silence": "0",
}
SHORT = [0.5, 1, 2.9, 4]


def _sound(folder: Path, name: str | float, *, rate: int = 48_000) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    song = folder / f"{name}.wav"
    if not isinstance(name, str):
        return _wav(song, _tune(seconds=name, rate=rate), rate)
    sound = f"aevalsrc='{TONES[name]}':s={rate}:d=5"
    _ffmpeg("-f", "lavfi", "-i", sound, "-c:a", "pcm_s16le", str(song))
    return song


def _mp3(song: Path) -> Path:
    _ffmpeg("-i", str(song), "-c:a", "libmp3lame", "-b:a", "192k", str(song.with_suffix(".mp3")))
    song.unlink()
    return song.with_suffix(".mp3")


@pytest.fixture
def library(tmp_path: Path) -> Iterator[tuple[AutomationService, Path]]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-short")
    with closing(AutomationService.open(seeded.app_paths)) as service:
        yield service, seeded.media_directory / "Tapes"


@pytest.mark.parametrize("target", LOSSLESS)
def test_short_and_steady_songs_are_decoded_to_lossless_files(
    library: tuple[AutomationService, Path], target: ConversionTarget
) -> None:
    service, folder = library
    songs = [_mp3(_sound(folder, name)) for name in (*SHORT, *TONES)]
    plan = _plan(service, *songs, target=target.value)
    assert {item["status"] for item in plan["items"]} == {"ready"}, plan["items"]
    results = _convert(service, plan)
    assert [item["state"] for item in results] == ["COMMITTED"] * len(songs), results


def _needs_fpcalc() -> None:
    if not ChromaprintAdapter().availability().available:
        pytest.skip("fpcalc is required for the proof of a lossy file")


@pytest.mark.parametrize("target", LOSSY)
def test_short_and_steady_songs_become_lossy_files(
    library: tuple[AutomationService, Path], target: ConversionTarget
) -> None:
    _needs_fpcalc()
    service, folder = library
    songs = [_sound(folder, name) for name in (*SHORT, *TONES)]
    plan = _plan(service, *songs, target=target.value)
    assert {item["status"] for item in plan["items"]} == {"ready"}, plan["items"]
    results = _convert(service, plan)
    assert [item["state"] for item in results] == ["COMMITTED"] * len(songs), results


@pytest.mark.parametrize("seconds", [1, 5])
@pytest.mark.parametrize("target", LOSSY)
def test_a_pure_tone_of_a_low_rate_passes(
    tmp_path: Path, target: ConversionTarget, seconds: int
) -> None:
    for rate in (8_000, 16_000, 22_050, 44_100):
        song = _wav(tmp_path / f"{rate}.wav", _tune(seconds=seconds, rate=rate), rate)
        options = ConversionOptions(target)
        stage = tmp_path / f".stage{rate}{target.suffix}"
        assert _convert_file(song, stage, options).output_frames
        if rate > 8_000 and seconds == 5:
            tone = _sound(tmp_path / str(rate), "4 kHz", rate=rate)
            stage = tmp_path / f".tone{rate}{target.suffix}"
            assert _convert_file(tone, stage, options).output_frames


@pytest.mark.parametrize("fault", ["volume=0", "atempo=1.05", "volume=-1:eval=once", "volume=0.7"])
@pytest.mark.parametrize("name", [1, "quieter 4 kHz"])
@pytest.mark.parametrize("target", [*LOSSY, ConversionTarget.FLAC])
def test_another_sound_is_still_refused(
    tmp_path: Path, target: ConversionTarget, name: str | float, fault: str
) -> None:
    song = _sound(tmp_path, name)
    song = _mp3(song) if target.lossless else song
    with pytest.raises(ConversionVerificationError):
        _convert_file(
            song, tmp_path / f".stage{target.suffix}", ConversionOptions(target), fault=fault
        )


def test_only_a_missing_fpcalc_is_called_that(library: tuple[AutomationService, Path]) -> None:
    """A lossless file needs no fingerprint, so it needs no fpcalc either."""

    service, folder = library
    song, copy = _sound(folder, 1), _mp3(_sound(folder / "MP3", 4))
    broken = folder.parent / "fpcalc.exe"
    broken.write_bytes(b"this is no program")
    for program in (str(folder.parent / "nothing here"), str(broken)):
        service.update_settings({"fingerprint_executable": program})
        blocked = _plan(service, song, target="mp3")
        assert blocked["ready_count"] == 0
        assert blocked["confirmation_id"] is None
        (item,) = blocked["items"]
        assert item["status"] == "unsupported"
        assert item["reason"] == (
            "BeatNeat could not read a fingerprint for this song. Check fpcalc in Settings."
        )
        (item,) = _plan(service, copy, target="flac")["items"]
        assert item["status"] == "ready"
