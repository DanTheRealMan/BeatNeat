"""Plan sample ranges in a single-file album. A cue sheet never chooses a path to open."""

from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass
from pathlib import PureWindowsPath

from beatneat.application.cue_sheets import _MAX_BYTES, _decoded
from beatneat.audio import cd_edition_toc as toc

# Keep the disc reader's syntax but accept only ASCII for keywords, not Unicode lookalikes.
_FLAGS = re.IGNORECASE | re.ASCII
_FILE = re.compile(toc._CUE_FILE.pattern, _FLAGS)
_TRACK = re.compile(toc._CUE_TRACK.pattern, _FLAGS)
_INDEX = re.compile(r"INDEX\s+01\s+([0-9]{2}:[0-9]{2}:[0-9]{2})", _FLAGS)
_LABEL = re.compile(r'(TITLE|PERFORMER)\s+(?:"([^"]+)"|([^\s"]+))', _FLAGS)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u2028\u2029]")


@dataclass(frozen=True, slots=True)
class CueSegment:
    """A song's half-open range of samples per channel."""

    number: int
    start_sample: int
    end_sample: int
    title: str | None = None
    performer: str | None = None


def _commands(data: bytes) -> deque[str]:
    if not 0 < len(data) <= _MAX_BYTES:
        raise ValueError("The cue sheet is empty or too large.")
    text, _ = _decoded(data)
    if _CONTROL.search(text):
        raise ValueError("Unexpected control character in the cue sheet.")
    lines = deque[str]()
    for raw in text.splitlines():
        line = raw.strip()
        if line and line.split(maxsplit=1)[0].upper() != "REM":
            lines.append(line)
    return lines


def _labels(lines: deque[str]) -> dict[str, str]:
    labels: dict[str, str] = {}
    while lines and (match := _LABEL.fullmatch(lines[0])):
        key = match[1].upper()
        value = (match[2] or match[3]).strip()
        if not value or key in labels:
            raise ValueError("A cue sheet title or performer is empty or repeated.")
        labels[key] = value
        lines.popleft()
    return labels


def _require_source(line: str, source_name: str) -> None:
    file = _FILE.fullmatch(line)
    suffix = PureWindowsPath(source_name).suffix.lower()
    if (
        file is None
        or (file[1] or file[2]) != source_name
        or not toc._basename(source_name)
        or suffix not in {".wav", ".flac"}
        or (suffix == ".wav" and line.upper().endswith("FLAC"))
    ):
        raise ValueError("The cue sheet must name the selected WAV or FLAC file.")


def plan_cue_segments(
    data: bytes, *, source_name: str, sample_rate: int, total_samples: int
) -> tuple[CueSegment, ...]:
    """Partition a known source or raise ValueError without returning a partial plan.

    Each track needs one INDEX 01. Reject gaps, other indexes and fractional samples instead
    of guessing where to cut. Labels are optional track text, never filenames or write authority.
    """

    if any(type(value) is not int or value <= 0 for value in (sample_rate, total_samples)):
        raise ValueError("The sample rate and length must be positive whole numbers.")
    lines = _commands(data)
    _labels(lines)  # Album details do not describe individual songs.
    _require_source(lines.popleft() if lines else "", source_name)
    starts: list[tuple[int, dict[str, str]]] = []
    while lines:
        track = _TRACK.fullmatch(lines.popleft())
        if track is None or int(track[1]) != len(starts) + 1:
            raise ValueError("Expected consecutive audio tracks starting at 01.")
        labels = _labels(lines)
        index = _INDEX.fullmatch(lines.popleft() if lines else "")
        sectors = toc._time_sectors(index[1]) if index else None
        if sectors is None:
            raise ValueError("Each track needs exactly one valid INDEX 01.")
        sample, remainder = divmod(sectors * sample_rate, toc._SECTORS_PER_SECOND)
        if remainder or sample >= total_samples:
            raise ValueError("The track boundaries do not fit the selected file.")
        if (not starts and sample != 0) or (starts and sample <= starts[-1][0]):
            raise ValueError("Track starts must begin at zero and increase.")
        starts.append((sample, labels))
    if len(starts) < 2:
        raise ValueError("The album needs at least two songs.")
    return tuple(
        CueSegment(
            number,
            start,
            starts[number][0] if number < len(starts) else total_samples,
            labels.get("TITLE"),
            labels.get("PERFORMER"),
        )
        for number, (start, labels) in enumerate(starts, 1)
    )
