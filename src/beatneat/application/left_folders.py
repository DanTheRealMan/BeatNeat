"""What a stopped program left in hidden folders beside songs, looked at by each start (0.9.12).

``filesystem/work_folder_notes`` says where to look. A file goes back only to the place that its
note names, and only when it still is the file of that note. Then the change that was taking it
away goes on with it, as if it had not begun. A file whose origin no journal proves stays where it
is: the start names its place once, in a notice and in Activity.
"""

from __future__ import annotations

import os
import stat
from contextlib import suppress
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING

from beatneat.application import exact_files
from beatneat.application import recovery_availability as availability
from beatneat.application.metadata_mutation import (
    MetadataMutationError,
    _assert_no_reparse_components,
)
from beatneat.application.tool_run_activity import record_places
from beatneat.domain.work_folders import work_folder_id
from beatneat.filesystem import work_folder_notes
from beatneat.filesystem.work_folder_notes import WorkFolderNote

if TYPE_CHECKING:
    from beatneat.application.format_conversion_transactions import FormatConversionTransactions
    from beatneat.db.engine import SessionFactory

TOOL = "Recovery"
TITLE = "Hidden folders left by a stopped change"
_CHECK_ERRORS = (OSError, ValueError, MetadataMutationError)


def return_held_files(sessions: SessionFactory) -> int:
    """Before anything else is settled: the files that a stopped removal held go back to their
    places. How many did."""

    returned = 0
    places: list[tuple[str, str]] = []
    for note in work_folder_notes.notes():
        if note.file:
            with suppress(*_CHECK_ERRORS):  # the look at what is left names it
                if _is_there(note.place) and _put_back(note):
                    returned += 1
                    places.append((note.file, str(note.place.parent / note.file)))
    if places:
        from beatneat.ui import messages_pages as words

        record_places(
            sessions,
            tool=TOOL,
            title=words.RECOVERY_BACK(),
            summary=words.RECOVERY_ORIGINAL(),
            entries=places,
        )
    return returned


def settle_left_folders(
    sessions: SessionFactory, conversions: FormatConversionTransactions, told: list[WorkFolderNote]
) -> tuple[str, ...]:
    """After the conversions are settled: take away what the journal proves and name the places of
    everything else, each once."""

    from beatneat.application.format_conversion_transactions import RecoveryFolderUnavailable
    from beatneat.ui import messages_pages as words

    new: list[tuple[WorkFolderNote, str]] = []
    pending: list[str] = []
    compare = words.RECOVERY_COMPARE()
    for note in work_folder_notes.notes():
        why = compare
        inaccessible = False
        try:
            if not _is_there(note.place) or _settled(note.place, conversions):
                continue
        except RecoveryFolderUnavailable:
            why = words.RECOVERY_SPACE()
        except OSError:
            why = words.RECOVERY_ACCESS()
            inaccessible = True
        except _CHECK_ERRORS:
            pass
        if note.inaccessible and not inaccessible:
            # A previous row reported the failed access. Give the result of this check once.
            note = replace(note, told=False, recorded=False)
        if note.told:
            continue
        pending.append(str(note.place))
        if note.recorded:
            told.append(note)
        else:
            new.append((replace(note, inaccessible=inaccessible), why))
    if not new:
        return tuple(pending)

    recorded = record_places(
        sessions,
        tool=TOOL,
        title=TITLE,
        summary=words.RECOVERY_FOLDERS(),
        entries=[(note.place.name, f"{note.place / note.file} · {why}") for note, why in new],
    )
    for index in recorded:
        note = replace(new[index][0], recorded=True)
        told.append(note)
        with suppress(OSError):
            work_folder_notes.write(note)
    return tuple(pending)


def acknowledge(told: list[WorkFolderNote]) -> None:
    """The recovery summary will reach the caller. A failed start must warn again."""
    for note in told:
        with suppress(OSError):
            work_folder_notes.write(replace(note, told=True))


def _is_there(folder: Path) -> bool:
    """Whether the folder still is there. Its note goes when it is not, and stays while its drive
    or the folder around it is away."""

    if work_folder_id(folder.name) is None or not folder.is_absolute():
        work_folder_notes.forget(folder)
        return False
    if not availability.drives_answer([folder.parent]):
        raise OSError("Drive unavailable")
    try:
        status = folder.lstat()
    except FileNotFoundError:
        if not os.path.lexists(folder.parent):
            raise
        work_folder_notes.forget(folder)
        return False
    if not stat.S_ISDIR(status.st_mode) or folder.is_junction():
        work_folder_notes.forget(folder)  # a link or a file with such a name is not BeatNeat's
        return False
    return True


def _settled(folder: Path, conversions: FormatConversionTransactions) -> bool:
    """Whether nothing is left there, or an entry of its own in Activity says what is."""

    _assert_no_reparse_components(folder)
    if any(folder.iterdir()) and not conversions.settle_left_folder(folder):
        return False
    if os.path.lexists(folder):
        if any(folder.iterdir()):
            return True  # its conversion still waits
        folder.rmdir()
    work_folder_notes.forget(folder)
    return True


def _put_back(note: WorkFolderNote) -> bool:
    folder, place = note.place, note.place.parent / note.file
    held = folder / note.file
    _assert_no_reparse_components(folder)
    if Path(note.file).name != note.file or [path.name for path in folder.iterdir()] != [note.file]:
        return False  # empty: the removal was done. Else somebody put another file there
    status = held.lstat()
    if (status.st_size, status.st_mtime_ns) != (note.size, note.modified_ns):
        return False
    if os.path.lexists(place):
        # It was on its way back: its place has a second name or a whole copy of it.
        with exact_files.hold(held) as opened:
            same = exact_files.descriptor_content(opened.fd, opened=opened.info)
        with exact_files.hold(place, same) as kept:
            exact_files.retire(held, same, keep=kept)
    else:
        exact_files.move(held, place, None, approved=status)
    # Even if something still holds the folder open, the file is already back.
    with suppress(OSError):
        folder.rmdir()
        work_folder_notes.forget(folder)
    return True


__all__ = ["TITLE", "TOOL", "acknowledge", "return_held_files", "settle_left_folders"]
