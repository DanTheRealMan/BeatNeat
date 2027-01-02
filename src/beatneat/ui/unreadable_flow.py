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

from beatneat.messages import Message
from beatneat.ui import messages_home
from beatneat.ui import messages_unreadable as msg
from beatneat.ui.duplicates_presenter import (
    removal_destination,
    removal_destination_summary,
)
from beatneat.ui.playlist_file_confirmation import (
    playlist_removal_dialog_fields,
    playlist_removal_rows,
)
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

# A row's state, in plain words.
_STATES: Final[dict[str, Message]] = {
    "removable": msg.UNREADABLE_REMOVABLE,
    "no_readable_copy": msg.UNREADABLE_NO_READABLE_COPY,
    "name_tags_disagree": msg.UNREADABLE_NAME_TAGS_DISAGREE,
    "only_changed_copy": msg.UNREADABLE_ONLY_CHANGED_COPY,
    "backup_better": msg.UNREADABLE_BACKUP_BETTER,
}
# Why a file was left out of a removal, in plain words.
_REASONS: Final[dict[str, Message]] = {
    "not_unreadable": msg.UNREADABLE_NOT_UNREADABLE,
    "file_missing": msg.UNREADABLE_FILE_MISSING,
    "no_readable_copy": msg.UNREADABLE_NO_PRINT,
    "name_tags_disagree": msg.UNREADABLE_DIFFERENT_SONG,
    "only_changed_copy": msg.UNREADABLE_SOUND_CHANGED,
    "copy_unavailable": msg.UNREADABLE_COPY_UNAVAILABLE,
    "copy_not_listed": msg.UNREADABLE_COPY_NOT_LISTED,
    "backup_decodes_better": msg.UNREADABLE_BACKUP_DECODES_BETTER,
    "backup_check_unavailable": msg.UNREADABLE_BACKUP_CHECK_UNAVAILABLE,
    "user_data_unreadable": msg.UNREADABLE_USER_DATA_UNREADABLE,
    "user_data_target_not_in_plex": msg.UNREADABLE_USER_DATA_TARGET_NOT_IN_PLEX,
    "user_data_carry_failed": msg.UNREADABLE_USER_DATA_CARRY_FAILED,
}
# The backup check's words.
_BACKUPS: Final[dict[str, Message]] = {
    "no_mirror_folders": msg.UNREADABLE_NO_MIRROR_FOLDERS,
    "check_unavailable": msg.UNREADABLE_CHECK_UNAVAILABLE,
    "no_better_backup": msg.UNREADABLE_NO_BETTER_BACKUP,
    "backup_better": msg.UNREADABLE_BETTER,
}

# Keep the exported English vocabulary independent of the viewer's language.
STATES: Final = {key: label.text for key, label in _STATES.items()}
REASONS: Final = {key: label.text for key, label in _REASONS.items()}
BACKUPS: Final = {key: label.text for key, label in _BACKUPS.items()}

_KINDS: Final = {
    "drm_protected": (msg.UNREADABLE_DRM, msg.UNREADABLE_DRM_HELP),
    "audio_all_zero": (msg.UNREADABLE_ZEROS, msg.UNREADABLE_ZEROS_HELP),
    "not_audio": (msg.UNREADABLE_NOT_AUDIO, msg.UNREADABLE_NOT_AUDIO_HELP),
    "mostly_undecodable": (msg.UNREADABLE_MOSTLY, msg.UNREADABLE_MOSTLY_HELP),
    "damaged_frames": (msg.UNREADABLE_FRAMES, msg.UNREADABLE_FRAMES_HELP),
}


def _kind_label(item: Mapping[str, Any]) -> str:
    pair = _KINDS.get(str(item.get("kind")))
    return pair[0]() if pair else ""


def _kind_text(item: Mapping[str, Any]) -> str:
    kind = str(item.get("kind"))
    share = item.get("decoded_share")
    if kind == "mostly_undecodable" and share is not None and 0 <= share < 1:
        return msg.UNREADABLE_PERCENT(percent=min(99, round(share * 100)))
    pair = _KINDS.get(kind)
    return pair[1]() if pair else ""


def _destination(item: Mapping[str, Any]) -> str:
    code = (
        "windows_recycle_bin"
        if item.get("destination") == "windows_recycle_bin"
        else "managed_recovery"
    )
    return removal_destination(code)


def name(path: str) -> str:
    return PureWindowsPath(path).name


def row_words(item: Mapping[str, Any]) -> tuple[str, str, str, str, str]:
    """(file, why, readable copy, backup, state) of one listed file."""

    if item.get("status") == "measurement_failed":
        if item.get("empty"):
            state = messages_home.EMPTY_FILE()
        elif item.get("fingerprinted"):
            state = msg.UNREADABLE_FINGERPRINTED()
        elif item.get("fingerprint_blocked_by_scan"):
            state = msg.UNREADABLE_SCAN_FAILED()
        else:
            state = msg.UNREADABLE_FINGERPRINT()
        return (name(str(item["path"])), str(item["message"]), "", "", state)
    copy = item.get("copy") or ""
    copies = item.get("copies") or []
    if copy:
        copy_text = name(str(copy))
    elif copies:
        copy_text = msg.UNREADABLE_NOT_CONFIRMED(file=name(str(copies[0]["path"])))
    else:
        copy_text = msg.UNREADABLE_NO_COPY()
    backup = item.get("backup") or {}
    backup_text = _BACKUPS.get(str(backup.get("status")), msg.UNREADABLE_UNCHECKED)()
    state_label = _STATES.get(str(item.get("status")))
    return (
        name(str(item["path"])),
        _kind_label(item),
        copy_text,
        backup_text,
        state_label() if state_label else "",
    )


def row_tooltip(item: Mapping[str, Any]) -> str:
    """The row's whole account: the path, why, the copy and the backup."""

    if item.get("status") == "measurement_failed":
        return f"{item['path']}\n{item['message']}"
    lines = [str(item["path"]), _kind_text(item)]
    if item.get("name_agrees") is False:
        lines.append(
            msg.UNREADABLE_MISMATCH(name=str(item.get("name_title")), title=str(item.get("title")))
        )
    for copy in item.get("copies") or []:
        lines.append(msg.UNREADABLE_READABLE_COPY(path=str(copy["path"])))
    backup = item.get("backup") or {}
    if backup.get("copy"):
        lines.append(msg.UNREADABLE_DECODES(path=str(backup["copy"])))
    if backup.get("note"):
        lines.append(str(backup["note"]))
    return "\n".join(line for line in lines if line)


def left_out(items: Sequence[Mapping[str, Any]]) -> tuple[str, ...]:
    found: list[str] = []
    for item in items:
        if item.get("status") == "ready":
            continue
        reason = str(item.get("reason"))
        label = _REASONS.get(reason)
        found.append(f"{name(str(item['path']))}: {label() if label else reason}")
    return tuple(found)


def removal_confirmation(preview: Mapping[str, Any]) -> WriteConfirmationSpec:
    """The one structured confirmation of a removal preview's ready files (a "remove" kind:
    the red-outline button, never amber)."""

    items = list(preview.get("items") or [])
    ready = [item for item in items if item.get("status") == "ready"]
    count = len(ready)
    carries = sum(1 for item in ready if item.get("user_data_authority"))
    title = msg.UNREADABLE_REMOVE_TITLE(n=count, count=count)
    destinations = removal_destination_summary(preview)
    summary = msg.UNREADABLE_MOVES(destinations=destinations) if destinations else ""
    summary += (
        msg.UNREADABLE_CARRY(n=carries, count=carries) if carries else msg.UNREADABLE_PLAYLIST()
    )

    rows = [
        ChangeRow(
            name(str(item["path"])),
            _kind_label(item),
            msg.UNREADABLE_IN_LIBRARY(),
            msg.UNREADABLE_STAYS(destination=_destination(item), copy=name(str(item["copy"]))),
            str(item["path"]),
        )
        for item in ready
    ]
    rows.extend(
        ChangeRow(
            name(str(item["path"])),
            msg.UNREADABLE_COMPANION(),
            str(item["path"]),
            msg.UNREADABLE_VERIFIED(),
        )
        for item in preview.get("companions") or []
    )
    return WriteConfirmationSpec(
        title=title,
        summary=summary,
        rows=(*rows, *playlist_removal_rows(preview)),
        steps=(
            msg.UNREADABLE_VERIFY_COPY(),
            msg.UNREADABLE_GIVE(),
            msg.UNREADABLE_MOVE(),
            msg.UNREADABLE_RESCAN(),
        ),
        **playlist_removal_dialog_fields(preview, left_out(items)),
        unchanged=(msg.UNREADABLE_AUDIO_TAGS(), msg.UNREADABLE_BACKUPS()),
        reversibility=msg.UNREADABLE_REVERSIBILITY(),
        kind="remove",
        confirm_label=title,
    )


def outcome_text(result: Mapping[str, Any]) -> str:
    """The status line after a removal."""

    removed = int(result.get("removed_count") or 0)
    kept = len(result.get("kept") or [])
    failed = len(result.get("failed") or [])
    parts = [msg.UNREADABLE_REMOVED_COUNT(n=removed, count=removed)]
    if kept:
        parts.append(msg.UNREADABLE_KEPT(n=kept, count=kept))
    if failed:
        parts.append(msg.UNREADABLE_NOT_MOVED(n=failed, count=failed))
    if count := len(result.get("companion_completed") or []):
        parts.append(msg.UNREADABLE_IN_RECOVERY(n=count, count=count))
    if count := len(result.get("companion_failed") or []):
        parts.append(msg.UNREADABLE_COMPANION_FAILED(n=count, count=count))

    if result.get("stopped"):
        # 0.8.61: the removal's Cancel (no Stop): the files moved so far stay, with Restore.
        parts.append(msg.UNREADABLE_STOPPED())
    if removed:
        parts.append(msg.UNREADABLE_RESTORE())
    return " · ".join(parts)


def completion(result: Mapping[str, Any]) -> tuple[str, str]:
    """The completion message after a removal that removed something (else empty)."""

    removed = int(result.get("removed_count") or 0)
    if not removed:
        return "", ""
    detail = msg.UNREADABLE_DETAIL()

    if companions := result.get("companion_completed"):
        detail += (
            " "
            + msg.UNREADABLE_ENTERED()
            + "\n"
            + "\n".join(str(item["path"]) for item in companions)
        )
    if failures := result.get("companion_failed"):
        detail += (
            "\n"
            + msg.UNREADABLE_FAILED_COMPANIONS()
            + "\n"
            + "\n".join(f"{item['path']} · {item['message']}" for item in failures)
        )
    return (
        msg.UNREADABLE_REMOVED_COUNT(n=removed, count=removed) + ".",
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
