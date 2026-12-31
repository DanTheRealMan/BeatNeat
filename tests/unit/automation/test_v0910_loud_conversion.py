"""0.9.10: a loud MP3 or Ogg holds peaks above full scale. As a lossless file it would clip, so the
new file is made quieter by what that takes, says so, and gets level tags. It is never refused.

Format conversion as the program runs it, on made-up songs."""

from __future__ import annotations

import math
import re
import struct
from array import array
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from tests.unit.audio.test_v0910_conversion_proof import _tune, _wav

from beatneat.application.uat_seed import seed_synthetic_uat
from beatneat.audio.lossless_codec import FfmpegCodec, run_streaming
from beatneat.audio.loudness_tags import read_loudness_tags
from beatneat.automation.service import AutomationService

TOOL = "library.convert_formats"
MADE = {
    "mp3": ("mp3", "libmp3lame", "-b:a", "128k"),
    "ogg": ("ogg", "libvorbis", "-q:a", "3"),
    "aac": ("m4a", "aac", "-b:a", "128k"),
    "opus": ("opus", "libopus", "-b:a", "96k"),
}


def _ffmpeg(*arguments: str) -> bytes:
    ffmpeg = FfmpegCodec().availability().ffmpeg
    if ffmpeg is None:
        pytest.skip("FFmpeg and FFprobe are required for synthetic conversion.")
    sound = bytearray()
    run = run_streaming(
        [ffmpeg, "-nostdin", "-y", "-v", "error", *arguments],
        timeout=60,
        on_stdout=sound.extend,
        is_cancelled=None,
    )
    assert run.returncode == 0, run.stderr
    return bytes(sound)


def _peak(song: Path) -> float:
    """The greatest sample of a file, in decibels of full scale. A lossy one can be above it."""

    samples = array("f", _ffmpeg("-i", str(song), "-f", "f32le", "-"))
    return 20 * math.log10(max(max(samples), -min(samples)))


def _song(folder: Path, kind: str, *, louder: str) -> Path:
    """A song in a lossy format. A loud one was cut at full scale before it was encoded, as many
    are: the encoder's rounding lifts its peaks above that."""

    folder.mkdir(parents=True, exist_ok=True)
    suffix, encoder, *quality = MADE[kind]
    plain = _wav(folder / "plain.wav", _tune())
    song = folder / f"{kind} {louder}.{suffix}"
    _ffmpeg("-i", str(plain), "-af", f"volume={louder}", "-c:a", encoder, *quality, str(song))
    plain.unlink()
    return song


@pytest.fixture
def library(tmp_path: Path) -> Iterator[tuple[AutomationService, Path]]:
    seeded = seed_synthetic_uat(tmp_path / "mp3-cleaner-uat-loud")
    with closing(AutomationService.open(seeded.app_paths)) as service:
        yield service, seeded.media_directory / "Tapes"


def _plan(service: AutomationService, *songs: Path, **request: Any) -> dict[str, Any]:
    wanted = {"scope": {"paths": [str(song) for song in songs]}, "location": "beside", **request}
    return service.invoke(f"{TOOL}.preview", {"request": wanted})


def _convert(service: AutomationService, plan: dict[str, Any]) -> list[dict[str, Any]]:
    started = service.invoke(f"{TOOL}.execute", {"confirmation_id": plan["confirmation_id"]})
    done = service.get_operation_run(started["run_id"], wait_seconds=60)
    return done["result"]["items"]


@pytest.mark.parametrize("target", ["flac", "alac", "wav", "aiff"])
@pytest.mark.parametrize("kind", MADE)
def test_a_loud_song_is_made_quieter_and_not_refused(
    library: tuple[AutomationService, Path], kind: str, target: str
) -> None:
    service, folder = library
    song = _song(folder, kind, louder="18dB")
    over = _peak(song)
    assert over > 0.05

    # A new M4A file can't lie beside an M4A file of the same name.
    location = "replace" if song.suffix == ".m4a" and target == "alac" else "beside"
    plan = _plan(service, song, target=target, location=location)
    (item,) = plan["items"]
    assert item["status"] == "ready", item
    quieter = -item["audio"]["headroom_db"]
    # What it takes, in tenths of a decibel, and no more.
    assert over < quieter <= over + 0.12
    assert item["quality_note"] == (
        f"Same audio, bigger file. {quieter:.1f} dB quieter, so it doesn't clip."
    )

    (result,) = _convert(service, plan)
    assert result["state"] == "COMMITTED", result
    new = Path(item["target"])
    assert -0.13 < _peak(new) < 0
    # The song had no level tags. The new file gets them, so that players play it as loud.
    tags = read_loudness_tags(new, include_r128=True)
    (gain,) = tags["REPLAYGAIN_TRACK_GAIN"]
    assert re.fullmatch(r"[+-][0-9.]+ dB", gain)


def test_one_song_is_quieter_and_the_other_stays_as_loud(
    library: tuple[AutomationService, Path],
) -> None:
    service, folder = library
    loud, calm = _song(folder, "mp3", louder="18dB"), _song(folder, "mp3", louder="0dB")
    plan = _plan(service, loud, calm, target="flac")
    first, second = (item["audio"]["headroom_db"] for item in plan["items"])
    assert first < 0 == second
    assert plan["items"][1]["quality_note"] == "Same audio, bigger file."
    assert [one["state"] for one in _convert(service, plan)] == ["COMMITTED"] * 2
    assert abs(_peak(calm.with_suffix(".flac")) - _peak(calm)) < 0.001
    assert not read_loudness_tags(calm.with_suffix(".flac"), include_r128=True)


@pytest.mark.parametrize("caps", [{"sample_rate_cap_hz": 22_050}, {"sample_bits_cap": 16}])
def test_a_smaller_loud_file_does_not_clip_either(
    library: tuple[AutomationService, Path], caps: dict[str, int]
) -> None:
    service, folder = library
    song = _song(folder, "mp3", louder="18dB")
    plan = _plan(service, song, target="wav", **caps)
    assert plan["items"][0]["audio"]["headroom_db"] < 0
    assert _convert(service, plan)[0]["state"] == "COMMITTED"
    assert _peak(Path(plan["items"][0]["target"])) < 0


def test_a_lossy_file_of_a_loud_song_keeps_its_level(
    library: tuple[AutomationService, Path],
    preview_fpcalc: None,
) -> None:
    service, folder = library
    plan = _plan(service, _song(folder, "ogg", louder="18dB"), target="mp3")
    assert plan["items"][0]["status"] == "ready", plan["items"][0]
    assert plan["items"][0]["audio"]["headroom_db"] == 0


def test_a_song_of_floats_far_above_full_scale_fits(
    library: tuple[AutomationService, Path],
) -> None:
    """An Opus of a song that was made 30 dB too loud: no more than it takes, however much."""

    service, folder = library
    folder.mkdir(parents=True)
    tune = array("f", (sample / 32_768 * 30 for sample in _tune()))
    raw = folder / "loud.f32"
    raw.write_bytes(struct.pack(f"<{len(tune)}f", *tune))
    song = folder / "loud.ogg"
    _ffmpeg(
        "-f", "f32le", "-ar", "44100", "-ac", "1", "-i", str(raw), "-c:a", "libvorbis", str(song)
    )
    raw.unlink()
    over = _peak(song)
    assert over > 10
    plan = _plan(service, song, target="flac")
    assert over < -plan["items"][0]["audio"]["headroom_db"] <= over + 0.12
    assert _convert(service, plan)[0]["state"] == "COMMITTED"
    assert -0.13 < _peak(song.with_suffix(".flac")) < 0
