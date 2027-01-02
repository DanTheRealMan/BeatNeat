"""The audio formats BeatNeat reads and writes natively: one registry (0.7.41).

Every stage that handles media (discovery, inspection, the integrity audit, the transactional
metadata and artwork writers, naming, the file dialogs) asks this registry about a path instead of
comparing suffixes itself. A format is identified by its filename extension; the writers and the
audit then require the container's own structure (an MPEG frame sync, ``fLaC``, ``OggS``,
``MAC ``, the ASF header GUID) before any byte is trusted, so an extension alone never grants
write authority.

MP3 and MP2 use the MPEG ID3 reader and writer. Other containers have a backend module
that provides the same operations (:class:`MediaBackend`).
"""

from __future__ import annotations

import importlib
from collections.abc import Callable
from dataclasses import dataclass
from os import PathLike
from pathlib import Path, PurePath
from typing import TYPE_CHECKING, BinaryIO, Final, Literal

if TYPE_CHECKING:
    from beatneat.audio.ape_tagged_media import ApeTaggedBackend
    from beatneat.audio.embedded_id3_media import EmbeddedID3Backend
    from beatneat.audio.id3_reader import EmbeddedArtworkPreview, InspectionResult
    from beatneat.audio.id3_writer import EmbeddedArtwork, ManagedID3Values

type TagSystem = Literal["id3", "mp4", "vorbis", "apev2", "asf", "matroska"]
type StructureSeverity = Literal["attention", "fail"]

# Sample rates the integrity audit treats as ordinary. Lossless and multichannel formats are
# commonly mastered at the high-resolution rates too.
_STANDARD_RATES: Final[frozenset[int]] = frozenset({32_000, 44_100, 48_000})
_HIGH_RESOLUTION_RATES: Final[frozenset[int]] = frozenset({88_200, 96_000, 176_400, 192_000})
_PORTABLE_ARTWORK: Final[frozenset[str]] = frozenset({"image/jpeg", "image/png"})
DSF_SAMPLE_RATES: Final = frozenset(
    base * factor for base in (44_100, 48_000) for factor in (64, 128, 256, 512)
)


@dataclass(frozen=True, slots=True)
class MediaFormat:
    """One natively supported audio container."""

    key: str
    label: str
    suffixes: tuple[str, ...]
    tag_system: TagSystem
    tag_label: str
    lossless: bool
    # Cover formats embedded as is; any other validated image is transcoded to JPEG or PNG.
    artwork_mime_types: frozenset[str]
    # Sample rates and channel counts the integrity audit treats as ordinary.
    typical_sample_rates: frozenset[int]
    max_channels: int
    # What the integrity audit checks in this container, in plain language.
    integrity_checks: str
    # The native backend module (``None``: the MPEG ID3 reader/writer).
    backend_module: str | None = None
    # The MPEG layers permitted by this format (MP3: III; MP2: II or III).
    mpeg_layers: frozenset[int] = frozenset()
    write_restriction: str | None = None

    def accepts_artwork(self, mime_type: str) -> bool:
        """Whether a validated cover of ``mime_type`` can be embedded without transcoding."""

        return mime_type in self.artwork_mime_types

    def describe(self) -> dict[str, object]:
        """A JSON-ready description for the automation interfaces and documentation."""

        writes = "verified copy-on-stage transaction (backup, Undo, recovery)"
        if self.write_restriction:
            writes += f". {self.write_restriction}"
        return {
            "key": self.key,
            "label": self.label,
            "extensions": list(self.suffixes),
            "tag_format": self.tag_label,
            "lossless": self.lossless,
            "artwork_types": sorted(self.artwork_mime_types),
            "combined_tag_and_cover_rewrite": self.key == "mp3",
            "integrity_checks": self.integrity_checks,
            "writes": writes,
        }


@dataclass(frozen=True, slots=True)
class StructureFinding:
    """One container-structure observation for the integrity audit."""

    code: str
    severity: StructureSeverity
    summary: str


@dataclass(frozen=True, slots=True)
class StructureAudit:
    """A bounded, read-only structural check of one container."""

    findings: tuple[StructureFinding, ...] = ()
    frames_confirmed: int = 0
    bytes_read: int = 0


@dataclass(frozen=True, slots=True)
class MediaBackend:
    """The read and staged-write operations of one native container.

    Every writer works on a staged copy BeatNeat controls and verifies it before returning:
    the managed tags (or the single front cover) read back exactly and the audio payload digest is
    unchanged. Failures raise ``ID3WriteError`` (the transaction services' staging error).
    """

    inspect: Callable[[str | PathLike[str]], InspectionResult]
    read_front_cover: Callable[..., EmbeddedArtworkPreview | None]
    read_compilation_flag: Callable[[str | PathLike[str]], bool]
    stage_metadata_copy: Callable[[Path, Path, ManagedID3Values], Path]
    replace_artwork_in_staged_copy: Callable[[Path, EmbeddedArtwork], Path]
    audio_payload_digest: Callable[[Path], bytes]
    # ``None``: the integrity audit checks this container itself (MP4, since 0.7.40).
    audit_structure: Callable[[BinaryIO, int], StructureAudit] | None = None
    # 0.7.48: the metadata writer's source preconditions, read-only and bounded (the container
    # signature, its structure walk and its codec, never a full payload hash). Raises
    # ``CodecMismatchError`` for another codec and ``ID3WriteError`` for a damaged structure.
    require_writable: Callable[[Path], None] | None = None
    read_embedded_id3_tag: Callable[[Path], bytes] | None = None
    embedded_id3: EmbeddedID3Backend | None = None
    ape_tagged: ApeTaggedBackend | None = None


MP3: Final = MediaFormat(
    key="mp3",
    label="MP3",
    suffixes=(".mp3",),
    tag_system="id3",
    tag_label="ID3v2",
    lossless=False,
    artwork_mime_types=frozenset({"image/jpeg", "image/png", "image/webp"}),
    typical_sample_rates=_STANDARD_RATES,
    max_channels=2,
    integrity_checks=(
        "ID3v2 bounds, MPEG Layer III frame runs at the start and end of the audio, a truncated "
        "final frame (repairable), the first frame's bitrate, and the technical details."
    ),
    mpeg_layers=frozenset({3}),
)
MP4: Final = MediaFormat(
    key="mp4",
    label="M4A/MP4",
    suffixes=(".m4a", ".mp4"),
    tag_system="mp4",
    tag_label="MP4 metadata atoms",
    lossless=False,
    artwork_mime_types=_PORTABLE_ARTWORK,
    typical_sample_rates=_STANDARD_RATES,
    max_channels=2,
    integrity_checks=(
        "The box structure and media-data payload, a truncated box, video tracks, and the "
        "technical details."
    ),
    backend_module="beatneat.audio.mp4_writer",
)
FLAC: Final = MediaFormat(
    key="flac",
    label="FLAC",
    suffixes=(".flac",),
    tag_system="vorbis",
    tag_label="Vorbis comments",
    lossless=True,
    artwork_mime_types=_PORTABLE_ARTWORK,
    typical_sample_rates=_STANDARD_RATES | _HIGH_RESOLUTION_RATES,
    max_channels=8,
    integrity_checks=(
        "The metadata block chain and STREAMINFO, the first frame's header CRC-8 at sample 0, "
        "and a final frame whose CRC-16 ends the file at the declared total sample count "
        "(a truncated copy fails), and the technical details."
    ),
    backend_module="beatneat.audio.flac_media",
)
OGG_VORBIS: Final = MediaFormat(
    key="ogg",
    label="Ogg Vorbis",
    suffixes=(".ogg",),
    tag_system="vorbis",
    tag_label="Vorbis comments",
    lossless=False,
    artwork_mime_types=_PORTABLE_ARTWORK,
    typical_sample_rates=_STANDARD_RATES | _HIGH_RESOLUTION_RATES,
    max_channels=8,
    integrity_checks=(
        "Page CRCs and the three Vorbis header packets, and a complete, CRC-valid last page "
        "marked as the end of the stream, and the technical details."
    ),
    backend_module="beatneat.audio.ogg_media",
)

OGG_OPUS: Final = MediaFormat(
    key="opus",
    label="Ogg Opus",
    suffixes=(".opus",),
    tag_system="vorbis",
    tag_label="OpusTags (Vorbis comments)",
    lossless=False,
    artwork_mime_types=_PORTABLE_ARTWORK,
    typical_sample_rates=frozenset({48_000}),
    max_channels=8,
    integrity_checks=(
        "Ogg page CRCs, OpusHead and OpusTags, and the final page and granule. "
        "A staged write verifies audio packets and the original output gain."
    ),
    backend_module="beatneat.audio.opus_media",
)

APE: Final = MediaFormat(
    key="ape",
    label="Monkey's Audio (APE)",
    suffixes=(".ape",),
    tag_system="apev2",
    tag_label="APEv2",
    lossless=True,
    artwork_mime_types=_PORTABLE_ARTWORK,
    typical_sample_rates=_STANDARD_RATES | _HIGH_RESOLUTION_RATES,
    max_channels=8,
    integrity_checks=(
        "The Monkey's Audio descriptor, header and seek table, and that the frame data the "
        "header declares fits before the APEv2 tag (a truncated copy fails), and the technical "
        "details."
    ),
    backend_module="beatneat.audio.ape_media",
)
# Many ".mp2" files in the wild are MPEG-1 Layer III streams; genuine MPEG Layer II is accepted too.
MP2: Final = MediaFormat(
    key="mp2",
    label="MP2",
    suffixes=(".mp2",),
    tag_system="id3",
    tag_label="ID3v2",
    lossless=False,
    artwork_mime_types=_PORTABLE_ARTWORK,
    typical_sample_rates=_STANDARD_RATES,
    max_channels=2,
    integrity_checks=(
        "ID3v2 bounds and MPEG Layer II or III frame runs at the start and end of the audio "
        "(a cut-short final Layer III frame is repairable; a Layer II one is noted), and the "
        "technical details."
    ),
    mpeg_layers=frozenset({2, 3}),
)
WMA: Final = MediaFormat(
    key="wma",
    label="WMA",
    suffixes=(".wma",),
    tag_system="asf",
    tag_label="ASF attributes",
    lossless=False,
    artwork_mime_types=_PORTABLE_ARTWORK,
    typical_sample_rates=_STANDARD_RATES | _HIGH_RESOLUTION_RATES,
    max_channels=8,
    integrity_checks=(
        "The ASF header objects, an audio stream, the Data Object's declared size and packet "
        "count against the bytes present (a truncated copy fails), video streams and DRM, and "
        "the technical details."
    ),
    backend_module="beatneat.audio.asf_media",
)
AIFF: Final = MediaFormat(
    key="aiff",
    label="AIFF",
    suffixes=(".aif", ".aiff", ".aifc"),
    tag_system="id3",
    tag_label="ID3v2 chunk",
    lossless=True,
    artwork_mime_types=_PORTABLE_ARTWORK,
    typical_sample_rates=_STANDARD_RATES | _HIGH_RESOLUTION_RATES,
    max_channels=8,
    integrity_checks=(
        "FORM and chunk boundaries, declared sample count and the sound extent. "
        "AIFF-C is supported for linear PCM. A staged write checks all bytes outside the ID3 chunk."
    ),
    backend_module="beatneat.audio.aiff_media",
)
WAV: Final = MediaFormat(
    key="wav",
    label="WAV",
    suffixes=(".wav", ".wave"),
    tag_system="id3",
    tag_label="ID3v2 chunk and RIFF INFO list",
    lossless=True,
    artwork_mime_types=_PORTABLE_ARTWORK,
    typical_sample_rates=_STANDARD_RATES | _HIGH_RESOLUTION_RATES,
    max_channels=64,
    integrity_checks="Verify the RIFF boundaries and complete linear PCM frames.",
    backend_module="beatneat.audio.wav_media",
    write_restriction=(
        "Linear integer PCM only. Tags and the cover go in the ID3 chunk; the title, artist, "
        "album, date, genre and track are also written to the RIFF INFO list."
    ),
)
WAVPACK: Final = MediaFormat(
    key="wavpack",
    label="WavPack",
    suffixes=(".wv",),
    tag_system="apev2",
    tag_label="APEv2",
    lossless=False,  # The same container can hold lossless or hybrid audio.
    artwork_mime_types=_PORTABLE_ARTWORK,
    typical_sample_rates=_STANDARD_RATES | _HIGH_RESOLUTION_RATES,
    max_channels=8,
    integrity_checks="Verify WavPack block boundaries, sample groups and hybrid flags.",
    backend_module="beatneat.audio.wavpack_media",
    write_restriction=(
        "Hybrid tags and covers can be written at the current path. "
        "Moves and removal can separate the audio from a .wvc correction file."
    ),
)
MUSEPACK: Final = MediaFormat(
    key="musepack",
    label="Musepack",
    suffixes=(".mpc", ".mp+"),
    tag_system="apev2",
    tag_label="APEv2",
    lossless=False,
    artwork_mime_types=_PORTABLE_ARTWORK,
    typical_sample_rates=_STANDARD_RATES | {37_800},
    max_channels=2,
    integrity_checks=(
        "Verify SV8 header checksum, packet bounds and the stream end marker; "
        "verify SV7 frame lengths, final samples and padding."
    ),
    backend_module="beatneat.audio.musepack_media",
    write_restriction="SV7 tags and covers require a verified audio boundary.",
)
DSF: Final = MediaFormat(
    key="dsf",
    label="DSF (DSD)",
    suffixes=(".dsf",),
    tag_system="id3",
    tag_label="ID3v2 trailer",
    lossless=True,
    artwork_mime_types=_PORTABLE_ARTWORK,
    typical_sample_rates=DSF_SAMPLE_RATES,
    max_channels=6,
    integrity_checks=(
        "Verify the DSF format, declared DSD samples and their complete channel blocks, "
        "plus the location of the optional ID3v2 tag. Writes preserve all DSD bytes."
    ),
    backend_module="beatneat.audio.dsf_media",
)
DFF: Final = MediaFormat(
    key="dff",
    label="DSDIFF (DSD)",
    suffixes=(".dff",),
    tag_system="id3",
    tag_label="ID3v2 chunk",
    lossless=True,
    artwork_mime_types=_PORTABLE_ARTWORK,
    typical_sample_rates=DSF_SAMPLE_RATES,
    max_channels=6,
    integrity_checks=(
        "Verify the DSDIFF chunk bounds, the format version, the sound properties and complete "
        "DSD channel bytes, plus at most one ID3 chunk. Writes preserve all DSD bytes."
    ),
    backend_module="beatneat.audio.dff_media",
    write_restriction=(
        "DST-compressed files stay read-only. The edited-master artist and title chunk is kept "
        "as it is."
    ),
)

# 0.8.62: Matroska and WebM audio, tagged by BeatNeat's own EBML writer
# (audio/matroska_media). The codec varies (Vorbis, Opus, FLAC, AAC, PCM ...), so neither is
# counted as lossless by its extension.
MATROSKA: Final = MediaFormat(
    key="matroska",
    label="Matroska audio",
    suffixes=(".mka", ".mkv"),
    tag_system="matroska",
    tag_label="Matroska tags (SimpleTags) and cover attachments",
    lossless=False,
    artwork_mime_types=_PORTABLE_ARTWORK,
    typical_sample_rates=_STANDARD_RATES | _HIGH_RESOLUTION_RATES,
    max_channels=8,
    integrity_checks=(
        "The EBML header, every top-level element's bounds (a truncated copy fails), the "
        "CRC-32 of the metadata elements, an audio track, video tracks, and the SeekHead and "
        "Cues positions."
    ),
    backend_module="beatneat.audio.matroska_media",
    write_restriction=(
        "Audio-only files: a file with a video track is read and never written. Tags go to "
        "the album (50) and track (30) levels; the cover is a cover.jpg or cover.png "
        "attachment."
    ),
)
WEBM: Final = MediaFormat(
    key="webm",
    label="WebM audio",
    suffixes=(".webm",),
    tag_system="matroska",
    tag_label="Matroska tags (SimpleTags)",
    lossless=False,
    # WebM has no attachments, so it never holds a cover.
    artwork_mime_types=frozenset(),
    typical_sample_rates=_STANDARD_RATES | _HIGH_RESOLUTION_RATES,
    max_channels=8,
    integrity_checks=(
        "The EBML header, every top-level element's bounds (a truncated copy fails), an audio "
        "track, video tracks, and the SeekHead and Cues positions."
    ),
    backend_module="beatneat.audio.matroska_media",
    write_restriction=(
        "Audio-only files. WebM has no attachments, so covers are never written to WebM files."
    ),
)

MEDIA_FORMATS: Final[tuple[MediaFormat, ...]] = (
    MP3,
    MP4,
    FLAC,
    OGG_VORBIS,
    APE,
    MP2,
    WMA,
    OGG_OPUS,
    AIFF,
    WAV,
    WAVPACK,
    MUSEPACK,
    DSF,
    DFF,
    MATROSKA,
    WEBM,
)
_BY_SUFFIX: Final[dict[str, MediaFormat]] = {
    suffix: media_format for media_format in MEDIA_FORMATS for suffix in media_format.suffixes
}
SUPPORTED_MEDIA_SUFFIXES: Final[frozenset[str]] = frozenset(_BY_SUFFIX)
# The supported extensions in registry order, for regular expressions and file dialogs.
SUPPORTED_MEDIA_EXTENSIONS: Final[tuple[str, ...]] = tuple(_BY_SUFFIX)
SUPPORTED_MEDIA_LABEL: Final[str] = (
    "MP3, M4A/MP4, FLAC, Ogg Vorbis, APE, MP2, WMA, Ogg Opus, AIFF, WAV, WavPack, Musepack, DSF, "
    "DSDIFF, Matroska or WebM audio"
)


def media_format_for_suffix(suffix: str) -> MediaFormat | None:
    """The supported format of one filename extension (``".FLAC"`` included), else None."""

    return _BY_SUFFIX.get(suffix.casefold())


def media_format_for_path(path: str | PathLike[str]) -> MediaFormat | None:
    """The supported format a path's extension names, else None."""

    return media_format_for_suffix(PurePath(path).suffix)


def media_backend(media_format: MediaFormat) -> MediaBackend:
    """The native backend of a container (its module is imported on first use)."""

    if media_format.backend_module is None:
        raise ValueError(f"{media_format.label} uses the ID3 reader and writer.")
    if media_format is OGG_OPUS:
        # A regular lazy import lets frozen desktop analysis find the new backend.
        from beatneat.audio.opus_media import BACKEND

        return BACKEND
    if media_format is AIFF:
        from beatneat.audio.aiff_media import BACKEND as aiff_backend

        return aiff_backend
    if media_format is WAV:
        from beatneat.audio.wav_media import BACKEND as wav_backend

        return wav_backend
    if media_format is WAVPACK:
        from beatneat.audio.wavpack_media import BACKEND as wavpack_backend

        return wavpack_backend
    if media_format is MUSEPACK:
        from beatneat.audio.musepack_media import BACKEND as musepack_backend

        return musepack_backend
    if media_format is DSF:
        from beatneat.audio.dsf_media import BACKEND as dsf_backend

        return dsf_backend
    if media_format is DFF:
        from beatneat.audio.dff_media import BACKEND as dff_backend

        return dff_backend
    if media_format is MATROSKA or media_format is WEBM:
        from beatneat.audio.matroska_media import BACKEND as matroska_backend

        return matroska_backend
    module = importlib.import_module(media_format.backend_module)
    backend = getattr(module, "BACKEND", None)
    if not isinstance(backend, MediaBackend):
        raise TypeError(f"{media_format.backend_module} does not provide a media backend.")
    return backend


def file_dialog_filter() -> str:
    """The Qt file-dialog filter for every supported extension, in both letter cases."""

    patterns = " ".join(f"*{suffix} *{suffix.upper()}" for suffix in SUPPORTED_MEDIA_EXTENSIONS)
    return f"Supported audio ({patterns})"
