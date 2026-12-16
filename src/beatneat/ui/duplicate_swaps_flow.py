"""The words of Duplicates > More > Past removals to review (0.8.36 part DQ), without Qt.

The re-audit of past duplicate removals (``automation/duplicate_reaudit``) records each swap it
would make as a proposal; the dialog (``ui/duplicate_swaps_dialog``) lists them for review. This
module turns a proposal into the dialog's row words and the approved proposals' preview into the
one structured write confirmation, so both can be tested without a window.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import PureWindowsPath
from typing import Any, Final

from beatneat.application.home_overview import plural
from beatneat.ui.playlist_file_confirmation import (
    playlist_removal_dialog_fields,
    playlist_removal_rows,
)
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

HEADERS: Final = ("State", "Swap", "Keep", "Remove from Library", "Why")
RECOVERY_COLUMN: Final = "To recovery folder"
STATE_LABELS: Final[Mapping[str, str]] = {
    "proposed": "Waiting for review",
    "approved": "Approved",
    "rejected": "Rejected",
    "applied": "Carried out",
    "failed": "Did not complete",
    "stale": "No longer needed",
}
VERDICT_LABELS: Final[Mapping[str, str]] = {
    "swap": "Swap in the better copy",
    "restore_keep_both": "Restore the better copy, keep both",
    "album_swap": "Swap in the better album",
    "different_recording": "Restore another recording, keep both",
}
# The filter's choices: words and the states they list.
FILTERS: Final[tuple[tuple[str, tuple[str, ...]], ...]] = (
    ("Waiting for review", ("proposed",)),
    ("Approved", ("approved",)),
    ("Rejected", ("rejected",)),
    ("Carried out", ("applied", "failed")),
    ("All", ()),
)
INTRO: Final = (
    "Past duplicate removals compared again with today's ranking and proof. Each row is a swap "
    "that would bring a better copy or another recording back from the recovery folder, from "
    "a backup copy proven to be the removed file, or from your backup's original with its older "
    "tags (researched after restore). Review "
    "swaps before carrying them out. The swap repairs a copy with a repairable finding. Activity "
    "shows how to restore the copies a swap removed."
)
# 0.8.59: a copy restored from your backup's original (not byte-identical to the removed copy).
ORIGINAL_WORDS: Final = "from your backup, with its older tags"


def name(path: object) -> str:
    return PureWindowsPath(str(path)).name


def copy_words(copy: Mapping[str, Any]) -> str:
    """One copy: its file name and quality ("Greenfields.mp3 · MP3 192 kbps · repaired")."""

    words = [name(copy.get("path")), str(copy.get("quality") or "")]
    if copy.get("restored") and copy.get("original"):
        # 0.8.59: restored from your backup's original; its tags are researched after restore.
        words.append(f"restored {ORIGINAL_WORDS}")
    elif copy.get("restored") and copy.get("mirror_root"):
        # 0.8.59: restored from a backup copy rather than from the recovery folder.
        words.append("restored from a backup copy")
    elif copy.get("restored"):
        words.append("restored")
    if copy.get("repair"):
        words.append("repaired")
    return " · ".join(word for word in words if word)


def copies_words(copies: Sequence[Mapping[str, Any]]) -> str:
    if not copies:
        return "—"
    return "; ".join(copy_words(copy) for copy in copies)


def row_words(proposal: Mapping[str, Any]) -> tuple[str, ...]:
    """The table's words of one proposal (see :data:`HEADERS`)."""

    return (
        STATE_LABELS.get(str(proposal.get("state")), str(proposal.get("state") or "")),
        VERDICT_LABELS.get(str(proposal.get("verdict")), str(proposal.get("verdict") or "")),
        copies_words(list(proposal.get("keep") or [])),
        copies_words(list(proposal.get("recycle") or [])),
        str(proposal.get("reason") or ""),
    )


def row_tooltip(proposal: Mapping[str, Any], *, recovery_folder: bool = False) -> str:
    """Every path of the swap, in full."""

    lines = [VERDICT_LABELS.get(str(proposal.get("verdict")), "")]
    # 0.8.59: "Restores from the backup copy in <mirror folder>." and the backup copy's path.
    lines += [str(note) for note in proposal.get("restore_notes") or []]
    lines += [f"Keep: {copy.get('path')}" for copy in proposal.get("keep") or []]
    lines += [
        f"Backup copy: {copy.get('backup_path')}"
        + (" (not byte-identical to the removed copy)" if copy.get("original") else "")
        for copy in proposal.get("keep") or []
        if copy.get("backup_path")
    ]
    destination = RECOVERY_COLUMN if recovery_folder else HEADERS[3]
    lines += [f"{destination}: {copy.get('path')}" for copy in proposal.get("recycle") or []]
    if proposal.get("note"):
        lines.append(f"Note: {proposal['note']}")
    return "\n".join(line for line in lines if line)


def summary(listing: Mapping[str, Any]) -> str:
    """The status line of a listing: how many proposals wait, are approved and so on."""

    counts = listing.get("counts") or {}
    totals = {
        state: sum(int(value) for value in (counts.get(state) or {}).values())
        for state in STATE_LABELS
    }
    if not any(totals.values()):
        return "No swap proposals yet. Find swaps compares the past removals again."
    parts = [
        f"{totals[state]:,} {STATE_LABELS[state].lower()}"
        for state in ("proposed", "approved", "applied", "rejected", "failed", "stale")
        if totals[state]
    ]
    return " · ".join(parts)


def propose_outcome(result: Mapping[str, Any]) -> str:
    recorded = result.get("recorded") or {}
    new = int(recorded.get("new") or 0)
    again = int(recorded.get("reopened") or 0)
    stale = int(result.get("marked_stale") or 0)
    if result.get("stop_reason"):
        lead = "Ended early; the swaps found so far are listed"
    else:
        lead = f"{plural(int(result.get('actionable') or 0), 'swap', 'swaps')} found"
    extras = []
    if new:
        extras.append(f"{new:,} new")
    if again:
        extras.append(f"{again:,} proposed again (their plan changed)")
    if stale:
        extras.append(f"{stale:,} no longer needed")
    waiting = int((result.get("by_verdict") or {}).get("needs_analysis") or 0)
    if waiting:
        # The ranking compares measured audio: those past removals wait for their analysis.
        extras.append(
            f"{plural(waiting, 'past removal needs its', 'past removals need their')} audio "
            "analysed first (audio-quality analysis of the past removals)"
        )
    return lead + (" · " + " · ".join(extras) if extras else "")


def decide_outcome(result: Mapping[str, Any]) -> str:
    decided = int(result.get("decided") or 0)
    refused = sum(int(value) for value in (result.get("refused") or {}).values())
    word = {"approve": "approved", "reject": "rejected", "reopen": "back for review"}.get(
        str(result.get("decision")), "decided"
    )
    text = f"{plural(decided, 'swap', 'swaps')} {word}"
    if refused:
        text += f" · {plural(refused, 'swap', 'swaps')} left as they were"
    return text


def execute_outcome(result: Mapping[str, Any]) -> str:
    """Describe the destination when the completed removal receipts agree."""

    restored = int(result.get("files_restored") or 0)
    removed = int(result.get("files_removed") or 0)
    repaired = int(result.get("files_repaired") or 0)
    removal = result.get("duplicates_removal") or {}
    destinations = [
        str(entry.get("destination") or "")
        for group in removal.get("groups") or []
        for entry in group.get("removed") or []
    ]
    action = "removed from the Library"
    if removed and len(destinations) == removed:
        targets = set(destinations)
        if targets == {"managed_recovery"}:
            action = "moved to the recovery folder"
        elif targets == {"windows_recycle_bin"}:
            action = "sent to the Windows Recycle Bin"
    return (
        f"{plural(restored, 'copy', 'copies')} restored · "
        f"{plural(removed, 'copy', 'copies')} {action} · "
        f"{plural(repaired, 'copy', 'copies')} repaired"
    )


def confirmation(
    preview: Mapping[str, Any], *, confirm_review: bool = False
) -> WriteConfirmationSpec:
    """The structured confirmation of a swap preview."""

    items = list(preview.get("items") or [])
    actionable = [item for item in items if item.get("verdict") in VERDICT_LABELS]
    restored = int(preview.get("files_restored") or 0)
    from_backups = int(preview.get("files_from_backup_copies") or 0)
    from_originals = int(preview.get("files_from_backup_originals") or 0)
    removed = int(preview.get("files_removed") or 0)
    repaired = int(preview.get("files_repaired") or 0)
    removal_field = "Moved to the recovery folder" if confirm_review else "Removed from the Library"
    removal_destination = (
        "Recovery folder" if confirm_review else "Removal destination from Settings"
    )
    rows: list[ChangeRow] = []
    for item in actionable:
        for copy in item.get("keep") or []:
            if not copy.get("restored"):
                continue
            from_backup = bool(copy.get("mirror_root"))
            field = (
                "Copied from your backup's original, with its older tags"
                if copy.get("original")
                else "Copied from a backup copy"
                if from_backup
                else "Restored"
            )
            rows.append(
                ChangeRow(
                    name(copy.get("path")),
                    field + (" and repaired" if copy.get("repair") else ""),
                    f"In the backup copies at {copy.get('mirror_root')}"
                    if from_backup
                    else "In the recovery folder",
                    copy_words(copy),
                    str(copy.get("path")),
                )
            )
        for copy in item.get("recycle") or []:
            rows.append(
                ChangeRow(
                    name(copy.get("path")),
                    removal_field,
                    copy_words(copy),
                    removal_destination,
                    str(copy.get("path")),
                )
            )
    scope = "selected" if confirm_review else "approved"
    # 0.8.61: the approved swaps whose plan changed since approval are left out; each is named
    # by the copies it was approved with.
    left_out = tuple(
        f"{copies_words(list(entry.get('keep') or []))}: changed since you approved; not included."
        for entry in preview.get("not_included") or []
    )
    removal_summary = (
        f"{plural(removed, 'copy moves', 'copies move')} to the recovery folder"
        if confirm_review
        else f"{plural(removed, 'copy leaves', 'copies leave')} the Library"
    )
    summary_text = (
        f"{plural(len(actionable), f'{scope} swap', f'{scope} swaps')}: "
        + (
            f"{plural(restored, 'copy comes', 'copies come')} back from the recovery folder"
            if not from_backups
            else f"{plural(restored, 'copy comes', 'copies come')} back, "
            f"{from_backups:,} of them copied from backup copies (the backup copies don't "
            "change)"
        )
        + (f", {removal_summary}" if removed else "")
        + (
            f", {plural(repaired, 'restored copy is', 'restored copies are')} repaired"
            if repaired
            else ""
        )
        + ". Playlist entries, Plex user data and reviewed tags follow the kept copy."
        + (
            f" {plural(from_originals, 'copy is', 'copies are')} your backup's original, not "
            "byte-identical to the removed copy: restored with its older tags, no tag is "
            "written or carried onto it, and its tags are researched after restore."
            if from_originals
            else ""
        )
    )
    return WriteConfirmationSpec(
        title=(
            f"Swap {plural(len(actionable), 'proposal')}"
            if confirm_review
            else f"Carry out {plural(len(actionable), 'swap', 'swaps')}"
        ),
        summary=summary_text
        + (
            ""
            if not left_out
            else " 1 approved swap changed since you approved and is not included."
            if len(left_out) == 1
            else f" {len(left_out):,} approved swaps changed since you approved and are not "
            "included."
        ),
        rows=tuple(rows) + playlist_removal_rows(preview),
        **playlist_removal_dialog_fields(preview, left_out),
        steps=(
            "Restore each better copy from the recovery folder and verify its receipt, or copy "
            "it from its proven backup copy or your backup's original and verify its SHA-256 "
            "after copying.",
            "Fingerprint the restored copies, then remove the copies they replace through the "
            "normal duplicate removal checks for proof, whole albums, carries and Plex.",
            "Repair a restored copy's repairable finding (the existing repairs).",
        ),
        reversibility=(
            (
                "Restore from Activity to bring back the copies moved to the recovery folder. "
                if confirm_review
                else "Activity shows how to bring back the copies this swap removed. "
            )
            + "The copies the swap restored from the recovery folder stay in the Library; "
            "Undo moves the copies it copied from backup copies to the recovery folder."
        ),
    )


# 0.8.37 (part LE, design decision 5A): what the empty list says (EmptyState), by filter, and the
# next step's words.
EMPTY_TEXTS: Final[Mapping[str, str]] = {
    "Waiting for review": "No swap is waiting for review. Find swaps compares every past removal "
    "again with today's ranking.",
    "Approved": "No approved swap. Approve swaps from Waiting for review first.",
    "Rejected": "No rejected swap.",
    "Carried out": "No swap carried out yet.",
    "All": "No swap proposals yet. Find swaps compares every past removal again with today's "
    "ranking.",
}
EMPTY_ACTION: Final = "Find swaps"


def empty_text(filter_label: str) -> str:
    """What the empty list says for the filter ``filter_label`` (one of :data:`FILTERS`)."""

    return EMPTY_TEXTS.get(filter_label, "No swap proposals match this filter.")


__all__ = [
    "EMPTY_ACTION",
    "EMPTY_TEXTS",
    "FILTERS",
    "HEADERS",
    "INTRO",
    "ORIGINAL_WORDS",
    "RECOVERY_COLUMN",
    "STATE_LABELS",
    "VERDICT_LABELS",
    "confirmation",
    "copies_words",
    "copy_words",
    "decide_outcome",
    "empty_text",
    "execute_outcome",
    "propose_outcome",
    "row_tooltip",
    "row_words",
    "summary",
]
