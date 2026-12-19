"""What the Undo of several repaired songs did, in words (0.9.1). Activity and the page Trim song
starts and ends say the same."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class UndoResult:
    """What an Undo did: how many songs have their original file, how many could not be put back,
    and both in words."""

    back: int
    left: int
    words: str


def undo_result(result: Mapping[str, Any]) -> UndoResult:
    # A song whose trim had failed before was never changed: it has nothing to put back.
    results = [
        item
        for item in result.get("results") or ()
        if item.get("state") != "FAILED" or item.get("resumed")
    ]
    left = [item for item in results if not _is_back(item)]
    back = len(results) - len(left)
    parts = []
    if back:
        songs, files = (
            ("1 song has its", "original file")
            if back == 1
            else (f"{back:,} songs have their", "original files")
        )
        parts.append(f"{songs} {files} back.")
    if left:
        why = str(left[0].get("error") or left[0].get("message") or "").rstrip(".")
        parts.append(f"{len(left):,} could not be put back{f': {why}' if why else ''}.")
    return UndoResult(back, len(left), " ".join(parts))


def _is_back(item: Mapping[str, Any]) -> bool:
    """The song has its original file, also when that could not be written down, or when the Undo
    of an open trim found it at its place."""

    return item.get("state") in {"UNDONE", "FAILED"} or bool(item.get("restored"))


__all__ = ["UndoResult", "undo_result"]
