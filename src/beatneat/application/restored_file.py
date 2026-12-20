"""The end of a restore: whether the recovery copy may go, and what the person is told."""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from beatneat.application import exact_files
from beatneat.application.recovery_retirement import PRIVATE_FOLDER

# Windows: the file is open in another program that does not share it.
_IN_USE = frozenset({32, 33})


def release_recovery_copy(
    restored: Path, data: exact_files.Content, copy: Path, *, retain: bool = False
) -> str | None:
    """Remove the recovery copy of a file that was just put back at its place.

    It can be the last full original, and another program can save over the restored file at once.
    So it goes only where a lasting file number proves, right before the removal, that the
    restored file is still at its name. Elsewhere it stays.

    Returns the text for the person if a copy is left. ``retain``: the caller needs the copy. It
    stays in any case, and only something that the person has to know gives a text.
    """
    place = copy
    try:
        with exact_files.hold(restored, data) as kept:
            if kept.provable():
                if not retain:
                    exact_files.retire(copy, data, keep=kept, last_original=True)
                return None
    except (OSError, RuntimeError) as error:
        # Linux and macOS move the copy to a private folder first. It can be stuck there.
        stuck = Path(str(getattr(error, "filename", None) or copy))
        if stuck.parent.name.startswith(PRIVATE_FOLDER):
            place = stuck
        elif not os.path.lexists(copy):
            return str(error)  # it names the folder in which to look
    return kept_copy_notice(restored, data, place)


def kept_copy_notice(
    restored: Path, data: exact_files.Content, copy: Path, *, what: str = "the recovery copy"
) -> str:
    """Why this copy is still there, and where. The copy itself is not read."""
    place = f'{what} at "{copy}"'
    try:
        with exact_files.hold(restored, data) as held:
            if not held.provable():
                return (
                    f'This drive can\'t prove that "{restored}" stays unchanged, so BeatNeat '
                    f"keeps {place}."
                )
    except (exact_files.Changed, FileNotFoundError):
        return f'Another program changed or moved "{restored}", so BeatNeat keeps {place}.'
    except OSError as error:
        if getattr(error, "winerror", None) in _IN_USE:
            return f'"{restored}" is open in another program, so BeatNeat keeps {place}.'
        return f'"{restored}" can\'t be read right now, so BeatNeat keeps {place}.'
    return f"BeatNeat keeps {place}."


def shown_notices(notices: Sequence[str], limit: int = 5) -> list[str]:
    """The first notices of a larger run, then how many more there are and where all copies lie.

    Each notice names its file and ends with the place of its copy, so the full list can be long.
    """
    shown, more = list(notices[:limit]), len(notices) - limit
    if more > 0:
        folder = _folder_of_all(notices)
        place = f'All of them are in "{folder}"' if folder else "Activity lists each place"
        shown.append(f"{more} more {'copy is' if more == 1 else 'copies are'} kept. {place}.")
    return shown


def _folder_of_all(notices: Sequence[str]) -> str | None:
    """The folder that all the copies have in common, below the root of a drive."""
    places = [notice.rsplit(' at "', 1)[-1].partition('"')[0] for notice in notices]
    try:
        folder = os.path.commonpath([os.path.dirname(place) for place in places])
    except ValueError:  # two drives, or a text without a place
        return None
    return folder if os.path.dirname(folder) not in ("", folder) else None


def restore_notice(result: Mapping[str, Any]) -> dict[str, str]:
    """The notice of one restore, as a part of its row in a larger restore's result."""
    receipt = result.get("receipt")
    notice = receipt.get("notice") if isinstance(receipt, Mapping) else result.get("notice")
    return {"notice": str(notice)} if notice else {}
