"""What the desktop says about files BeatNeat cannot read (0.8.x, unreleased; part Y).

The Unreadable files list (``ui/unreadable_files_dialog.py``, from Library health's Show files)
shows each file of ``library.unreadable.list`` with why its audio cannot be read, its readable
copy and, once checked, its backup. This module words the rows, the one structured confirmation
of a removal (``library.unreadable.recycle.preview``) and the outcome; it holds no widget and
never shows a code.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import PureWindowsPath
from typing import Any, Final

from beatneat.domain.unreadable_audio import kind_label, kind_text
from beatneat.ui import messages_home
from beatneat.ui.duplicates_presenter import (
    REMOVAL_DESTINATION_LABELS,
    removal_destination_summary,
)
from beatneat.ui.home_workspace import plural
from beatneat.ui.playlist_file_confirmation import (
    playlist_removal_dialog_fields,
    playlist_removal_rows,
)
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

# A row's state, in plain words.
STATES: Final[dict[str, str]] = {
    "removable": "Has a readable copy",
    "no_readable_copy": "No readable copy",
    "name_tags_disagree": "Name and tags disagree",
    "only_changed_copy": "Only copies with changed sound",
    "backup_better": "A backup decodes better",
}
# Why a file was left out of a removal, in plain words.
REASONS: Final[dict[str, str]] = {
    "not_unreadable": "its audio is not recorded as unreadable (fingerprint it first)",
    "file_missing": "it is no longer where the Library has it",
    "no_readable_copy": "no other file of the song has a fingerprint",
    "name_tags_disagree": "its name names another song than its tags",
    "only_changed_copy": "the Sound workshop changed the sound of its only readable copies",
    "copy_unavailable": "its readable copy is gone",
    "copy_not_listed": "the chosen copy is not one of its copies",
    "backup_decodes_better": "a backup copy decodes better: replace its audio instead",
    "backup_check_unavailable": "the backups could not be compared (ffmpeg is not available)",
    "user_data_unreadable": "Plex did not answer, so its ratings and plays could not be kept",
    "user_data_target_not_in_plex": "its readable copy is not in Plex yet; synchronize it first",
    "user_data_carry_failed": "its Plex ratings and plays could not be carried; it was kept",
}
# The backup check's words.
BACKUPS: Final[dict[str, str]] = {
    "no_mirror_folders": "No mirror folders set",
    "check_unavailable": "Could not compare",
    "no_better_backup": "No better backup",
    "backup_better": "Decodes better",
}


def name(path: str) -> str:
    return PureWindowsPath(path).name


def row_words(item: Mapping[str, Any]) -> tuple[str, str, str, str, str]:
    """(file, why, readable copy, backup, state) of one listed file."""

    if item.get("status") == "measurement_failed":
        if item.get("empty"):
            state = messages_home.EMPTY_FILE()
        elif item.get("fingerprinted"):
            state = "Already fingerprinted"
        elif item.get("fingerprint_blocked_by_scan"):
            state = "Scan could not inspect the file"
        else:
            state = "Fingerprint to check for readable copies"
        return (name(str(item["path"])), str(item["message"]), "", "", state)
    copy = item.get("copy") or ""
    copies = item.get("copies") or []
    if copy:
        copy_text = name(str(copy))
    elif copies:
        copy_text = f"{name(str(copies[0]['path']))} (not confirmed)"
    else:
        copy_text = "None"
    backup = item.get("backup") or {}
    backup_text = BACKUPS.get(str(backup.get("status")), "Not checked") if backup else "Not checked"
    return (
        name(str(item["path"])),
        kind_label(str(item.get("kind") or "")),
        copy_text,
        backup_text,
        STATES.get(str(item.get("status")), ""),
    )


def row_tooltip(item: Mapping[str, Any]) -> str:
    """The row's whole account: the path, why, the copy and the backup."""

    if item.get("status") == "measurement_failed":
        return f"{item['path']}\n{item['message']}"
    lines = [str(item["path"]), kind_text(item.get("kind"), item.get("decoded_share"))]
    if item.get("name_agrees") is False:
        lines.append(
            f"The file name names “{item.get('name_title')}”, its tags "
            f"“{item.get('title')}”: a copy of the tagged song is not its copy."
        )
    for copy in item.get("copies") or []:
        lines.append(f"Readable copy: {copy['path']}")
    backup = item.get("backup") or {}
    if backup.get("copy"):
        lines.append(f"Backup copy that decodes better: {backup['copy']}")
    if backup.get("note"):
        lines.append(str(backup["note"]))
    return "\n".join(line for line in lines if line)


def left_out(items: Sequence[Mapping[str, Any]]) -> tuple[str, ...]:
    found: list[str] = []
    for item in items:
        if item.get("status") == "ready":
            continue
        reason = str(item.get("reason"))
        found.append(f"{name(str(item['path']))}: {REASONS.get(reason, reason)}")
    return tuple(found)


def removal_confirmation(preview: Mapping[str, Any]) -> WriteConfirmationSpec:
    """The one structured confirmation of a removal preview's ready files (a "remove" kind:
    the red-outline button, never amber)."""

    items = list(preview.get("items") or [])
    ready = [item for item in items if item.get("status") == "ready"]
    count = len(ready)
    carries = sum(1 for item in ready if item.get("user_data_authority"))
    title = f"Remove {plural(count, 'unreadable file', 'unreadable files')}"
    destinations = removal_destination_summary(preview)
    summary = (
        (f"This moves {destinations}. " if destinations else "")
        + "Each file's Plex playlist entries go to its readable copy"
        + (
            f", and {plural(carries, 'file gives', 'files give')} its Plex rating, plays, "
            "collections and labels to its copy"
            if carries
            else ""
        )
        + "."
    )
    rows = [
        ChangeRow(
            name(str(item["path"])),
            kind_label(str(item.get("kind") or "")),
            "In the Library",
            f"{REMOVAL_DESTINATION_LABELS.get(str(item.get('destination')), 'Recovery folder')} · "
            f"its copy {name(str(item['copy']))} stays",
            str(item["path"]),
        )
        for item in ready
    ]
    rows.extend(
        ChangeRow(
            name(str(item["path"])),
            "Companion file",
            str(item["path"]),
            "Verified companion recovery",
        )
        for item in preview.get("companions") or []
    )
    return WriteConfirmationSpec(
        title=title,
        summary=summary,
        rows=(*rows, *playlist_removal_rows(preview)),
        steps=(
            "Check each file and its readable copy are exactly as they were in the preview.",
            "Give each file's Plex rating, plays, collections and labels to its readable copy, "
            "and record it.",
            "Move each file to the Recycle Bin or the recovery folder (never deleted) and point "
            "its Plex playlist entries at its copy.",
            "Ask Plex to rescan the folders and check it no longer lists the removed files.",
        ),
        **playlist_removal_dialog_fields(preview, left_out(items)),
        unchanged=("the readable copies' audio and tags", "your backup copies"),
        reversibility=(
            "Undo in Activity brings the files back from the recovery folder and takes back what "
            "moved in Plex. Restore files in the Recycle Bin in Windows."
        ),
        kind="remove",
        confirm_label=title,
    )


def outcome_text(result: Mapping[str, Any]) -> str:
    """The status line after a removal."""

    removed = int(result.get("removed_count") or 0)
    kept = len(result.get("kept") or [])
    failed = len(result.get("failed") or [])
    text = f"Removed {plural(removed, 'unreadable file', 'unreadable files')}"
    if kept:
        text += f" · {plural(kept, 'file', 'files')} kept (Plex data not carried)"
    if failed:
        text += f" · {plural(failed, 'file', 'files')} not moved"
    companions = result.get("companion_completed") or []
    if companions:
        text += f" · {plural(len(companions), 'companion', 'companions')} in recovery"
    if companion_failed := result.get("companion_failed"):
        text += f" · {plural(len(companion_failed), 'companion', 'companions')} not moved"
    if result.get("stopped"):
        # 0.8.61: the removal's Cancel (no Stop): the files moved so far stay, with Restore.
        text += " · cancelled"
    return text + (" · Restore is in Activity" if removed else "")


def completion(result: Mapping[str, Any]) -> tuple[str, str]:
    """The completion message after a removal that removed something (else empty)."""

    removed = int(result.get("removed_count") or 0)
    if not removed:
        return "", ""
    detail = (
        "Their readable copies keep their place in Plex playlists. Restore in Activity brings "
        "them back."
    )
    if companions := result.get("companion_completed"):
        detail += " These companion files entered recovery.\n" + "\n".join(
            str(item["path"]) for item in companions
        )
    if failures := result.get("companion_failed"):
        detail += "\nSome companion files could not enter recovery.\n" + "\n".join(
            f"{item['path']} · {item['message']}" for item in failures
        )
    return (
        f"Removed {plural(removed, 'unreadable file', 'unreadable files')}.",
        detail,
    )


__all__ = [
    "BACKUPS",
    "REASONS",
    "STATES",
    "completion",
    "left_out",
    "outcome_text",
    "removal_confirmation",
    "row_tooltip",
    "row_words",
]
