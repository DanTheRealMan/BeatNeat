"""The names of the hidden folders in which BeatNeat works beside songs (0.9.12)."""

from __future__ import annotations

import re
from typing import Final

# A conversion makes its new file in ``.convert-<id>``. On Linux and macOS, a file that is checked
# once more before it goes waits in ``.beatneat-recovery-<id>``.
_WORK_FOLDER: Final = re.compile(r"\.(?:convert|beatneat-recovery)-([0-9a-f]{32})")


def work_folder_id(name: str) -> str | None:
    """The id in the name of such a folder. None: BeatNeat gives no folder this name."""

    found = _WORK_FOLDER.fullmatch(name)
    return found[1] if found else None


__all__ = ["work_folder_id"]
