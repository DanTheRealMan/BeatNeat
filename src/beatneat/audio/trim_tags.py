"""What a cut does to a file's tags (0.9.1).

Every tag and picture stays, with two exceptions, both found by name in the tag snapshot the
other writers use (``audio/tag_preservation``):

* **Values measured over the whole audio** are no longer true: loudness and peaks, the fingerprint,
  iTunes' and Windows Media Player's volume values, the audio's size, a seek table inside the tag.
  They are removed, and the plan names each one. The length (``TLEN``) is set to the new length,
  as the duration-header repair does.
* **Times inside the audio** (chapters, a cue sheet, synchronized lyrics, a DJ program's cue points
  and beat grid) would point to another moment. Such a file is refused, unless only its end is cut
  and every lyric line is still inside.

What stays, stays byte for byte where the usual readers would lose it: FLAC comments and APEv2
items are cut out of the stored bytes, never read and written again.
"""

from __future__ import annotations

import json
import re
import struct
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Literal, cast

from beatneat.audio import song_artists, tag_preservation
from beatneat.audio.id3_writer import ID3WriteError
from beatneat.audio.tag_preservation import TagItem, TagSnapshot, WriteScope
from beatneat.domain.loudness import managed_name

type TagAction = Literal["removed", "set"]

_FREE_TEXT: Final = ("ID3:TXXX:", "FLAC:VORBIS:", "APE:")
LOUDNESS: Final = "Loudness values (ReplayGain)"
_SOUND_CHECK: Final = "iTunes Sound Check value"
_ITUNES_GAPLESS: Final = "iTunes gapless playback value"
_PLAYER_VOLUME: Final = "Windows Media Player volume values"
_FINGERPRINT: Final = "AcoustID fingerprint"
_LENGTH: Final = "Length"
_SIZE: Final = "Size of the audio"
_SEEK: Final = "Seek table inside the tag"
_REASONS: Final[dict[str, str]] = {
    LOUDNESS: "They were measured over the whole file. Measure the loudness of the album again.",
    _SOUND_CHECK: "It was measured over the whole file. iTunes measures it again.",
    _ITUNES_GAPLESS: "It describes the old start and end. The MP3 header holds the new ones.",
    _PLAYER_VOLUME: "They were measured over the whole file.",
    _FINGERPRINT: "It was made from the whole file. BeatNeat makes a new one.",
    _LENGTH: "It is set to the new length.",
    _SIZE: "It is the size of the old audio.",
    _SEEK: "It points into the old audio.",
}
_TIMED: Final[dict[str, tuple[str, str]]] = {
    "CHAP": ("chapters", "chapters"),
    "CTOC": ("chapters", "chapters"),
    "SYTC": ("a tempo map", "times_in_tag"),
    "ETCO": ("event times", "times_in_tag"),
    "POSS": ("a start position", "times_in_tag"),
}
_CUE_NAMES: Final = frozenset({"CUESHEET", "CUE SHEET", "CUE"})
# Cue points, loops, beat grids and waveforms of DJ programs. A play count holds no place.
_SERATO: Final = "Serato's cue points and beat grid"
_TRAKTOR: Final = "Traktor's cue points and beat grid"
_OTHER_DJ: Final = "cue points or a beat grid"
_DJ_NAMES: Final = {"TRAKTOR4": _TRAKTOR, "CUEPOINTS": _OTHER_DJ, "BEATGRID": _OTHER_DJ}
_CHAPTER: Final = re.compile(r"CHAPTER\d{2,4}(?:NAME|URL)?", re.ASCII)
_LYRIC_NAMES: Final = frozenset(
    {"LYRICS", "UNSYNCEDLYRICS", "UNSYNCED LYRICS", "SYNCEDLYRICS", "LRC", "LYRIC"}
)
_LYRIC_TIME: Final = re.compile(r"[\[<](\d{1,3}):([0-5]?\d)(?:[.:](\d{1,3}))?[\]>]", re.ASCII)
_MILLISECONDS: Final = 2  # SYLT's time format
_APE_EDGE: Final = 32  # the size of an APEv2 header or footer
_APE_HAS_HEADER: Final = 0x8000_0000
_PADDING_BLOCK: Final = 1
_COMMENT_BLOCK: Final = 4
_OWN_BLOCKS: Final = frozenset({0, 3})  # STREAMINFO and the seek table


@dataclass(frozen=True, slots=True)
class TagChange:
    """One tag the cut removes or sets, in plain words."""

    name: str
    action: TagAction
    reason: str
    keys: tuple[str, ...]
    value: str | None = None

    def document(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "action": self.action,
            "reason": self.reason,
            "fields": list(self.keys),
            "value": self.value,
        }


class TimedTagError(ValueError):
    """The file holds times the cut would move."""

    def __init__(self, what: str, *, code: str) -> None:
        super().__init__(
            f"The file holds {what}; after the cut they would point to the wrong moment."
        )
        self.code = code


def last_lyric_time(text: str) -> float | None:
    """The last time in LRC lyrics, in seconds; None when the text has no times."""

    latest: float | None = None
    for minutes, seconds, fraction in _LYRIC_TIME.findall(text):
        value = int(minutes) * 60 + int(seconds)
        value += int(fraction) / 10 ** len(fraction) if fraction else 0
        latest = value if latest is None or value > latest else latest
    return latest


def _name(key: str) -> str | None:
    """The free-text name of a snapshot key (``replaygain_track_gain``), upper case."""

    for prefix in _FREE_TEXT:
        if key.startswith(prefix):
            return key[len(prefix) :].upper()
    return None


def _dj_data(key: str) -> str | None:
    """The plain name of a DJ program's places in the audio, else None."""

    name = _name(key)
    if name is not None:
        if name.startswith("SERATO_") and name != "SERATO_PLAYCOUNT":
            return _SERATO
        return _DJ_NAMES.get(name)
    frame, _, rest = key.removeprefix("ID3:").partition(":")
    owner = rest.upper()
    if frame == "GEOB":
        return _SERATO if owner.startswith("SERATO ") else _DJ_NAMES.get(owner)
    if frame == "PRIV" and owner.startswith("TRAKTOR"):
        return _TRAKTOR
    return None


def stale_value(key: str) -> str | None:
    """The plain name of a value measured over the whole audio, else None."""

    name = _name(key)
    if name is not None:
        flat = name.replace(" ", "_")
        if managed_name(name) is not None or flat.startswith("REPLAYGAIN_"):
            return LOUDNESS
        if flat in {"MP3GAIN_MINMAX", "MP3GAIN_ALBUM_MINMAX"}:
            return LOUDNESS
        if flat == "ACOUSTID_FINGERPRINT":
            return _FINGERPRINT
        if flat == "ITUNNORM":
            return _SOUND_CHECK
        if flat == "ITUNSMPB":
            return _ITUNES_GAPLESS
        return None
    if not key.startswith("ID3:"):
        return None
    frame, _, rest = key[4:].partition(":")
    lowered = rest.casefold()
    if frame == "COMM" and lowered.startswith("itunnorm"):
        return _SOUND_CHECK
    if frame == "COMM" and lowered.startswith("itunsmpb"):
        return _ITUNES_GAPLESS
    if frame == "RVA2" and lowered in {"track", "album"}:
        return LOUDNESS
    if frame == "PRIV" and lowered.startswith(("averagelevel", "peakvalue")):
        return _PLAYER_VOLUME
    return {"TLEN": _LENGTH, "TSIZ": _SIZE, "MLLT": _SEEK, "ASPI": _SEEK}.get(frame)


def require_no_moved_times(
    snapshot: TagSnapshot, *, cuts_start: bool, kept_seconds: float
) -> tuple[str, ...]:
    """Raise :class:`TimedTagError` for times the cut would move; else the notes for the plan."""

    notes: set[str] = set()
    for item in snapshot.items:
        name = _name(item.key)
        frame = item.key[4:].partition(":")[0] if item.key.startswith("ID3:") else ""
        if frame in _TIMED:
            what, code = _TIMED[frame]
            raise TimedTagError(what, code=code)
        if (places := _dj_data(item.key)) is not None:
            raise TimedTagError(places, code="cue_points")
        if name in _CUE_NAMES or item.key == "FLAC:CUESHEET":
            raise TimedTagError("a cue sheet", code="cue_sheet")
        if name is not None and _CHAPTER.fullmatch(name):
            raise TimedTagError("chapters", code="chapters")
        latest: float | None = None
        if frame == "SYLT":
            latest = _last_synchronized(item)
        elif frame == "USLT" or name in _LYRIC_NAMES:
            latest = last_lyric_time("\n".join(tag_preservation.item_texts(item.value)))
        if latest is None:
            continue
        if cuts_start or latest > kept_seconds:
            raise TimedTagError("synchronized lyrics", code="timed_lyrics")
        notes.add("The synchronized lyrics still fit: the start is not cut.")
    return tuple(sorted(notes))


def _last_synchronized(item: TagItem) -> float:
    """The last time of an ID3 synchronized-lyrics frame (infinite when it counts in frames)."""

    value = json.loads(item.value)
    lines = value.get("text") if isinstance(value, dict) else None
    if not isinstance(lines, list) or value.get("format") != _MILLISECONDS:
        return float("inf")
    return max((float(line[1]) / 1000 for line in lines if len(line) == 2), default=0.0)


def plan_changes(items: Iterable[TagItem], kept_milliseconds: int) -> tuple[TagChange, ...]:
    """The values the cut removes or sets, one entry per plain name."""

    found: dict[str, list[str]] = {}
    for item in items:
        name = stale_value(item.key)
        if name is not None and item.key not in found.setdefault(name, []):
            found[name].append(item.key)
    return tuple(
        TagChange(
            name,
            "set" if name == _LENGTH else "removed",
            _REASONS[name],
            tuple(keys),
            f"{kept_milliseconds} ms" if name == _LENGTH else None,
        )
        for name, keys in sorted(found.items())
    )


def ape_snapshot(path: Path) -> TagSnapshot:
    """The APEv2 tag some MP3 taggers write after the music (empty when there is none)."""

    return tag_preservation._capture_ape(path)


def apply_changes(
    staged: Path,
    suffix: str,
    changes: tuple[TagChange, ...],
    kept_milliseconds: int,
    *,
    keep_artist_list_version: bool = False,
) -> None:
    """Remove and set the planned values in ``staged``; every other value stays as it is."""

    keys = {key for change in changes for key in change.keys}
    if not keys:
        return
    if any(not key.startswith(("ID3:", "APE:")) for key in keys):
        _change_flac(staged, keys)
        return
    if ape := {key for key in keys if key.startswith("APE:")}:
        _change_ape(staged, ape)
    if native := {key for key in keys if key.startswith("ID3:")}:
        _change_id3(staged, suffix, native, kept_milliseconds, keep_artist_list_version)


def rehearse(
    path: Path,
    suffix: str,
    changes: tuple[TagChange, ...],
    kept_milliseconds: int,
    *,
    keep_artist_list_version: bool = False,
) -> None:
    """Everything :func:`apply_changes` does except the write: the preview refuses a file whose
    tags could not be changed safely."""

    keys = {key for change in changes for key in change.keys}
    if any(not key.startswith(("ID3:", "APE:")) for key in keys):
        _changed_blocks(path, keys)
    if ape := {key for key in keys if key.startswith("APE:")}:
        _changed_ape(path, ape)
    if native := {key for key in keys if key.startswith("ID3:")}:
        _changed_id3(path, suffix, native, kept_milliseconds, keep_artist_list_version)


def require_same_blocks(path: Path, staged: Path, changes: tuple[TagChange, ...]) -> None:
    """The staged FLAC holds the original's metadata byte for byte without the planned comments
    (the stream's own description, seek table and padding are its own)."""

    keys = {key for change in changes for key in change.keys}
    before, after = (
        [block for block in _changed_blocks(found, taken) if block[0] not in _OWN_BLOCKS]
        for found, taken in ((path, keys), (staged, set[str]()))
    )
    if before != after:
        raise ID3WriteError("The new file's metadata is not the original's.")


def scope_of(changes: tuple[TagChange, ...]) -> WriteScope:
    """The preservation check's scope: exactly the planned keys may differ."""

    return WriteScope(
        frozenset(f"key:{key}" for change in changes for key in change.keys),
        "trim",
        keep_malformed=True,
    )


def _changed_id3(
    staged: Path,
    suffix: str,
    keys: set[str],
    kept_milliseconds: int,
    keep_artist_list_version: bool,
) -> tuple[Any, Any]:
    """The tag without the planned values, and the ID3 version to store it as."""

    from mutagen.id3 import TLEN

    from beatneat.audio import id3_writer as writer

    scope = WriteScope(frozenset(f"key:{key}" for key in keys), "trim", keep_malformed=True)
    if suffix == ".mp3":
        tags: Any = writer._load_tags_for_rewrite(staged)
        song_artists.keep_id3_version(tags, keep_artist_list_version)
        stored = writer._stored_tag_bytes(staged)
    else:
        tags, stored = _embedded_tag(staged, suffix)
    writer.keep_unparsed_frames(tags, stored, scope)
    writer.keep_empty_text_frames(tags, stored, scope)
    for key in list(tags):
        if any(item.key in keys for item in tag_preservation._id3_frame_items(tags[key])):
            del tags[key]
    if "ID3:TLEN" in keys:
        tags.add(cast(Any, TLEN)(encoding=0, text=[str(kept_milliseconds)]))
    version = writer._safe_output_version(tags)
    writer.store_values_exactly(tags, version)
    return tags, version


def _change_id3(
    staged: Path,
    suffix: str,
    keys: set[str],
    kept_milliseconds: int,
    keep_artist_list_version: bool,
) -> None:
    tags, version = _changed_id3(staged, suffix, keys, kept_milliseconds, keep_artist_list_version)
    if suffix != ".mp3":
        tags.save(staged, v2_version=version, v23_sep=None)
        return
    trailer = tag_preservation.id3v1_trailer(staged, strict=True)
    tags.save(staged, v1=0, v2_version=version, v23_sep=None)
    if trailer is not None:
        with staged.open("ab") as stream:
            stream.write(trailer)


def _embedded_tag(staged: Path, suffix: str) -> tuple[Any, bytes]:
    """The ID3 tag inside a WAV or AIFF and its stored bytes."""

    from mutagen.aiff import AIFF
    from mutagen.wave import WAVE

    from beatneat.audio.formats import media_backend, media_format_for_suffix

    media_format = media_format_for_suffix(suffix)
    read = None if media_format is None else media_backend(media_format).read_embedded_id3_tag
    loader = cast(Any, WAVE if suffix in {".wav", ".wave"} else AIFF)
    tags = loader(staged, translate=False, load_v1=False).tags
    if read is None or tags is None:  # pragma: no cover - a planned key came from this tag
        raise ID3WriteError("The staged file lost its ID3 tag.")
    return tags, read(staged)


def _changed_ape(path: Path, keys: set[str]) -> tuple[int, bytes]:
    """Where the APEv2 tag starts, and the bytes from there on without the planned items. The
    other items stay byte for byte, also two whose names differ only in case."""

    trailer = tag_preservation.id3v1_trailer(path, strict=True) or b""
    end = path.stat().st_size - len(trailer)
    unclear = ID3WriteError("The APE tag after the music is damaged.")
    with path.open("rb") as stream:
        stream.seek(max(0, end - _APE_EDGE))
        footer = stream.read(_APE_EDGE)
        if len(footer) != _APE_EDGE or not footer.startswith(b"APETAGEX"):
            raise unclear
        size, count, flags = struct.unpack_from("<III", footer, 12)
        body_start = end - size
        start = body_start - (_APE_EDGE if flags & _APE_HAS_HEADER else 0)
        if size < _APE_EDGE or start < 0:
            raise unclear
        stream.seek(start)
        header = stream.read(body_start - start)
        body = stream.read(size - _APE_EDGE)
    if header and not header.startswith(b"APETAGEX"):
        raise unclear
    wanted = {key.casefold() for key in keys}
    kept: list[bytes] = []
    position = 0
    for _ in range(count):
        name_end = body.find(b"\0", position + 8)
        if name_end < 0:
            raise unclear
        stop = name_end + 1 + int(struct.unpack_from("<I", body, position)[0])
        if stop > len(body):
            raise unclear
        name = body[position + 8 : name_end].decode("latin-1")
        if f"APE:{name}".casefold() not in wanted:
            kept.append(body[position:stop])
        position = stop
    if position != len(body):
        raise unclear
    if not kept:
        return start, trailer
    items = b"".join(kept)

    def edge(old: bytes) -> bytes:
        counts = struct.pack("<II", len(items) + _APE_EDGE, len(kept))
        return old[:12] + counts + old[20:] if old else b""

    return start, edge(header) + items + edge(footer) + trailer


def _change_ape(staged: Path, keys: set[str]) -> None:
    start, content = _changed_ape(staged, keys)
    with staged.open("r+b") as stream:
        stream.seek(start)
        stream.write(content)
        stream.truncate()


def _changed_blocks(path: Path, keys: set[str]) -> list[tuple[int, bytes]]:
    """The FLAC's metadata blocks without the planned comments."""

    from beatneat.audio.flac_rebuild import read_flac_blocks

    return [
        (code, _without_comments(content, keys) if code == _COMMENT_BLOCK else content)
        for code, content in read_flac_blocks(path)
        if code != _PADDING_BLOCK
    ]


def _without_comments(content: bytes, keys: set[str]) -> bytes:
    from beatneat.audio.flac_rebuild import FlacRebuildError, flac_comments

    try:
        vendor, comments = flac_comments(content)
    except FlacRebuildError as error:
        raise ID3WriteError(str(error)) from error
    kept: list[bytes] = []
    for comment in comments:
        name, equals, _value = comment[4:].partition(b"=")
        if not equals or f"FLAC:VORBIS:{name.decode('ascii', 'replace')}" not in keys:
            kept.append(comment)
    return vendor + struct.pack("<I", len(kept)) + b"".join(kept)


def _change_flac(staged: Path, keys: set[str]) -> None:
    from beatneat.audio.flac_rebuild import FlacRebuildError, write_flac_blocks

    try:
        write_flac_blocks(staged, _changed_blocks(staged, keys))
    except FlacRebuildError as error:
        raise ID3WriteError(str(error)) from error


__all__ = [
    "LOUDNESS",
    "TagChange",
    "TimedTagError",
    "ape_snapshot",
    "apply_changes",
    "last_lyric_time",
    "plan_changes",
    "rehearse",
    "require_no_moved_times",
    "require_same_blocks",
    "scope_of",
    "stale_value",
]
