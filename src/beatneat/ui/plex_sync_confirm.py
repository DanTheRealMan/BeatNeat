"""The one confirmation of Sync to Plex: every change, what Plex does first, and no Undo (0.9.9).

It lists each change of the comparison that is sent (never a part of them), the merges first:
they have no Undo at all. It says which folders Plex scans, which tracks it does not list yet, and
first what to look at: what was left out because it changed since the comparison, an album that
only some of the tracks leave, folders that are not scanned this time.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence

from beatneat.messages import display_number
from beatneat.ui import review_messages as msg
from beatneat.ui.plex_sync_rows import CHIPS, SyncReview, chip_text
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec


def sync_confirmation(review: SyncReview, notes: Sequence[str] = ()) -> WriteConfirmationSpec:
    """What the sync of a whole comparison changes in Plex. ``notes`` are said first: what of the
    ticked tracks is not in it and why, for example."""

    rows = tuple(sorted(review.changes(review.changing), key=lambda row: row.kind != "split"))
    counts = Counter(row.chip for row in rows)
    new = counts["new"]
    sent = len(rows) - new
    summary = [msg.PLEX_SYNC_CONFIRM_CHANGES(n=sent)] if sent else []
    if counts["split"]:
        summary.append(msg.PLEX_SYNC_CONFIRM_MERGES(n=counts["split"]))
    if new:
        waits = msg.PLEX_SYNC_CONFIRM_NEW if review.sends else msg.PLEX_SYNC_CONFIRM_NEW_SCAN
        summary.append(waits(n=new))
    elif review.folders:
        summary.append(msg.PLEX_SYNC_CONFIRM_FOLDERS(n=review.folders))
    summary.append(msg.PLEX_SYNC_CONFIRM_ONLY())
    order = [*CHIPS, *(key for key in counts if key not in CHIPS)]
    only_scans = (not sent and not review.sends) or not rows
    return WriteConfirmationSpec(
        title=(
            msg.PLEX_SYNC_CONFIRM_SCAN(n=review.folders)
            if only_scans
            else msg.PLEX_SYNC_CONFIRM(n=len(review.changing))
        ),
        summary=" ".join(summary),
        rows=tuple(
            ChangeRow(
                f"{row.title} · {row.where}" if row.where else row.title,
                row.label,
                row.plex_value,
                row.result,
                tooltip="\n".join(review.tracks[index].path for index in row.tracks[:20]),
            )
            for row in rows
        ),
        steps=(
            *((msg.PLEX_SYNC_STEP_SCAN(),) if review.folders or new else ()),
            *((msg.PLEX_SYNC_STEP_SEND(),) if review.sends else ()),
            msg.PLEX_SYNC_STEP_READ(),
            msg.PLEX_SYNC_STEP_ACTIVITY(),
        ),
        confirm_label=(
            msg.PLEX_SYNC_CONFIRM_BUTTON_SCAN() if only_scans else msg.PLEX_SYNC_CONFIRM_BUTTON()
        ),
        problems=tuple(notes),
        unchanged=(msg.PLEX_SYNC_KEEPS_FILES(), msg.PLEX_SYNC_KEEPS_SETTINGS()),
        reversibility=" ".join(
            (msg.PLEX_SYNC_NO_UNDO(), *((msg.SCOPE_MERGES(),) if review.merges else ()))
        ),
        no_undo=True,
        item_heading=msg.PLEX_SYNC_TRACK_OR_ALBUM() if counts["split"] else "",
        eyebrow=msg.TOOL_PAGE_PLEX(),
        kind="change",
        scope=" · ".join(
            f"{chip_text(key)} {display_number(counts[key])}" for key in order if counts[key]
        ),
    )


__all__ = ["sync_confirmation"]
