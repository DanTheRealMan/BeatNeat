"""The plain words of the transaction recovery notice (0.8.61).

The previous notice "Transaction recovery needs attention ... 2 recovery-required" did not say
which files it meant or how to fix them. The window banner, Home's Configuration and health (which
lists the banner) and Activity's interrupted-changes banner now name the files, with what each
change was, and offer Check and resolve (``ui/recovery_check_dialog``).
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Final

if TYPE_CHECKING:
    from beatneat.application.recovery_attention import (
        RecoveryAttention,
        RecoveryAttentionReport,
    )

MAX_NAMED: Final = 3
_KINDS: Final = {
    "filename_apply": "a Rename",
    "filename_undo": "an Undo of a Rename",
    "file_apply": "a tag change",
    "file_undo": "an Undo of a tag change",
    "artwork_apply": "a cover change",
    "artwork_undo": "an Undo of a cover change",
    "bulk_file_apply": "a batch of tag changes",
    "bulk_file_undo": "an Undo of a batch of tag changes",
}


def file_name(path: str) -> str:
    """A file's name from a Windows or POSIX path (Library paths are Windows paths)."""

    return PureWindowsPath(path).name or Path(path).name or path


def entry_label(item: RecoveryAttention) -> str:
    """One entry in plain words: “066 - Easybeats - Friday On My Mind.mp3” (a tag change and
    rename), or a batch's size."""

    kind = _KINDS.get(item.transaction_kind, "a change")
    if item.category == "batch":
        count = len(item.affected_paths)
        return f"{kind} of {count:,} file{'' if count == 1 else 's'}"
    path = item.path
    if item.transaction_kind == "file_apply" and len(item.affected_paths) == 2:
        # A rename: the name the file has had all along (its new name never stood).
        kind, path = "a tag change and rename", item.affected_paths[-1]
    name = file_name(path) if path else "A file"
    return f"“{name}” ({kind})"


def named_entries(items: Sequence[RecoveryAttention], limit: int = MAX_NAMED) -> str:
    """Up to ``limit`` entries named, then how many more: "A, B and C", "A, B and 3 more"."""

    labels = [entry_label(item) for item in items[:limit]]
    more = len(items) - len(labels)
    if more > 0:
        labels.append(f"{more:,} more")
    if len(labels) <= 1:
        return "".join(labels)
    return ", ".join(labels[:-1]) + " and " + labels[-1]


def notice_text(report: RecoveryAttentionReport) -> str:
    """The banner's words: which files, what is known, and what Check and resolve does."""

    count = report.total
    if count <= 0:
        return "No interrupted change needs attention."
    lead = (
        "1 interrupted change needs a check: "
        if count == 1
        else f"{count:,} interrupted changes need a check: "
    )
    known = []
    required = report.recovery_required
    if required:
        which = (
            ("it" if count == 1 else "they")
            if required == count
            else ("1 of them" if required == 1 else f"{required:,} of them")
        )
        known.append(f"BeatNeat couldn't prove whether {which} took effect")
    if report.projection_blocked:
        known.append(
            ("1 is" if report.projection_blocked == 1 else f"{report.projection_blocked:,} are")
            + " written but not yet recorded in the library"
        )
    return (
        f"{lead}{named_entries(report.items)}. "
        + ("; ".join(known) + ". " if known else "")
        + "Check and resolve shows each file as it is now. No file was changed during this check."
    )


__all__ = ["MAX_NAMED", "entry_label", "file_name", "named_entries", "notice_text"]
