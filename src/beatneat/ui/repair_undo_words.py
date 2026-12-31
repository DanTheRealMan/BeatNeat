"""What the Undo of several songs did, in words (0.9.1). Activity and the page Trim song starts and
ends say the same."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from beatneat.ui import review_messages as msg
from beatneat.ui.playlists_left_words import playlists_left_words


@dataclass(frozen=True, slots=True)
class UndoResult:
    """What an Undo did: how many songs have their original file, how many could not be put back,
    and both in words."""

    back: int
    left: int
    words: str
    # Those that were back before.
    before: int = 0


def undo_result(result: Mapping[str, Any]) -> UndoResult:
    if "restored_count" in result and "left_out" in result:
        return _apply_undone(result)
    # A song whose trim had failed before was never changed: it has nothing to put back.
    results = [
        item
        for item in result.get("results") or ()
        if item.get("state") != "FAILED" or item.get("resumed")
    ]
    # 0.9.10: a song can have had several covers, each with its own result. It has its original
    # file back once every one of them is undone, those that a Cancel left waiting included.
    songs: dict[object, Mapping[str, Any]] = {}
    for number, item in enumerate(results):
        song = item.get("song") or number
        if song not in songs or (_is_back(songs[song]) and not _is_back(item)):
            songs[song] = item
    left = [item for item in songs.values() if not _is_back(item)]
    waiting = set(result.get("waiting") or ())
    back = sum(_is_back(item) and song not in waiting for song, item in songs.items())
    parts = []
    if back:
        parts.append(msg.ACTIVITY_TRIM_RESTORED(n=back))
    if left:
        why = str(left[0].get("error") or left[0].get("message") or "").rstrip(".")
        parts.append(
            msg.ACTIVITY_TRIM_PARTIAL_REASON(n=len(left), reason=why)
            if why
            else msg.ACTIVITY_TRIM_PARTIAL(n=len(left))
        )
    return UndoResult(back, len(left), " ".join(parts))


def _apply_undone(result: Mapping[str, Any]) -> UndoResult:
    """The Undo of one Apply of Mood or of BPM and key (0.9.10), which counts by itself."""

    back, before = int(result["restored_count"]), int(result.get("already_undone_count") or 0)
    left = [item for item in result["left_out"] if isinstance(item, Mapping)]
    parts = [msg.ACTIVITY_UNDO_RETURNED(n=back)] if back else []
    if before:
        parts.append(msg.TOOL_APPLIED_ALREADY(n=before))
    if left:
        why = str(left[0].get("reason") or "").rstrip(".")
        parts.append(msg.ACTIVITY_TRIM_PARTIAL_REASON(n=len(left), reason=why))
    if behind := len(result.get("library_behind") or ()):
        parts.append(msg.TOOL_APPLIED_BEHIND(n=behind))
    if playlists := playlists_left_words([result]):
        parts.append(playlists)
    return UndoResult(back, len(left), " ".join(parts), before)


def _is_back(item: Mapping[str, Any]) -> bool:
    """The song has its original file, also when that could not be written down, or when the Undo
    of an open trim found it at its place."""

    return item.get("state") in {"UNDONE", "FAILED"} or bool(item.get("restored"))


__all__ = ["UndoResult", "undo_result"]
