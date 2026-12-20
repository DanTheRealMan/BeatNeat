"""Prove a single mistaken reading of UTF-8 without guessing at spelling."""

import codecs
from typing import Annotated, Literal
from unicodedata import category

from pydantic import BaseModel, ConfigDict, Field

_MISREAD_AS = ("latin1", "cp1252", "cp1251", "cp1253", "cp932")
# Windows maps 81, 8D, 8F, 90 and 9D to the corresponding C1 controls. Python
# rejects them. Build a complete one-to-one table, then use strict codecs both ways.
_WINDOWS = "".join(
    chr(byte) if char == "\ufffd" else char
    for byte, char in enumerate(bytes(range(256)).decode("cp1252", errors="replace"))
)
_WINDOWS_ENCODE = codecs.charmap_build(_WINDOWS)

type LetterField = Literal["title", "artist", "album", "album_artist"]
LETTER_FIELDS: tuple[LetterField, ...] = ("title", "artist", "album", "album_artist")


class LetterPreviewRequest(BaseModel):
    """Name the selected proposal. No values, actions or other tracks are accepted."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    inventory_id: int = Field(strict=True, ge=1, le=2**63 - 1)
    path: str = Field(strict=True, min_length=1, max_length=32767)
    candidate_id: str = Field(strict=True, min_length=1, max_length=36)
    keep: tuple[LetterField, ...] = Field(default=(), max_length=4)


class LetterBatchRequest(BaseModel):
    """The proposal on each selected Review row, without replacement text."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    songs: tuple[LetterPreviewRequest, ...] = Field(min_length=1, max_length=256)


class LetterExecuteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    confirmation_id: str = Field(strict=True, pattern=r"^[a-f0-9]{64}$")
    selected_rows: tuple[Annotated[int, Field(strict=True, ge=1, le=1024)], ...] | None = Field(
        default=None, min_length=1, max_length=1024
    )


def _readings(text: str) -> set[str]:
    # Latin-1 and Windows-1252 often agree on all the bytes involved. Count the
    # distinct readings, not names for the same one. Some CP932 codes are aliases
    # that encode but *do not* read back as the character we started with.
    results = set()
    for encoding in _MISREAD_AS:
        try:
            raw = (
                codecs.charmap_encode(text, "strict", _WINDOWS_ENCODE)[0]
                if encoding == "cp1252"
                else text.encode(encoding, errors="strict")
            )
            candidate = raw.decode("utf-8", errors="strict")
            back = (
                codecs.charmap_decode(candidate.encode(), "strict", _WINDOWS)[0]
                if encoding == "cp1252"
                else candidate.encode().decode(encoding)
            )
            if candidate != text and back == text:
                results.add(candidate)
        except UnicodeError:
            continue
    return results


def scan_spelling(value: str) -> str:
    """A possible trailing à (UTF-8 C3 A0) loses its nonbreaking space in the scan.

    Both preview and confirmation require the missing byte in the actual tag.
    """
    return value + "\u00a0" if value.endswith("Ã") else value


def proven_letters(existing: str, research: str | None) -> str | None:
    """Return only the independently supplied, exactly recovered spelling."""
    if (
        not research
        or not existing
        or len(existing) > 4096
        or len(research) > 4096
        or existing == research
        or research != research.strip()
        or "\ufffd" in research
        or any(category(char) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for char in research)
    ):
        return None
    if _readings(existing) != {research} or _readings(research):
        return None
    return research
