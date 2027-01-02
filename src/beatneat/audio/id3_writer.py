"""Verified copy-on-stage ID3v2.3 writing primitives.

The transaction executors use these functions to create and verify a new staged copy. This module
never promotes that copy, removes a source, or writes the source path in place.
"""

from __future__ import annotations

import copy
import dataclasses
import hashlib
import re
import shutil
from dataclasses import dataclass, replace
from dataclasses import field as dataclass_field
from os import PathLike
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, cast

from mutagen import MutagenError
from mutagen.id3 import (
    APIC,
    ID3,
    IPLS,
    TALB,
    TCOM,
    TCON,
    TDRC,
    TIPL,
    TIT2,
    TPE1,
    TPE2,
    TPOS,
    TPUB,
    TRCK,
    USLT,
    ID3NoHeaderError,
)

from beatneat.audio import classical_credits, conductor, disc_titles, song_artists
from beatneat.audio.album_frames import apply_id3_album_frames, id3_album_frames_written
from beatneat.audio.classical_tags import (
    apply_id3_classical_tags,
    id3_classical_tags_written,
    supports_classical_write,
)
from beatneat.audio.credit_values import (
    PRODUCER_ROLE,
    credit_entries,
    credit_unchanged,
    is_role,
    other_role_entries,
    replace_role_entries,
)
from beatneat.audio.id3_reader import (
    ID3Metadata,
    _metadata_from_tags,
    frame_text,
    involved_people_text,
    read_id3_metadata,
)
from beatneat.audio.id3_version import switch_to_v24, switched
from beatneat.audio.release_identity import apply_id3_musicbrainz, musicbrainz_values_written
from beatneat.audio.sort_names import (
    apply_sort_names,
    prepare_sort_targets,
    supports_sort_names,
    verify_planned_sorts,
)
from beatneat.audio.user_frames import apply_id3_user_frames, id3_user_frames_written
from beatneat.domain.album_frames import AlbumFramePlan
from beatneat.domain.classical_credits import CreditPlan
from beatneat.domain.classical_tags import ClassicalTags
from beatneat.domain.conductor import ConductorPlan
from beatneat.domain.disc_titles import DiscTitlePlan
from beatneat.domain.genre_values import (
    GENRE_CONTAINERS,
    GENRE_MULTI_VALUE_FORMATS,
    GenreContainer,
    read_back_genres,
    stored_genre_values,
    value_form,
    writable_genres_refusal,
)
from beatneat.domain.inbox_write import InboxParts
from beatneat.domain.loudness import LoudnessTags
from beatneat.domain.lyrics import (
    ID3_LYRICS_DESCRIPTION,
    ID3_LYRICS_LANGUAGE,
    LYRICS_TAG_SUFFIXES,
    lyric_text,
)
from beatneat.domain.musical_tag_values import MusicalTagValues
from beatneat.domain.release_identity import MusicBrainzTags, canonical_uuid
from beatneat.domain.song_artists import SongArtistPlan
from beatneat.domain.sort_names import SortNamePlan, SortNames
from beatneat.domain.tag_editor import TagPatch, validate_tag_date
from beatneat.domain.user_frames import UserFramePlan
from beatneat.media_reads import read_slot
from beatneat.ui import messages_inbox_write as messages

if TYPE_CHECKING:
    from beatneat.audio.formats import MediaFormat
    from beatneat.audio.tag_preservation import TagSnapshot

_MAX_TEXT_LENGTH = 4096
_MAX_DATE_LENGTH = 32
_MAX_GENRE_LENGTH = 1024
_COPY_CHUNK_SIZE = 1024 * 1024
_MAX_ARTWORK_BYTES = 25_000_000
_MPEG_HEADER_SCAN_LIMIT = 1024 * 1024
_MPEG_HEADER_SCAN_STEP = 64 * 1024
_LAYER_III: frozenset[int] = frozenset({3})


class ID3WriteError(RuntimeError):
    """A staged copy could not be produced and verified safely."""


def discard_partial_copy(path: Path) -> None:
    """Remove a writer's own partial staged copy without hiding why the write failed (0.7.60).

    A failure to remove it is ignored: the staged copy is the operation's own, hidden, and the
    transaction removes or sets aside what is left. Example: removing a staged name the NAS
    had refused raised a second ``OSError`` from the writer's cleanup, which replaced the
    original error.
    """

    try:
        path.unlink(missing_ok=True)
    except OSError:
        return


def file_system_error(exc: BaseException) -> OSError | None:
    """``exc`` when it is an operating-system error (not one of Mutagen's), else ``None``."""

    return exc if isinstance(exc, OSError) and not isinstance(exc, MutagenError) else None


def staging_os_error(exc: OSError, label: str) -> ID3WriteError:
    """The staging error for an operating-system failure: what the system said, no guesswork."""

    winerror = getattr(exc, "winerror", None)
    code = (
        f"WinError {winerror}"
        if isinstance(winerror, int)
        else f"Errno {exc.errno}"
        if isinstance(exc.errno, int)
        else type(exc).__name__
    )
    message = " ".join(str(exc.strerror or "").split())[:200] or type(exc).__name__
    return ID3WriteError(
        f"The staged {label} copy could not be written to the file system ({code}: {message})."
    )


class CodecMismatchError(ID3WriteError):
    """The bytes are not the codec or container the filename extension names (0.7.48).

    Raised by the writers' source preconditions (an ``.mp3`` without a verified MPEG Layer III
    stream, MP4 bytes under an ``.mp3`` name, an ``.m4a`` that is no MP4 container, ...). It is an
    ``ID3WriteError``, so every transaction boundary handles it as before; the read-only
    write-readiness check (``audio/write_preconditions``) names it ``not_writable_codec_mismatch``.
    """


class ExactValueError(ID3WriteError):
    """A credits repair's exact value cannot be written, or did not read back exactly (0.7.55).

    ``field`` names the value (``composer``, ``producer``, ``publisher``, ``involved_people`` or
    an ID3 frame key such as ``COMM:iTunNORM:eng``) and ``reason`` is a stable code:
    ``joined_frame_not_writable`` and ``joined_frame_not_representable`` (``exact_frame_refusal``,
    the rule the planner shares), ``frame_missing`` (the frame to restore is gone) and
    ``exact_verification_failed`` (the staged copy does not read back the planned values). The
    write isolation of a batch uses ``field`` to leave out every other file whose plan writes the
    same field after one such failure (``automation/isolated_writes``).
    """

    def __init__(self, message: str, *, field: str, reason: str) -> None:
        super().__init__(message)
        self.field = field
        self.reason = reason


_MAX_INVOLVED_PEOPLE_PAIRS = 512


@dataclass(frozen=True, slots=True)
class InvolvedPeople:
    """The exact involved-people list a credits repair writes into an ID3 tag (0.7.54).

    ``frame_id`` is the frame the list is stored in (``TIPL``, or ``IPLS`` for an ID3v2.3 tag
    that stored it so); ``pairs`` are the role/person pairs in order, exactly as the evidence
    held them. Every TIPL and IPLS frame of the file is replaced by this one frame.
    """

    frame_id: str
    pairs: tuple[tuple[str, str], ...]

    def __post_init__(self) -> None:
        if self.frame_id not in {"TIPL", "IPLS"}:
            raise ValueError("Involved people are stored in a TIPL or IPLS frame.")
        if not isinstance(self.pairs, tuple) or not 1 <= len(self.pairs) <= (
            _MAX_INVOLVED_PEOPLE_PAIRS
        ):
            raise ValueError("Involved people must be 1-512 role/person pairs.")
        for pair in self.pairs:
            if (
                not isinstance(pair, tuple)
                or len(pair) != 2
                or not all(isinstance(text, str) for text in pair)
                or not pair[0].strip()
                or any("\x00" in text or len(text) > _MAX_TEXT_LENGTH for text in pair)
            ):
                raise ValueError("An involved-people pair must be a role and a person name.")

    def document(self) -> dict[str, object]:
        return {"frame": self.frame_id, "pairs": [list(pair) for pair in self.pairs]}

    @classmethod
    def from_document(cls, document: object) -> InvolvedPeople:
        if not isinstance(document, dict) or set(document) != {"frame", "pairs"}:
            raise ValueError("Involved people document has an unexpected shape.")
        pairs = document["pairs"]
        if not isinstance(pairs, list):
            raise ValueError("Involved people pairs must be a list.")
        return cls(
            frame_id=str(document["frame"]),
            pairs=tuple(
                (str(pair[0]), str(pair[1]))
                if isinstance(pair, list) and len(pair) == 2
                else ("", "")
                for pair in pairs
            ),
        )


_MAX_CREDIT_VALUES = 64


# ID3 text frames a repair may write back exactly: plain text frames (not the ones the managed
# fields own), user text (TXXX:<description>) and comments (COMM:<description>:<language>).
# A comment's language is whatever three characters the file stores ("eng", "XXX", NULs).
_EXACT_FRAME_KEY = re.compile(r"T(?!XXX)[A-Z0-9]{3}|TXXX:.{0,200}|COMM:.{0,200}:.{3}", re.DOTALL)
_MANAGED_TEXT_FRAMES = frozenset(
    {"TIT2", "TPE1", "TPE2", "TALB", "TRCK", "TPOS", "TDRC", "TYER", "TDAT", "TIME", "TCON"}
)
MAX_EXACT_FRAMES = _MAX_CREDIT_VALUES
# 0.7.56: a value a repair writes back exactly may be longer than a managed field's 4,096
# characters (example: MusicMatch biography comments of over 5,000 characters, which every
# encoding stores and reads back exactly); the frame stays bounded, and the round trip, the
# rehearsal and the staged copy's verification still check every value.
_MAX_EXACT_VALUE_LENGTH = 32_768
_MAX_EXACT_FRAME_CHARACTERS = 65_536
# 0.7.56: the genre frame a repair may restore (``genre_values_refusal``); its first value is the
# managed genre the reader reads.
EXACT_GENRE_KEY = "TCON"


def plain_genre_values(values: object) -> bool:
    """Whether ``values`` are 2-64 genre names the reader reads back unchanged (0.7.56).

    Each is a non-blank name without surrounding spaces or NUL, at most 1,024 characters, that
    Mutagen's genre parsing leaves as it is (a numeric reference such as "(17)" or "17", or
    "RX"/"CR", would be read as another value).
    """

    if (
        not isinstance(values, tuple)
        or not 2 <= len(values) <= _MAX_CREDIT_VALUES
        or any(
            not isinstance(value, str)
            or not value.strip()
            or value != value.strip()
            or "\x00" in value
            or len(value) > _MAX_GENRE_LENGTH
            for value in values
        )
    ):
        return False
    try:
        return list(cast(Any, TCON)(encoding=_UTF16, text=list(values)).genres) == list(values)
    except (ValueError, TypeError):
        return False


def genre_values_refusal(values: object) -> str | None:
    """Why a repair cannot restore ``values`` as the file's genres exactly (0.7.56).

    The rule the credits planner and the ID3 writer share for the genre frame (TCON), whose
    several values an ID3v2.3 save joined with "/" until 0.7.54. ``None`` when it can: the values
    are plain genre names (``plain_genre_values``) and, in ID3v2.3 and ID3v2.4, some encoding
    stores them so they read back exactly. Otherwise ``genre_values_not_writable`` (over 64
    values, a value over 1,024 characters or with NUL), ``genre_values_translated`` (a blank or
    padded value, or one the reader translates) or ``genre_values_not_representable``.
    """

    if (
        not isinstance(values, tuple)
        or not 2 <= len(values) <= _MAX_CREDIT_VALUES
        or any(
            not isinstance(value, str) or "\x00" in value or len(value) > _MAX_GENRE_LENGTH
            for value in values
        )
    ):
        return "genre_values_not_writable"
    if not plain_genre_values(values):
        return "genre_values_translated"
    for version in _ID3_OUTPUT_VERSIONS:
        if (
            exact_frame_encoding(EXACT_GENRE_KEY, values, current_encoding=0, version=version)
            is None
        ):
            return "genre_values_not_representable"
    return None


def exact_frame_allowed(key: object, values: object) -> bool:
    """Whether a repair may write ``values`` back to the ID3 frame ``key`` exactly (0.7.54).

    The key is a plain text frame (not one a managed field or a credit owns), a user text frame
    or a comment; the values are 2-64 strings without NUL, each of at most 32,768 characters and
    65,536 together (0.7.56; 4,096 each before). 0.7.56: or the genre frame with plain genre
    names (``plain_genre_values``).
    """

    if key == EXACT_GENRE_KEY:
        return plain_genre_values(values)
    return (
        isinstance(key, str)
        and _EXACT_FRAME_KEY.fullmatch(key) is not None
        and key not in _MANAGED_TEXT_FRAMES
        and key not in {"TCOM", "TPUB"}
        and isinstance(values, tuple)
        and 2 <= len(values) <= _MAX_CREDIT_VALUES
        and all(
            isinstance(value, str) and "\x00" not in value and len(value) <= _MAX_EXACT_VALUE_LENGTH
            for value in values
        )
        and sum(len(value) for value in values) <= _MAX_EXACT_FRAME_CHARACTERS
    )


# -- 0.7.55: what an exact frame write can store and read back ------------------------------------
#
# A credits repair stopped on files whose plan restored the
# iTunes sound-check comment ``COMM:iTunNORM:eng`` as [" 00000317 ... 00011187", ""]: iTunes had
# stored it in an ID3v2.4 tag as one Latin-1 string followed by two NUL bytes, which Mutagen
# reads as the value and an empty second value; the 0.7.53 ID3v2.3 save joined them into
# "... 00011187/". Writing the two values back into the ID3v2.3 tag the writer saves produces
# the same bytes (the value, NUL, NUL), but Mutagen's ID3v2.3 reader treats NUL bytes at the end
# of a text frame as padding (Mutagen issue 276) and reads one value: the staged copy failed
# exact verification. In a UTF-16 frame every value carries a byte-order mark, so an empty last
# value survives; ID3v2.4 keeps it in any encoding. The writer therefore keeps a frame's encoding
# when the values round-trip in it and otherwise writes the frame as UTF-16, and the planner asks
# the same question (``exact_frame_refusal``) before it plans a frame.

_ID3_OUTPUT_VERSIONS = (3, 4)
_UTF16 = 1
_UTF8 = 3


def _exact_frame(key: str, values: tuple[str, ...], encoding: int) -> Any:
    """A Mutagen frame of the kind ``key`` names (a text frame, TXXX or COMM) with ``values``."""

    from mutagen.id3 import COMM, TXXX, Frames

    if key.startswith("COMM:"):
        if len(key) < 9 or key[-4] != ":":
            raise ValueError("A comment key ends with ':' and its three-character language.")
        return cast(Any, COMM)(encoding=encoding, lang=key[-3:], desc=key[5:-4], text=list(values))
    if key.startswith("TXXX:"):
        return cast(Any, TXXX)(encoding=encoding, desc=key[5:], text=list(values))
    frame_type = Frames.get(key)
    if frame_type is None:
        raise ValueError(f"{key} is not a text frame Mutagen writes.")
    return cast(Any, frame_type)(encoding=encoding, text=list(values))


def exact_frame_round_trips(
    key: str, values: tuple[str, ...], *, encoding: int, version: int
) -> bool:
    """Whether ``values`` written to ``key`` in ``encoding`` read back exactly (0.7.55).

    The frame is saved alone, in memory, into an ID3v2 tag of ``version`` exactly as the writer
    saves (several values stay several values) and read back as the writer's verification reads
    it: the same frame key and exactly these values, in order.
    """

    import io

    try:
        tags = cast(Any, ID3)()
        tags.add(_exact_frame(key, values, encoding))
        buffer = io.BytesIO()
        tags.save(buffer, v1=0, v2_version=version, v23_sep=None, padding=lambda _info: 0)
        buffer.seek(0)
        frames = list(cast(Any, ID3)(buffer, translate=False, load_v1=False).values())
    except (MutagenError, ValueError, TypeError, KeyError, UnicodeError, OverflowError):
        return False
    return (
        len(frames) == 1
        and str(frames[0].HashKey) == key
        and tuple(str(text) for text in frames[0].text) == values
    )


def exact_frame_encoding(
    key: str, values: tuple[str, ...], *, current_encoding: int, version: int
) -> int | None:
    """The encoding an exact frame write uses: the frame's own when the values round-trip in
    it, else UTF-16 (ID3v2.4 also UTF-8); ``None`` when none does (0.7.55)."""

    candidates = [int(current_encoding), _UTF16] + ([_UTF8] if version == 4 else [])
    for encoding in dict.fromkeys(candidates):
        if exact_frame_round_trips(key, values, encoding=encoding, version=version):
            return encoding
    return None


def exact_frame_refusal(key: object, values: object) -> str | None:
    """Why a repair cannot write ``values`` back to ``key`` and read them back exactly (0.7.55).

    The one rule the credits planner and the ID3 writer share. ``None`` when it can: the frame
    is allowed (``exact_frame_allowed``) and, in whichever ID3v2 version the writer saves
    (ID3v2.3, or ID3v2.4 for a tag with unknown v2.4 frames), some encoding stores the values so
    the reader reads exactly them. Otherwise ``joined_frame_not_writable`` (over the exact-write
    limits) or ``joined_frame_not_representable`` (no encoding round-trips them). The genre
    frame has its own reasons (``genre_values_refusal``, 0.7.56).
    """

    if key == EXACT_GENRE_KEY:
        return genre_values_refusal(values)
    if not exact_frame_allowed(key, values):
        return "joined_frame_not_writable"
    frame_key = cast(str, key)
    frame_values = cast(tuple[str, ...], values)
    for version in _ID3_OUTPUT_VERSIONS:
        if (
            exact_frame_encoding(frame_key, frame_values, current_encoding=0, version=version)
            is None
        ):
            return "joined_frame_not_representable"
    return None


ID3V1_COMMENT_FIELD = "ID3v1:comment"
_ID3V1_COMMENT_BYTES = 30


def id3v1_comment_refusal(text: object) -> str | None:
    """Why a repair cannot write ``text`` back as the ID3v1 trailer's comment (0.7.56).

    The rule the credits planner and the ID3 writer share. ``None`` when it can: a non-blank
    Latin-1 text without NUL of at most 30 characters, the comment slot of an ID3v1 trailer (the
    trailer's own encoding; 28 characters beside an ID3v1.1 track number, 30 without one).
    Otherwise ``id3v1_comment_not_writable``.
    """

    if (
        not isinstance(text, str)
        or not text.strip()
        or "\x00" in text
        or len(text) > _ID3V1_COMMENT_BYTES
    ):
        return "id3v1_comment_not_writable"
    try:
        text.encode("latin-1")
    except UnicodeEncodeError:
        return "id3v1_comment_not_writable"
    return None


# 0.7.57: the ID3v2 frame Mutagen builds from an ID3v1 trailer's comment when it loads a tag with
# the trailer merged in (``load_v1``). Writes before 0.7.56 loaded the tag that way and saved the
# frame for real; a repair removes it where evidence proves a tool write added it.
COPIED_V1_COMMENT_KEY = "COMM:ID3v1 Comment:eng"
COPIED_V1_COMMENT_FIELD = "copied_id3v1_comment_frame"


def merged_v1_comment(comment: bytes | str | None) -> str | None:
    """The text Mutagen's ID3v1 merge makes of a trailer comment, ``None`` when it makes none.

    Mutagen keeps the comment up to its first NUL, strips it and decodes it as Latin-1
    (``mutagen.id3._id3v1.ParseID3v1``); an empty result adds no frame. ``comment`` is the
    trailer's comment slot (28 bytes beside an ID3v1.1 track number, else 30) or its text.
    """

    if comment is None:
        return None
    text = comment.decode("latin-1") if isinstance(comment, bytes) else comment
    merged = text.split("\x00", 1)[0].strip()
    return merged or None


def copied_v1_comment_refusal(value: object) -> str | None:
    """Why ``value`` cannot be the value of a frame copied from an ID3v1 comment (0.7.57).

    Shared by the comment-frame audit and the ID3 writer: a copy is non-blank Latin-1 text
    without NUL of at most 30 characters with no surrounding whitespace (what
    ``merged_v1_comment`` makes). Otherwise ``copied_comment_not_a_trailer_comment``.
    """

    if (
        not isinstance(value, str)
        or not value
        or value != value.strip()
        or "\x00" in value
        or len(value) > _ID3V1_COMMENT_BYTES
    ):
        return "copied_comment_not_a_trailer_comment"
    try:
        value.encode("latin-1")
    except UnicodeEncodeError:
        return "copied_comment_not_a_trailer_comment"
    return None


@dataclass(frozen=True, slots=True)
class ExactCredits:
    """The exact credit and multi-valued text values a repair writes back (0.7.54).

    ``composer``, ``producer`` and ``publisher`` are the field's values exactly as the evidence
    held them, one stored value each (ID3: the TCOM/TPUB frame's values and, for the producer,
    the producer entries of the involved-people list; Vorbis comments, MP4 atoms, APEv2 items and
    ASF attributes: one value per entry); ``None`` leaves the field to
    ``composer``/``producer``/``publisher``. ``id3_frames`` (ID3 only) are text frames, by
    Mutagen's frame key (``TSRC``, ``TXXX:CATALOGNUMBER``, ``COMM:iTunNORM:eng``), whose values
    an ID3v2.3 save joined with "/" until 0.7.54: each is written back with exactly these values.
    ``id3v1_comment`` (0.7.56, MP3/MP2) is the ID3v1 trailer's comment exactly as the evidence
    held it, which earlier saves emptied (Mutagen regenerates the trailer from the ID3v2 frames,
    and no frame mirrors the comment).
    """

    composer: tuple[str, ...] | None = None
    producer: tuple[str, ...] | None = None
    publisher: tuple[str, ...] | None = None
    id3_frames: tuple[tuple[str, tuple[str, ...]], ...] = ()
    id3v1_comment: str | None = None

    def __post_init__(self) -> None:
        if (
            self.composer is None
            and self.producer is None
            and self.publisher is None
            and not self.id3_frames
            and self.id3v1_comment is None
        ):
            raise ValueError("Exact credits must name at least one field.")
        if self.id3v1_comment is not None and id3v1_comment_refusal(self.id3v1_comment):
            raise ValueError("An exact ID3v1 comment is 1-30 Latin-1 characters without NUL.")
        for name in ("composer", "producer", "publisher"):
            entries = getattr(self, name)
            if entries is None:
                continue
            if (
                not isinstance(entries, tuple)
                or not 1 <= len(entries) <= _MAX_CREDIT_VALUES
                or any(
                    not isinstance(entry, str)
                    or not entry.strip()
                    or "\x00" in entry
                    or len(entry) > _MAX_TEXT_LENGTH
                    for entry in entries
                )
            ):
                raise ValueError(f"Exact {name} values must be 1-64 non-blank names.")
        if not isinstance(self.id3_frames, tuple) or len(self.id3_frames) > _MAX_CREDIT_VALUES:
            raise ValueError("Exact ID3 frames must be a bounded tuple.")
        keys: set[str] = set()
        for entry in self.id3_frames:
            if (
                not isinstance(entry, tuple)
                or len(entry) != 2
                or entry[0] in keys
                or not exact_frame_allowed(entry[0], entry[1])
            ):
                raise ValueError("An exact ID3 frame is a text frame key and 2-64 values.")
            keys.add(entry[0])

    def fields(self) -> tuple[str, ...]:
        return tuple(name for name in ("composer", "producer", "publisher") if getattr(self, name))

    def document(self) -> dict[str, object]:
        document: dict[str, object] = {
            name: None if getattr(self, name) is None else list(getattr(self, name))
            for name in ("composer", "producer", "publisher")
        }
        document["id3_frames"] = [[key, list(values)] for key, values in self.id3_frames]
        if self.id3v1_comment is not None:
            # 0.7.56; absent otherwise, so journal documents keep their 0.7.54 shape.
            document["id3v1_comment"] = self.id3v1_comment
        return document

    @classmethod
    def from_document(cls, document: object) -> ExactCredits:
        base = {"composer", "producer", "publisher", "id3_frames"}
        if not isinstance(document, dict) or set(document) not in (
            base,
            base | {"id3v1_comment"},
        ):
            raise ValueError("Exact credits document has an unexpected shape.")
        id3v1_comment = document.get("id3v1_comment")
        if id3v1_comment is not None and not isinstance(id3v1_comment, str):
            raise ValueError("An exact ID3v1 comment must be text.")

        def entries(value: object) -> tuple[str, ...] | None:
            if value is None:
                return None
            if not isinstance(value, list):
                raise ValueError("Exact credit values must be a list.")
            return tuple(str(item) for item in value)

        frames = document["id3_frames"]
        if not isinstance(frames, list):
            raise ValueError("Exact ID3 frames must be a list.")
        return cls(
            composer=entries(document["composer"]),
            producer=entries(document["producer"]),
            publisher=entries(document["publisher"]),
            id3_frames=tuple(
                (str(item[0]), tuple(str(value) for value in item[1]))
                if isinstance(item, list) and len(item) == 2 and isinstance(item[1], list)
                else ("", ())
                for item in frames
            ),
            id3v1_comment=id3v1_comment,
        )


# 0.8.61: the stored forms of a WAV's RIFF INFO texts (ManagedID3Values.riff_info_text).
RIFF_INFO_TEXT_CHOICES: Final = ("windows_compatible", "utf8")


@dataclass(frozen=True, slots=True)
class ManagedID3Values:
    """Complete desired values for the managed ID3 field subset.

    ``None`` means that the corresponding managed frame must be absent. Unmanaged frames—including
    artwork, comments, ratings, ReplayGain, and application-specific text—are retained.
    A lyrics-only write manages the plain lyrics tag and leaves the core fields intact.

    ``musicbrainz`` (0.7.50) is the MusicBrainz release identity the write manages (see
    ``domain/release_identity``): ``None`` leaves every MusicBrainz identifier as the file has
    it; otherwise each managed field is written exactly (an empty tuple removes it) in the
    container's own tag format and verified on the staged copy.

    ``involved_people`` (0.7.54, ID3 only) is the exact involved-people list a credits repair
    writes; ``None`` leaves the list as the file has it except for the producer entries.

    ``remove_copied_v1_comment`` (0.7.57, MP3/MP2 only) is the exact value of the
    ``COMM:ID3v1 Comment:eng`` frame an earlier tool write copied from the ID3v1 trailer: the
    write removes that frame, and only when the file still holds it with exactly this value and
    the trailer the staged copy keeps holds the same comment (``merged_v1_comment``), so the
    comment itself is never lost. ``None`` leaves every comment frame as it is.

    A loudness-only plan scopes the write to ``loudness_tags``. Its title and artist are journal
    labels, and all unrelated tags are verified against the source snapshot.

    Since 0.7.54 every write is checked against the tag preservation invariant
    (``audio/tag_preservation``): whatever these values do not manage must be preserved exactly.
    """

    title: str | None
    artist: str | None
    album_artist: str | None
    album: str | None
    track_number: int | None
    track_total: int | None
    disc_number: int | None
    disc_total: int | None
    date: str | None
    genre: str | None
    composer: str | None = None
    producer: str | None = None
    publisher: str | None = None
    musicbrainz: MusicBrainzTags | None = None
    involved_people: InvolvedPeople | None = None
    exact_credits: ExactCredits | None = None
    remove_copied_v1_comment: str | None = None
    # 0.7.95 (ruling cl): an album write's original-date frames, compilation flag and
    # Various Artists album-artist sort (``domain/album_frames``); None leaves them as they are.
    album_frames: AlbumFramePlan | None = None
    # 0.7.96 part B: the fields a values row clears (``domain/cleared_fields``:
    # date, genre, track, disc), sorted; each cleared value is None. Empty: nothing cleared.
    cleared: tuple[str, ...] = ()
    # 0.7.98 part A: the rating and play-count frames a duplicate removal carries to
    # the kept copy (``domain/user_frames``); None leaves every such frame as it is.
    user_frames: UserFramePlan | None = None
    # 0.8.36 part LM: several genres (2-64 names, the first being ``genre``), stored in the
    # container's form under ``genre_format`` (the ``genre_multi_value_format`` setting,
    # ``domain/genre_values``). None writes ``genre`` alone, and a first genre the file
    # already reads keeps every genre the file holds.
    genres: tuple[str, ...] | None = None
    genre_format: str = "plex"
    loudness_tags: LoudnessTags | None = None
    lyrics: str | None = None
    # A confirmed classical movement. None leaves the container's work and movement tags intact.
    classical_tags: ClassicalTags | None = None
    sort_names: SortNamePlan | None = None
    musical_tags: MusicalTagValues | None = None
    tag_patch: TagPatch | None = None
    # 0.8.61: whether a WAV write also writes the RIFF INFO list (the wav_riff_info_tags
    # setting); False writes the ID3 chunk only and keeps the INFO list byte for byte. Other
    # formats ignore it.
    riff_info: bool = True
    # 0.8.61: how a WAV write stores the RIFF INFO texts it writes (the wav_riff_info_text
    # setting): Windows-1252 where every character fits, else UTF-8 (windows_compatible), or
    # always UTF-8 (utf8).
    riff_info_text: str = "windows_compatible"
    # 0.8.62: whether a Matroska write in the Matroska tag layout also writes the names FFmpeg
    # reads for the album (ALBUM, ALBUM_ARTIST, DATE, DISC: the matroska_ffmpeg_names
    # setting); False writes the Matroska names only and removes those. Other formats ignore it.
    matroska_ffmpeg_names: bool = True
    disc_title: DiscTitlePlan | None = None
    # Review's manual spelling repair binds the current research run to this exact patch.
    # Ordinary Tag editor writes, imports and older manifests never carry this field.
    letter_run_id: str | None = None
    song_artists: SongArtistPlan | None = dataclass_field(
        default=None, metadata={"omit_if_none": True}
    )
    # An unrelated edit can preserve a list's ID3 version without managing any artists.
    keep_artist_list_version: bool = dataclass_field(
        default=False, metadata={"omit_if_false": True}
    )
    conductor: ConductorPlan | None = dataclass_field(default=None, metadata={"omit_if_none": True})
    # 0.9.8: the orchestra and the soloists of the approved recording, like the conductor.
    orchestra: CreditPlan | None = dataclass_field(default=None, metadata={"omit_if_none": True})
    soloists: CreditPlan | None = dataclass_field(default=None, metadata={"omit_if_none": True})
    inbox: InboxParts | None = dataclass_field(default=None, metadata={"omit_if_none": True})

    def __post_init__(self) -> None:
        if self.inbox is not None and (
            not isinstance(self.inbox, InboxParts)
            or self._has_other_fields()
            or any(
                value is not None
                for value in (
                    self.tag_patch,
                    self.musical_tags,
                    self.loudness_tags,
                    self.classical_tags,
                    self.disc_title,
                    self.sort_names,
                    self.letter_run_id,
                )
            )
        ):
            raise ValueError(messages.INBOX_WRITE_SCOPE())
        if not isinstance(self.keep_artist_list_version, bool):
            raise TypeError("keep_artist_list_version must be a bool.")
        if not isinstance(self.riff_info, bool):
            raise TypeError("riff_info must be a bool.")
        if not isinstance(self.matroska_ffmpeg_names, bool):
            raise TypeError("matroska_ffmpeg_names must be a bool.")
        if self.riff_info_text not in RIFF_INFO_TEXT_CHOICES:
            raise ValueError("riff_info_text must be windows_compatible or utf8.")
        if self.conductor is not None:
            if not isinstance(self.conductor, ConductorPlan):
                raise TypeError("conductor must be a ConductorPlan or None.")
            if self.lyrics is not None or self.exact_credits is not None:
                raise ValueError("Only a release write can add a conductor.")
        for role in ("orchestra", "soloists"):
            credit = getattr(self, role)
            if credit is None:
                continue
            if not isinstance(credit, CreditPlan) or credit.role != role:
                raise TypeError(f"{role} must be a CreditPlan or None.")
            if self.lyrics is not None or self.exact_credits is not None:
                raise ValueError("Only a release write can add these credits.")
        if isinstance(self.tag_patch, TagPatch) and self.tag_patch.release_fill:
            for role in ("orchestra", "soloists"):
                credit, chosen = getattr(self, role), dict(self.tag_patch.fields).get(role)
                if (credit is None and chosen is not None) or (
                    credit is not None and (not credit.values or chosen != credit.values)
                ):
                    raise ValueError("A credit fill must match the confirmed recording credit.")
            selected = dict(self.tag_patch.fields).get("conductor")
            if (self.conductor is None and selected is not None) or (
                self.conductor is not None
                and (not self.conductor.value or selected != (self.conductor.value,))
            ):
                raise ValueError("A conductor fill must match the confirmed recording credit.")
        if self.tag_patch is not None and (
            not isinstance(self.tag_patch, TagPatch)
            or self._has_other_fields(allow_filled_artists=True)
            or any(
                value is not None
                for value in (
                    self.musical_tags,
                    self.loudness_tags,
                    self.classical_tags,
                )
            )
        ):
            raise ValueError("A tag editor write manages only the exact selected fields.")
        if self.letter_run_id is not None:
            from beatneat.domain.garbled_letters import LETTER_FIELDS

            if (
                canonical_uuid(self.letter_run_id) != self.letter_run_id
                or self.tag_patch is None
                or self.tag_patch.release_fill
                or any(
                    name not in LETTER_FIELDS or len(values) != 1
                    for name, values in self.tag_patch.fields
                )
            ):
                raise ValueError("A letter repair needs its research run and exact name fields.")
        if self.loudness_tags is not None and (
            not isinstance(self.loudness_tags, LoudnessTags)
            or self.musical_tags is not None
            or self._has_other_fields()
        ):
            raise ValueError("A loudness write manages only the exact ReplayGain fields.")
        if self.musical_tags is not None and (
            not isinstance(self.musical_tags, MusicalTagValues)
            or self.classical_tags is not None
            or self._has_other_fields()
        ):
            raise ValueError("A musical tag write manages only the exact BPM, initial key or mood.")
        if self.lyrics is not None:
            if lyric_text(self.lyrics) != self.lyrics:
                raise ValueError(
                    "Lyrics must contain bounded, nonblank text with valid line endings."
                )
            if self.cleared or any(
                value is not None
                for value in (
                    self.musicbrainz,
                    self.involved_people,
                    self.exact_credits,
                    self.remove_copied_v1_comment,
                    self.album_frames,
                    self.user_frames,
                    self.genres,
                )
            ):
                raise ValueError("A lyrics-only write cannot include other tag changes.")
        if self.disc_title is not None:
            if not isinstance(self.disc_title, DiscTitlePlan):
                raise TypeError("disc_title must be a DiscTitlePlan or None.")
            if any(
                value is not None
                for value in (
                    self.lyrics,
                    self.loudness_tags,
                    self.musical_tags,
                    self.tag_patch,
                    self.exact_credits,
                )
            ):
                raise ValueError("An isolated write cannot include a disc title.")
        if self.classical_tags is not None:
            if not isinstance(self.classical_tags, ClassicalTags):
                raise TypeError("classical_tags must be ClassicalTags or None.")
            if self.lyrics is not None or self.loudness_tags is not None:
                raise ValueError(
                    "An isolated lyrics or ReplayGain write cannot include classical tags."
                )
            if self.exact_credits is not None and any(
                key.casefold() == "txxx:work" for key, _ in self.exact_credits.id3_frames
            ):
                raise ValueError(
                    "A restored work frame and classical tags cannot be written together."
                )
        if self.song_artists is not None:
            if not isinstance(self.song_artists, SongArtistPlan):
                raise TypeError("song_artists must be a SongArtistPlan or None.")
            if self.lyrics is not None or self.exact_credits is not None:
                raise ValueError("Only a release write can include separate song artists.")
        if self.sort_names is not None:
            if not isinstance(self.sort_names, SortNamePlan):
                raise TypeError("sort_names must be a SortNamePlan or None.")
            if self.sort_names.cleared_album_artist_sort and (
                not self.album_frames or not self.album_frames.clear_various_artists_sort
            ):
                raise ValueError("Only an approved album cleanup can clear a sort name.")
            if any(
                value is not None
                for value in (
                    self.tag_patch,
                    self.lyrics,
                    self.musical_tags,
                    self.loudness_tags,
                    self.exact_credits,
                )
            ):
                raise ValueError("Only a release write can include its sort names.")
        if self.cleared:
            from beatneat.domain.cleared_fields import normalize_clear

            if normalize_clear(self.cleared) != tuple(self.cleared):
                raise ValueError("cleared must name distinct clearable fields in sorted order.")
            for name in self.cleared:
                values = {
                    "date": (self.date,),
                    "genre": (self.genre,),
                    "track": (self.track_number, self.track_total),
                    "disc": (self.disc_number, self.disc_total),
                }[name]
                if any(value is not None for value in values):
                    raise ValueError(f"A cleared {name} has no value.")
        if self.exact_credits is not None and not isinstance(self.exact_credits, ExactCredits):
            raise TypeError("exact_credits must be ExactCredits or None.")
        if self.genres is not None:
            refusal = writable_genres_refusal(self.genres)
            if refusal is not None:
                raise ValueError(refusal)
            if self.genre != self.genres[0]:
                raise ValueError("Several genres start with the managed genre.")
            if (
                self.exact_credits is not None
                and dict(self.exact_credits.id3_frames).get(EXACT_GENRE_KEY) is not None
            ):
                raise ValueError(
                    "A restored genre list and several genres are not written together."
                )
        if self.genre_format not in GENRE_MULTI_VALUE_FORMATS:
            raise ValueError("genre_format must be plex, separate or semicolon.")
        if self.remove_copied_v1_comment is not None and copied_v1_comment_refusal(
            self.remove_copied_v1_comment
        ):
            raise ValueError(
                "A copied ID3v1 comment is 1-30 Latin-1 characters without NUL or surrounding "
                "whitespace."
            )
        if self.musicbrainz is not None and not isinstance(self.musicbrainz, MusicBrainzTags):
            raise TypeError("musicbrainz must be MusicBrainzTags or None.")
        if self.album_frames is not None and not isinstance(self.album_frames, AlbumFramePlan):
            raise TypeError("album_frames must be AlbumFramePlan or None.")
        if self.user_frames is not None and not isinstance(self.user_frames, UserFramePlan):
            raise TypeError("user_frames must be UserFramePlan or None.")
        if self.involved_people is not None and not isinstance(
            self.involved_people, InvolvedPeople
        ):
            raise TypeError("involved_people must be InvolvedPeople or None.")
        for name in ("title", "artist", "album_artist", "album"):
            _validate_text(name, cast(str | None, getattr(self, name)), _MAX_TEXT_LENGTH)
        _validate_date(self.date)
        _validate_text("genre", self.genre, _MAX_GENRE_LENGTH)
        restored_genres = (
            None
            if self.exact_credits is None
            else dict(self.exact_credits.id3_frames).get(EXACT_GENRE_KEY)
        )
        if restored_genres is not None and self.genre != restored_genres[0]:
            # 0.7.56: the reader reads a frame's first genre; the managed value must be it.
            raise ValueError("A restored genre list must start with the managed genre.")
        for name in ("composer", "producer", "publisher"):
            _validate_text(name, cast(str | None, getattr(self, name)), _MAX_TEXT_LENGTH)
        _validate_position("track", self.track_number, self.track_total)
        _validate_position("disc", self.disc_number, self.disc_total)

    @property
    def planned_sorts(self) -> SortNames | None:
        return None if self.sort_names is None else self.sort_names.values

    @property
    def changes_sorts(self) -> bool:
        return self.sort_names is not None and bool(self.sort_names.changes())

    def confirmation_fields(self) -> tuple[str, ...]:
        """Keep the original field set for operations that seal each value separately."""
        return tuple(
            name
            for name in self.__dataclass_fields__
            if (name != "keep_artist_list_version" or self.keep_artist_list_version)
            and (name != "inbox" or self.inbox is not None)
        )

    def _has_other_fields(self, *, allow_filled_artists: bool = False) -> bool:
        # This is evidence for exactly the same ordered addition, not a second tag write.
        artists = self.song_artists
        performance = self.conductor
        credits = (self.orchestra, self.soloists)
        if allow_filled_artists and self.tag_patch and self.tag_patch.release_fill:
            performance = None  # The exact value and evidence were checked together above.
            credits = (None, None)
        if (
            allow_filled_artists
            and isinstance(artists, SongArtistPlan)
            and self.tag_patch
            and self.tag_patch.release_fill
            and not artists.previous
            and artists.values
            and self.artist == artists.display
            and dict(self.tag_patch.fields).get("song_artists") == artists.values
        ):
            artists = None
        return (
            bool(self.cleared)
            or self.genre_format != "plex"
            or any(
                value is not None
                for value in (
                    self.album_artist,
                    self.album,
                    self.track_number,
                    self.track_total,
                    self.disc_number,
                    self.disc_total,
                    self.date,
                    self.genre,
                    self.composer,
                    self.producer,
                    self.publisher,
                    self.musicbrainz,
                    self.involved_people,
                    self.exact_credits,
                    self.remove_copied_v1_comment,
                    self.album_frames,
                    self.user_frames,
                    self.genres,
                    self.lyrics,
                    artists,
                    performance,
                    *credits,
                )
            )
        )


@dataclass(frozen=True, slots=True)
class EmbeddedArtwork:
    """Validated front-cover bytes for one staged ID3 APIC replacement."""

    data: bytes
    mime_type: str
    description: str = "Front cover"

    def __post_init__(self) -> None:
        if not self.data or len(self.data) > _MAX_ARTWORK_BYTES:
            raise ValueError("Embedded artwork must contain between 1 byte and 25 MB.")
        expected = _artwork_mime_from_signature(self.data)
        if (
            self.mime_type not in {"image/jpeg", "image/png", "image/webp"}
            or expected != self.mime_type
        ):
            raise ValueError("Embedded artwork MIME type must match its byte signature.")
        if (
            not self.description
            or self.description != self.description.strip()
            or "\x00" in self.description
            or len(self.description) > 200
        ):
            raise ValueError("Artwork description must be bounded non-blank text.")


def stage_id3_copy(
    source: str | PathLike[str],
    destination: str | PathLike[str],
    values: ManagedID3Values,
    *,
    artwork: EmbeddedArtwork | None = None,
    source_snapshot: TagSnapshot | None = None,
) -> Path:
    """Create and verify a new ID3 copy while leaving ``source`` untouched.

    The destination and its parent must not be created implicitly by this low-level primitive. Any
    failure removes the partial staged file before raising ``ID3WriteError``. ID3v2.3 is the
    default. Version-sensitive fields, including separate artists, keep v2.4 on existing tags.

    ``artwork`` (0.7.17, MP3 only) also replaces every APIC frame with exactly that front cover
    in the same single tag save, so tags and cover need one staged rewrite instead of two. The
    copy is then verified for the audio payload, the managed values and the exact cover.

    ``source_snapshot`` (0.7.57) is ``tag_preservation.capture(source)`` when the caller has
    just read it (the metadata transaction journals it as the before-state): the preservation
    invariant compares the staged copy with it instead of reading the source's tags again. The
    caller guarantees it was read from exactly these bytes (the transaction's verified backup).
    """

    source_path = Path(source)
    destination_path = Path(destination)
    if values.inbox is not None:
        from beatneat.audio.inbox_writer import stage_inbox_copy

        return stage_inbox_copy(source_path, destination_path, values, values.inbox, artwork)
    if values.musical_tags is not None:
        if artwork is not None:
            raise ID3WriteError("A musical tag write cannot change artwork.")
        from beatneat.audio.musical_tags import stage_musical_tag_copy

        return stage_musical_tag_copy(
            source_path,
            destination_path,
            bpm=values.musical_tags.bpm,
            initial_key=values.musical_tags.initial_key,
            mood=values.musical_tags.mood,
            keep_artist_list_version=values.keep_artist_list_version,
            source_snapshot=source_snapshot,
        )
    if values.loudness_tags is not None:
        if artwork is not None:
            raise ID3WriteError("A loudness write cannot change artwork.")
        from beatneat.audio.loudness_tags import stage_loudness_copy

        return stage_loudness_copy(
            source_path,
            destination_path,
            values.loudness_tags,
            source_snapshot=source_snapshot,
            keep_artist_list_version=values.keep_artist_list_version,
        )
    if values.lyrics is not None and (
        source_path.suffix.casefold() not in LYRICS_TAG_SUFFIXES or artwork is not None
    ):
        raise ID3WriteError("This file format or combined write does not support adding lyrics.")
    if (
        values.disc_title is not None
        and values.disc_title.changes
        and not disc_titles.supports_disc_title(source_path)
    ):
        raise ID3WriteError("This format does not support a disc title.")
    if values.classical_tags is not None and not supports_classical_write(source_path):
        raise ID3WriteError("The file format does not support classical work and movement writes.")
    if values.changes_sorts and not supports_sort_names(source_path):
        raise ID3WriteError("Sort names are not supported for this file.")
    if (
        values.conductor
        and values.conductor.value
        and not conductor.supports_conductor(source_path)
    ):
        raise ID3WriteError("The file format does not support a conductor tag.")
    if classical_credits.planned_credits(values) and not classical_credits.supports_credits(
        source_path
    ):
        raise ID3WriteError("The file format does not support these credits.")
    if (
        values.song_artists
        and values.song_artists.changes()
        and not song_artists.supports_song_artists(source_path)
    ):
        raise ID3WriteError("Separate song artists are not supported for this file.")
    backend_format = _container_format(source_path.suffix)
    if values.tag_patch is not None:
        from beatneat.audio.tag_editor import require_tag_editor_format

        if artwork is not None:
            raise ID3WriteError("A tag editor write cannot change artwork.")
        require_tag_editor_format(source_path)
    if backend_format is not None:
        if artwork is not None:
            raise ID3WriteError("A single tag and artwork rewrite supports MP3 files only.")
        if backend_format.tag_system != "id3" and (
            values.involved_people is not None
            or (values.exact_credits is not None and values.exact_credits.id3_frames)
        ):
            raise ID3WriteError("An exact involved-people list is written to ID3 tags only.")
        if values.remove_copied_v1_comment is not None:
            raise ID3WriteError("A copied ID3v1 comment frame is removed from MPEG files only.")
        from beatneat.audio.formats import media_backend

        return media_backend(backend_format).stage_metadata_copy(
            source_path, destination_path, values
        )
    layers = _mpeg_layers_for(source_path.suffix)
    if source_path.resolve(strict=False) == destination_path.resolve(strict=False):
        raise ID3WriteError("The staged destination must be different from the source path.")
    if not source_path.is_file():
        raise ID3WriteError("The source MP3 is unavailable or is not a regular file.")
    if destination_path.exists():
        raise ID3WriteError("The staged destination already exists.")
    if not destination_path.parent.is_dir():
        raise ID3WriteError("The staged destination directory does not exist.")
    if artwork is not None:
        from beatneat.audio.media import is_mp4_container

        # Same guard as the artwork-only writer: MP4 bytes behind an .mp3 name can contain an
        # MPEG-like pattern and must never gain ID3 authority.
        if (
            not isinstance(artwork, EmbeddedArtwork)
            or is_mp4_container(source_path)
            or layers != _LAYER_III
        ):
            raise ID3WriteError("The source is not a verified MPEG Layer III file.")
    # 0.7.48: the tag-only rewrite refuses MP4 bytes behind an ID3 extension too (the artwork
    # guard above), before the bounded MPEG scan could mistake an MP4 byte pattern for a frame.
    _require_not_mp4_container(source_path)

    from beatneat.audio import tag_preservation

    try:
        _require_mpeg_payload(source_path, layers)
        artist_check = song_artists.prepare_song_artists(source_path, values)
        conductor_check = conductor.prepare_planned_conductor(source_path, values.conductor)
        credit_checks = classical_credits.prepare_planned_credits(source_path, values)
        source_audio_digest = _audio_payload_digest(source_path)
        source_credits = _stored_involved_people(source_path)
        # 0.7.54: everything this write does not manage must come back exactly.
        scope = tag_preservation.metadata_scope(
            values, _source_metadata(source_path), artwork=artwork is not None
        )
        if scope.kind == "release_fill":
            from beatneat.audio.release_fill import require_empty_id3_fill

            require_empty_id3_fill(source_path, scope.fields)
        preservation = (
            tag_preservation.PreservationCheck.start(source_path, source_path.suffix, scope)
            if source_snapshot is None
            else tag_preservation.PreservationCheck(source_path.suffix, scope, source_snapshot)
        )
        source_v1_comment = _v1_comment_to_write(source_path, values)
        with read_slot():
            shutil.copy2(source_path, destination_path)
        tags = _load_tags_for_rewrite(destination_path)
        _discard_unserializable_legacy_frames(tags)
        # 0.7.60: frames Mutagen cannot read are written back exactly instead of dropped.
        stored = _stored_tag_bytes(destination_path)
        keep_unparsed_frames(tags, stored, scope)
        # 0.7.90 (part B): so are text frames that hold no text (Mutagen's save skips them).
        keep_empty_text_frames(tags, stored, scope)
        if values.song_artists is not None and values.song_artists.switch_from is not None:
            # The confirmed list also moves this tag to ID3v2.4.
            preservation = replace(
                preservation, before=switch_to_v24(tags, scope, preservation.before)
            )
            source_credits = _stored_involved_people_of(tags)
        if values.disc_title is not None and values.disc_title.changes:
            disc_titles.require_empty_id3_disc_title(destination_path)
        disc_titles.add_planned_title(tags, values.disc_title, preservation.before, kind="id3")
        if values.sort_names is not None and values.sort_names.changes():
            prepare_sort_targets(
                tags,
                values.sort_names,
                kind="id3",
                path=destination_path,
                before=preservation.before,
            )
        _replace_managed_frames(tags, values)
        if values.planned_sorts is not None:
            apply_sort_names(tags, values.planned_sorts, kind="id3")
        movement = values.classical_tags
        mvin = apply_id3_classical_tags(tags, movement) if movement is not None else None
        _remove_copied_v1_comment(tags, values, source_v1_comment)
        if artwork is not None:
            _replace_front_cover(tags, artwork)
        if conductor_check is not None:
            conductor_check = replace(conductor_check, native=f"id3v2{_safe_output_version(tags)}")
        credit_checks = classical_credits.with_output_version(
            credit_checks, _safe_output_version(tags)
        )
        _save_rewritten_tags(tags, destination_path, values, source_v1_comment)
        song_artists.verify_song_artists(artist_check, destination_path, suffix=source_path.suffix)
        conductor.verify_conductor(conductor_check, destination_path, suffix=source_path.suffix)
        classical_credits.verify_credits(credit_checks, destination_path, suffix=source_path.suffix)
        if _audio_payload_digest(destination_path) != source_audio_digest:
            raise ID3WriteError("The staged copy did not preserve the source audio payload.")
        _require_mpeg_payload(destination_path, layers)
        if values.tag_patch is not None:
            from beatneat.audio.tag_editor import require_tag_patch_written

            require_tag_patch_written(destination_path, values.tag_patch, suffix=source_path.suffix)
        elif values.lyrics is None:
            _verify_managed_values(destination_path, values)
        if (
            movement is not None
            and mvin is not None
            and not id3_classical_tags_written(
                _load_tags_for_rewrite(destination_path), movement, mvin
            )
        ):
            raise ID3WriteError("The staged ID3 copy failed classical tag verification.")
        if values.disc_title is not None and values.disc_title.changes:
            disc_titles.verify_planned_title(
                _load_tags_for_rewrite(destination_path), values.disc_title, kind="id3"
            )
        if values.sort_names is not None and values.sort_names.changes():
            verify_planned_sorts(
                _load_tags_for_rewrite(destination_path), values.sort_names, kind="id3"
            )
        _verify_copied_v1_comment_removed(destination_path, values)
        if values.tag_patch is None:
            _verify_involved_people(destination_path, source_credits, values)
        tag_preservation.require_exact_credits(
            destination_path, source_path.suffix, values.exact_credits, label="ID3"
        )
        if artwork is not None:
            _verify_front_cover(destination_path, artwork)
        preservation.finish(
            destination_path, _format_label(source_path.suffix), lyrics=values.lyrics
        )
    except Exception as exc:
        discard_partial_copy(destination_path)
        if isinstance(exc, ID3WriteError):
            raise
        if isinstance(exc, OSError) and not isinstance(exc, MutagenError):
            # 0.7.60: the file system refused the copy; say so instead of blaming the tags.
            raise staging_os_error(exc, _format_label(source_path.suffix)) from exc
        # Mutagen can surface malformed or legacy frames as several ordinary
        # Python exception types (not only MutagenError). This is still a
        # controlled staging failure: the source was never touched and the
        # partial copy has just been removed. Keep the low-level cause chained
        # for diagnostics, but return one actionable domain-level error.
        raise ID3WriteError(
            "The staged ID3 copy could not be written and verified. The source may contain "
            "malformed or unsupported legacy ID3 frames; run the integrity audit or replace "
            "the damaged tag before retrying."
        ) from exc
    return destination_path


# The largest ID3v2 tag the rehearsal reads into memory (a tag declares at most 256 MiB; covers
# make most tags a few MiB). A larger tag is not rehearsed; the write still verifies it.
MAX_REHEARSED_TAG_BYTES = 64 * 1024 * 1024


def read_id3v2_tag_bytes(path: str | PathLike[str]) -> bytes | None:
    """The ID3v2 tag at the start of a file (header, body, footer), ``b""`` when it has none,
    ``None`` when it is too large to rehearse (0.7.55, read-only)."""

    with Path(path).open("rb") as stream:
        header = stream.read(10)
        if len(header) < 10 or not header.startswith(b"ID3"):
            return b""
        if any(value & 0x80 for value in header[6:10]):
            raise ID3WriteError("The source ID3 header is malformed; its tag size is unsafe.")
        size = (header[6] << 21) | (header[7] << 14) | (header[8] << 7) | header[9]
        size += 10 if header[5] & 0x10 else 0
        if size > MAX_REHEARSED_TAG_BYTES:
            return None
        body = stream.read(size)
    if len(body) != size:
        raise ID3WriteError("The source ID3 tag is shorter than its header declares.")
    return header + body


def _stored_tag_bytes(path: Path) -> bytes | None:
    """``read_id3v2_tag_bytes``, or ``None`` when the tag cannot be read whole (0.7.60).

    Only the keeping of unreadable frames uses it: a tag it cannot read keeps nothing extra and
    the write runs exactly as before (the preservation invariant still checks the result).
    """

    try:
        return read_id3v2_tag_bytes(path)
    except (ID3WriteError, OSError):
        return None


def _tags_from_bytes(data: bytes) -> Any:
    import io

    if not data:
        return cast(Any, ID3)()
    return cast(Any, ID3)(io.BytesIO(data), translate=False, load_v1=False)


def rehearse_id3_write(source: str | PathLike[str], values: ManagedID3Values) -> bool:
    """Rehearse ``stage_id3_copy``'s tag rewrite in memory, writing nothing (0.7.55).

    Write readiness (0.7.48) checked only the source's preconditions, so a repair batch learned
    at execute time that a planned value could not be written (example: the iTunes
    sound-check comments). This reads the source's ID3v2 tag, applies exactly the writer's frame
    changes and save (same version, same encodings, several values kept), parses the result
    back and runs the staged copy's checks that depend only on the tag: the exact credits, the
    involved-people list and the preservation invariant (the ID3v1 trailer, the audio payload
    and the managed values are verified when the copy is written). Raises the error the staged
    copy would raise (``ExactValueError``, ``TagPreservationError``, ``ID3WriteError``); returns
    ``False`` without a verdict for a format this rehearsal does not cover (every non-ID3
    container) or a tag over ``MAX_REHEARSED_TAG_BYTES``, ``True`` when the rehearsal passed.
    """

    import io

    from beatneat.audio import tag_preservation

    source_path = Path(source)
    if _container_format(source_path.suffix) is not None:
        return False
    try:
        data = read_id3v2_tag_bytes(source_path)
        if data is None:
            return False
        artist_check = song_artists.prepare_song_artists(source_path, values)
        conductor_check = conductor.prepare_planned_conductor(source_path, values.conductor)
        credit_checks = classical_credits.prepare_planned_credits(source_path, values)
        before = tag_preservation.capture_id3_tag_bytes(data)
        scope = tag_preservation.metadata_scope(values, _source_metadata(source_path))
        source_credits = _stored_involved_people_of(_tags_from_bytes(data))
        tags = _tags_from_bytes(data)
        _discard_unserializable_legacy_frames(tags)
        keep_unparsed_frames(tags, data, scope)
        keep_empty_text_frames(tags, data, scope)
        if values.song_artists is not None and values.song_artists.switch_from is not None:
            before = switch_to_v24(tags, scope, before)
            source_credits = _stored_involved_people_of(tags)
        if values.disc_title is not None and values.disc_title.changes:
            disc_titles.require_empty_id3_disc_title(source_path)
        disc_titles.add_planned_title(tags, values.disc_title, before, kind="id3")
        if values.sort_names is not None and values.sort_names.changes():
            prepare_sort_targets(
                tags, values.sort_names, kind="id3", path=source_path, before=before
            )
        _replace_managed_frames(tags, values)
        if values.planned_sorts is not None:
            apply_sort_names(tags, values.planned_sorts, kind="id3")
        movement = values.classical_tags
        mvin = apply_id3_classical_tags(tags, movement) if movement is not None else None
        if values.remove_copied_v1_comment is not None:
            # 0.7.57: the comment the staged copy's trailer would carry, as the writer finds it.
            _remove_copied_v1_comment(tags, values, _v1_comment_to_write(source_path, values))
        output_version = _safe_output_version(tags)
        if conductor_check is not None:
            conductor_check = replace(conductor_check, native=f"id3v2{output_version}")
        credit_checks = classical_credits.with_output_version(credit_checks, output_version)
        if output_version == 3 and values.musicbrainz is not None:
            _join_managed_musicbrainz_values(tags, values.musicbrainz)
        store_values_exactly(tags, output_version)
        buffer = io.BytesIO()
        tags.save(buffer, v1=0, v2_version=output_version, v23_sep=None, padding=lambda _i: 0)
        rendered = buffer.getvalue()
        song_artists.verify_rendered_song_artists(artist_check, rendered)
        conductor.verify_rendered_conductor(conductor_check, rendered)
        classical_credits.verify_rendered_credits(credit_checks, rendered)
        if values.disc_title is not None and values.disc_title.changes:
            disc_titles.verify_planned_title(
                _tags_from_bytes(rendered), values.disc_title, kind="id3"
            )
        if (
            movement is not None
            and mvin is not None
            and not id3_classical_tags_written(_tags_from_bytes(rendered), movement, mvin)
        ):
            raise ID3WriteError("The rehearsed ID3 tag failed classical tag verification.")
        if values.sort_names is not None and values.sort_names.changes():
            verify_planned_sorts(_tags_from_bytes(rendered), values.sort_names, kind="id3")
        # 0.8.65 (ASF3, item 5): the managed values read back as set. The staged copy checks
        # them once written; a value the tag library reads back otherwise (the genre "(255)",
        # say) is found here, so a batch leaves that file out before it starts.
        # Read back as ``read_id3_metadata`` reads the staged copy (the tag library translates
        # old genre numbers as it loads), not as the rehearsal's own untranslated parse.
        # As for the staged copy: a Tag editor change or a lyrics write sets only its own
        # frames, so the other managed values are not what the file should hold.
        if values.tag_patch is None and values.lyrics is None:
            read_back = cast(Any, ID3)(io.BytesIO(rendered), load_v1=False)
            mismatch = _managed_values_mismatch(_metadata_from_tags(read_back), values)
            if mismatch is not None:
                raise _translated_value_error(mismatch)
        if values.tag_patch is None:
            _verify_stored_involved_people(
                _stored_involved_people_of(_tags_from_bytes(rendered)), source_credits, values
            )
        else:
            from beatneat.audio.tag_editor import require_id3_patch_written

            require_id3_patch_written(rendered, values.tag_patch)
        after = tag_preservation.capture_id3_tag_bytes(rendered)
        tag_preservation.require_exact_credits_in(
            after, _without_id3v1_comment(source_path, values.exact_credits), label="ID3"
        )
        tag_preservation.require_preserved(
            before, after, scope, label=_format_label(source_path.suffix)
        )
    except ID3WriteError:
        raise
    except Exception as exc:
        raise ID3WriteError(
            "The tag rewrite could not be rehearsed: the source may contain malformed or "
            "unsupported legacy ID3 frames; run the integrity audit or replace the damaged tag."
        ) from exc
    return True


def _without_id3v1_comment(source: Path, exact: ExactCredits | None) -> ExactCredits | None:
    """The rehearsal's exact values: the ID3v1 comment is not in the in-memory tag (0.7.56).

    The trailer is written with the staged copy and verified there; here only its precondition
    is rehearsed (the file has a trailer: ``_v1_comment_to_write``).
    """

    if exact is None or exact.id3v1_comment is None:
        return exact
    from beatneat.audio import tag_preservation

    if tag_preservation.id3v1_comment(source) is None:
        raise ExactValueError(
            "The file has no ID3v1 trailer to restore the comment into.",
            field=ID3V1_COMMENT_FIELD,
            reason="id3v1_trailer_missing",
        )
    if (
        exact.composer is None
        and exact.producer is None
        and exact.publisher is None
        and not exact.id3_frames
    ):
        return None
    return replace(exact, id3v1_comment=None)


def stage_artwork_copy(
    source: str | PathLike[str],
    destination: str | PathLike[str],
    artwork: EmbeddedArtwork,
    *,
    keep_artist_list_version: bool = False,
) -> Path:
    """Create and verify a new copy whose APIC set is exactly one front cover."""

    source_path = Path(source)
    destination_path = Path(destination)
    backend_format = _container_format(source_path.suffix)
    if backend_format is not None:
        if source_path.resolve(strict=False) == destination_path.resolve(strict=False):
            raise ID3WriteError("The staged destination must be different from the source path.")
        if not source_path.is_file():
            raise ID3WriteError("The source media file is unavailable or is not a regular file.")
        if destination_path.exists():
            raise ID3WriteError("The staged destination already exists.")
        if not destination_path.parent.is_dir():
            raise ID3WriteError("The staged destination directory does not exist.")
        try:
            with read_slot():
                shutil.copy2(source_path, destination_path)
            from beatneat.audio.formats import media_backend

            return media_backend(backend_format).replace_artwork_in_staged_copy(
                destination_path, artwork
            )
        except Exception:
            discard_partial_copy(destination_path)
            raise
    layers = _mpeg_layers_for(source_path.suffix)
    if source_path.resolve(strict=False) == destination_path.resolve(strict=False):
        raise ID3WriteError("The staged destination must be different from the source path.")
    if not source_path.is_file():
        raise ID3WriteError("The source MP3 is unavailable or is not a regular file.")
    if destination_path.exists():
        raise ID3WriteError("The staged destination already exists.")
    if not destination_path.parent.is_dir():
        raise ID3WriteError("The staged destination directory does not exist.")

    try:
        _require_mpeg_payload(source_path, layers)
        with read_slot():
            shutil.copy2(source_path, destination_path)
        replace_artwork_in_staged_copy(
            destination_path,
            artwork,
            expected_media_suffix=source_path.suffix,
            keep_artist_list_version=keep_artist_list_version,
        )
    except Exception as exc:
        discard_partial_copy(destination_path)
        if isinstance(exc, ID3WriteError):
            raise
        if isinstance(exc, OSError) and not isinstance(exc, MutagenError):
            raise staging_os_error(exc, "artwork") from exc
        if isinstance(exc, (MutagenError, OSError, TypeError, ValueError)):
            raise ID3WriteError(
                "The staged artwork copy could not be written and verified."
            ) from exc
        raise
    return destination_path


def replace_artwork_in_staged_copy(
    staged: str | PathLike[str],
    artwork: EmbeddedArtwork,
    *,
    expected_media_suffix: str | None = None,
    keep_artist_list_version: bool = False,
) -> Path:
    """Replace APIC frames in an already-controlled regular staged copy and verify it."""

    staged_path = Path(staged)
    from beatneat.audio.formats import MP4, media_backend, media_format_for_suffix
    from beatneat.audio.media import is_mp4_container

    expected_format = (
        None if expected_media_suffix is None else media_format_for_suffix(expected_media_suffix)
    )
    if expected_media_suffix is not None and expected_format is None:
        raise ID3WriteError("The staged artwork copy has an unsupported media format.")
    # A staged transaction path deliberately has a neutral ``.stage`` suffix, so the reviewed
    # source suffix is the format authority. Reject an MP4 container before the bounded MPEG sync
    # scan: arbitrary MP4 bytes can contain an MPEG-like pattern and must never grant ID3 authority.
    if (
        expected_format is not None
        and expected_format.mpeg_layers
        and is_mp4_container(staged_path)
    ):
        raise ID3WriteError("The source is not a verified MPEG Layer III file.")
    if expected_format is not None:
        backend_format = None if expected_format.mpeg_layers else expected_format
    else:
        backend_format = _container_format(staged_path.suffix)
        if backend_format is None and is_mp4_container(staged_path):
            backend_format = MP4
    if backend_format is not None:
        return media_backend(backend_format).replace_artwork_in_staged_copy(staged_path, artwork)
    layers = _mpeg_layers_for(
        staged_path.suffix if expected_media_suffix is None else expected_media_suffix
    )
    if not staged_path.is_file():
        raise ID3WriteError("The staged artwork copy is unavailable or is not a regular file.")
    _require_mpeg_payload(staged_path, layers)
    source_audio_digest = _audio_payload_digest(staged_path)
    from beatneat.audio import tag_preservation

    format_suffix = expected_media_suffix or staged_path.suffix
    try:
        # 0.7.54: a cover write manages the front cover and nothing else.
        cover = tag_preservation.cover_scope()
        preservation = tag_preservation.PreservationCheck.start(staged_path, format_suffix, cover)
        source_v1_comment = tag_preservation.id3v1_comment(staged_path)
        tags = _load_tags_for_rewrite(staged_path)
        song_artists.keep_id3_version(tags, keep_artist_list_version)
        _discard_unserializable_legacy_frames(tags)
        stored = _stored_tag_bytes(staged_path)
        keep_unparsed_frames(tags, stored, cover)
        keep_empty_text_frames(tags, stored, cover)  # 0.7.90 (part B)
        _replace_front_cover(tags, artwork)
        _save_rewritten_tags(tags, staged_path, None, source_v1_comment)
        if _audio_payload_digest(staged_path) != source_audio_digest:
            raise ID3WriteError(
                "The staged artwork copy did not preserve the source audio payload."
            )
        _require_mpeg_payload(staged_path, layers)
        _verify_front_cover(staged_path, artwork)
        preservation.finish(staged_path, _format_label(format_suffix))
    except Exception as exc:
        if isinstance(exc, ID3WriteError):
            raise
        if isinstance(exc, (MutagenError, OSError, TypeError, ValueError)):
            raise ID3WriteError(
                "The staged artwork copy could not be written and verified."
            ) from exc
        raise
    return staged_path


_FRONT_COVER_PICTURE_TYPES = frozenset({0, 3})


def _replace_front_cover(tags: Any, artwork: EmbeddedArtwork) -> None:
    """Make ``artwork`` the only front cover, first among the pictures (0.7.54).

    Pictures of type 3 (front cover) and 0 ("other", where iTunes and older taggers store the
    cover) are replaced; every other picture (back cover, leaflet, media, artist ...) is kept in
    its order after the new front cover. Until 0.7.54 every picture was replaced.
    """

    kept = [
        frame
        for frame in tags.getall("APIC")
        if int(getattr(frame, "type", 0)) not in _FRONT_COVER_PICTURE_TYPES
    ]
    tags.delall("APIC")
    apic_factory = cast(Any, APIC)
    cover = apic_factory(
        encoding=3,
        mime=artwork.mime_type,
        type=3,
        desc=artwork.description,
        data=artwork.data,
    )
    tags.add(cover)
    for frame in kept:
        if frame.HashKey == cover.HashKey:
            raise ID3WriteError(
                "A kept picture has the new front cover's description; the cover cannot be "
                "added without replacing it."
            )
        tags.add(frame)


def _verify_front_cover(path: Path, artwork: EmbeddedArtwork) -> None:
    verify_id3_front_cover(_load_or_create_tags(path), artwork)


def verify_id3_front_cover(tags: Any, artwork: EmbeddedArtwork) -> None:
    """Verify the exact front cover in a reloaded ID3 tag."""

    written = tags.getall("APIC")
    fronts = [
        frame for frame in written if int(getattr(frame, "type", 0)) in _FRONT_COVER_PICTURE_TYPES
    ]
    if (
        len(fronts) != 1
        or not written
        or written[0] is not fronts[0]
        or written[0].type != 3
        or written[0].mime != artwork.mime_type
        or written[0].desc != artwork.description
        or written[0].data != artwork.data
    ):
        raise ID3WriteError("The staged copy failed embedded-artwork verification.")


def _load_or_create_tags(path: Path) -> Any:
    id3_factory = cast(Any, ID3)
    try:
        return id3_factory(path)
    except ID3NoHeaderError:
        return id3_factory()


@dataclass(frozen=True, slots=True)
class _StoredInvolvedPeople:
    """The involved-people frames exactly as a tag stores them (0.7.51).

    ``tipl``/``ipls`` hold the role/person pairs of every TIPL or IPLS frame (``None`` when the
    tag has no such frame) and ``tmcl`` the musician credits. Mutagen's v2.4 translation turns an
    IPLS frame into TIPL and drops an IPLS frame beside a TIPL frame; the reader reports the
    producer of the translated list, which is TIPL when the tag stores one and IPLS otherwise.
    """

    tipl: tuple[tuple[str, str], ...] | None
    ipls: tuple[tuple[str, str], ...] | None
    tmcl: tuple[tuple[str, str], ...] | None

    @property
    def read_view(self) -> tuple[tuple[str, str], ...]:
        """The pairs the reader's producer comes from."""

        return self.tipl if self.tipl is not None else self.ipls or ()

    @property
    def all_pairs(self) -> tuple[tuple[str, str], ...]:
        return (self.tipl or ()) + (self.ipls or ())


def _stored_involved_people(path: Path) -> _StoredInvolvedPeople:
    """Read the involved-people frames of a file without translating them (0.7.51)."""

    id3_factory = cast(Any, ID3)
    try:
        tags = id3_factory(path, translate=False)
    except ID3NoHeaderError:
        return _StoredInvolvedPeople(None, None, None)
    return _stored_involved_people_of(tags)


def _stored_involved_people_of(tags: Any) -> _StoredInvolvedPeople:
    """The involved-people frames of a loaded, untranslated tag (0.7.55: shared by the
    rehearsal, which reads the rewritten tag from memory)."""

    def pairs(frame_id: str) -> tuple[tuple[str, str], ...] | None:
        frames = tags.getall(frame_id)
        if not frames:
            return None
        return tuple(
            (str(role), str(person))
            for frame in frames
            for role, person in getattr(frame, "people", ())
        )

    return _StoredInvolvedPeople(pairs("TIPL"), pairs("IPLS"), pairs("TMCL"))


def _load_tags_for_rewrite(path: Path) -> Any:
    """The tag to rewrite, exactly as the file stores its frames (0.7.54).

    Until 0.7.54 the rewrite applied Mutagen's ID3v2.4 translation (``update_to_v24``) first,
    which changes frames the write does not manage: an ID3v2.3 tag's TYER/TDAT/TIME became TDRC
    (on a cover write too), TORY became TDOR, IPLS became TIPL (0.7.51 wrote it back), an IPLS
    frame beside TIPL was dropped (0.7.51 kept it), and RVAD (volume adjustment), TRDA, TSIZ and
    the unknown EQUA were deleted. The frames are now rewritten as stored; the managed frames
    are replaced as before (the date: every TDRC, TYER, TDAT and TIME frame, then TDRC).

    0.7.56: without the ID3v1 trailer. Mutagen merges the trailer's fields into the loaded tag
    as frames the ID3v2 tag lacks, and the save then stored them for real: every write of an MP3
    whose trailer has a comment and whose ID3v2 tag has no plain comment added a frame
    "COMM:ID3v1 Comment:eng", unseen by the preservation check, which merged the same way. The
    trailer is rebuilt by the save and its comment written back (``_restore_id3v1_comment``).
    """

    id3_factory = cast(Any, ID3)
    try:
        return id3_factory(path, translate=False, load_v1=False)
    except ID3NoHeaderError:
        return id3_factory()


def _save_rewritten_tags(
    tags: Any, path: Path, values: ManagedID3Values | None, v1_comment: bytes | None
) -> None:
    """Save a rewritten tag keeping every stored value (0.7.54).

    Several values of one text frame are kept as several values (null-separated, as ID3v2.4
    stores them and Mutagen reads them): until 0.7.54 an ID3v2.3 save joined them with "/" into
    one value. The managed MusicBrainz identifiers keep their ID3v2.3 form ("/"-joined, as
    MusicBrainz Picard writes them). The ID3v1 trailer's comment, which no ID3v2 frame mirrors,
    is written back (Mutagen regenerates the trailer from the ID3v2 frames).

    0.7.55: a Latin-1 frame whose values an ID3v2.3 tag cannot store so that they read back is
    written as UTF-16 (``store_values_exactly``).
    """

    output_version = _safe_output_version(tags)
    if output_version == 3 and values is not None and values.musicbrainz is not None:
        _join_managed_musicbrainz_values(tags, values.musicbrainz)
    store_values_exactly(tags, output_version)
    if values is not None and (
        values.lyrics is not None or values.tag_patch is not None or values.inbox is not None
    ):
        from beatneat.audio.tag_preservation import id3v1_trailer

        original = id3v1_trailer(path, strict=True)
        wanted = original
        patch = values.inbox.tags if values.inbox is not None else values.tag_patch
        if patch is not None:
            from beatneat.audio.tag_editor import clear_id3v1_fallback

            wanted = clear_id3v1_fallback(original, patch)
        tags.save(path, v1=0, v2_version=output_version, v23_sep=None)
        if wanted is not None:
            with path.open("ab") as stream:
                stream.write(wanted)
        if id3v1_trailer(path, strict=True) != wanted:
            raise ID3WriteError("The staged copy did not preserve the legacy ID3 tag.")
        return
    tags.save(path, v1=1, v2_version=output_version, v23_sep=None)
    if v1_comment is not None:
        _restore_id3v1_comment(path, v1_comment)


def _ends_with_an_empty_value(frame: Any) -> bool:
    text = getattr(frame, "text", None)
    if isinstance(text, list) and len(text) >= 2 and text[-1] == "":
        return True
    people = getattr(frame, "people", None)
    return bool(
        isinstance(people, list)
        and people
        and any(str(value) == "" for value in list(people[-1])[1:])
    )


def _frame_reads_back(frame: Any, version: int) -> bool:
    """Whether ``frame``, saved alone into an in-memory tag of ``version``, reads back with
    exactly its values (the encoding aside)."""

    import io

    from beatneat.audio import tag_preservation

    try:
        tags = cast(Any, ID3)()
        tags.add(copy.deepcopy(frame))
        buffer = io.BytesIO()
        tags.save(buffer, v1=0, v2_version=version, v23_sep=None, padding=lambda _info: 0)
        buffer.seek(0)
        frames = list(cast(Any, ID3)(buffer, translate=False, load_v1=False).values())
    except (MutagenError, ValueError, TypeError, KeyError, UnicodeError, OverflowError):
        return False
    return len(frames) == 1 and (
        tag_preservation.id3_frame_value(frames[0]) == tag_preservation.id3_frame_value(frame)
    )


def store_values_exactly(tags: Any, output_version: int) -> tuple[str, ...]:
    """Give UTF-16 to every Latin-1 frame an ID3v2.3 save would not store exactly (0.7.55).

    Mutagen's ID3v2.3 reader takes NUL bytes at the end of a text frame for padding, so a
    Latin-1 frame whose last value is empty reads back without it: iTunes' sound-check comment
    ``COMM:iTunNORM:eng`` ("value", "") in an ID3v2.4 source. A random sample of 300 MP3s
    found such a frame in about one file in five, and since 0.7.54 the tag preservation invariant
    refused every metadata or cover write of them (until then the empty value was dropped, or
    joined with "/"). In UTF-16 every value carries a byte-order mark, so the empty value
    survives; only the encoding changes (normalization 1). A frame UTF-16 would not fix either
    is left as it is, for the invariant to name. Returns the frame keys it changed.
    """

    if output_version != 3:
        return ()
    changed: list[str] = []
    for frame in list(tags.values()):
        if int(getattr(frame, "encoding", -1)) != 0 or not _ends_with_an_empty_value(frame):
            continue
        if _frame_reads_back(frame, 3):
            continue
        candidate = copy.deepcopy(frame)
        candidate.encoding = _UTF16
        if _frame_reads_back(candidate, 3):
            frame.encoding = _UTF16
            changed.append(str(frame.HashKey))
    return tuple(changed)


def _join_managed_musicbrainz_values(tags: Any, plan: MusicBrainzTags) -> None:
    from beatneat.audio.release_identity import field_of_key

    managed = set(plan.managed_fields())
    for frame in tags.getall("TXXX"):
        if field_of_key(f"TXXX:{frame.desc}") in managed and len(frame.text) > 1:
            frame.text = ["/".join(str(text) for text in frame.text)]


def _v1_comment_to_write(source: Path, values: ManagedID3Values) -> bytes | None:
    """The ID3v1 comment a write puts back into the regenerated trailer.

    The source's own (0.7.54), or the one a credits repair restores (0.7.56,
    ``ExactCredits.id3v1_comment``): the trailer the save regenerates must already exist (the
    save only updates a trailer, it never adds one), else the repair is refused for the field.
    """

    from beatneat.audio import tag_preservation

    current = tag_preservation.id3v1_comment(source)
    exact = values.exact_credits
    if exact is None or exact.id3v1_comment is None:
        return current
    if current is None:
        raise ExactValueError(
            "The file has no ID3v1 trailer to restore the comment into.",
            field=ID3V1_COMMENT_FIELD,
            reason="id3v1_trailer_missing",
        )
    return exact.id3v1_comment.encode("latin-1")


def _restore_id3v1_comment(path: Path, comment: bytes) -> None:
    """Write the source's ID3v1 comment back into the regenerated trailer (0.7.54).

    Mutagen builds the trailer from the ID3v2 frames and leaves its comment empty unless the
    tag holds a COMM frame without description. A 28-byte comment fits beside an ID3v1.1 track
    number; a longer one is kept whole and the trailer then carries no track number (TRCK does).
    """

    text = comment.rstrip(b"\x00")
    if not text:
        return
    size = path.stat().st_size
    if size < 128:
        return
    with path.open("r+b") as stream:
        stream.seek(size - 128)
        trailer = bytearray(stream.read(128))
        if not trailer.startswith(b"TAG"):
            return
        has_track = trailer[125] == 0 and trailer[126] != 0
        if len(text) <= 28 and has_track:
            trailer[97:125] = text.ljust(28, b"\x00")
        else:
            trailer[97:127] = text[:30].ljust(30, b"\x00")
        stream.seek(size - 128)
        stream.write(bytes(trailer))
        stream.flush()


def keep_unparsed_frames(tags: Any, data: bytes | None, scope: Any) -> tuple[str, ...]:
    """Write back, byte for byte, the frames Mutagen cannot read at all (0.7.60).

    Example: "Al Dimeola - Beyond The Mirage.mp3" (ID3v2.3) holds a TOPE
    (original artist) frame and a TENC (encoded by) frame that contain only their encoding byte,
    and a WXXX (user URL) frame with an empty description and no URL. Mutagen drops such frames
    as junk when it loads a tag, so every save dropped them and the tag preservation invariant
    refused every write of the file ("a frame no reader can parse would be dropped").

    Each such frame of the tag ``data`` (``tag_preservation.unparsed_id3_frames``) is given back
    to Mutagen as an unknown frame, which a save of the same tag version writes verbatim: the
    staged copy keeps exactly the stored bytes, header flags included. A frame of a field the
    write manages (``scope``: an empty title of a write that sets the title) is not kept; the
    write replaces it, as before. Returns the IDs of the frames kept. ``data`` ``None`` (a tag
    too large to read) or a tag Mutagen loaded as another version keeps nothing.
    """

    if not data or len(data) < 10:
        return ()
    from beatneat.audio import tag_preservation

    if getattr(tags, "_unknown_v2_version", None) != data[3]:
        return ()
    unknown = getattr(tags, "unknown_frames", None)
    if not isinstance(unknown, list):
        return ()
    kept: list[str] = []
    for frame_id, raw in tag_preservation.unparsed_id3_frames(data):
        if scope is not None and scope.manages(tag_preservation.unreadable_item(frame_id)):
            continue
        unknown.append(raw)
        kept.append(frame_id)
    return tuple(kept)


def keep_empty_text_frames(tags: Any, data: bytes | None, scope: Any) -> tuple[str, ...]:
    """Write back, byte for byte, the text frames that hold no text (0.7.90 part B).

    Example: "Marshall Marz Mason - Ghetto Blues.mp3" (ID3v2.3, an mp3.com
    download) holds TCOP and TCOM frames of only their encoding byte and a UTF-16 byte-order
    mark. Mutagen reads each as ``text=[""]``, but its save skips every text frame whose text
    joins to nothing, so the staged copy lost both and the tag preservation invariant refused
    the tranche's write ("would change tag data this metadata write does not manage: TCOP (ID3)
    (removed: 1 value(s) before, 0 after); TCOM (ID3) ..."). Each such frame of the stored tag
    ``data`` (``tag_preservation.empty_text_id3_frames``) whose loaded frame is still empty is
    given back to Mutagen as an unknown frame, which a save of the same tag version writes
    verbatim (as ``keep_unparsed_frames`` does): the staged copy keeps exactly the stored
    bytes. A frame of a field the write manages (``scope``: an empty TRCK of a write that sets
    the track) is not kept; the write replaces or removes it, as before. Returns the IDs kept.
    ``data`` ``None`` (a tag too large to read) or a tag Mutagen loaded as another version keeps
    nothing.
    """

    if not data or len(data) < 10:
        return ()
    from mutagen.id3 import TextFrame

    from beatneat.audio import tag_preservation

    if getattr(tags, "_unknown_v2_version", None) != data[3]:
        return ()
    unknown = getattr(tags, "unknown_frames", None)
    if not isinstance(unknown, list):
        return ()
    kept: list[str] = []
    for frame_id, hash_key, raw in tag_preservation.empty_text_id3_frames(data):
        loaded = tags.get(hash_key)
        if not isinstance(loaded, TextFrame) or str(loaded) != "":
            # Merged with a frame that holds text (the save keeps it), or already gone.
            continue
        item = tag_preservation.id3_frame_item(loaded)
        if scope is not None and item is not None and scope.manages(item, tag_system="id3"):
            continue
        unknown.append(raw)
        kept.append(frame_id)
    return tuple(kept)


def _discard_unserializable_legacy_frames(tags: Any) -> tuple[str, ...]:
    """Drop only malformed LINK recovery frames that Mutagen cannot serialize.

    Mutagen represents some damaged legacy link frames as synthetic ``LINK`` objects so the
    remainder of the tag can still be read. A corrupt embedded frame identifier (for example the
    mixed-case ``WCOh`` observed in a real tag) cannot be written as ID3v2.3 or ID3v2.4 and
    previously caused the entire safe staged write to fail. Such an identifier was never a valid
    ID3 frame, so retaining it byte-for-byte is impossible. Remove only that invalid recovery
    object from the staged copy; valid frames, artwork, comments, and the source audio remain
    protected by the existing digest and managed-value verification.
    """

    discarded: list[str] = []
    for key, frame in tuple(tags.items()):
        if getattr(frame, "FrameID", None) != "LINK":
            continue
        linked_frame_id = getattr(frame, "frameid", None)
        if isinstance(linked_frame_id, str) and re.fullmatch(r"[A-Z0-9]{4}", linked_frame_id):
            continue
        tags.pop(key, None)
        discarded.append(str(key))
    return tuple(discarded)


def _replace_managed_frames(tags: Any, values: ManagedID3Values) -> None:
    song_artists.keep_id3_version(tags, values.keep_artist_list_version)
    song_artists.apply_song_artists(tags, values, kind="id3")
    if values.tag_patch is None and values.conductor and values.conductor.value:
        conductor.apply_conductor(tags, values.conductor.value, kind="id3")
    classical_credits.apply_planned_credits(tags, values, kind="id3")
    if (
        values.sort_names is not None
        and tags.size
        and ("TSOP" in tags or "TSO2" in tags or values.sort_names.status in {"ready", "present"})
    ):
        # Existing sorts keep their version even without an addition this time.
        tags._beatneat_keep_version = True
    if values.tag_patch is not None:
        from beatneat.audio.tag_editor import apply_id3_patch

        apply_id3_patch(tags, values.tag_patch)
        return
    if values.lyrics is not None:
        tags.add(
            cast(Any, USLT)(
                encoding=1,
                lang=ID3_LYRICS_LANGUAGE,
                desc=ID3_LYRICS_DESCRIPTION,
                text=values.lyrics,
            )
        )
        return
    # 0.7.56: a genre frame the reader already reads the managed genre from is kept exactly,
    # with every genre it holds. Replacing it with the managed (first) genre dropped the
    # others from every write of a file with several genres, and the preservation invariant
    # allowed it, the genre being managed.
    several = values.genres
    keep_genre = several is None and _reader_genre_unchanged(tags, values.genre)
    managed_frame_ids = (
        "TIT2",
        "TPE1",
        "TPE2",
        "TALB",
        "TRCK",
        "TPOS",
        "TDRC",
        "TYER",
        "TDAT",
        "TIME",
        *(() if keep_genre else ("TCON",)),
    )
    for frame_id in managed_frame_ids:
        tags.delall(frame_id)

    _add_text(tags, TIT2, values.title)
    _add_text(tags, TPE1, values.artist)
    _add_text(tags, TPE2, values.album_artist)
    _add_text(tags, TALB, values.album)
    _add_text(tags, TRCK, _format_position(values.track_number, values.track_total))
    _add_text(tags, TPOS, _format_position(values.disc_number, values.disc_total))
    _add_text(tags, TDRC, values.date)
    if several is not None:
        # 0.8.36 part LM: several genres in the tag version's form (ID3v2.4: separate
        # values; ID3v2.3: one value joined with ";" by default, which Plex splits).
        form = value_form(values.genre_format, _genre_container(tags))
        tags.add(cast(Any, TCON)(encoding=1, text=list(stored_genre_values(several, form))))
    elif not keep_genre:
        _add_text(tags, TCON, values.genre)
    # 0.7.51: a producer the write sets to what the file already reads keeps the involved-people
    # list exactly; a changed producer replaces only the producer entries of that list. A
    # composer or publisher frame holding exactly the set value is kept as it is (a frame with
    # several values is still replaced: an ID3v2.3 save joins them with "/", which the reader
    # would read as another value).
    exact = values.exact_credits
    if exact is not None and exact.composer is not None:
        # 0.7.54: a credits repair writes the exact values its evidence holds.
        tags.delall("TCOM")
        tags.add(cast(Any, TCOM)(encoding=1, text=list(exact.composer)))
    elif values.composer is not None and not _reader_value_unchanged(tags, "TCOM", values.composer):
        tags.delall("TCOM")
        _add_text(tags, TCOM, values.composer)
    if values.involved_people is not None:
        # 0.7.54: a credits repair writes the exact list its evidence holds.
        _write_involved_people(tags, values.involved_people)
    elif exact is not None and exact.producer is not None:
        _replace_involved_role(tags, PRODUCER_ROLE, exact.producer)
    elif values.producer is not None and not credit_unchanged(
        _read_view_involved_people(tags, PRODUCER_ROLE), values.producer
    ):
        _replace_involved_role(tags, PRODUCER_ROLE, credit_entries(values.producer))
    if exact is not None and exact.publisher is not None:
        tags.delall("TPUB")
        tags.add(cast(Any, TPUB)(encoding=1, text=list(exact.publisher)))
    elif values.publisher is not None and not _reader_value_unchanged(
        tags, "TPUB", values.publisher
    ):
        tags.delall("TPUB")
        _add_text(tags, TPUB, values.publisher)
    if exact is not None:
        for key, frame_values in exact.id3_frames:
            _write_exact_frame(tags, key, frame_values)
    if values.musicbrainz is not None:
        apply_id3_musicbrainz(tags, values.musicbrainz)
    if values.album_frames is not None:
        # 0.7.95 (ruling cl): the frames a compilation rip left, aligned with the album.
        apply_id3_album_frames(tags, values.album_frames)
    if values.user_frames is not None:
        # 0.7.98 part A: a removed duplicate's ratings and play counts.
        if values.user_frames.tag_system != "id3":
            raise ID3WriteError("The planned rating frames are not ID3 frames.")
        apply_id3_user_frames(tags, values.user_frames)


def _write_exact_frame(tags: Any, key: str, frame_values: tuple[str, ...]) -> None:
    """Give one existing text frame exactly ``frame_values`` (0.7.54, a repair of "/" joins)."""

    frame = tags.get(key)
    if frame is None:
        raise ExactValueError(
            f"The frame {key} to restore is no longer in the file.",
            field=key,
            reason="frame_missing",
        )
    # 0.7.55: the rule the planner shares (``exact_frame_refusal``), then the encoding that
    # stores these values so they read back exactly in the version this tag is saved as (a
    # Latin-1 frame whose last value is empty becomes UTF-16 in an ID3v2.3 tag).
    refusal = exact_frame_refusal(key, frame_values)
    encoding = (
        None
        if refusal is not None
        else exact_frame_encoding(
            key,
            frame_values,
            current_encoding=int(frame.encoding),
            version=_safe_output_version(tags),
        )
    )
    if encoding is None:
        reason = refusal or "joined_frame_not_representable"
        raise ExactValueError(
            f"The frame {key} cannot be written back exactly ({reason}).",
            field=key,
            reason=reason,
        )
    frame.text = list(frame_values)
    frame.encoding = encoding


def _reader_genre_unchanged(tags: Any, genre: str | None) -> bool:
    """Whether the reader already reads ``genre`` from the file's one genre frame (0.7.56).

    The reader takes the first non-blank genre of the frame as Mutagen translates it (numeric
    references become names); the rewrite loads the frame untranslated, so it is translated
    here the same way.
    """

    frames = tags.getall("TCON")
    if genre is None or len(frames) != 1:
        return False
    try:
        genres = [str(value).strip() for value in frames[0].genres]
    except (ValueError, TypeError):
        return False
    first = next((value for value in genres if value), None)
    return first == genre


def _reader_value_unchanged(tags: Any, frame_id: str, value: str) -> bool:
    """Whether the reader already reads ``value`` from the frame (0.7.51, 0.7.54).

    The frame is then kept exactly, with every value it holds: since 0.7.54 a rewrite keeps
    several values of a frame as several values, so a frame such as TCOM "A" + "B", whose
    reader value is "A", no longer has to be replaced by its first value.
    """

    return bool(tags.getall(frame_id)) and credit_unchanged(frame_text(tags, frame_id), value)


def _write_involved_people(tags: Any, people: InvolvedPeople) -> None:
    """Replace every TIPL and IPLS frame with exactly ``people`` (0.7.54, credits repair)."""

    tags.delall("TIPL")
    tags.delall("IPLS")
    factory = cast(Any, TIPL if people.frame_id == "TIPL" else IPLS)
    persons = tuple(text for pair in people.pairs for text in pair)
    tags.add(
        factory(
            encoding=_credit_encoding(0, persons),
            people=[list(pair) for pair in people.pairs],
        )
    )


def _involved_people_frames(tags: Any) -> list[Any]:
    return [frame for frame_id in ("TIPL", "IPLS") for frame in tags.getall(frame_id)]


def _read_view_involved_people(tags: Any, role: str) -> str | None:
    """``role`` as the reader reads it: from TIPL when the tag has one, else from IPLS."""

    tipl = tags.getall("TIPL")
    return involved_people_text(tipl if tipl else tags.getall("IPLS"), role)


def _replace_involved_role(tags: Any, role: str, persons: tuple[str, ...]) -> None:
    """Replace ``role``'s entries in the involved-people frames, keeping every other pair (0.7.51).

    The new entries go where the role already is (in each frame that names it), else to the end
    of the first frame; a tag without an involved-people frame gains a TIPL frame. With no
    ``persons`` the role's entries are removed, and a frame only when nothing else is left in it.
    """

    frames = _involved_people_frames(tags)
    if not frames:
        if persons:
            tipl_factory = cast(Any, TIPL)
            tags.add(
                tipl_factory(
                    encoding=_credit_encoding(1, persons),
                    people=[[role, person] for person in persons],
                )
            )
        return
    holders = [
        frame
        for frame in frames
        if any(len(pair) >= 2 and is_role(pair[0], role) for pair in frame.people)
    ] or frames[:1]
    for frame in holders:
        people = replace_role_entries(frame.people, role, persons)
        if people:
            frame.people = people
            frame.encoding = _credit_encoding(frame.encoding, persons)
        else:
            tags.delall(frame.FrameID)


def _credit_encoding(encoding: int, persons: tuple[str, ...]) -> int:
    """The frame's own text encoding, raised to UTF-16 when Latin-1 cannot hold a new name."""

    if encoding != 0:
        return encoding
    try:
        for person in persons:
            person.encode("latin-1")
    except UnicodeEncodeError:
        return 1
    return 0


def _genre_container(tags: Any) -> GenreContainer:
    """The ID3 version a save of ``tags`` writes, as a genre container (0.8.36 part LM)."""

    try:
        return "id3v24" if _safe_output_version(tags) == 4 else "id3v23"
    except ID3WriteError:  # the save refuses the same tag
        return "id3v23"


def several_genres_read_back(actual: tuple[str, ...], expected: ManagedID3Values) -> bool:
    """Whether a reader reading ``actual`` genres finds the several genres ``expected`` wrote,
    in any container form of its ``genre_format`` (0.8.36 part LM)."""

    if expected.genres is None:
        return True
    return any(
        actual == read_back_genres(expected.genres, value_form(expected.genre_format, container))
        for container in GENRE_CONTAINERS
    )


def _safe_output_version(tags: Any) -> int:
    unknown_frames = getattr(tags, "unknown_frames", ())
    if switched(tags) and not unknown_frames:
        return 4
    if not unknown_frames:
        # A planned addition can request the current version. TMOO and TMCL exist only in
        # ID3v2.4. A list of separate artists stays separate in ID3v2.3 too, but some servers
        # then combine the names. A tag holding any of these keeps its version, whatever the
        # settings say. Other fields change no policy.
        return (
            4
            if getattr(tags, "version", ())[1:2] == (4,)
            and (
                "TMOO" in tags
                or "TMCL" in tags
                or getattr(tags, "_beatneat_keep_version", False)
                or song_artists.holds_separate_names(tags)
            )
            else 3
        )
    unknown_version = getattr(tags, "_unknown_v2_version", None)
    if unknown_version == 4:
        return 4
    if unknown_version == 3:
        return 3
    raise ID3WriteError("Unknown legacy ID3 frames cannot be converted without data loss.")


def _add_text(tags: Any, frame_type: Any, value: str | None) -> None:
    if value is not None:
        tags.add(frame_type(encoding=1, text=[value]))


def _format_position(number: int | None, total: int | None) -> str | None:
    if number is None:
        return None
    return str(number) if total is None else f"{number}/{total}"


class ManagedValueTranslated(ID3WriteError):
    """A managed value the tag library itself changes on save (0.8.65, ASF3 item 5).

    Example: the genre "(255)", an old ID3v1 genre code, is stored as written but read back as
    "Unknown" (so are "(12)", "(RX)" and a bare "80"), so a staged copy holding it never
    verifies. A value typed in Review or sent by a catalog can be one. ``field`` names the
    value; ``written`` and ``read_back`` are what was set and what the file reads.
    """

    def __init__(self, message: str, *, field: str, written: object, read_back: object) -> None:
        super().__init__(message)
        self.field = field
        self.written = written
        self.read_back = read_back


def _managed_values_mismatch(
    actual: ID3Metadata, expected: ManagedID3Values
) -> tuple[str, object, object] | None:
    """The first managed field whose read-back differs from ``expected``: (field, set, read)."""

    expected_artists = () if expected.artist is None else (expected.artist,)
    expected_subset = ID3Metadata(
        title=expected.title,
        artists=expected_artists,
        album_artist=expected.album_artist,
        album=expected.album,
        track_number=expected.track_number,
        track_total=expected.track_total,
        disc_number=expected.disc_number,
        disc_total=expected.disc_total,
        date=expected.date,
        year=int(expected.date[:4]) if expected.date and expected.date[:4].isdigit() else None,
        # 0.8.36 part LM: several genres are checked as the reader splits them (below).
        genre=actual.genre if expected.genres is not None else expected.genre,
        artwork_count=actual.artwork_count,
        composer=actual.composer if expected.composer is None else expected.composer,
        producer=actual.producer if expected.producer is None else expected.producer,
        publisher=actual.publisher if expected.publisher is None else expected.publisher,
        genres=actual.genres,
        # The staged writer separately verifies the exact frame values and any retained total.
        work=actual.work,
        movement_name=actual.movement_name,
        movement_number=actual.movement_number,
    )
    if actual != expected_subset:
        for field in dataclasses.fields(ID3Metadata):
            written = getattr(expected_subset, field.name)
            read_back = getattr(actual, field.name)
            if written != read_back:
                return field.name, written, read_back
    if not several_genres_read_back(actual.genres, expected):
        return "genres", expected.genres, actual.genres
    return None


def _translated_value_error(mismatch: tuple[str, object, object]) -> ID3WriteError:
    """The refusal of a value that does not read back as set (0.8.65, ASF3 item 5)."""

    field, written, read_back = mismatch
    if field == "genre" and isinstance(written, str) and written:
        return ManagedValueTranslated(
            f'Its genre "{written}" is an old ID3v1 genre code, which reads back as '
            f'"{read_back}". Choose a genre for it in Review, then apply it again.',
            field=field,
            written=written,
            read_back=read_back,
        )
    return ManagedValueTranslated(
        f"Its {field.replace('_', ' ')} {written!r} would read back as {read_back!r} once written.",
        field=field,
        written=written,
        read_back=read_back,
    )


def _verify_managed_values(path: Path, expected: ManagedID3Values) -> None:
    actual = read_id3_metadata(path)
    if _managed_values_mismatch(actual, expected) is not None:
        raise ID3WriteError("The staged copy failed managed-tag verification.")
    if expected.musicbrainz is not None and not musicbrainz_values_written(
        _load_or_create_tags(path), expected.musicbrainz
    ):
        raise ID3WriteError("The staged copy failed MusicBrainz identifier verification.")
    if expected.album_frames is not None and not id3_album_frames_written(
        _load_or_create_tags(path), expected.album_frames
    ):
        raise ID3WriteError("The staged copy failed album-frame verification.")
    if expected.user_frames is not None and not id3_user_frames_written(
        _load_or_create_tags(path), expected.user_frames
    ):
        raise ID3WriteError("The staged copy failed rating-frame verification.")


def _remove_copied_v1_comment(
    tags: Any, values: ManagedID3Values, trailer_comment: bytes | None
) -> None:
    """Remove the frame an earlier write copied from the ID3v1 comment (0.7.57).

    Only the planned frame with exactly its planned value, and only when the trailer the
    written file keeps holds that same comment (Mutagen's reading of it): otherwise the write
    is refused with an ``ExactValueError`` naming ``copied_id3v1_comment_frame``.
    """

    value = values.remove_copied_v1_comment
    if value is None:
        return
    frame = tags.get(COPIED_V1_COMMENT_KEY)
    if frame is None or [str(text) for text in getattr(frame, "text", [])] != [value]:
        raise ExactValueError(
            "The copied ID3v1 comment frame is no longer exactly the planned one.",
            field=COPIED_V1_COMMENT_FIELD,
            reason="copied_comment_frame_changed",
        )
    if merged_v1_comment(trailer_comment) != value:
        raise ExactValueError(
            "The ID3v1 trailer does not hold the copied comment; removing the frame would lose it.",
            field=COPIED_V1_COMMENT_FIELD,
            reason="copied_comment_not_in_trailer",
        )
    del tags[COPIED_V1_COMMENT_KEY]


def _verify_copied_v1_comment_removed(path: Path, values: ManagedID3Values) -> None:
    """The staged copy's ID3v2 tag (without the trailer merged in) no longer holds the frame."""

    if values.remove_copied_v1_comment is None:
        return
    try:
        tags = cast(Any, ID3)(path, translate=False, load_v1=False)
    except ID3NoHeaderError:
        return
    if tags.get(COPIED_V1_COMMENT_KEY) is not None:
        raise ExactValueError(
            "The staged copy still holds the copied ID3v1 comment frame.",
            field=COPIED_V1_COMMENT_FIELD,
            reason="copied_comment_frame_kept",
        )


def _verify_involved_people(
    path: Path, source: _StoredInvolvedPeople, expected: ManagedID3Values
) -> None:
    """Every involved-people pair the write does not manage is still there, in order (0.7.51).

    The managed producer itself is compared by ``_verify_managed_values`` (the reader's value).
    Here the staged copy's TIPL/IPLS pairs of every other role, and its musician credits (TMCL),
    must equal the source's; when the write leaves the producer as it is (not set, or set to the
    value the file already reads), the producer entries must be equal too.
    """

    _verify_stored_involved_people(_stored_involved_people(path), source, expected)


def _expected_tmcl(
    source: _StoredInvolvedPeople, expected: ManagedID3Values
) -> tuple[tuple[str, str], ...]:
    """The source's musician credits, or the soloists a planned addition writes there."""
    planned = classical_credits.planned_musician_pairs(expected)
    if planned is not None and not source.tmcl:
        return planned
    return source.tmcl or ()


def _verify_stored_involved_people(
    staged: _StoredInvolvedPeople, source: _StoredInvolvedPeople, expected: ManagedID3Values
) -> None:
    """``_verify_involved_people`` on already-read frames (0.7.55: shared with the rehearsal)."""

    if expected.involved_people is not None:
        exact = expected.involved_people
        stored = staged.tipl if exact.frame_id == "TIPL" else staged.ipls
        other = staged.ipls if exact.frame_id == "TIPL" else staged.tipl
        if (
            stored != exact.pairs
            or other is not None
            or (staged.tmcl or ()) != _expected_tmcl(source, expected)
        ):
            raise ExactValueError(
                "The staged copy failed involved-people verification.",
                field="involved_people",
                reason="exact_verification_failed",
            )
        return
    if expected.exact_credits is not None and expected.exact_credits.producer is not None:
        # The producer entries are verified exactly by ``require_exact_credits``; every other
        # pair must still be the source's, in order.
        if other_role_entries(staged.all_pairs, PRODUCER_ROLE) != other_role_entries(
            source.all_pairs, PRODUCER_ROLE
        ) or (staged.tmcl or ()) != _expected_tmcl(source, expected):
            raise ID3WriteError("The staged copy failed involved-people verification.")
        return
    producer_kept = expected.producer is None or credit_unchanged(
        involved_people_text((_PairsFrame(source.read_view),), PRODUCER_ROLE),
        expected.producer,
    )
    if producer_kept:
        kept_equal = staged.all_pairs == source.all_pairs
    else:
        kept_equal = other_role_entries(staged.all_pairs, PRODUCER_ROLE) == other_role_entries(
            source.all_pairs, PRODUCER_ROLE
        )
    if not kept_equal or (staged.tmcl or ()) != _expected_tmcl(source, expected):
        raise ID3WriteError("The staged copy failed involved-people verification.")


@dataclass(frozen=True, slots=True)
class _PairsFrame:
    """Role/person pairs in the shape the involved-people reader takes."""

    people: tuple[tuple[str, str], ...]


def mp3_audio_payload_length(path: Path) -> int:
    """Bytes of an MP3's audio payload: after its ID3v2 tag, before an ID3v1 trailer (0.7.37).

    Two files whose payload lengths differ cannot carry the same audio bytes; only files of one
    length need ``mp3_audio_payload_digest``. Reads the tag header and the last 128 bytes.
    """

    start, end = _audio_payload_span(path)
    return end - start


def mp3_audio_payload_digest(path: Path) -> bytes:
    """SHA-256 of an MP3's audio payload (``mp3_audio_payload_length``), tags excluded (0.7.37)."""

    return _audio_payload_digest(path)


def mp3_audio_payload_span(path: Path) -> tuple[int, int]:
    """``(start, end)`` byte offsets of an MP3's audio payload: after its ID3v2 tag, before an
    ID3v1 trailer (0.7.61, the duplicate-copies audit hashes the file and the payload in one
    read). The same span ``mp3_audio_payload_digest`` hashes."""

    return _audio_payload_span(path)


def _audio_payload_span(path: Path) -> tuple[int, int]:
    start = _id3v2_size(path)
    end = path.stat().st_size
    if end - start >= 128:
        with path.open("rb") as stream:
            stream.seek(end - 128)
            if stream.read(3) == b"TAG":
                end -= 128
    return start, max(start, end)


@read_slot()
def _audio_payload_digest(path: Path) -> bytes:
    start, end = _audio_payload_span(path)
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        stream.seek(start)
        remaining = end - start
        while remaining > 0:
            chunk = stream.read(min(_COPY_CHUNK_SIZE, remaining))
            if not chunk:
                raise ID3WriteError("The source audio payload ended unexpectedly.")
            digest.update(chunk)
            remaining -= len(chunk)
    return digest.digest()


def _id3v2_size(path: Path) -> int:
    try:
        tags = _load_or_create_tags(path)
    except (MutagenError, OSError, ValueError):
        return 0
    size = getattr(tags, "size", 0)
    return size if isinstance(size, int) and size >= 0 else 0


def _require_mpeg_layer_iii_payload(path: Path) -> None:
    """Reject another codec hidden behind an ``.mp3`` name before ID3 mutation.

    Raw AAC/ADTS files can be decoded by general media players despite an ``.mp3`` suffix.
    Mutagen's ID3 writer is not an AAC container writer, however, and prepending ID3 bytes can make
    such a file undecodable. The transaction boundary therefore requires an actual MPEG Layer III
    frame header both before and after staging; a filename extension alone is never write authority.
    """

    _require_mpeg_payload(path, _LAYER_III)


def _require_mpeg_payload(path: Path, layers: frozenset[int]) -> None:
    """Require an MPEG audio frame header of one of ``layers`` (0.7.41).

    An ``.mp2`` accepts Layer II or Layer III (many ``.mp2`` files in the wild are MPEG-1
    Layer III streams); an ``.mp3`` still requires Layer III.

    0.7.48: the first MiB after the ID3 tag is read in 64 KiB steps (three bytes overlap, so every
    4-byte window of that MiB is still examined): a stream whose first frame is near the start,
    almost every file, reads 64 KiB instead of 1 MiB. Previews now run this check per file.
    """

    found = False
    try:
        with path.open("rb") as stream:
            header = stream.read(10)
            audio_offset = _raw_id3_audio_offset(header, path.stat().st_size)
            stream.seek(audio_offset)
            remaining = _MPEG_HEADER_SCAN_LIMIT
            carry = b""
            while remaining > 0 and not found:
                chunk = stream.read(min(_MPEG_HEADER_SCAN_STEP, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                sample = carry + chunk
                found = any(
                    _is_mpeg_audio_header(sample[index : index + 4], layers)
                    for index in range(max(0, len(sample) - 3))
                )
                carry = sample[-3:]
    except OSError as exc:
        raise ID3WriteError("The MP3 payload could not be verified before writing.") from exc
    if not found:
        if layers == _LAYER_III:
            raise CodecMismatchError(
                "The source is not a verified MPEG Layer III stream. AAC or another codec stored "
                "under an .mp3 filename cannot be modified safely."
            )
        raise CodecMismatchError(
            "The source is not a verified MPEG Layer II or III stream. Another codec stored "
            "under an .mp2 filename cannot be modified safely."
        )


def _require_not_mp4_container(path: Path) -> None:
    from beatneat.audio.media import is_mp4_container

    if is_mp4_container(path):
        raise CodecMismatchError(
            "The file contains MP4 audio (AAC or ALAC) under an MPEG filename. Rename it "
            "to .m4a and rescan it so BeatNeat can write it safely as MP4. The check "
            "for files named as another format lists other affected files."
        )


def require_id3_writable(path: str | PathLike[str]) -> None:
    """The ID3 writer's source preconditions, read-only and bounded (0.7.48).

    Exactly what ``stage_id3_copy`` requires of its source before it copies a byte: a regular
    file that is no MP4 container, an ID3v2 header (if any) that leaves an audio payload, an MPEG
    frame header of the extension's layers within the first MiB of that payload (the
    ``_require_mpeg_payload`` scan), and an ID3 tag Mutagen can parse and save without dropping
    unknown legacy frames. Raises ``CodecMismatchError`` when the bytes are another codec and
    ``ID3WriteError`` for any other refusal; reads at most the tag and 1 MiB of audio. The full
    payload digest and the staged verification still run at write time.
    """

    source = Path(path)
    if not source.is_file():
        raise ID3WriteError("The source MP3 is unavailable or is not a regular file.")
    layers = _mpeg_layers_for(source.suffix)
    _require_not_mp4_container(source)
    _require_mpeg_payload(source, layers)
    try:
        tags = _load_or_create_tags(source)
    except (MutagenError, OSError, ValueError, TypeError) as exc:
        raise ID3WriteError(
            "The source ID3 tag could not be read; run the integrity audit or replace the "
            "damaged tag before retrying."
        ) from exc
    _safe_output_version(tags)


def _source_metadata(path: Path) -> ID3Metadata | None:
    """The reader's values of the source (``None`` when unreadable: then every set credit field
    counts as managed by the preservation check)."""

    try:
        return read_id3_metadata(path)
    except Exception:
        return None


def _format_label(suffix: str) -> str:
    from beatneat.audio.formats import media_format_for_suffix

    media_format = media_format_for_suffix(suffix)
    return media_format.label if media_format is not None else "ID3"


def _container_format(suffix: str) -> MediaFormat | None:
    """The registry format of an extension with a native container backend."""

    from beatneat.audio.formats import media_format_for_suffix

    media_format = media_format_for_suffix(suffix)
    if media_format is None or media_format.backend_module is None:
        return None
    return media_format


def _mpeg_layers_for(suffix: str) -> frozenset[int]:
    """The MPEG audio layers an ID3-tagged file of this extension may contain (MP3: III)."""

    from beatneat.audio.formats import media_format_for_suffix

    media_format = media_format_for_suffix(suffix)
    return media_format.mpeg_layers if media_format and media_format.mpeg_layers else _LAYER_III


def _raw_id3_audio_offset(header: bytes, file_size: int) -> int:
    if not header.startswith(b"ID3"):
        return 0
    if len(header) < 10 or any(value & 0x80 for value in header[6:10]):
        raise ID3WriteError("The source ID3 header is malformed; its audio boundary is unsafe.")
    declared_size = (header[6] << 21) | (header[7] << 14) | (header[8] << 7) | header[9]
    footer_size = 10 if header[5] & 0x10 else 0
    offset = 10 + declared_size + footer_size
    if offset >= file_size:
        raise ID3WriteError("The source ID3 header does not leave a verifiable audio payload.")
    return offset


def _is_mpeg_layer_iii_header(header: bytes) -> bool:
    return _is_mpeg_audio_header(header, _LAYER_III)


def _is_mpeg_audio_header(header: bytes, layers: frozenset[int]) -> bool:
    if len(header) < 4 or header[0] != 0xFF or header[1] & 0xE0 != 0xE0:
        return False
    version = (header[1] >> 3) & 0x03
    # Layer bits: 01 = Layer III, 10 = Layer II, 11 = Layer I, 00 = reserved.
    layer = 4 - ((header[1] >> 1) & 0x03)
    bitrate_index = (header[2] >> 4) & 0x0F
    sample_rate_index = (header[2] >> 2) & 0x03
    return (
        version != 0x01
        and layer in layers
        and bitrate_index not in {0x00, 0x0F}
        and sample_rate_index != 0x03
    )


def _validate_text(name: str, value: object, maximum: int) -> None:
    if value is None:
        return
    if not isinstance(value, str):
        raise TypeError(f"{name} must be text or None.")
    if not value or value != value.strip():
        raise ValueError(f"{name} must be non-blank and must not have surrounding whitespace.")
    if "\x00" in value or len(value) > maximum:
        raise ValueError(f"{name} is not a safe bounded ID3 text value.")


def _validate_date(value: object) -> None:
    _validate_text("date", value, _MAX_DATE_LENGTH)
    if value is None:
        return
    if not isinstance(value, str):
        raise TypeError("date must be text or None.")
    validate_tag_date(value)


def _validate_position(name: str, number: object, total: object) -> None:
    if number is None:
        if total is not None:
            raise ValueError(f"{name} total requires a {name} number.")
        return
    if not isinstance(number, int) or isinstance(number, bool) or number <= 0 or number > 9999:
        raise ValueError(f"{name} number must be an integer between 1 and 9999.")
    if total is None:
        return
    if not isinstance(total, int) or isinstance(total, bool) or total < number or total > 9999:
        raise ValueError(f"{name} total must be between the {name} number and 9999.")


def _artwork_mime_from_signature(data: bytes) -> str | None:
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if len(data) >= 12 and data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    return None
