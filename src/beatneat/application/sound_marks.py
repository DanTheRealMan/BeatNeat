"""What the Sound workshop did to a song: in the new file's tags, and for whoever compares copies.

The journals say it first (``application.audio_origins``), the note in the file's own tags
second. The note is for a file the journals don't know, as in a new database. It may only lower
what a file counts as (:func:`counted`).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import Final

from beatneat.application.audio_origins import AudioOrigins, FoundOrigin, LibraryFile
from beatneat.audio.format_conversion_tags import ConversionTags
from beatneat.audio.sound_note import read_note_text, write_note_text
from beatneat.domain.audio_quality import LossyOrigin
from beatneat.domain.sound_chain import STEP_NAMES, SoundMark
from beatneat.domain.sound_note import (
    LOSSY_CODECS,
    NOTE_FIELD,
    SAVE_STEP,
    SoundNote,
    WorkshopSound,
    changes_beyond_format,
    codec_name,
    read_note,
)
from beatneat.domain.sound_plan import SoundRecord

# The field that ``audio.format_conversion_tags`` carries from file to file.
NOTE_NAME: Final = "sound note"
ENHANCED: Final = "(enhanced)"
_NAMES: Final = {kind.value: name for kind, name in STEP_NAMES.items()}


def note_of(record: SoundRecord, earlier: SoundNote | None = None) -> SoundNote:
    """The note for a new file. ``earlier``: the note of the song it was made from."""

    codec = codec_name(record.source_codec)
    if not record.source_lossless and codec not in LOSSY_CODECS:
        codec = "lossy"
    kinds = (str(step.get("step")) for step in record.steps)
    return SoundNote(
        record.mark.value,
        tuple(kind for kind in kinds if kind != SAVE_STEP),
        codec,
        record.source_bitrate_kbps,
    ).after(earlier)


def mark_tags(tags: ConversionTags, record: SoundRecord) -> ConversionTags:
    """The tags of a new file with its note, after what the song's own note says."""

    earlier = read_note(next(iter(tags.fields.get(NOTE_NAME, ())), None))
    note = note_of(record, earlier).text()
    return replace(tags, fields={**tags.fields, NOTE_NAME: (note,)})


def mark_file(path: Path, record: SoundRecord) -> None:
    """The same for a new file that already has every tag of its song, its note included."""

    write_note_text(path, note_of(record, read_note(read_note_text(path))).text())


def copy_stem(stem: str, mark: SoundMark) -> str:
    """The file name of a copy without its ending: one that adds sound says so."""

    enhanced = mark is SoundMark.ADDS and not stem.endswith(ENHANCED)
    return f"{stem} {ENHANCED}" if enhanced else stem


@dataclass(frozen=True, slots=True)
class CountedSound:
    """What a file counts as among copies: made from a lossy file for sure, perhaps made from
    one, and what the workshop did to it."""

    origin: LossyOrigin | None = None
    possible: LossyOrigin | None = None
    sound: WorkshopSound | None = None


NOTHING: Final = CountedSound()


def counted(
    found: FoundOrigin | None,
    sound: WorkshopSound | None,
    note: SoundNote | None,
    *,
    lossless: bool,
) -> CountedSound:
    """The journals' answer and the file's own note as one. ``lossless``: the file's format."""

    origin = found.origin if found is not None and found.certain else None
    possible = found.origin if found is not None and not found.certain else None
    if note is not None:
        origin, sound = _with_note(origin, sound, note, lossless=lossless)
        if origin is not None:
            possible = None
    if origin is not None and not lossless:
        origin = replace(origin, lossy_file=True)
    # A perhaps is about a lossless file: a lossy one is no better than it says anyway.
    return CountedSound(origin, possible if lossless else None, sound)


def _with_note(
    origin: LossyOrigin | None, sound: WorkshopSound | None, note: SoundNote, *, lossless: bool
) -> tuple[LossyOrigin | None, WorkshopSound | None]:
    if note.from_lossy:
        noted = LossyOrigin(note.codec, note.kbps, from_note=True)
        if origin is None:
            origin = noted
        elif note.kbps and note.kbps < (origin.bitrate_kbps or 0):
            origin = replace(origin, codec=note.codec, bitrate_kbps=note.kbps)
    if not changes_beyond_format(note.mark, note.steps, lossless=lossless):
        return origin, sound
    names = tuple(_NAMES.get(step, step) for step in note.steps)
    said = WorkshopSound(note.mark, names, changed=True, certain=False)
    if sound is None:
        return origin, said
    if not sound.changed or said.rank < sound.rank:
        return origin, replace(sound, mark=said.mark, steps=said.steps, changed=True)
    # The journal knows this file, and it still says what it is: nobody put another one there.
    return origin, replace(sound, certain=True)


@lru_cache(maxsize=1 << 14)
def _note_in(path: str, _size_bytes: int, _modified_time_ns: int) -> str | None:
    return read_note_text(Path(path))


def note_in(row: LibraryFile) -> str | None:
    """The note in a file's own tags: one read for each file and process."""

    return _note_in(row.path, row.size_bytes, row.modified_time_ns)


def own_copies(sounds: Sequence[WorkshopSound | None]) -> list[bool]:
    """Which files of a group are copies a person made of the group's song: made beside an
    original that was kept, while that one, or another copy of the song in the group, is there."""

    copies = [sound is not None and sound.kept for sound in sounds]
    song_is_here = not all(copies)
    return [
        copy and (song_is_here or (sound is not None and sound.original is not None))
        for copy, sound in zip(copies, sounds, strict=True)
    ]


def counted_file(
    origins: AudioOrigins, row: LibraryFile, header_note: str | None, *, lossless: bool
) -> CountedSound:
    """What one file counts as. ``header_note``: the text of the note in its tags, if the caller
    has it."""

    return counted(
        origins.of(row), origins.sound_of(row), read_note(header_note), lossless=lossless
    )


__all__ = [
    "NOTE_FIELD",
    "NOTE_NAME",
    "CountedSound",
    "copy_stem",
    "counted",
    "counted_file",
    "mark_file",
    "mark_tags",
    "note_in",
    "note_of",
]
