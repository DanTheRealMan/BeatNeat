"""MP4/M4A inspection diagnostics."""

from pathlib import Path

import pytest

from beatneat.audio.mp4_reader import inspect_mp4
from beatneat.audio.quality_analysis import read_header
from beatneat.audio.synthetic_media import write_m4a


def test_zero_filled_m4a_reports_corruption_instead_of_codec_failure(tmp_path: Path) -> None:
    source = tmp_path / "zero-filled.m4a"
    source.write_bytes(bytes(256_000))

    result = inspect_mp4(source)

    assert result.status == "error"
    assert result.error_message == (
        "The file is zero-filled and contains no recoverable MP4/M4A audio data."
    )


@pytest.mark.parametrize("fragmented", [False, True], ids=["plain", "fragmented"])
@pytest.mark.parametrize(
    ("config", "channels"),
    [
        ("1210", 2),  # AAC LC, 44.1 kHz, stereo
        ("1208", 1),  # mono; no SBR above 24 kHz, so no hidden stereo either
        ("120856e500", 1),  # as FFmpeg writes it
        ("1388", 2),  # 22.05 kHz, mono core: HE-AAC v2 may make stereo of it
        ("138856e500", 1),  # the same, and it says that there is no SBR
        ("138856e5a5", 2),  # with SBR
    ],
)
def test_a_mono_song_is_mono_although_its_sample_entry_says_two(
    tmp_path: Path, config: str, channels: int, fragmented: bool
) -> None:
    """0.9.10: FFmpeg before 7 and iTunes write 2 there for every AAC song. Duplicates kept such a
    song and its MP3 apart: "One file is mono and the other stereo"."""

    song = write_m4a(
        tmp_path / "song.m4a", config=bytes.fromhex(config), fragmented=fragmented, title="One"
    )
    technical = inspect_mp4(song).technical
    assert technical is not None and technical.channels == channels
    assert read_header(song).channels == channels
