"""Read-only normalization for the ID3 slice used by BeatNeat."""

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from os import PathLike
from typing import Any, cast

from mutagen import MutagenError
from mutagen.id3 import ID3, ID3NoHeaderError
from mutagen.mp3 import MP3, BitrateMode

from beatneat.audio import read_failures
from beatneat.audio.classical_tags import id3_work_frames
from beatneat.audio.mpeg_duration import measure_mpeg_duration
from beatneat.domain.genre_values import split_genre_values
from beatneat.domain.metadata import normalize_position


@dataclass(frozen=True, slots=True)
class ID3Metadata:
    """Core ID3 fields normalized into immutable application data."""

    title: str | None
    artists: tuple[str, ...]
    album_artist: str | None
    album: str | None
    track_number: int | None
    track_total: int | None
    disc_number: int | None
    disc_total: int | None
    year: int | None = None
    date: str | None = None
    genre: str | None = None
    artwork_count: int = 0
    composer: str | None = None
    producer: str | None = None
    publisher: str | None = None
    # 0.8.36 part LM: every genre the file holds, in order (``domain/genre_values``: the
    # container's values, each split at ";" and NUL); ``genre`` stays the first stored value.
    genres: tuple[str, ...] = ()
    work: str | None = None
    movement_name: str | None = None
    movement_number: str | None = None

    def __post_init__(self) -> None:
        # Some encoders store the same credit in more than one tag. Keep distinct
        # spellings and their order across all containers, without changing raw tags.
        if len(self.artists) > 1:
            object.__setattr__(self, "artists", tuple(dict.fromkeys(self.artists)))


@dataclass(frozen=True, slots=True)
class TechnicalMetadata:
    """Read-only technical MP3 details when Mutagen can parse audio frames."""

    duration_seconds: float | None
    bitrate: int | None
    sample_rate: int | None
    channels: int | None
    # 0.7.85: the header reader's (Mutagen's) length when it was an estimate and
    # ``duration_seconds`` is the stream's counted length instead (a variable-bitrate MP3
    # without a Xing/VBRI header, a bogus leading frame, a header whose byte count is not the
    # stream's: ``audio/mpeg_duration``); None when the header length stands.
    header_duration_seconds: float | None = None


@dataclass(frozen=True, slots=True)
class InspectionResult:
    """Complete read-only inspection outcome for one file."""

    status: str
    metadata: ID3Metadata
    technical: TechnicalMetadata
    error_message: str | None = None
    # 0.7.90 (part B): the container the bytes hold when it is not the one the extension names
    # (``media.content_mismatch``: "mp4" for MP4/AAC under an .mp3 name); not persisted.
    content_format: str | None = None
    # 0.8.14: with ``keep_front_cover`` the front cover the tag holds (the same picture
    # ``read_embedded_front_cover`` returns), so a scan records its cover facts without reading
    # the file again; ``front_cover_refused`` when the tag has a picture that reader refuses.
    # Transient: never persisted, never compared.
    front_cover: "EmbeddedArtworkPreview | None" = field(default=None, compare=False, repr=False)
    front_cover_refused: bool = field(default=False, compare=False, repr=False)
    playlist_audio_fields: dict[str, float | str | bool | None] | None = field(
        default=None, compare=False, repr=False
    )

    custom_tag_values: dict[str, tuple[str, ...]] = field(
        default_factory=dict, compare=False, repr=False
    )
    custom_tag_identity: tuple[int, int] | None = field(default=None, compare=False, repr=False)
    # 0.9.7: an embedded ID3 chunk's BPM, key and mood texts (``musical_tags.read_musical_tags``
    # of the tag the inspection read: WAV, AIFF, DSF, DFF), so the scan's playlist facts need no
    # second open. None for the other formats. Transient: never persisted, never compared.
    musical_tag_values: dict[str, tuple[str, ...]] | None = field(
        default=None, compare=False, repr=False
    )
    # 0.8.64: every read the inspection needed finished without an I/O error (the tag read and
    # the technical reads), so what it says is about the file. Only the MP3 reader says so; a
    # tag it refuses (a format error) skips the technical read, so that is not complete either.
    # Transient: never persisted, never compared.
    reads_complete: bool = field(default=False, compare=False, repr=False)

    def to_record(self) -> dict[str, Any]:
        """Return a flat mapping suitable for inventory persistence."""
        artist = "; ".join(self.metadata.artists) if self.metadata.artists else None
        return {
            "status": self.status,
            "error_message": self.error_message,
            "title": self.metadata.title,
            "artist": artist,
            "album_artist": self.metadata.album_artist,
            "album": self.metadata.album,
            "track_number": self.metadata.track_number,
            "track_total": self.metadata.track_total,
            "disc_number": self.metadata.disc_number,
            "disc_total": self.metadata.disc_total,
            "year": self.metadata.year,
            "date": self.metadata.date,
            "genre": self.metadata.genre,
            "genres": list(self.metadata.genres),
            "composer": self.metadata.composer,
            "producer": self.metadata.producer,
            "publisher": self.metadata.publisher,
            "artwork_count": self.metadata.artwork_count,
            "duration_seconds": self.technical.duration_seconds,
            "header_duration_seconds": self.technical.header_duration_seconds,
            "bitrate": self.technical.bitrate,
            "sample_rate": self.technical.sample_rate,
            "channels": self.technical.channels,
            **(
                {"playlist_audio_fields": self.playlist_audio_fields}
                if self.playlist_audio_fields is not None
                else {}
            ),
        }


@dataclass(frozen=True, slots=True)
class EmbeddedArtworkPreview:
    """One bounded embedded image suitable for a read-only current-art preview."""

    data: bytes
    mime_type: str
    description: str


class EmbeddedPictureRefused(ValueError):
    """The tag holds a picture that is not previewed: empty, over the size limit, or of a type
    its bytes contradict. Callers tell it from an unreadable tag by this kind, never by the
    wording."""


# 0.7.27: non-standard spellings of image/jpeg that taggers write in APIC frames, compared after
# ``casefold``. Files with an "image/jpg" frame over JPEG bytes (FF D8) could not be read
# ("Embedded artwork type does not match its image signature"), so a group selection held them
# (example: Elton John "Step into Christmas"). A declared type that names another format
# (image/png over JPEG bytes) is still refused.
_IMAGE_MIME_ALIASES = {"image/jpg": "image/jpeg", "image/pjpeg": "image/jpeg"}

EMPTY_ID3_METADATA = ID3Metadata(
    title=None,
    artists=(),
    album_artist=None,
    album=None,
    track_number=None,
    track_total=None,
    disc_number=None,
    disc_total=None,
)
EMPTY_TECHNICAL_METADATA = TechnicalMetadata(
    duration_seconds=None,
    bitrate=None,
    sample_rate=None,
    channels=None,
)


def read_id3_metadata(path: str | PathLike[str]) -> ID3Metadata:
    """Read core ID3 frames from ``path`` without modifying the file."""
    id3_factory = cast("Any", ID3)
    return _metadata_from_tags(id3_factory(path))


def metadata_from_id3_tags(tags: Any) -> ID3Metadata:
    """The metadata the reader reports for loaded ID3 tags."""

    return _metadata_from_tags(tags)


def _metadata_from_tags(tags: Any) -> ID3Metadata:
    """The core frames of loaded ID3 tags."""

    track_number, track_total = _split_position(_text(tags, "TRCK"))
    disc_number, disc_total = _split_position(_text(tags, "TPOS"))

    return ID3Metadata(
        title=_text(tags, "TIT2"),
        artists=_texts(tags, "TPE1"),
        album_artist=_text(tags, "TPE2"),
        album=_text(tags, "TALB"),
        track_number=track_number,
        track_total=track_total,
        disc_number=disc_number,
        disc_total=disc_total,
        year=_year(tags),
        date=_text(tags, "TDRC") or _text(tags, "TYER"),
        genre=_text(tags, "TCON"),
        genres=split_genre_values(_texts(tags, "TCON")),
        artwork_count=len(tags.getall("APIC")),
        composer=_text(tags, "TCOM"),
        producer=_involved_people(tags, "producer"),
        publisher=_text(tags, "TPUB"),
        work=next(
            (value for item in id3_work_frames(tags) if (value := _text(tags, item.HashKey))), None
        ),
        movement_name=_text(tags, "MVNM"),
        movement_number=(_text(tags, "MVIN") or "").partition("/")[0] or None,
    )


def read_id3_compilation_flag(path: str | PathLike[str]) -> bool:
    """Return the iTunes compilation flag (TCMP, or a TXXX "COMPILATION") without writing.

    A file without an ID3 tag is not flagged; other read failures raise.
    """

    id3_factory = cast("Any", ID3)
    try:
        tags = id3_factory(path)
    except ID3NoHeaderError:
        return False
    return compilation_flag(tags)


def compilation_flag(tags: Any) -> bool:
    """Read the compilation flag from loaded ID3 frames."""

    values = list(_texts(tags, "TCMP"))
    values.extend(
        str(text).strip()
        for frame in tags.getall("TXXX")
        if str(getattr(frame, "desc", "")).strip().casefold() == "compilation"
        for text in getattr(frame, "text", ())
    )
    return any(value.strip().casefold() in {"1", "true", "yes"} for value in values)


def read_embedded_front_cover(
    path: str | PathLike[str], *, maximum_bytes: int = 25_000_000
) -> EmbeddedArtworkPreview | None:
    """Return the preferred embedded cover without modifying the source file.

    Front-cover APIC frames are preferred. A bounded first image is used only when the tag has
    artwork but does not identify a front cover. Unsupported or signature-mismatched image data
    is rejected before it reaches the UI decoder.
    """

    if maximum_bytes < 1 or maximum_bytes > 25_000_000:
        raise ValueError("Embedded artwork limit must be between 1 byte and 25 MB.")
    id3_factory = cast("Any", ID3)
    return _front_cover_from_tags(id3_factory(path), maximum_bytes=maximum_bytes)


def _front_cover_from_tags(tags: Any, *, maximum_bytes: int) -> EmbeddedArtworkPreview | None:
    """The preferred cover of loaded ID3 tags (see ``read_embedded_front_cover``)."""

    images = tuple(tags.getall("APIC"))
    if not images:
        return None
    image = next((frame for frame in images if int(frame.type) == 3), images[0])
    data = bytes(image.data)
    if not data or len(data) > maximum_bytes:
        raise EmbeddedPictureRefused(
            "Embedded artwork is empty or exceeds the 25 MB preview limit."
        )
    mime_type = str(image.mime).strip().casefold()
    # 0.7.27: a tagger's alias of image/jpeg is image/jpeg, and the cover is reported (and so
    # re-embedded) as image/jpeg.
    mime_type = _IMAGE_MIME_ALIASES.get(mime_type, mime_type)
    expected_type = _image_type_from_signature(data)
    if mime_type not in {"image/jpeg", "image/png", "image/webp"} or mime_type != expected_type:
        raise EmbeddedPictureRefused("Embedded artwork type does not match its image signature.")
    return EmbeddedArtworkPreview(
        data=data,
        mime_type=mime_type,
        description=str(image.desc).strip() or "Embedded cover",
    )


def _involved_people(tags: Any, role: str) -> str | None:
    return involved_people_text(
        (frame for frame_id in ("TIPL", "IPLS") for frame in tags.getall(frame_id)), role
    )


def involved_people_text(frames: Iterable[Any], role: str) -> str | None:
    """Every distinct person of ``role`` in involved-people frames, joined with "; " (0.7.51).

    The value the reader reports for the producer; the writer compares a managed producer with
    it to leave an unchanged list exactly as the file has it.
    """

    values: list[str] = []
    for frame in frames:
        for credit_role, person in getattr(frame, "people", ()):
            if str(credit_role).strip().casefold() == role.casefold():
                clean = str(person).strip()
                if clean and clean not in values:
                    values.append(clean)
    return "; ".join(values) or None


def frame_text(tags: Any, frame_id: str) -> str | None:
    """The first non-blank text value of a frame, as the reader reports it (0.7.51)."""

    return _text(tags, frame_id)


def inspect_mp3(path: str | PathLike[str], *, keep_front_cover: bool = False) -> InspectionResult:
    """Inspect a file without writing tags, audio, sidecars, fingerprints, or uploads.

    ``keep_front_cover`` (0.8.14: a scan recording cover facts) keeps the front cover
    the loaded tag holds on the result; nothing more is read."""
    from beatneat.audio.tag_editor import read_native_custom_text

    front_cover: EmbeddedArtworkPreview | None = None
    custom_tags: dict[str, tuple[str, ...]] = {}
    refused = False
    with read_failures.recording() as failures:
        try:
            id3_factory = cast("Any", ID3)
            tags = id3_factory(path)
            metadata = _metadata_from_tags(tags)
            custom_tags = read_native_custom_text("id3", tags)
            status = "ok"
            error_message = None
            if keep_front_cover:
                try:
                    front_cover = _front_cover_from_tags(tags, maximum_bytes=25_000_000)
                except ValueError:
                    refused = True
        except ID3NoHeaderError:
            tags = None
            metadata = EMPTY_ID3_METADATA
            status = "no_id3"
            error_message = None
        except (MutagenError, OSError, ValueError) as exc:
            return InspectionResult(
                status="error",
                metadata=EMPTY_ID3_METADATA,
                technical=EMPTY_TECHNICAL_METADATA,
                error_message=str(exc) or exc.__class__.__name__,
            )
        technical = _read_technical_metadata(path, tags)

    return InspectionResult(
        status=status,
        metadata=metadata,
        technical=technical,
        error_message=error_message,
        front_cover=front_cover,
        front_cover_refused=refused,
        custom_tag_values=custom_tags,
        reads_complete=not failures,
    )


def _text(tags: Any, frame_id: str) -> str | None:
    """Return the first non-empty text value for a frame."""
    values = _texts(tags, frame_id)
    if not values:
        return None
    return values[0]


def _image_type_from_signature(data: bytes) -> str | None:
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(data) >= 12 and data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def _texts(tags: Any, frame_id: str) -> tuple[str, ...]:
    """Return stripped text values for a frame, omitting blanks."""
    frame = tags.get(frame_id)
    if frame is None:
        return ()

    return tuple(value for value in (str(item).strip() for item in frame.text) if value)


def _split_position(value: str | None) -> tuple[int | None, int | None]:
    """Parse ID3 position strings such as ``3/12`` into number and total."""
    if value is None:
        return None, None

    number_text, separator, total_text = value.partition("/")
    number = _to_int(number_text)
    if number is None:
        return None, None
    return normalize_position(number, _to_int(total_text) if separator else None)


def _to_int(value: str) -> int | None:
    """Convert a stripped decimal ID3 component to an integer when present."""
    value = value.strip()
    if not value:
        return None
    if not value.isdecimal():
        return None
    return int(value)


def _year(tags: Any) -> int | None:
    """Extract the leading year from ID3 date frames when present."""
    date = _text(tags, "TDRC") or _text(tags, "TYER")
    if date is None:
        return None
    match = re.match(r"\d{4}", date)
    return int(match.group(0)) if match else None


def _read_technical_metadata(path: str | PathLike[str], tags: ID3 | None) -> TechnicalMetadata:
    """Best-effort technical details; tag-only fixtures may not contain audio frames."""
    try:
        mp3_factory = cast("Any", MP3)
        # Mutagen needs the tag size to locate the audio. Give it the same tag (or
        # the same absence of one) without decoding every picture and text value again.
        audio = mp3_factory(path, ID3=lambda _stream: tags)
    except (MutagenError, OSError) as error:
        read_failures.note(error)  # 0.8.64: an I/O error is no verdict on the file
        return EMPTY_TECHNICAL_METADATA
    info = audio.info
    if info is None:
        return EMPTY_TECHNICAL_METADATA
    duration = float(info.length) if info.length is not None else None
    bitrate = int(info.bitrate) if info.bitrate is not None else None
    if (bitrate is None or bitrate <= 0) and duration is not None and duration > 0:
        # 0.7.58: a Xing/Info header whose byte count is present but 0 makes Mutagen report a
        # bit rate of 0 (it divides the declared bytes, less the first frame, by the frame
        # count's playing time). Such files usually decode completely. The rate
        # is then the audio's own: its bytes, from the first frame to the trailing tags, over
        # the length the header's frame count gives.
        bitrate = _audio_bytes_bitrate(path, getattr(info, "frame_offset", None), duration)
    header_duration: float | None = None
    measured = measure_mpeg_duration(
        path,
        header_seconds=duration,
        header_bitrate=bitrate,
        frame_offset=getattr(info, "frame_offset", None),
        has_vbr_header=getattr(info, "bitrate_mode", BitrateMode.UNKNOWN) != BitrateMode.UNKNOWN,
    )
    if (
        measured is not None
        and duration is not None
        and (abs(measured.seconds - duration) >= MEASURED_DURATION_MINIMUM_DIFFERENCE)
    ):
        # 0.7.85: the header length was an estimate; the stream's frames are its length.
        header_duration = duration
        duration = measured.seconds
        bitrate = measured.bitrate or bitrate
    return TechnicalMetadata(
        duration_seconds=duration,
        bitrate=bitrate,
        sample_rate=int(info.sample_rate) if info.sample_rate is not None else None,
        channels=int(info.channels) if info.channels is not None else None,
        header_duration_seconds=header_duration,
    )


# 0.7.85: a counted length within this many seconds of the header's replaces nothing (encoder
# delay, padding and the info frame are a fraction of a second).
MEASURED_DURATION_MINIMUM_DIFFERENCE = 0.5


_ID3V1_SIZE = 128
_APE_FOOTER_SIZE = 32


def _audio_bytes_bitrate(
    path: str | PathLike[str], frame_offset: object, duration: float
) -> int | None:
    """Average bit rate of the MPEG audio: first frame to the trailing tags, over ``duration``.

    The end excludes an ID3v1 trailer (``TAG``) and an APEv2 tag before it (``APETAGEX`` footer,
    its declared size and optional header). ``None`` when the audio cannot be bounded.
    """

    if not isinstance(frame_offset, int) or frame_offset < 0 or duration <= 0:
        return None
    try:
        with open(path, "rb") as stream:
            end = stream.seek(0, 2)
            tail_size = min(end, _ID3V1_SIZE + _APE_FOOTER_SIZE)
            stream.seek(end - tail_size)
            tail = stream.read(tail_size)
    except OSError as error:
        read_failures.note(error)
        return None
    if len(tail) >= _ID3V1_SIZE and tail[-_ID3V1_SIZE : -_ID3V1_SIZE + 3] == b"TAG":
        end -= _ID3V1_SIZE
        tail = tail[:-_ID3V1_SIZE]
    if len(tail) >= _APE_FOOTER_SIZE and tail[-_APE_FOOTER_SIZE : -_APE_FOOTER_SIZE + 8] == (
        b"APETAGEX"
    ):
        footer = tail[-_APE_FOOTER_SIZE:]
        size = int.from_bytes(footer[12:16], "little")
        flags = int.from_bytes(footer[20:24], "little")
        total = size + (_APE_FOOTER_SIZE if flags & (1 << 31) else 0)
        if _APE_FOOTER_SIZE <= total <= end - frame_offset:
            end -= total
    audio_bytes = end - frame_offset
    if audio_bytes <= 0:
        return None
    return max(1, round(audio_bytes * 8 / duration))
