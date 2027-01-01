"""Format-aware audio-container boundaries shared by discovery and mutation."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from os import PathLike
from pathlib import Path, PurePath
from typing import Any, BinaryIO, Final, cast

from mutagen import MutagenError
from mutagen.id3 import ID3NoHeaderError
from mutagen.mp3 import MP3 as MP3File

from beatneat.audio import read_failures
from beatneat.audio.formats import (
    AIFF,
    APE,
    DFF,
    DSF,
    FLAC,
    MATROSKA,
    MP2,
    MP3,
    MP4,
    MUSEPACK,
    OGG_OPUS,
    OGG_VORBIS,
    SUPPORTED_MEDIA_EXTENSIONS,
    SUPPORTED_MEDIA_SUFFIXES,
    WAV,
    WAVPACK,
    WMA,
    MediaFormat,
    media_backend,
    media_format_for_path,
)
from beatneat.audio.id3_reader import (
    EmbeddedArtworkPreview,
    InspectionResult,
    inspect_mp3,
    read_embedded_front_cover,
    read_id3_compilation_flag,
)
from beatneat.domain.work_folders import work_folder_id
from beatneat.media_reads import read_slot

__all__ = [
    "CONTENT_LABELS",
    "MP4_MEDIA_SUFFIXES",
    "SUPPORTED_MEDIA_SUFFIXES",
    "ContentMismatch",
    "content_mismatch",
    "inspect_media",
    "is_hidden_or_staging_name",
    "is_library_media_path",
    "is_mp4_container",
    "is_staging_media_name",
    "is_supported_media_path",
    "media_audio_payload_digest",
    "media_format_for_path",
    "read_media_compilation_flag",
    "read_media_embedded_front_cover",
    "sniff_container",
    "sniff_stream",
]

MP4_MEDIA_SUFFIXES: Final[frozenset[str]] = frozenset(MP4.suffixes)


# 0.7.29: the operation-unique copies BeatNeat stages beside a source ("{id}" is the hex
# operation or manifest ID): ".{stem}.{id}.stage.mp3" (Apply), ".{stem}.{id}.undo-stage.mp3" (tag
# Undo), ".{stem}.{id}.rename-stage.mp3" (rename), ".{id}.case-rename.mp3" (case-only rename),
# ".{id}.frame-repair.mp3" and ".{pid}-{ns}.frame-restore.mp3" (truncated-frame repair; 0.8.64:
# ".{id}-undo.frame-restore.mp3" and ".{id}-put-back.frame-restore.mp3"). Every one starts with "."
# as written; the pattern also recognizes one whose dot was lost. 0.7.41: every supported extension
# (the staged copy keeps the source's extension).
_STAGING_MEDIA_NAME = re.compile(
    r"(?:^|\.)(?:[0-9a-f]{16,64}\.(?:stage|undo-stage|rename-stage|case-rename|frame-repair)"
    r"|(?:\d+-\d+|[0-9a-f]{16,64}-(?:undo|put-back))\.frame-restore)\.(?:"
    + "|".join(re.escape(suffix[1:]) for suffix in SUPPORTED_MEDIA_EXTENSIONS)
    + r")\Z",
    re.IGNORECASE,
)


def is_supported_media_path(path: str | PathLike[str]) -> bool:
    """Return whether a path has a natively supported audio-container suffix."""

    return Path(path).suffix.casefold() in SUPPORTED_MEDIA_SUFFIXES


def is_staging_media_name(name: str) -> bool:
    """Whether BeatNeat gave this name to its own work copy of a song."""

    return _STAGING_MEDIA_NAME.search(name) is not None


def is_hidden_or_staging_name(name: str) -> bool:
    """Whether a file or folder name is never a library track (0.7.29).

    A name that starts with "." is hidden on the QNAP NAS (Linux, shared over SMB) and to Plex,
    which runs there, and every staging or temporary copy BeatNeat writes beside media starts
    with "." too. Example: a library scan inventoried ".Michael Schenker Group - Into the Arena.
    f8b450b7b3e04b06b76a7df8f8232688.undo-stage.mp3", the copy an unpromoted tag Undo had left,
    as a track. Also true for the tool's staging names (``_STAGING_MEDIA_NAME``) without their
    leading dot.
    """

    return name.startswith(".") or is_staging_media_name(name)


def is_library_media_path(path: str | PathLike[str]) -> bool:
    """A supported media file a library scan inventories: not hidden, not a staging copy."""

    name = Path(path).name
    return is_supported_media_path(name) and not is_hidden_or_staging_name(name)


def is_library_directory_name(name: str, *, include_hidden: bool = False) -> bool:
    """Eligible directory names. Staging names stay excluded from automatic traversal, and so do
    the hidden folders in which BeatNeat works (0.9.12)."""

    if work_folder_id(name) is not None:
        return False
    return (include_hidden or not name.startswith(".")) and not _STAGING_MEDIA_NAME.search(name)


def is_mp4_container(path: str | PathLike[str]) -> bool:
    """Identify an ISO-BMFF container from its first bounded box header."""

    try:
        with Path(path).open("rb") as stream:
            header = stream.read(12)
    except OSError:
        return False
    return len(header) >= 12 and header[4:8] == b"ftyp"


# -- what the bytes are, whatever the name says (0.7.90 part B) ------------------------------

# The containers a file's first bytes name, the format BeatNeat reads them with (``None``: no
# backend) and the extension their content needs.
CONTENT_LABELS: Final[dict[str, str]] = {
    "mp4": "MP4 (AAC or ALAC) audio",
    "flac": "a FLAC stream",
    "ogg": "an Ogg stream",
    "opus": "Ogg Opus audio",
    "asf": "an ASF (WMA) container",
    "ape": "Monkey's Audio",
    "aiff": "AIFF",
    "wavpack": "a WavPack stream",
    "musepack": "a Musepack stream",
    "dsf": "a DSF (DSD) file",
    "dff": "a DSDIFF (DSD) file",
    # 0.8.62: an EBML file whose DocType is matroska or webm (one family: a WebM file is a
    # Matroska file with fewer elements).
    "matroska": "a Matroska or WebM file",
    "wav": "a RIFF WAVE file",
    "aac_adts": "raw AAC (ADTS) audio",
    "mpeg": "MPEG audio",
    # 0.7.97 part B (ruling dj): Layer II under an .mp3 name.
    "mpeg_layer_2": "MPEG Layer II audio",
}
_CONTENT_FORMATS: Final[dict[str, MediaFormat]] = {
    "mp4": MP4,
    "flac": FLAC,
    "ogg": OGG_VORBIS,
    "opus": OGG_OPUS,
    "asf": WMA,
    "ape": APE,
    "aiff": AIFF,
    "wav": WAV,
    "wavpack": WAVPACK,
    "musepack": MUSEPACK,
    "dsf": DSF,
    "dff": DFF,
    "matroska": MATROSKA,
}
# The formats one content kind covers (a Matroska name holding WebM, or the reverse, is no
# mismatch).
_CONTENT_FAMILIES: Final[dict[str, frozenset[str]]] = {"matroska": frozenset({"matroska", "webm"})}
_CONTENT_SUFFIXES: Final[dict[str, str]] = {
    "mp4": ".m4a",
    "flac": ".flac",
    "ogg": ".ogg",
    "opus": ".opus",
    "asf": ".wma",
    "ape": ".ape",
    "aiff": ".aiff",
    "wavpack": ".wv",
    "musepack": ".mpc",
    "dsf": ".dsf",
    "dff": ".dff",
    "matroska": ".mka",
    "wav": ".wav",
    "aac_adts": ".aac",
    "mpeg": ".mp3",
    "mpeg_layer_2": ".mp2",
}
_ASF_GUID: Final = bytes.fromhex("3026b2758e66cf11a6d900aa0062ce6c")
_SNIFF_BYTES: Final = 4_096


def _signature(head: bytes) -> str | None:
    if len(head) >= 12 and head[4:8] == b"ftyp":
        return "mp4"
    if head.startswith(b"fLaC"):
        return "flac"
    if head.startswith(b"OggS"):
        if len(head) > 27 and head[4] == 0 and head[5] & 2 and head[26]:
            body = 27 + head[26]
            if head[27] >= 19 and head[body : body + 8] == b"OpusHead":
                return "opus"
        return "ogg"
    if head.startswith(_ASF_GUID):
        return "asf"
    if head.startswith(b"MAC "):
        return "ape"
    if head.startswith(b"FORM") and head[8:12] in {b"AIFF", b"AIFC"}:
        return "aiff"
    if head.startswith(b"wvpk"):
        return "wavpack"
    if head.startswith((b"MPCK", b"MP+")):
        return "musepack"
    if head.startswith(b"DSD "):
        return "dsf"
    if head.startswith(b"FRM8") and head[12:16] == b"DSD ":
        return "dff"
    if head.startswith(b"RIFF") and head[8:12] == b"WAVE":
        return "wav"
    if head.startswith(b"\x1aE\xdf\xa3") and _ebml_doc_type(head) in {"matroska", "webm"}:
        return "matroska"
    if len(head) >= 2 and head[0] == 0xFF and head[1] & 0xF0 == 0xF0 and head[1] & 0x06 == 0:
        return "aac_adts"
    if len(head) >= 2 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0 and head[1] & 0x06:
        # 0.7.97 part B (ruling dj): MPEG Layer II, confirmed by a second frame
        # header right after the first within the bytes read, is told apart; any other MPEG
        # audio (or a Layer II frame the window cuts) stays "mpeg".
        return "mpeg_layer_2" if _confirmed_layer_ii(head) else "mpeg"
    return None


def _ebml_doc_type(head: bytes) -> str | None:
    """The DocType of the EBML header at the start of ``head`` (0.8.62), else None."""

    from beatneat.audio import ebml

    try:
        header = ebml.read_header(head, 0)
        if header.size is None or header.end > len(head):
            return None
        for child in ebml.children(head, header.data_start, header.end, limit=64):
            if child.id == 0x4282:
                return ebml.decode_text(head[child.data_start : child.end])[0]
    except ebml.EbmlError:
        return None
    return "matroska"


def _confirmed_layer_ii(head: bytes) -> bool:
    from beatneat.audio.mp2_conversion import frame_header

    first = frame_header(head, 0)
    if first is None or first[0].layer != 2:
        return False
    second = frame_header(head, first[1])
    return second is not None and second[0].layer == 2


def sniff_stream(stream: BinaryIO, *, window: int = _SNIFF_BYTES) -> tuple[str | None, int]:
    """``sniff_container`` of an open binary stream positioned at the file's start: the
    container and the bytes read (two reads of ``window`` at most; the stream is left wherever
    the reads end)."""

    head = stream.read(window)
    read = len(head)
    if (
        head.startswith(b"ID3")
        and len(head) >= 10
        and not any(value & 0x80 for value in head[6:10])
    ):
        size = (head[6] << 21) | (head[7] << 14) | (head[8] << 7) | head[9]
        stream.seek(10 + size + (10 if head[5] & 0x10 else 0))
        after = stream.read(window)
        # Padding a tagger left after the tag is no audio.
        return _signature(after.lstrip(b"\x00")), read + len(after)
    return _signature(head), read


def sniff_container(path: str | PathLike[str]) -> str | None:
    """What the first bytes of a file are (0.7.90 part B): ``mp4``, ``flac``, ``ogg``, ``asf``,
    ``ape``, ``wav``, ``aac_adts`` or ``mpeg`` (a leading ID3v2 tag skipped), ``None`` when
    they name nothing known or the file cannot be read. Bounded: at most two 4 KiB reads."""

    try:
        return read_container(path)
    except OSError:
        return None


def read_container(path: str | PathLike[str]) -> str | None:
    """As ``sniff_container``, but a file that is not there, or that cannot be read (its drive is
    away, another program holds it), raises ``OSError`` (0.9.9): nothing is known of it."""

    with Path(path).open("rb") as stream:
        return sniff_stream(stream)[0]


@dataclass(frozen=True, slots=True)
class ContentMismatch:
    """A file whose bytes are another container than its extension names (0.7.90 part B)."""

    extension_format: str
    content: str
    suggested_suffix: str
    readable_as: MediaFormat | None

    @property
    def content_label(self) -> str:
        return CONTENT_LABELS.get(self.content, self.content)

    def suggested_path(self, path: str | PathLike[str]) -> PurePath:
        source = PurePath(path)
        return source.with_name(source.stem + self.suggested_suffix)

    def message(self, path: str | PathLike[str]) -> str:
        source = PurePath(path)
        named = source.suffix or "(no extension)"
        if self.content == "mpeg_layer_2":
            # 0.7.97 part B, ruling dj.
            return (
                f"The file holds MPEG Layer II audio under a {named} name. BeatNeat can "
                f"read its tags. Preview converting it to MP3 or renaming it to .mp2 "
                f"according to your MPEG Layer II setting. Conversion keeps the tags and "
                f"cover and sends the original to managed recovery."
            )
        writable = (
            f"rename it to {self.suggested_suffix} (the extension of its content) and rescan "
            "it; BeatNeat then reads and writes it as "
            f"{self.readable_as.label}."
            if self.readable_as is not None
            else f"convert it, or rename it to {self.suggested_suffix} outside the Library."
        )
        return (
            f"The file holds {self.content_label} under a {named} name: BeatNeat reads its "
            f"tags but never writes it as {self.extension_format.upper()}; {writable}"
        )

    def document(self, path: str | PathLike[str]) -> dict[str, object]:
        suggested = self.suggested_path(path)
        return {
            "extension_format": self.extension_format,
            "content": self.content,
            "content_label": self.content_label,
            "readable_as": None if self.readable_as is None else self.readable_as.key,
            "suggested_suffix": self.suggested_suffix,
            "suggested_path": str(suggested),
            "message": self.message(path),
        }


def content_mismatch(
    path: str | PathLike[str], *, content: str | None = None
) -> ContentMismatch | None:
    """The container a supported file's bytes hold when it is not the one its extension names
    (0.7.90 part B: six files in one incoming folder were MP4/AAC under .mp3 names), else
    ``None``. MPEG audio counts for both .mp3 and .mp2; unknown bytes claim nothing.
    ``content`` is a ``sniff_container`` result already read."""

    media_format = media_format_for_path(path)
    if media_format is None:
        return None
    found = sniff_container(path) if content is None else content
    if found is None:
        return None
    if found in {"mpeg", "mpeg_layer_2"}:
        if media_format.mpeg_layers:
            # 0.7.97 part B (ruling dj; Marty Stuart 104082): MPEG Layer II audio
            # under an .mp3 name is MPEG audio too, but no MP3 writer takes it (the sniff's first
            # two frame headers; .mp2 names may hold Layer II or III).
            if found == "mpeg_layer_2" and media_format is MP3:
                return ContentMismatch(
                    extension_format=MP3.key,
                    content="mpeg_layer_2",
                    suggested_suffix=MP2.suffixes[0],
                    readable_as=MP2,
                )
            return None
    elif _CONTENT_FORMATS.get(found) is media_format or media_format.key in _CONTENT_FAMILIES.get(
        found, frozenset()
    ):
        return None
    return ContentMismatch(
        extension_format=media_format.key,
        content=found,
        suggested_suffix=_CONTENT_SUFFIXES.get(found, media_format.suffixes[0]),
        readable_as=_CONTENT_FORMATS.get(found),
    )


def _backend_format(path: str | PathLike[str]) -> MediaFormat | None:
    """The registry format of a path with a native container backend."""

    media_format = media_format_for_path(path)
    if media_format is None or media_format.backend_module is None:
        return None
    return media_format


def inspect_media(path: str | PathLike[str], *, keep_front_cover: bool = False) -> InspectionResult:
    """Inspect one supported media file without modifying it.

    ``keep_front_cover`` (0.8.14) keeps an ID3 tag's front cover on the result (a scan
    records its cover facts from it); other tag formats keep none.

    MP3 and MP2 (and any other extension, as before 0.7.41) use the ID3 reader; every other
    format its registry backend.

    0.7.90 (part B): an MP3 or MP2 name whose bytes are another container BeatNeat reads
    (MP4/AAC, FLAC, Ogg Vorbis, WMA, APE: ``content_mismatch``) is read with that container's
    backend, so its own tags and length are inventoried instead of "no ID3 tag". Writing it
    stays refused (the ID3 writer never writes another container) until it is renamed.
    """

    media_format = _backend_format(path)
    if media_format is None:
        result = inspect_mp3(path, keep_front_cover=keep_front_cover)
        if media_format_for_path(path) is None or (
            result.status not in {"no_id3", "error"} and result.technical.duration_seconds
        ):
            return result
        # Only a file the ID3 reader found no MPEG audio in is sniffed (an ordinary MP3 costs
        # no extra read during a scan).
        mismatch = content_mismatch(path)
        if mismatch is None or mismatch.readable_as is None:
            return result
        try:
            found = media_backend(mismatch.readable_as).inspect(path)
        except Exception:  # an unreadable container: the ID3 reader's verdict stands
            return result
        return replace(found, content_format=mismatch.content)
    return media_backend(media_format).inspect(path)


def read_media_embedded_front_cover(
    path: str | PathLike[str], *, maximum_bytes: int = 25_000_000
) -> EmbeddedArtworkPreview | None:
    """Read a bounded front cover from the file's own tag format."""

    media_format = _backend_format(path)
    try:
        if media_format is not None:
            return media_backend(media_format).read_front_cover(path, maximum_bytes=maximum_bytes)
        return read_embedded_front_cover(path, maximum_bytes=maximum_bytes)
    except ID3NoHeaderError as error:
        # A missing tag says nothing about whether these bytes are audio. Only a
        # readable MPEG file qualifies as a song with room for its first cover.
        if Path(path).stat().st_size == 0:
            raise OSError("The file is empty.") from error
        if media_format is not None or content_mismatch(path) is not None:
            raise  # Cover facts read a mislabeled container with its own reader.
        try:
            cast("Any", MP3File)(path)
        except MutagenError as missing_audio:
            if (failure := read_failures.io_error(missing_audio)) is not None:
                raise OSError("The file could not be read.") from failure
            # Preserve the no-tag result for cover facts, without offering a write.
            raise error from missing_audio
        return None
    except MutagenError as error:
        if (failure := read_failures.io_error(error)) is not None:
            raise OSError("The file could not be read.") from failure
        raise ValueError("The audio or its tags could not be read.") from error


def read_media_compilation_flag(path: str | PathLike[str]) -> bool | None:
    """Read the compilation flag (ID3 TCMP, MP4 cpil, Vorbis/APE COMPILATION, WMA
    WM/IsCompilation) read-only; ``None`` when unreadable."""

    try:
        media_format = _backend_format(path)
        if media_format is None:
            return read_id3_compilation_flag(path)
        return media_backend(media_format).read_compilation_flag(path)
    except (MutagenError, OSError, TypeError, ValueError):
        return None


@read_slot()
def media_audio_payload_digest(path: Path) -> bytes:
    """A digest of the audio a file carries with every tag excluded (0.7.41).

    Two files of the same format with equal digests carry the same audio bytes. Raises
    ``ID3WriteError`` (or ``OSError``) when the container cannot be verified.
    """

    media_format = _backend_format(path)
    if media_format is None:
        from beatneat.audio.id3_writer import mp3_audio_payload_digest

        return mp3_audio_payload_digest(path)
    return media_backend(media_format).audio_payload_digest(path)
