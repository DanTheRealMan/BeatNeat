"""What a write of files says about the ones it did not write (0.9.9), for every page that writes.

A file that failed is as it was only when the write could put it back. One with
``recovery_required`` may have changed, so no page may call it unchanged, or say that nothing was
written: it gets a sentence of its own, and Activity is the place to look.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import PureWindowsPath
from typing import Any, Final

from beatneat.ui import review_messages as words
from beatneat.ui.credit_details import refusal_text
from beatneat.ui.tool_common import entries

WRITTEN: Final = "written"
LEFT_OUT: Final = "left_out"
IN_DOUBT: Final = "in_doubt"


def conversion_ends(items: Iterable[Mapping[str, Any]]) -> tuple[str, ...]:
    """How each file of a conversion or of Audio leveling ended. One that broke off is in doubt,
    not left out. One whose new version is there and stays needs no recovery, so it is written,
    as its row says."""

    from beatneat.application.format_conversion_transactions import NEW_STAYS

    ends = {"COMMITTED": WRITTEN, "FAILED": LEFT_OUT, "UNDONE": LEFT_OUT}
    return tuple(
        WRITTEN
        if (item.get("outcome") or {}).get(NEW_STAYS)
        else ends.get(str(item.get("state")), IN_DOUBT)
        for item in items
    )


def files_in_doubt(result: Mapping[str, Any]) -> int:
    """How many files a write changed, or may have, and could not put back. Only Activity can."""

    named = sum(bool(item.get("recovery_required")) for item in entries(result.get("failed_files")))
    return named or int(bool(result.get("recovery_required")))


def failed_unchanged(result: Mapping[str, Any]) -> int:
    """How many files failed and are as they were before the write."""

    failed = entries(result.get("failed_files"))
    named = sum(bool(item.get("recovery_required")) for item in failed)
    return max(0, int(result.get("failed_count") or len(failed)) - named)


def write_problems(result: Mapping[str, Any]) -> tuple[str, ...]:
    """What a repair did not write, in sentences: how many files it could not put back, how many
    failed and are as they were, how many it did not get to, and why it ended or why the first
    one failed."""

    failed, not_written = (entries(result.get(name)) for name in ("failed_files", "not_written"))
    said = []
    if doubt := files_in_doubt(result):
        said.append(words.TOOL_FILES_IN_DOUBT(n=doubt))
    if count := failed_unchanged(result):
        said.append(words.RELEASE_IDS_FAILED(n=count))
    if left := max(len(not_written), int(result.get("remaining_count") or 0)):
        said.append(words.RELEASE_IDS_NOT_WRITTEN(n=left))
    if reason := str(result.get("message") or ""):
        said.append(reason)
    elif failed:
        name = PureWindowsPath(str(failed[0].get("path") or "")).name
        reason = str(failed[0].get("message") or "") or refusal_text(failed[0], display=True)
        said.append(words.RELEASE_IDS_FILE_WHY(name=name, why=reason))
    return tuple(said)


__all__ = [
    "IN_DOUBT",
    "LEFT_OUT",
    "WRITTEN",
    "conversion_ends",
    "failed_unchanged",
    "files_in_doubt",
    "write_problems",
]
