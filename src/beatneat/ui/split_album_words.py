"""The words of an album that is split into songs: its page and its row in Activity (0.9.13)."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from pathlib import PureWindowsPath
from typing import Any, Final

from beatneat.messages import Message
from beatneat.ui import messages_tools_split as words
from beatneat.ui.repair_undo_words import UndoResult
from beatneat.ui.tool_texts import tool_text
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

_UNDONE: Final = frozenset({"UNDONE", "FAILED"})
_WITH_A_NUMBER: Final[tuple[tuple[Message, re.Pattern[str]], ...]] = tuple(
    (message, re.compile(re.escape(message.text).replace(r"\{number\}", r"(?P<number>\d+)")))
    for message in (
        words.SPLIT_BEYOND_END,
        words.SPLIT_BETWEEN_SAMPLES,
        words.SPLIT_BAD_INDEX,
        words.SPLIT_EMPHASIS,
    )
)
_LONG_LAST: Final = re.compile(
    re.escape(words.SPLIT_LONG_LAST.text)
    .replace(r"\{last\}", r"(?P<last>[\d:]+)")
    .replace(r"\{typical\}", r"(?P<typical>[\d:]+)")
)
_LINE_REASON: Final = re.compile(r"Line (?P<line>\d+): (?P<reason>.+)", re.DOTALL)
_SONG_REASON: Final = re.compile(r"Song (?P<number>\d+): (?P<reason>.+)", re.DOTALL)
_SHEET_STAYS: Final = re.compile(r"The cue sheet stays: (?P<reason>.+)", re.DOTALL)
# What a request calls a value of the album, and what the page calls it.
ALBUM_FIELDS: Final[Mapping[str, Message]] = {
    "album": words.SPLIT_ALBUM,
    "album_artist": words.SPLIT_ALBUM_ARTIST,
    "date": words.SPLIT_YEAR,
    "genre": words.SPLIT_GENRE,
}

LETTERS: Final[Mapping[str, Message]] = {
    "utf-8": words.SPLIT_LETTERS_UTF8,
    "cp1252": words.SPLIT_LETTERS_WEST,
    "cp1250": words.SPLIT_LETTERS_CENTRAL,
    "cp1251": words.SPLIT_LETTERS_CYRILLIC,
    "cp1253": words.SPLIT_LETTERS_GREEK,
    "cp1254": words.SPLIT_LETTERS_TURKISH,
    "cp932": words.SPLIT_LETTERS_JAPANESE,
    "gb18030": words.SPLIT_LETTERS_CHINESE,
    "big5": words.SPLIT_LETTERS_TAIWAN,
    "cp949": words.SPLIT_LETTERS_KOREAN,
}


def letters_name(encoding: str) -> str:
    message = LETTERS.get(encoding)
    return encoding if message is None else message()


def split_reason(said: str) -> str:
    """A sentence of the service in the reader's language. One without a text of its own stays
    English."""

    for message, pattern in _WITH_A_NUMBER:
        if found := pattern.fullmatch(said):
            return message(**found.groupdict())
    if found := _LONG_LAST.fullmatch(said):
        return words.SPLIT_LONG_LAST(last=found["last"], typical=found["typical"])
    if found := _LINE_REASON.fullmatch(said):
        return words.SPLIT_LINE(line=found["line"], reason=split_reason(found["reason"]))
    if found := _SONG_REASON.fullmatch(said):
        return words.SPLIT_SONG_REASON(number=found["number"], reason=split_reason(found["reason"]))
    if found := _SHEET_STAYS.fullmatch(said):
        return words.SPLIT_SHEET_STAYS(reason=split_reason(found["reason"]))
    return tool_text(said)


def original_said(original: Mapping[str, Any]) -> tuple[str, bool]:
    """What became of the big file after its split, and whether that is what was asked for."""

    state, message = original.get("state"), split_reason(str(original.get("message") or ""))
    if state == "moved":
        if not message:
            return words.SPLIT_MOVED(), True
        return f"{words.SPLIT_MOVED_BIG()} {message}", False
    # That sentence says itself that the big file stays.
    if message and state == "stays" and original["message"] != words.SPLIT_IN_A_PLAYLIST.text:
        message = words.SPLIT_STAYED(reason=message)
    return message, not message


def split_undo_spec(
    songs: Iterable[tuple[str, str]], *, scope: str = "", plex_playlist_songs: int | None = None
) -> WriteConfirmationSpec:
    """The question before the songs of one split are taken back. ``songs``: names and files."""

    listed = tuple(songs)
    return WriteConfirmationSpec(
        title=words.SPLIT_UNDO_TITLE(),
        problems=(words.SPLIT_PLEX_LOSS(n=plex_playlist_songs),) if plex_playlist_songs else (),
        summary=words.SPLIT_UNDO_SUMMARY(n=len(listed)),
        rows=tuple(
            ChangeRow(
                name,
                words.SPLIT_FILE_COLUMN(),
                words.SPLIT_UNDO_BEFORE(),
                words.SPLIT_UNDO_AFTER(),
                path,
                kind="removals",
            )
            for name, path in listed
        ),
        steps=(words.SPLIT_UNDO_BIG(), words.SPLIT_UNDO_CHECK()),
        confirm_label=words.SPLIT_UNDO_CONFIRM(),
        reversibility=words.SPLIT_UNDO_REDO(),
        scope=scope,
    )


def split_undone(result: Mapping[str, Any]) -> UndoResult:
    """What an Undo of a split did: the songs that are gone, those that stay with the reason of the
    first one, and what is still in recovery of the big file and its sheet."""

    items = [item for item in result.get("items") or () if isinstance(item, Mapping)]
    left = [item for item in items if item.get("state") not in _UNDONE]
    back = len(items) - len(left)
    waiting = max(0, int(result.get("total") or 0) - len(items))
    parts: list[str] = []
    if back and not left and not waiting:
        parts.append(words.SPLIT_UNDO_DONE())
    if back:
        parts.append(words.SPLIT_UNDONE(n=back))
    if waiting:
        parts.append(words.SPLIT_WAITING(n=waiting))
    if left:
        why = split_reason(str(left[0].get("message") or ""))
        name = PureWindowsPath(str(left[0].get("path") or "")).name
        parts.append(
            words.SPLIT_NOT_UNDONE(n=len(left), reason=" · ".join(filter(None, (name, why))))
        )
    if not items and not waiting:
        parts.append(words.SPLIT_NOTHING_BACK())
    away = [it for it in result.get("still_in_recovery") or () if isinstance(it, Mapping)]
    parts.extend(
        words.SPLIT_STILL_AWAY(
            name=PureWindowsPath(str(it.get("path") or "")).name,
            reason=split_reason(str(it.get("message") or "")),
        )
        for it in away
    )
    stay = len(left) + waiting + len(away)
    return UndoResult(back, stay, " ".join(parts), 0 if items or waiting else 1)


__all__ = [
    "ALBUM_FIELDS",
    "LETTERS",
    "letters_name",
    "original_said",
    "split_reason",
    "split_undo_spec",
    "split_undone",
]
