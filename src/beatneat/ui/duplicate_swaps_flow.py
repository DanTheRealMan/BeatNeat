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

from beatneat.messages import display_number, inline_field
from beatneat.ui import review_messages as msg
from beatneat.ui.duplicate_ranking_text import ranking_sentence
from beatneat.ui.playlist_file_confirmation import (
    playlist_removal_dialog_fields,
    playlist_removal_rows,
)
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

_HEADERS = (
    msg.DUP_PAST_STATE,
    msg.DUP_PAST_SWAP,
    msg.DUP_PAST_KEEP,
    msg.DUP_PAST_REMOVE,
    msg.DUP_PAST_WHY,
)
HEADERS: Final = tuple(header.text for header in _HEADERS)
RECOVERY_COLUMN: Final = msg.DUP_PAST_RECOVERY.text
_STATES = {
    "proposed": msg.DUP_PAST_PROPOSED,
    "approved": msg.DUP_PAST_APPROVED,
    "rejected": msg.DUP_PAST_REJECTED,
    "applied": msg.DUP_PAST_APPLIED,
    "failed": msg.DUP_PAST_FAILED,
    "stale": msg.DUP_PAST_STALE,
}
_VERDICTS = {
    "swap": msg.DUP_PAST_BETTER,
    "restore_keep_both": msg.DUP_PAST_BOTH,
    "album_swap": msg.DUP_PAST_ALBUM,
    "different_recording": msg.DUP_PAST_RECORDING,
}
STATE_LABELS: Final = {key: value.text for key, value in _STATES.items()}
VERDICT_LABELS: Final = {key: value.text for key, value in _VERDICTS.items()}
# The filter is selected by its state tuple. Keep the English interface for embedders.
_FILTERS = {
    ("proposed",): (msg.DUP_PAST_PROPOSED, msg.DUP_PAST_PENDING_EMPTY),
    ("approved",): (msg.DUP_PAST_APPROVED, msg.DUP_PAST_APPROVED_EMPTY),
    ("rejected",): (msg.DUP_PAST_REJECTED, msg.DUP_PAST_REJECTED_EMPTY),
    ("applied", "failed"): (msg.DUP_PAST_APPLIED, msg.DUP_PAST_APPLIED_EMPTY),
    (): (msg.DUP_PAST_ALL, msg.DUP_PAST_ALL_EMPTY),
}
FILTERS: Final = tuple((label.text, states) for states, (label, _) in _FILTERS.items())
INTRO: Final = msg.DUP_PAST_INTRO.text


def headers() -> tuple[str, ...]:
    return tuple(header() for header in _HEADERS)


def filters() -> tuple[tuple[str, tuple[str, ...]], ...]:
    return tuple((label(), states) for states, (label, _) in _FILTERS.items())


def empty_for_states(states: Sequence[str]) -> str:
    selected = _FILTERS.get(tuple(states))
    return selected[1]() if selected is not None else msg.DUP_PAST_EMPTY()


# 0.8.59: a copy restored from your backup's original (not byte-identical to the removed copy).
ORIGINAL_WORDS: Final = "from your backup, with its older tags"


def name(path: object) -> str:
    return PureWindowsPath(str(path)).name


def copy_words(copy: Mapping[str, Any]) -> str:
    """One copy: its file name and quality ("Greenfields.mp3 · MP3 192 kbps · repaired")."""

    words = [name(copy.get("path")), str(copy.get("quality") or "")]
    if copy.get("restored") and copy.get("original"):
        # 0.8.59: restored from your backup's original; its tags are researched after restore.
        words.append(msg.DUP_PAST_ORIGINAL())
    elif copy.get("restored") and copy.get("mirror_root"):
        # 0.8.59: restored from a backup copy rather than from the recovery folder.
        words.append(msg.DUP_PAST_BACKUP())
    elif copy.get("restored"):
        words.append(msg.DUP_PAST_RESTORED())
    if copy.get("repair"):
        words.append(msg.DUP_PAST_REPAIRED())
    return " · ".join(word for word in words if word)


def copies_words(copies: Sequence[Mapping[str, Any]]) -> str:
    if not copies:
        return "—"
    return "; ".join(copy_words(copy) for copy in copies)


def _restore_notes(proposal: Mapping[str, Any]) -> dict[str, str]:
    notes = {str(note): str(note) for note in proposal.get("restore_notes") or []}
    for copy in proposal.get("keep") or []:
        if root := copy.get("mirror_root"):
            label = msg.DUP_HISTORY_ORIGINAL if copy.get("original") else msg.DUP_HISTORY_BACKUP
            original = label.text.format(path=root)
            if original in notes:
                notes[original] = label(path=str(root))
    return notes


def _reason(proposal: Mapping[str, Any]) -> str:
    original = str(proposal.get("reason") or "")
    notes = _restore_notes(proposal)
    suffix = " ".join(notes)
    if suffix and original == suffix:
        return " ".join(notes.values())
    if suffix and original.endswith(" " + suffix):
        return (
            ranking_sentence(original.removesuffix(" " + suffix)) + " " + " ".join(notes.values())
        )
    return ranking_sentence(original)


def row_words(proposal: Mapping[str, Any]) -> tuple[str, ...]:
    """The table's words of one proposal (see :data:`HEADERS`)."""

    state = str(proposal.get("state") or "")
    verdict = str(proposal.get("verdict") or "")
    return (
        _STATES[state]() if state in _STATES else state,
        _VERDICTS[verdict]() if verdict in _VERDICTS else verdict,
        copies_words(list(proposal.get("keep") or [])),
        copies_words(list(proposal.get("recycle") or [])),
        _reason(proposal),
    )


def row_tooltip(proposal: Mapping[str, Any], *, recovery_folder: bool = False) -> str:
    """Every path of the swap, in full."""

    verdict = _VERDICTS.get(str(proposal.get("verdict")))
    lines = [verdict() if verdict else ""]
    # 0.8.59: "Restores from the backup copy in <mirror folder>." and the backup copy's path.
    notes = _restore_notes(proposal)
    lines += [notes[str(note)] for note in proposal.get("restore_notes") or []]
    lines += [
        msg.DUP_PAST_KEEP_PATH(path=str(copy.get("path"))) for copy in proposal.get("keep") or []
    ]
    lines += [
        (msg.DUP_PAST_NOT_IDENTICAL if copy.get("original") else msg.DUP_PAST_BACKUP_PATH)(
            path=str(copy.get("backup_path"))
        )
        for copy in proposal.get("keep") or []
        if copy.get("backup_path")
    ]
    destination = msg.DUP_PAST_RECOVERY() if recovery_folder else msg.DUP_PAST_REMOVE()
    lines += [
        msg.DUP_PAST_PATH(destination=destination, path=str(copy.get("path")))
        for copy in proposal.get("recycle") or []
    ]
    if proposal.get("note"):
        lines.append(msg.DUP_PAST_NOTE(note=str(proposal["note"])))
    return "\n".join(line for line in lines if line)


def summary(listing: Mapping[str, Any]) -> str:
    """The status line of a listing: how many proposals wait, are approved and so on."""

    counts = listing.get("counts") or {}
    totals = {
        state: sum(int(value) for value in (counts.get(state) or {}).values())
        for state in STATE_LABELS
    }
    if not any(totals.values()):
        return msg.DUP_PAST_NONE()
    parts = [
        f"{display_number(totals[state])} {inline_field(_STATES[state]())}"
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
        lead = msg.DUP_PAST_ENDED()
    else:
        lead = msg.DUP_PAST_FOUND(n=int(result.get("actionable") or 0))
    extras = []
    if new:
        extras.append(msg.DUP_PAST_NEW(n=new))
    if again:
        extras.append(msg.DUP_PAST_AGAIN(n=again))
    if stale:
        extras.append(msg.DUP_PAST_OBSOLETE(n=stale))
    waiting = int((result.get("by_verdict") or {}).get("needs_analysis") or 0)
    if waiting:
        # The ranking compares measured audio: those past removals wait for their analysis.
        extras.append(msg.DUP_PAST_ANALYSE(n=waiting))
    return lead + (" · " + " · ".join(extras) if extras else "")


def decide_outcome(result: Mapping[str, Any]) -> str:
    decided = int(result.get("decided") or 0)
    refused = sum(int(value) for value in (result.get("refused") or {}).values())
    decision = {
        "approve": msg.DUP_PAST_APPROVE,
        "reject": msg.DUP_PAST_REJECT,
        "reopen": msg.DUP_PAST_REOPEN,
    }.get(str(result.get("decision")), msg.DUP_PAST_DECIDED)
    text = decision(n=decided)
    if refused:
        text += " · " + msg.DUP_PAST_UNCHANGED(n=refused)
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
    action = msg.DUP_PAST_REMOVES
    if removed and len(destinations) == removed:
        targets = set(destinations)
        if targets == {"managed_recovery"}:
            action = msg.DUP_PAST_RECOVERS
        elif targets == {"windows_recycle_bin"}:
            action = msg.DUP_PAST_RECYCLES
    summary = " · ".join(
        (msg.DUP_PAST_RESTORES(n=restored), action(n=removed), msg.DUP_PAST_REPAIRS(n=repaired))
    )
    if proposals := int(result.get("proposals_removed") or 0):
        summary += " " + msg.DUP_REVIEW_AFTER(n=proposals)
    return summary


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
    removal_field = msg.DUP_SWAP_MOVED() if confirm_review else msg.DUP_SWAP_REMOVED()
    removal_destination = msg.DUP_INFO_RECOVERY() if confirm_review else msg.DUP_SWAP_SETTING()
    rows: list[ChangeRow] = []
    for item in actionable:
        for copy in item.get("keep") or []:
            if not copy.get("restored"):
                continue
            from_backup = bool(copy.get("mirror_root"))
            field = (
                msg.DUP_SWAP_ORIGINAL()
                if copy.get("original")
                else msg.DUP_SWAP_BACKUP()
                if from_backup
                else msg.DUP_SWAP_RESTORED()
            )
            rows.append(
                ChangeRow(
                    name(copy.get("path")),
                    msg.DUP_SWAP_REPAIR(field=field) if copy.get("repair") else field,
                    msg.DUP_SWAP_FROM(path=str(copy.get("mirror_root")))
                    if from_backup
                    else msg.DUP_SWAP_RECOVERY(),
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
    scope = msg.DUP_SWAP_SELECTED if confirm_review else msg.DUP_SWAP_APPROVED
    # 0.8.61: the approved swaps whose plan changed since approval are left out; each is named
    # by the copies it was approved with.
    left_out = tuple(
        msg.DUP_SWAP_CHANGED(copies=copies_words(list(entry.get("keep") or [])))
        for entry in preview.get("not_included") or []
    )
    parts = [
        msg.DUP_SWAP_BACKUPS(n=restored, backups=from_backups)
        if from_backups
        else msg.DUP_SWAP_RETURNS(n=restored)
    ]
    if removed:
        parts.append((msg.DUP_SWAP_MOVES if confirm_review else msg.DUP_SWAP_LEAVES)(n=removed))
    if repaired:
        parts.append(msg.DUP_SWAP_REPAIRED(n=repaired))
    summary_text = scope(n=len(actionable), summary=", ".join(parts)) + ". " + msg.DUP_SWAP_FOLLOW()
    if proposals := int(preview.get("proposals_removed") or 0):
        summary_text += " " + msg.DUP_REVIEW_BEFORE(n=proposals)
    if from_originals:
        summary_text += " " + msg.DUP_SWAP_ORIGINALS(n=from_originals)
    if left_out:
        summary_text += " " + msg.DUP_SWAP_LEFT(n=len(left_out))
    return WriteConfirmationSpec(
        title=(msg.DUP_SWAP_TITLE if confirm_review else msg.DUP_SWAP_CARRY)(n=len(actionable)),
        summary=summary_text,
        rows=tuple(rows) + playlist_removal_rows(preview),
        **playlist_removal_dialog_fields(preview, left_out),
        steps=(
            msg.DUP_SWAP_VERIFY(),
            msg.DUP_SWAP_FINGERPRINT(),
            msg.DUP_SWAP_FIX(),
        ),
        reversibility=(
            (msg.DUP_SWAP_ACTIVITY() if confirm_review else msg.DUP_SWAP_ACTIVITY_SWAP())
            + msg.DUP_SWAP_UNDO()
        ),
    )


# 0.8.37 (part LE, design decision 5A): what the empty list says (EmptyState), by filter, and the
# next step's words.
EMPTY_TEXTS: Final = {label.text: empty.text for label, empty in _FILTERS.values()}
EMPTY_ACTION: Final = msg.DUP_SWAPS_FIND.text


def empty_text(filter_label: str) -> str:
    """What the empty list says for the filter ``filter_label`` (one of :data:`FILTERS`)."""

    for label, empty in _FILTERS.values():
        if filter_label == label.text:
            return empty()
    return msg.DUP_PAST_EMPTY()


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
    "empty_for_states",
    "empty_text",
    "execute_outcome",
    "filters",
    "headers",
    "propose_outcome",
    "row_tooltip",
    "row_words",
    "summary",
]
