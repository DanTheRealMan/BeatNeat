"""Read source-bound audio CD tables of contents from adjacent CUE sheets and rip logs."""

from __future__ import annotations

import base64
import hashlib
import os
import re
import stat
import struct
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import BinaryIO

from beatneat.audio.flac_media import (
    FlacStructureError,
    audit_flac_structure,
    read_flac_layout,
)

_CD_SAMPLE_RATE = 44_100
_SECTORS_PER_SECOND = 75
_SAMPLES_PER_SECTOR = _CD_SAMPLE_RATE // _SECTORS_PER_SECOND
_MAX_DISC_SECTORS = 100 * 60 * _SECTORS_PER_SECOND
_MAX_TRACKS = 99
_MAX_SIBLINGS = 512
_MAX_SIDECARS = 8
_MAX_SIDECAR_BYTES = 128 * 1024
_AUDIO_SUFFIXES = frozenset({".flac", ".wav"})
_SIDECAR_SUFFIXES = frozenset({".cue", ".log"})
_CUE_METADATA = frozenset(
    {"CATALOG", "CDTEXTFILE", "ISRC", "PERFORMER", "REM", "SONGWRITER", "TITLE"}
)
_CUE_FILE = re.compile(r'FILE\s+(?:"([^"]+)"|([^\s"]+))\s+(?:WAVE|FLAC)', re.IGNORECASE)
_CUE_TRACK = re.compile(r"TRACK\s+([0-9]{2})\s+AUDIO", re.IGNORECASE)
_CUE_INDEX = re.compile(r"INDEX\s+01\s+00:00:00", re.IGNORECASE)
_LOG_ROW = re.compile(
    r"([0-9]{1,2})\s*\|\s*([0-9]{1,3}:[0-9]{2}\.[0-9]{2})\s*\|\s*"
    r"([0-9]{1,3}:[0-9]{2}\.[0-9]{2})\s*\|\s*([0-9]{1,6})\s*\|\s*([0-9]{1,6})"
)
_LOG_COLUMNS = ("Track", "Start", "Length", "Start sector", "End sector")
_LOG_TRACK = re.compile(r"Track\s+([0-9]{1,2})")
_LOG_FILE = re.compile(r"Filename\s+(.+)")
_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


def disc_id(offsets: tuple[int, ...], leadout: int) -> str:
    """Compute the MusicBrainz disc ID using audio track offsets and lead-out in LBA sectors."""
    if (
        not 1 <= len(offsets) <= _MAX_TRACKS
        or offsets[0] < 0
        or leadout > _MAX_DISC_SECTORS
        or any(left >= right for left, right in zip(offsets, (*offsets[1:], leadout), strict=True))
    ):
        raise ValueError("The disc table of contents has invalid boundaries.")
    padded = (leadout + 150, *(offset + 150 for offset in offsets), *((0,) * (99 - len(offsets))))
    data = f"01{len(offsets):02X}" + "".join(f"{offset:08X}" for offset in padded)
    digest = hashlib.sha1(data.encode("ascii"), usedforsecurity=False).digest()
    return base64.b64encode(digest).decode("ascii").translate(str.maketrans("+/=", "._-"))


@dataclass(frozen=True, slots=True)
class VerifiedDiscToc:
    """One agreed disc ID and source position, tied to the filesystem objects inspected."""

    disc_id: str
    position: int
    track_seconds: float
    sources: tuple[str, ...]
    _snapshots: tuple[tuple[Path, os.stat_result], ...]

    def is_current(self) -> bool:
        try:
            return all(_same_snapshot(before, path.lstat()) for path, before in self._snapshots)
        except OSError:
            return False


def verified_disc_toc(
    source: Path, *, is_cancelled: Callable[[], bool] | None = None
) -> VerifiedDiscToc | None:
    """Return a disc ID only when adjacent evidence binds this track and the full disc length."""
    source = source.absolute()
    if source.suffix.casefold() not in _AUDIO_SUFFIXES:
        return None
    folder = source.parent
    try:
        directory = folder.lstat()
        if not _ordinary(directory) or not stat.S_ISDIR(directory.st_mode):
            return None
        siblings, sidecars = _siblings(folder, is_cancelled=is_cancelled)
        track_lengths: dict[Path, tuple[int, os.stat_result] | None] = {}
        matches: dict[tuple[str, int, int], set[str]] = {}
        snapshots = {folder: directory}
        for sidecar in sidecars:
            if is_cancelled is not None and is_cancelled():
                return None
            try:
                text, identity = _read_text(sidecar)
                if sidecar.suffix.casefold() == ".cue":
                    parsed = _cue_tracks(text)
                    label = "CUE sheet"
                else:
                    parsed = _log_tracks(text, folder)
                    label = "rip log"
            except (OSError, UnicodeError):
                continue
            snapshots[sidecar] = identity
            if parsed is None:
                continue
            names, logged_lengths = parsed
            proof = _verified_boundaries(
                names,
                source=source,
                siblings=siblings,
                track_lengths=track_lengths,
                is_cancelled=is_cancelled,
            )
            if proof is None:
                continue
            position, sectors, track_snapshots = proof
            if logged_lengths is not None and logged_lengths != sectors:
                continue
            leadout = sum(sectors)
            if leadout > _MAX_DISC_SECTORS:
                continue
            offsets = tuple(sum(sectors[:index]) for index in range(len(sectors)))
            key = (disc_id(offsets, leadout), position, sectors[position - 1])
            matches.setdefault(key, set()).add(label)
            snapshots.update(track_snapshots)
    except OSError:
        return None
    if len(matches) != 1 or (is_cancelled is not None and is_cancelled()):
        return None
    (matched_id, matched_position, track_sectors), sources = next(iter(matches.items()))
    result = VerifiedDiscToc(
        matched_id,
        matched_position,
        track_sectors / _SECTORS_PER_SECOND,
        tuple(sorted(sources)),
        tuple(snapshots.items()),
    )
    return result if result.is_current() else None


def _siblings(
    folder: Path, *, is_cancelled: Callable[[], bool] | None
) -> tuple[dict[str, Path], list[Path]]:
    siblings: dict[str, Path] = {}
    sidecars: list[Path] = []
    with os.scandir(folder) as entries:
        for count, entry in enumerate(entries, start=1):
            if count > _MAX_SIBLINGS or (is_cancelled is not None and is_cancelled()):
                return {}, []
            key = os.path.normcase(entry.name)
            if key in siblings:
                return {}, []
            path = folder / entry.name
            siblings[key] = path
            if path.suffix.casefold() in _SIDECAR_SUFFIXES:
                sidecars.append(path)
                if len(sidecars) > _MAX_SIDECARS:
                    return {}, []
    return siblings, sorted(sidecars)


def _verified_boundaries(
    names: tuple[str, ...],
    *,
    source: Path,
    siblings: dict[str, Path],
    track_lengths: dict[Path, tuple[int, os.stat_result] | None],
    is_cancelled: Callable[[], bool] | None,
) -> tuple[int, tuple[int, ...], dict[Path, os.stat_result]] | None:
    keys = tuple(os.path.normcase(name) for name in names)
    source_name = os.path.normcase(source.name)
    if source_name not in keys or len(set(keys)) != len(keys):
        return None
    position = keys.index(source_name) + 1
    lengths: list[int] = []
    snapshots: dict[Path, os.stat_result] = {}
    for key in keys:
        if is_cancelled is not None and is_cancelled():
            return None
        path = siblings.get(key)
        if path is None or path.suffix.casefold() not in _AUDIO_SUFFIXES:
            return None
        if path not in track_lengths:
            track_lengths[path] = _read_track(path)
        track = track_lengths[path]
        if track is None:
            return None
        sectors, before = track
        lengths.append(sectors)
        snapshots[path] = before
    # Alternate names for the same file are never distinct CD tracks.
    if len({(item.st_dev, item.st_ino) for item in snapshots.values()}) != len(keys):
        return None
    return position, tuple(lengths), snapshots


type _ParsedToc = tuple[tuple[str, ...], tuple[int, ...] | None]


def _cue_tracks(text: str) -> _ParsedToc | None:
    # A CUE has track starts but no lead-out. Accept only one whole file per track and derive
    # every offset from the actual files. Explicit gaps, data and shared-image layouts are
    # outside this interpretation.
    lines = [
        line.strip()
        for line in text.splitlines()
        if line.strip() and line.split(maxsplit=1)[0].upper() not in _CUE_METADATA
    ]
    if not lines or len(lines) % 3 or len(lines) > 3 * _MAX_TRACKS:
        return None
    filenames: list[str] = []
    for start in range(0, len(lines), 3):
        file = _CUE_FILE.fullmatch(lines[start])
        track = _CUE_TRACK.fullmatch(lines[start + 1])
        if (
            file is None
            or track is None
            or int(track[1]) != len(filenames) + 1
            or _CUE_INDEX.fullmatch(lines[start + 2]) is None
        ):
            return None
        name = file[1] or file[2]
        if not _basename(name):
            return None
        filenames.append(name)
    return tuple(filenames), None


def _log_tracks(text: str, folder: Path) -> _ParsedToc | None:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    heading = "TOC of the extracted CD"
    if not lines or not lines[0].startswith("Exact Audio Copy ") or lines.count(heading) != 1:
        return None
    start = lines.index(heading) + 1
    if len(lines) <= start + 2 or tuple(part.strip() for part in lines[start].split("|")) != (
        _LOG_COLUMNS
    ):
        return None
    if re.fullmatch(r"-{5,}", lines[start + 1]) is None:
        return None
    first_row = start + 2
    lengths: list[int] = []
    sector = 0
    for line in lines[first_row:]:
        row = _LOG_ROW.fullmatch(line)
        if row is None:
            break
        number, start_time, length_time, start_sector, end_sector = row.groups()
        length = int(end_sector) + 1 - sector
        if (
            int(number) != len(lengths) + 1
            or _time_sectors(start_time) != sector
            or int(start_sector) != sector
            or length <= 0
            or _time_sectors(length_time) != length
        ):
            return None
        lengths.append(length)
        sector += length
    if not lengths or len(lengths) > _MAX_TRACKS or sector > _MAX_DISC_SECTORS:
        return None
    filenames = _logged_files(lines[first_row + len(lengths) :], folder)
    if filenames is None or len(filenames) != len(lengths):
        return None
    return filenames, tuple(lengths)


def _logged_files(lines: list[str], folder: Path) -> tuple[str, ...] | None:
    if lines.count("No errors occurred") != 1 or lines.count("End of status report") != 1:
        return None
    finished = lines.index("No errors occurred")
    if lines.index("End of status report") < finished:
        return None
    tracks: list[list[str]] = []
    for line in lines[:finished]:
        track = _LOG_TRACK.fullmatch(line)
        if track is not None:
            if int(track[1]) != len(tracks) + 1:
                return None
            tracks.append([])
        elif tracks:
            tracks[-1].append(line)
    names: list[str] = []
    for track_lines in tracks:
        files = [matched[1] for line in track_lines if (matched := _LOG_FILE.fullmatch(line))]
        if len(files) != 1 or track_lines.count("Copy OK") != 1:
            return None
        # A log may name the file by its absolute path. Compare the original parent literally,
        # then use only the existing directory entry. Paths in logs never open a file.
        reference = Path(files[0])
        name = reference.name
        if not _basename(name) or (reference.parent != Path(".") and reference.parent != folder):
            return None
        if reference.parent == Path(".") and not _basename(files[0]):
            return None
        names.append(name)
    return tuple(names)


def _basename(name: str) -> bool:
    return (
        bool(name)
        and name not in {".", ".."}
        and name == name.strip()
        and not name.endswith(".")
        and not PureWindowsPath(name).is_reserved()
        and not any(character in '\\/:"<>|?*' or ord(character) < 32 for character in name)
    )


def _time_sectors(value: str) -> int | None:
    minute, second, frame = (int(part) for part in re.split(r"[:.]", value))
    if second >= 60 or frame >= _SECTORS_PER_SECOND:
        return None
    return (minute * 60 + second) * _SECTORS_PER_SECOND + frame


def _ordinary(metadata: os.stat_result) -> bool:
    return not stat.S_ISLNK(metadata.st_mode) and not (
        getattr(metadata, "st_file_attributes", 0) & _REPARSE_POINT
    )


def _same_snapshot(before: os.stat_result, after: os.stat_result) -> bool:
    return (
        _ordinary(after)
        and os.path.samestat(before, after)
        and (before.st_size, before.st_mtime_ns, before.st_ctime_ns)
        == (after.st_size, after.st_mtime_ns, after.st_ctime_ns)
    )


@contextmanager
def _open_snapshot(path: Path) -> Iterator[tuple[BinaryIO, os.stat_result]]:
    before = path.lstat()
    if not _ordinary(before) or not stat.S_ISREG(before.st_mode):
        raise OSError("The disc evidence file is not a regular file.")
    flags = (
        os.O_RDONLY
        | getattr(os, "O_BINARY", 0)
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
    )
    with os.fdopen(os.open(path, flags), "rb") as stream:
        opened = os.fstat(stream.fileno())
        # On Windows lstat and fstat can report different ctime values for the same object.
        # Check the pathname and descriptor's ctime independently across the read.
        if (
            not stat.S_ISREG(opened.st_mode)
            or not os.path.samestat(before, opened)
            or (before.st_size, before.st_mtime_ns) != (opened.st_size, opened.st_mtime_ns)
            or not _same_snapshot(before, path.lstat())
        ):
            raise OSError("The disc evidence file changed before the read.")
        yield stream, before
        if not _same_snapshot(opened, os.fstat(stream.fileno())) or not _same_snapshot(
            before, path.lstat()
        ):
            raise OSError("The disc evidence file changed during the read.")


def _read_text(path: Path) -> tuple[str, os.stat_result]:
    with _open_snapshot(path) as (stream, before):
        if not 1 <= before.st_size <= _MAX_SIDECAR_BYTES:
            raise OSError("The disc evidence file is outside the supported size.")
        raw = stream.read(_MAX_SIDECAR_BYTES + 1)
        if len(raw) != before.st_size:
            raise OSError("The disc evidence file changed during the read.")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16"), before
    try:
        return raw.decode("utf-8-sig"), before
    except UnicodeDecodeError:
        return raw.decode("cp1252"), before


def _read_track(path: Path) -> tuple[int, os.stat_result] | None:
    try:
        with _open_snapshot(path) as (stream, before):
            samples = (
                _flac_samples(stream, before.st_size)
                if path.suffix.casefold() == ".flac"
                else _wave_samples(stream, before.st_size)
            )
            if samples and samples % _SAMPLES_PER_SECTOR == 0:
                return samples // _SAMPLES_PER_SECTOR, before
    except (OSError, FlacStructureError, struct.error):
        pass
    return None


def _flac_samples(stream: BinaryIO, size: int) -> int:
    layout = read_flac_layout(stream, size)
    channels_and_bits = int.from_bytes(layout.streaminfo[12:14], "big") >> 4 & 0xFF
    channels, bits = (channels_and_bits >> 5) + 1, (channels_and_bits & 31) + 1
    if (
        (layout.sample_rate, channels, bits) != (_CD_SAMPLE_RATE, 2, 16)
        or not 0 < layout.total_samples <= _MAX_DISC_SECTORS * _SAMPLES_PER_SECTOR
        or layout.max_framesize > 256 * 1024
    ):
        return 0
    check = audit_flac_structure(stream, size)
    return layout.total_samples if check.frames_confirmed == 2 and not check.findings else 0


def _wave_samples(stream: BinaryIO, size: int) -> int:
    header = stream.read(12)
    if (
        len(header) != 12
        or header[:4] != b"RIFF"
        or header[8:] != b"WAVE"
        or int.from_bytes(header[4:8], "little") + 8 != size
    ):
        return 0
    format_ok = False
    samples = 0
    for _ in range(64):
        if stream.tell() == size:
            return samples if format_ok else 0
        chunk = stream.read(8)
        if len(chunk) != 8:
            return 0
        name, length = struct.unpack("<4sI", chunk)
        end = stream.tell() + length + (length % 2)
        if end > size:
            return 0
        if name == b"fmt ":
            if (
                format_ok
                or length < 16
                or struct.unpack("<HHIIHH", stream.read(16))
                != (1, 2, _CD_SAMPLE_RATE, _CD_SAMPLE_RATE * 4, 4, 16)
            ):
                return 0
            format_ok = True
        elif name == b"data":
            if not format_ok or samples or not length or length % 4:
                return 0
            samples = length // 4
        stream.seek(end)
    return 0
