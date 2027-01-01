"""The Sound workshop's note in a file's tags, in every format (0.9.11).

The installer reads the names of the mood models through the module that uses this one, and starts
on a Python without any package. So mutagen is imported where it is used, never at the top.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Final, cast

from beatneat.domain.sound_note import NOTE_FIELD
from beatneat.domain.user_frames import MP4_FREEFORM_PREFIX

_MP4_KEY: Final = f"{MP4_FREEFORM_PREFIX}{NOTE_FIELD}"


def note_text(tags: Any) -> str | None:
    """The note's text in the tags mutagen read, or None."""

    if tags is None:
        return None
    from mutagen.id3 import ID3

    try:
        if isinstance(tags, ID3):
            frames = cast(Any, tags).getall(f"TXXX:{NOTE_FIELD}")
            values: Any = frames[0].text if frames else ()
        else:
            values = tags.get(_MP4_KEY) or tags.get(NOTE_FIELD) or ()
        value = values if isinstance(values, (str, bytes)) else next(iter(values), None)
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    if isinstance(value, bytes):
        value = value.decode("utf-8", "replace")
    return None if value is None else str(value) or None


def read_note_text(path: Path) -> str | None:
    """The note in a file. None: it has none, or its tags can't be read."""

    from mutagen import File as MutagenFile

    try:
        media = cast(Any, MutagenFile)(path)
    except Exception:  # a damaged file says nothing about its origin
        return None
    return None if media is None else note_text(media.tags)


def write_note_text(path: Path, text: str) -> None:
    """Put the note into a file that BeatNeat made and that has all its other tags already."""

    from mutagen import File as MutagenFile
    from mutagen.id3 import ID3, TXXX
    from mutagen.mp4 import MP4, MP4FreeForm

    media = cast(Any, MutagenFile)(path)
    if media is None:
        raise ValueError("The new file uses an unsupported tag container.")
    if media.tags is None:
        media.add_tags()
    tags = media.tags
    if isinstance(tags, ID3):
        cast(Any, tags).add(cast(Any, TXXX)(encoding=3, desc=NOTE_FIELD, text=[text]))
    elif isinstance(media, MP4):
        tags[_MP4_KEY] = [cast(Any, MP4FreeForm)(text.encode())]
    else:
        tags[NOTE_FIELD] = [text]
    media.save()
    if read_note_text(path) != text:
        raise ValueError("The note about the sound did not read back.")


__all__ = ["note_text", "read_note_text", "write_note_text"]
