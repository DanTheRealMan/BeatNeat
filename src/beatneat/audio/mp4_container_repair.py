"""The MP4 container repair: a media-data size that counts more than the file holds (0.8.63).

Example: three M4A files the integrity audit had called truncated were audio taken out of
YouTube video downloads by FrostWire ("..._H264_AAC_360p.m4a"). FrostWire kept the media-data
(``mdat``) box's size field from the download, so it still counted the video it stripped out
(6,277,266 bytes declared, 2,741,083 present). Every audio sample the sample tables list
(``stco``/``co64`` chunk offsets plus ``stsz`` sizes) lies inside the file and the last one ends
at its last byte: the audio is complete. ffmpeg decodes it to the end, but the MP4 writer
refuses the file (the box runs past the end), so its approved tags could not be written.

The repair changes only that size field. The ``mdat`` box is the last top-level box (any box after
it would lie inside its declared range), so its real size is the file's end minus its start; the
field is rewritten in place (4 bytes, or 8 for a 64-bit size). Every other byte stays: each sample,
the sample tables (no offset moves), every tag atom and the cover. Nothing is re-encoded or
remuxed; an ``ffmpeg -c copy`` remux would rebuild the ``moov`` and can drop iTunes atoms.

:func:`plan_media_size` says whether a file needs it (read-only, bounded: box headers and the
audio track's sample tables). A file whose samples run past its end is a truncated copy, never
repaired here (``samples_missing``); its audio is lost. 0.8.63: every sample is checked against
the media data present, and a file with more than one audio track is refused
(``samples_not_counted``), since an intact first track could hide a truncated second one.
:func:`write_corrected` writes the corrected copy, :func:`verify_corrected` checks it byte for
byte against the source and that the size field holds exactly the planned size.
"""

from __future__ import annotations

import os
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO, Final

from beatneat.audio.mp4_samples import Mp4LayoutError, mp4_audio_samples_inside_media
from beatneat.media_reads import read_slot

_TOP_LEVEL_LIMIT: Final = 200_000
_COPY_CHUNK: Final = 1024 * 1024
_SIZE_32_LIMIT: Final = 0xFFFFFFFF


class Mp4ContainerRepairError(Exception):
    """The file is not one this repair fixes (``code`` names why); nothing was written."""

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class MediaSizePlan:
    """Where the media-data box starts, what its size field says and what it should say."""

    mdat_offset: int
    header_bytes: int
    declared_bytes: int
    corrected_bytes: int
    file_bytes: int

    @property
    def field_offset(self) -> int:
        """Where the size field starts (the 64-bit size follows the box type)."""

        return self.mdat_offset + (8 if self.header_bytes == 16 else 0)

    @property
    def field_bytes(self) -> bytes:
        if self.header_bytes == 16:
            return struct.pack(">Q", self.corrected_bytes)
        return struct.pack(">I", self.corrected_bytes)

    @property
    def present_bytes(self) -> int:
        return self.file_bytes - self.mdat_offset

    def document(self) -> dict[str, Any]:
        return {
            "mdat_offset": self.mdat_offset,
            "header_bytes": self.header_bytes,
            "declared_bytes": self.declared_bytes,
            "corrected_bytes": self.corrected_bytes,
            "file_bytes": self.file_bytes,
            "message": (
                f"The media-data box declares {self.declared_bytes:,} bytes but "
                f"{self.present_bytes:,} are present, and every audio sample lies inside the "
                "file. The repair sets the size to what is present: only that size field "
                "changes; every sample, tag and cover stays byte for byte."
            ),
        }


def plan_media_size(path: Path) -> MediaSizePlan | None:
    """The repair a file needs, or None when its top-level boxes already end with the file.

    Raises :class:`Mp4ContainerRepairError`: ``not_mp4`` (no ``ftyp`` box first),
    ``box_truncated`` (a box other than ``mdat`` runs past the end), ``samples_missing`` (an
    audio sample lies past the end: a truncated copy whose audio is lost), ``samples_not_counted``
    (no sample table this check can account for, for example a fragmented file, or more than one
    audio track) or ``unreadable``."""

    try:
        file_size = path.stat().st_size
        with path.open("rb") as stream:
            truncated = _truncated_top_level_box(stream, file_size)
    except (OSError, struct.error) as error:
        raise Mp4ContainerRepairError(
            f"The file could not be read ({error}).", code="unreadable"
        ) from error
    if truncated is None:
        return None
    kind, offset, header, declared = truncated
    if kind != b"mdat":
        name = kind.decode("latin-1", errors="replace")
        raise Mp4ContainerRepairError(
            f"The '{name}' box runs past the end of the file; only a media-data size this "
            "repair can correct.",
            code="box_truncated",
        )
    # 0.8.63: every sample of the one audio track, each against the media data present (an
    # intact first track could hide a truncated second one, so a second track is refused).
    try:
        within = mp4_audio_samples_inside_media(path)
    except Mp4LayoutError as error:
        raise Mp4ContainerRepairError(
            f"{error} The audio cannot be confirmed complete, so the size is not corrected.",
            code="samples_not_counted",
        ) from error
    except OSError as error:
        raise Mp4ContainerRepairError(
            f"The file could not be read ({error}).", code="unreadable"
        ) from error
    if not within:
        raise Mp4ContainerRepairError(
            "An audio sample lies past the end of the file: the copy is truncated and its audio "
            "is incomplete, so a size correction cannot bring it back.",
            code="samples_missing",
        )
    corrected = file_size - offset
    if header == 8 and corrected > _SIZE_32_LIMIT:
        raise Mp4ContainerRepairError(
            "The corrected size does not fit the box's 32-bit size field.", code="size_too_large"
        )
    return MediaSizePlan(
        mdat_offset=offset,
        header_bytes=header,
        declared_bytes=declared,
        corrected_bytes=corrected,
        file_bytes=file_size,
    )


@read_slot()
def write_corrected(source: Path, staged: Path, plan: MediaSizePlan) -> None:
    """Copy ``source`` to the new file ``staged`` (never over a file) with the corrected size."""

    with source.open("rb") as reader, staged.open("xb") as writer:
        while chunk := reader.read(_COPY_CHUNK):
            writer.write(chunk)
        writer.flush()
        if writer.tell() != plan.file_bytes:
            raise Mp4ContainerRepairError(
                "The file's size changed while it was copied.", code="source_changed"
            )
        writer.seek(plan.field_offset)
        writer.write(plan.field_bytes)
        writer.flush()
        os.fsync(writer.fileno())


@read_slot()
def verify_corrected(source: Path, staged: Path, plan: MediaSizePlan) -> dict[str, Any]:
    """Check the corrected copy: the same size, every byte equal except the size field, which
    holds exactly the planned size, the top-level boxes ending exactly at the end of the file,
    and every audio sample inside it.
    Raises :class:`Mp4ContainerRepairError` (``verification_failed``) otherwise."""

    from beatneat.audio.id3_writer import ID3WriteError
    from beatneat.audio.mp4_writer import mp4_media_payload_digest

    field_start = plan.field_offset
    field_end = field_start + len(plan.field_bytes)
    changed = 0
    with source.open("rb") as left, staged.open("rb") as right:
        position = 0
        while True:
            first, second = left.read(_COPY_CHUNK), right.read(_COPY_CHUNK)
            if len(first) != len(second):
                raise Mp4ContainerRepairError(
                    "The corrected copy is not the same size.", code="verification_failed"
                )
            if not first:
                break
            # The size field's span inside this chunk (empty when the chunk does not hold it).
            start = min(max(field_start - position, 0), len(first))
            end = min(max(field_end - position, 0), len(first))
            if first[:start] != second[:start] or first[end:] != second[end:]:
                raise Mp4ContainerRepairError(
                    "Bytes outside the media-data size field differ.", code="verification_failed"
                )
            changed += sum(a != b for a, b in zip(first[start:end], second[start:end], strict=True))
            position += len(first)
    try:
        with staged.open("rb") as stream:
            # 0.8.63: the field must hold exactly the confirmed size. A zero, for one, means
            # "to the end of the file" and passes the structural checks below.
            stream.seek(field_start)
            written = stream.read(len(plan.field_bytes))
            still_truncated = _truncated_top_level_box(stream, staged.stat().st_size)
        mp4_media_payload_digest(staged)
        inside = mp4_audio_samples_inside_media(staged)
    except (OSError, struct.error, ID3WriteError, Mp4LayoutError) as error:
        raise Mp4ContainerRepairError(
            f"The corrected container does not verify ({error}).", code="verification_failed"
        ) from error
    if written != plan.field_bytes:
        raise Mp4ContainerRepairError(
            "The corrected copy's media-data size field does not hold the confirmed size.",
            code="verification_failed",
        )
    if still_truncated is not None or not inside:
        raise Mp4ContainerRepairError(
            "The corrected container still runs past the end, or an audio sample lies outside it.",
            code="verification_failed",
        )
    return {
        "bytes_changed": changed,
        "only_size_field_changed": True,
        "boxes_end_with_the_file": True,
        "samples_inside_the_file": True,
    }


def _truncated_top_level_box(
    stream: BinaryIO, file_size: int
) -> tuple[bytes, int, int, int] | None:
    """``(type, offset, header bytes, declared size)`` of the top-level box that runs past the
    end of the file, or None when the boxes end with the file. Refuses a file without ``ftyp``
    first."""

    stream.seek(0)
    head = stream.read(8)
    if len(head) < 8 or head[4:8] != b"ftyp":
        raise Mp4ContainerRepairError(
            "The file is not an MP4 container (no ftyp box first).", code="not_mp4"
        )
    position = 0
    boxes = 0
    while position + 8 <= file_size:
        boxes += 1
        if boxes > _TOP_LEVEL_LIMIT:
            raise Mp4ContainerRepairError("Too many top-level boxes.", code="unreadable")
        stream.seek(position)
        size, kind = struct.unpack(">I4s", stream.read(8))
        header = 8
        if size == 1:
            if position + 16 > file_size:
                raise Mp4ContainerRepairError(
                    "A top-level box header is cut short.", code="box_truncated"
                )
            size = struct.unpack(">Q", stream.read(8))[0]
            header = 16
        elif size == 0:
            return None  # extends to the end of the file by definition
        if size < header:
            raise Mp4ContainerRepairError(
                "A top-level box declares a size smaller than its header.", code="unreadable"
            )
        if position + size > file_size:
            return (kind, position, header, int(size))
        position += size
    if position != file_size:
        raise Mp4ContainerRepairError(
            "Stray bytes follow the last top-level box.", code="box_truncated"
        )
    return None


__all__ = [
    "MediaSizePlan",
    "Mp4ContainerRepairError",
    "plan_media_size",
    "verify_corrected",
    "write_corrected",
]
