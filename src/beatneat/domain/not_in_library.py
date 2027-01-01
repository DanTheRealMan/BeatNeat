"""One sentence for a song or a change that BeatNeat does not know (0.9.12).

Before, every service said "Unknown inventory path", which told nobody what to do. A song gets there
most often because another program renamed or moved it after BeatNeat last read its folder.
"""

from __future__ import annotations

from os import PathLike
from typing import Final

NOT_IN_LIBRARY: Final = (
    '"{file}" is not in the Library. If it was moved or renamed, scan its folder, then try again.'
)
# An Undo by the id of a change. Before: "No such trim in the journal."
NO_RECORD: Final = (
    "BeatNeat has no record of this change. Refresh Activity, then choose Undo there again."
)


def not_in_library(path: str | PathLike[str]) -> str:
    return NOT_IN_LIBRARY.replace("{file}", str(path))


def says_not_in_library(text: str) -> bool:
    """Whether a refusal is this one, for the callers that only have its words."""

    return NOT_IN_LIBRARY.partition("{file}")[2] in text


__all__ = ["NOT_IN_LIBRARY", "NO_RECORD", "not_in_library", "says_not_in_library"]
