"""The plain words of the transaction recovery notice (0.8.61).

The previous notice "Interrupted changes need attention ... 2 recovery-required" did not say
which files it meant or how to fix them. The window banner, Home's Configuration and health (which
lists the banner) and Activity's interrupted-changes banner now name the files, with what each
change was, and offer Check and resolve (``ui/recovery_check_dialog``).
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Final

from beatneat.ui import review_messages as msg

if TYPE_CHECKING:
    from beatneat.application.recovery_attention import (
        RecoveryAttention,
        RecoveryAttentionReport,
    )

MAX_NAMED: Final = 3
_KINDS: Final = {
    "album_move": msg.ACTIVITY_RECOVERY_FILENAME_APPLY,
    "album_move_undo": msg.ACTIVITY_RECOVERY_FILENAME_UNDO,
    "filename_apply": msg.ACTIVITY_RECOVERY_FILENAME_APPLY,
    "filename_undo": msg.ACTIVITY_RECOVERY_FILENAME_UNDO,
    "file_apply": msg.ACTIVITY_RECOVERY_FILE_APPLY,
    "file_undo": msg.ACTIVITY_RECOVERY_FILE_UNDO,
    "artwork_apply": msg.ACTIVITY_RECOVERY_ARTWORK_APPLY,
    "artwork_undo": msg.ACTIVITY_RECOVERY_ARTWORK_UNDO,
    "bulk_file_apply": msg.ACTIVITY_RECOVERY_BULK_FILE_APPLY,
    "bulk_file_undo": msg.ACTIVITY_RECOVERY_BULK_FILE_UNDO,
}


def file_name(path: str) -> str:
    """A file's name from a Windows or POSIX path (Library paths are Windows paths)."""

    return PureWindowsPath(path).name or Path(path).name or path


def entry_label(item: RecoveryAttention) -> str:
    """One entry in plain words: “066 - Easybeats - Friday On My Mind.mp3” (a tag change and
    rename), or a batch's size."""

    kind = _KINDS.get(item.transaction_kind, msg.ACTIVITY_RECOVERY_CHANGE)()
    if item.category == "batch":
        count = len(item.affected_paths)
        return msg.ACTIVITY_RECOVERY_BATCH(kind=kind, n=count)
    path = item.path
    if item.transaction_kind == "file_apply" and len(item.affected_paths) == 2:
        # A rename: the name the file has had all along (its new name never stood).
        kind, path = msg.ACTIVITY_RECOVERY_RENAME(), item.affected_paths[-1]
    name = file_name(path) if path else msg.ACTIVITY_RECOVERY_FILE()
    return msg.ACTIVITY_RECOVERY_ENTRY(name=name, kind=kind)


def named_entries(items: Sequence[RecoveryAttention], limit: int = MAX_NAMED) -> str:
    """Up to ``limit`` entries named, then how many more: "A, B and C", "A, B and 3 more"."""

    labels = [entry_label(item) for item in items[:limit]]
    more = len(items) - len(labels)
    if more > 0:
        labels.append(msg.ACTIVITY_RECOVERY_MORE(n=more))
    if len(labels) <= 1:
        return "".join(labels)
    return msg.ACTIVITY_RECOVERY_JOIN(names=", ".join(labels[:-1]), last=labels[-1])


def notice_text(report: RecoveryAttentionReport) -> str:
    """The banner's words: which files, what is known, and what Check and resolve does."""

    count = report.total
    if count <= 0:
        return msg.ACTIVITY_RECOVERY_NONE()
    lead = msg.ACTIVITY_RECOVERY_CHECK(n=count, names=named_entries(report.items))
    # An album may still be between its old and new paths. Do not call it written or
    # direct the user to the file journals' Check and resolve. The same for a conversion.
    if own := next((item for item in report.items if item.journal_settles), None):
        return f"{lead} {own.detail}"
    known = []
    required = report.recovery_required
    if required:
        unknown = (
            msg.ACTIVITY_RECOVERY_UNKNOWN
            if required == count
            else msg.ACTIVITY_RECOVERY_UNKNOWN_SOME
        )
        known.append(unknown(n=required))
    if report.projection_blocked:
        known.append(msg.ACTIVITY_RECOVERY_WRITTEN(n=report.projection_blocked))
    batch = next(
        (
            item.detail.partition("\n")[0] + " "
            for item in report.items
            if item.transaction_kind == "bulk_file_undo" and item.detail
        ),
        "",
    )
    return (
        f"{lead} "
        + ("; ".join(known) + ". " if known else "")
        + batch
        + msg.ACTIVITY_RECOVERY_GUIDE()
    )


__all__ = ["MAX_NAMED", "entry_label", "file_name", "named_entries", "notice_text"]
