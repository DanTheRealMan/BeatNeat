"""What a file says, and what the journals know, of the Sound workshop's work on it (0.9.11).

A copy from the Sound workshop carries a short note in its own tags (:data:`NOTE_FIELD`), so that
it is still known in another folder, under another name and in a new database:
``changes; tone, loudness; from mp3 320 kbps``. The first word is the mark, the second part names
the steps, and the last one the format the first song of the chain was in.

A note can be copied to any file by any program. So it alone may lower a file's place among
copies, never raise it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from typing import Final, Literal

type Mark = Literal["keeps", "changes", "adds"]

NOTE_FIELD: Final = "BEATNEAT_SOUND"
MARKS: Final[tuple[Mark, ...]] = ("keeps", "changes", "adds")
SAVE_STEP: Final = "save"
# The codecs that leave sound out, by their short name.
# ``lossy``: one that is lossy and has no name here.
LOSSY_CODECS: Final = frozenset({"mp3", "mp2", "aac", "vorbis", "opus", "wma", "musepack", "lossy"})
_MAXIMUM_LENGTH: Final = 400
_FROM: Final = re.compile(r"from ([a-z0-9_]{1,24})(?: (\d{1,5}) kbps)?")
_STEP: Final = re.compile(r"[a-z][a-z0-9_ -]{0,39}")


def codec_name(codec: str) -> str:
    """A codec's short name: ``wmav2`` is ``wma``, ``pcm_s16le`` is ``pcm``."""

    name = codec.casefold().strip()
    for start, short in (("wma", "wma"), ("mpc", "musepack"), ("pcm_", "pcm")):
        if name.startswith(start) and name != "wmalossless":
            return short
    return re.sub(r"[^a-z0-9_]", "", name)[:24] or "unknown"


def stronger(first: Mark, second: Mark) -> Mark:
    return max(first, second, key=MARKS.index)


@dataclass(frozen=True, slots=True)
class SoundNote:
    """The note in a file's tags. ``steps`` are their short names, without the saving.

    ``codec`` and ``kbps``: what the song was made from; the lossy file, when there is one
    anywhere in the chain."""

    mark: Mark
    steps: tuple[str, ...] = ()
    codec: str = "unknown"
    kbps: int | None = None

    @property
    def from_lossy(self) -> bool:
        return self.codec in LOSSY_CODECS

    def text(self) -> str:
        source = f"from {self.codec}" + (f" {self.kbps} kbps" if self.kbps else "")
        return "; ".join(part for part in (self.mark, ", ".join(self.steps), source) if part)

    def after(self, earlier: SoundNote | None) -> SoundNote:
        """This work, done to a file that had ``earlier`` in its tags: nothing of it is forgotten.

        A lossy file anywhere before is the one that counts, and of two the smaller one."""

        if earlier is None:
            return self
        first = earlier if earlier.from_lossy or not self.from_lossy else self
        if self.from_lossy and earlier.from_lossy and self.kbps:
            first = self if self.kbps < (earlier.kbps or self.kbps) else earlier
        return SoundNote(
            stronger(self.mark, earlier.mark),
            tuple(dict.fromkeys((*earlier.steps, *self.steps))),
            first.codec,
            first.kbps,
        )


def read_note(value: str | None) -> SoundNote | None:
    """The note in a tag's text. None: no note, or not one of BeatNeat's."""

    if not value or len(value) > _MAXIMUM_LENGTH:
        return None
    mark, *rest = (part.strip() for part in value.split(";"))
    known = next((each for each in MARKS if each == mark.casefold()), None)
    if known is None:
        return None
    note = SoundNote(known)
    for part in rest:
        if found := _FROM.fullmatch(part.casefold()):
            kbps = int(found[2]) if found[2] else None
            note = replace(note, codec=found[1], kbps=kbps or None)
        else:
            steps = (step.strip() for step in part.casefold().split(","))
            note = replace(note, steps=tuple(step for step in steps if _STEP.fullmatch(step)))
    return note


@dataclass(frozen=True, slots=True)
class WorkshopSound:
    """What the Sound workshop did to a file, as a comparison of copies sees it.

    ``changed`` is not said of a copy that was only saved in a lossy format: such a copy is
    compared by its format and bit rate like every other one."""

    mark: Mark
    # In plain words, for a person.
    steps: tuple[str, ...] = ()
    changed: bool = False
    # The files it was made from that are still there, as the inventory names them.
    sources: tuple[str, ...] = ()
    # Made beside its original, which was kept, and where that one is now, if it is still there.
    kept: bool = False
    original: str | None = None
    # Another program changed the file since, or only its own tags say so.
    certain: bool = True

    @property
    def rank(self) -> int:
        """2: the sound is the original's; 1: it was changed; 0: something was added to it."""

        if not self.changed:
            return 2
        return 0 if self.mark == "adds" else 1

    @property
    def phrase(self) -> str:
        """In plain words: "sound changed in the Sound workshop (Tone, Same loudness)"."""

        words = "enhanced" if self.mark == "adds" else "sound changed"
        steps = f" ({', '.join(self.steps)})" if self.steps else ""
        return f"{words} in the Sound workshop{steps}"

    def document(self) -> dict[str, object]:
        return {
            "mark": self.mark,
            "changed": self.changed,
            "steps": list(self.steps),
            "sources": list(self.sources),
            "original": self.original,
            "certain": self.certain,
            "description": self.phrase if self.changed else "made in the Sound workshop",
        }


def changes_beyond_format(mark: Mark, steps: Iterable[str], *, lossless: bool) -> bool:
    """Whether a file's sound is not the original's any more, apart from what its own lossy
    format leaves out. ``lossless``: the format of the file itself."""

    if mark == "keeps":
        return False
    return mark == "adds" or lossless or any(step != SAVE_STEP for step in steps)


__all__ = [
    "LOSSY_CODECS",
    "MARKS",
    "NOTE_FIELD",
    "SAVE_STEP",
    "Mark",
    "SoundNote",
    "WorkshopSound",
    "changes_beyond_format",
    "codec_name",
    "read_note",
    "stronger",
]
