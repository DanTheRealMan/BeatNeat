"""Offline lyrics preserve LRC headers and use the reviewed lyrics time stamp grammar."""

from __future__ import annotations

import codecs
import re
from dataclasses import dataclass
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field

from beatneat.domain.lyrics import MAX_LYRIC_CHARACTERS, lyric_text, words_after_timestamps

MAX_COMPANION_BYTES: Final = 4 * MAX_LYRIC_CHARACTERS + len(codecs.BOM_UTF8)
_LOOKS_TIMED = re.compile(r"(?m)^[^\S\n]*\[\d+[:;]")
_LRC_HEADER = re.compile(
    r"\[(?:ti|ar|al|au|by|length|offset|re|ve|tool|#):[^\]]*\]", re.IGNORECASE | re.ASCII
)


class LocalLyricsError(ValueError):
    """The selected source cannot be copied as one complete lyrics value."""


@dataclass(frozen=True, slots=True)
class LocalLyrics:
    text: str
    suffix: Literal[".txt", ".lrc"]

    @property
    def content(self) -> bytes:
        return self.text.encode("utf-8")


def _check_line_times(text: str) -> None:
    """Validate the cues without rebuilding the copy or counting headers as lyrics."""
    has_words = False
    for number, line in enumerate(text.split("\n"), start=1):
        if not line.strip() or _LRC_HEADER.fullmatch(line.strip()):
            continue
        words = words_after_timestamps(line)
        # A bad second cue must not pass as the words after a good first cue.
        while words is not None and _LOOKS_TIMED.match(words):
            words = words_after_timestamps(words.lstrip())
        if words is None:
            raise LocalLyricsError(f"Check the time stamps on line {number} of the lyrics.")
        if words.strip():
            has_words = True
    if not has_words:
        raise LocalLyricsError("Choose lyrics with words as well as time stamps.")


def _parse_lyrics(value: str, *, require_times: bool) -> LocalLyrics:
    text = lyric_text(value)
    if text is None or text.startswith("\ufeff"):
        raise LocalLyricsError(
            "Choose nonempty lyrics with at most 20,000 characters and no control codes."
        )
    if require_times or _LOOKS_TIMED.search(text):
        _check_line_times(text)
        return LocalLyrics(text, ".lrc")
    return LocalLyrics(text, ".txt")


def export_lyrics(value: str) -> LocalLyrics:
    """Choose the extension without stripping timestamps or manufacturing a timeline."""
    return _parse_lyrics(value, require_times=False)


def decode_companion(suffix: str, content: bytes) -> LocalLyrics:
    """Decode an explicitly selected companion. Never guess a legacy encoding."""
    suffix = suffix.casefold()
    if suffix not in {".lrc", ".txt"}:
        raise LocalLyricsError("Choose an .lrc or .txt file beside the song.")
    if len(content) > MAX_COMPANION_BYTES:
        raise LocalLyricsError("The lyrics file is too large. Choose up to 20,000 characters.")
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise LocalLyricsError("Save the lyrics file as UTF-8 and try again.") from exc
    words = _parse_lyrics(text, require_times=suffix == ".lrc")
    if words.suffix != suffix:
        raise LocalLyricsError("Use .lrc for words with line times and .txt for plain words.")
    return words


class LocalLyricsTrack(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    inventory_id: int = Field(strict=True, ge=1, le=2**63 - 1)
    path: str = Field(min_length=1, max_length=32767, strict=True)


class CopyLyricsRequest(LocalLyricsTrack):
    direction: Literal["import", "export"]
    number: int | None = Field(default=None, strict=True, ge=1)
    lyric_file: str | None = Field(default=None, strict=True, min_length=1, max_length=32767)


class ConfirmLyricsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    direction: Literal["import", "export"]
    confirmation_id: str = Field(pattern="^[a-f0-9]{64}$", strict=True)


class UndoLyricsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    operation_id: str = Field(pattern="^[a-f0-9]{32}$", strict=True)


class KeepLyricsRequest(UndoLyricsRequest):
    event_index: int = Field(strict=True, ge=1, le=2**63 - 1)
    confirm: bool = Field(strict=True)
