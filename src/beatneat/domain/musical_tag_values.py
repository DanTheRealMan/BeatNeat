"""Exact musical values bound by a confirmed tag write."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Final, Literal

type Mood = Literal["Upbeat", "Tense", "Calm", "Melancholy"]
MOODS: Final[tuple[Mood, ...]] = ("Upbeat", "Tense", "Calm", "Melancholy")

_KEY = re.compile(r"[A-G][#b]?m?")


@dataclass(frozen=True, slots=True)
class MusicalTagValues:
    """Set the supplied tags. An omitted tag retains its existing values."""

    bpm: int | None = None
    initial_key: str | None = None
    mood: Mood | None = None

    def __post_init__(self) -> None:
        if self.bpm is None and self.initial_key is None and self.mood is None:
            raise ValueError("Choose a BPM, initial key or mood to write.")
        if self.mood is not None:
            if self.mood not in MOODS:
                raise ValueError("Choose one of the local mood labels.")
            if self.bpm is not None or self.initial_key is not None:
                raise ValueError("A mood write cannot change BPM or the initial key.")
        if self.bpm is not None and (type(self.bpm) is not int or not 1 <= self.bpm <= 999):
            raise ValueError("BPM must be a whole number from 1 to 999.")
        if self.initial_key is not None and (
            not isinstance(self.initial_key, str) or not _KEY.fullmatch(self.initial_key)
        ):
            raise ValueError("Enter a musical key such as C, F# or Bbm.")

    def document(self) -> dict[str, int | str]:
        result: dict[str, int | str] = {}
        if self.bpm is not None:
            result["bpm"] = self.bpm
        if self.initial_key is not None:
            result["initial_key"] = self.initial_key
        if self.mood is not None:
            result["mood"] = self.mood
        return result

    @classmethod
    def from_document(cls, value: object) -> MusicalTagValues:
        if not isinstance(value, dict) or not value.keys() <= {"bpm", "initial_key", "mood"}:
            raise ValueError("Invalid musical tag write values.")
        bpm = value.get("bpm")
        initial_key = value.get("initial_key")
        mood = value.get("mood")
        if (
            ("bpm" in value and type(bpm) is not int)
            or ("initial_key" in value and not isinstance(initial_key, str))
            or ("mood" in value and mood not in MOODS)
        ):
            raise ValueError("Invalid musical tag write values.")
        return cls(bpm=bpm, initial_key=initial_key, mood=mood)
