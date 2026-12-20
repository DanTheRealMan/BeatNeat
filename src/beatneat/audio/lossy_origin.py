"""Render a bounded, local spectrogram using the shared ffmpeg runner."""

from __future__ import annotations

from pathlib import Path
from typing import Final

from beatneat.audio.quality_analysis import _base_command, _run, changed_while_read, file_state

SPECTROGRAM_SECONDS: Final = 90
_PNG_SIGNATURE: Final = b"\x89PNG\r\n\x1a\n"


def render_spectrogram(path: Path, ffmpeg: str, identity: tuple[int, int]) -> bytes:
    """Read a section of a known audio file and return one PNG."""
    before = file_state(str(path))
    if before is None or before[:2] != identity:
        raise ValueError("Scan this file again before opening its spectrogram.")
    command = [
        *_base_command(ffmpeg),
        "-protocol_whitelist",
        "file,pipe",
        "-format_whitelist",
        "mp3,flac,ape,mov,ogg,asf,wav,aiff",
        "-t",
        str(SPECTROGRAM_SECONDS),
        "-i",
        str(path),
        "-filter_complex_threads",
        "1",
        "-filter_complex",
        "[0:a:0]showspectrumpic=s=960x360:legend=1:color=intensity:scale=log[spectrum]",
        "-map",
        "[spectrum]",
        "-frames:v",
        "1",
        "-c:v",
        "png",
        "-f",
        "image2pipe",
        "pipe:1",
    ]
    try:
        result = _run(command, timeout=45, max_stdout=4 * 1024 * 1024, is_cancelled=None)
    except OSError as error:
        raise ValueError("Could not start ffmpeg to render the spectrogram.") from error
    if changed_while_read(before, file_state(str(path))):
        raise ValueError("This file changed while its spectrogram was being rendered.")
    if result.returncode != 0 or result.overflow or not result.stdout.startswith(_PNG_SIGNATURE):
        raise ValueError("ffmpeg could not render a spectrogram for this file.")
    return bytes(result.stdout)
