"""What Activity and Earlier failures say of the Sound workshop's writes (0.9.11).

The workshop writes through the format conversion's journal. Its start entries tell three kinds
apart: a copy beside its original, a song whose original the new sound replaced, and a copy that
took over a later correction of its original.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from beatneat.domain.sound_chain import SoundChainError, SoundMark
from beatneat.domain.sound_plan import SoundRecord

SOUND_COPY: Final = "sound_copy"
SOUND_REPLACED: Final = "sound_replaced"
SOUND_COPY_TAGS: Final = "sound_copy_tags"
SOUND_SOURCES: Final = frozenset({SOUND_COPY, SOUND_REPLACED, SOUND_COPY_TAGS})
BY_WORKSHOP: Final = "by the Sound workshop"


@dataclass(frozen=True, slots=True)
class SoundWords:
    """A run in plain words. ``done`` and ``undone`` take the counted noun ("3 copies")."""

    source: str
    noun: tuple[str, str]
    what: str
    done: str
    undone: str
    # What is left of the state before.
    kept: str


_WORDS: Final[Mapping[str, SoundWords]] = {
    SOUND_COPY: SoundWords(
        SOUND_COPY,
        ("copy", "copies"),
        "Making copies",
        "Made {count}",
        "Undid the making of {count}",
        "originals stay as they are",
    ),
    SOUND_REPLACED: SoundWords(
        SOUND_REPLACED,
        ("song", "songs"),
        "Changing the sound",
        "Changed the sound of {count}",
        "Undid the new sound of {count}",
        "originals kept in the recovery folder",
    ),
    SOUND_COPY_TAGS: SoundWords(
        SOUND_COPY_TAGS,
        ("copy", "copies"),
        "Updating copies",
        "Updated the tags of {count}",
        "Undid the new tags of {count}",
        "earlier versions kept in the recovery folder",
    ),
}
_SAME_SOUND: Final = SoundWords(
    SOUND_REPLACED,
    ("song", "songs"),
    "Making new files",
    "Made new files for {count}",
    "Undid the new files for {count}",
    "originals kept in the recovery folder",
)


def sound_source(started: Mapping[str, Any]) -> str | None:
    """Which of the three writes a start entry is. None: not one of the workshop."""

    if started.get("copy_tags") is not None:
        return SOUND_COPY_TAGS
    if started.get("sound") is None:
        return None
    return SOUND_COPY if started.get("retire_source") is False else SOUND_REPLACED


def sound_words(starts: Sequence[Mapping[str, Any]]) -> SoundWords | None:
    """The words for a run by its start entries. None: not a run of the workshop."""

    kinds = {sound_source(started) for started in starts}
    if None in kinds or not kinds:
        return None
    # A run that wrote both ways did replace songs, so it is never called less than that.
    source = next(it for it in (SOUND_REPLACED, SOUND_COPY, SOUND_COPY_TAGS) if it in kinds)
    if source == SOUND_REPLACED and all(
        (record := _record(started)) is not None and record.mark is SoundMark.KEEPS
        for started in starts
    ):
        return _SAME_SOUND
    return _WORDS[source]


def sound_steps(starts: Sequence[Mapping[str, Any]]) -> str:
    """The steps of a run as one phrase ("Tone, Same loudness"), "" when its songs differ or none
    is known."""

    found = {record.step_names for started in starts if (record := _record(started)) is not None}
    return ", ".join(next(iter(found))) if len(found) == 1 else ""


def _record(started: Mapping[str, Any]) -> SoundRecord | None:
    try:
        return SoundRecord.from_started(started)
    except SoundChainError:
        return None


__all__ = [
    "BY_WORKSHOP",
    "SOUND_COPY",
    "SOUND_COPY_TAGS",
    "SOUND_REPLACED",
    "SOUND_SOURCES",
    "SoundWords",
    "sound_source",
    "sound_steps",
    "sound_words",
]
