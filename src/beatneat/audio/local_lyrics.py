"""Read distinct native text slots for a local copy without touching the tag."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from beatneat.audio.id3_writer import ID3WriteError
from beatneat.audio.tag_preservation import (
    LYRICS,
    LyricsPresentError,
    TagItem,
    capture,
    require_empty_lyrics,
)
from beatneat.domain.local_lyrics import LocalLyrics, LocalLyricsError, export_lyrics
from beatneat.domain.lyrics import LYRICS_TAG_SUFFIXES


@dataclass(frozen=True, slots=True)
class LyricChoice:
    language: str
    description: str
    words: LocalLyrics


@dataclass(frozen=True, slots=True)
class LocalLyricTags:
    choices: tuple[LyricChoice, ...]
    reason: str

    @property
    def can_import(self) -> bool:
        return not self.choices and not self.reason

    def select(self, number: int | None) -> LyricChoice:
        """Only a single unambiguous value can be chosen without a row number."""
        if not self.choices:
            raise LocalLyricsError(self.reason or "The tag has no lyrics to copy.")
        if number is None and len(self.choices) == 1:
            return self.choices[0]
        if type(number) is not int or not 1 <= number <= len(self.choices):
            raise LocalLyricsError("Choose one version of the lyrics from the tag.")
        return self.choices[number - 1]


def _choice(item: TagItem) -> LyricChoice | None:
    if item.key.startswith("ID3:USLT:"):
        frame = json.loads(item.value)
        text = frame["text"]
        if isinstance(text, str) and text.strip():
            return LyricChoice(frame["lang"], frame["desc"], export_lyrics(text))
    elif item.field == LYRICS:
        text = json.loads(item.value)
        if isinstance(text, str) and text.strip():
            return LyricChoice("", "", export_lyrics(text))
    return None


def local_lyric_tags(path: Path) -> LocalLyricTags:
    """Use preservation's occupancy rule, including opaque and alternate lyric slots."""
    suffix = path.suffix.casefold()
    if suffix not in LYRICS_TAG_SUFFIXES:
        raise LocalLyricsError("Copying lyrics is not supported for this song format.")
    snapshot = capture(path)
    choices: list[LyricChoice] = []
    reason = ""
    for item in snapshot.items:
        try:
            choice = _choice(item)
        except LocalLyricsError as exc:
            reason = str(exc)
        else:
            if choice is not None:
                choices.append(choice)
    try:
        require_empty_lyrics(snapshot)
        if suffix in {".mp2", ".mp3"}:
            # An MPEG file can also have a separate set of lyrics after the audio.
            require_empty_lyrics(capture(path, suffix=".ape"))
    except ID3WriteError as exc:
        if not choices and isinstance(exc, LyricsPresentError):
            reason = reason or "This song has lyrics in a field that BeatNeat doesn't read."
        else:
            reason = reason or str(exc)
    if snapshot.tag_system == "mp4" and not any(
        item.key == "MP4:meta/hdlr" for item in snapshot.items
    ):
        # Creating a new metadata handler would fail the Tag editor's preservation check.
        reason = "Import is not supported when this MP4 file has no existing metadata handler."
    return LocalLyricTags(tuple(choices), reason)
