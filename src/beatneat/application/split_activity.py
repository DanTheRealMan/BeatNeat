"""What Activity and Earlier failures say of an album that was split into songs (0.9.13).

The split writes through the format conversion's journal, one entry a song. A person split one
album, so it is one row with one Undo for all its songs.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import PureWindowsPath
from typing import Any, Final

from beatneat.application.sound_activity import SoundWords

SPLIT_ALBUM: Final = "split_album"
SPLIT_UNDO_OPERATION: Final = "library.split_album.undo"
BY_SPLIT: Final = "by Split albums into songs"
SPLIT_WAITS: Final = "BeatNeat finishes or takes back the rest at its next start"
SPLIT_WORDS: Final = SoundWords(
    SPLIT_ALBUM,
    ("song", "songs"),
    "Splitting an album",
    "Split an album into {count}",
    "Undid the split of an album into {count}",
    "the big file was not changed",
)


def is_split(started: Mapping[str, Any]) -> bool:
    """Whether a start entry is one song of an album that was split."""

    return isinstance(started.get("split"), Mapping)


def split_words(starts: Sequence[Mapping[str, Any]]) -> SoundWords | None:
    """The words for a run by its start entries. None: it didn't split an album."""

    return SPLIT_WORDS if starts and all(is_split(started) for started in starts) else None


def big_file(path: str) -> str:
    """The name of the file that was split."""

    return PureWindowsPath(path).name or path


__all__ = [
    "BY_SPLIT",
    "SPLIT_ALBUM",
    "SPLIT_UNDO_OPERATION",
    "SPLIT_WAITS",
    "SPLIT_WORDS",
    "big_file",
    "is_split",
    "split_words",
]
