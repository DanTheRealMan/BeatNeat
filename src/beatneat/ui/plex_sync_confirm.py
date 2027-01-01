"""The one confirmation of Sync to Plex: every change, what Plex does first, and no Undo (0.9.9).

It lists each change of the comparison that is sent (never a part of them), the merges first:
they have no Undo at all. It says which folders Plex scans, which tracks it does not list yet, and
first what to look at: what was left out because it changed since the comparison, an album that
only some of the tracks leave, folders that are not scanned this time.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Sequence

from beatneat.messages import display_number
from beatneat.ui import review_messages as msg
from beatneat.ui.plex_sync_rows import CHIPS, SyncReview, chip_text
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec


def sync_confirmation(
    review: SyncReview, notes: Sequence[str] = (), *, chosen: Collection[int] | None = None
) -> WriteConfirmationSpec:
    """What the sync of a whole comparison changes in Plex. ``notes`` are said first: what of the
    ticked tracks is not in it and why, for example. ``chosen``: only these tracks of it, which
    are sent in parts (0.9.10); each part is compared once more right before."""

    tracks = review.changing if chosen is None else chosen
    rows = tuple(sorted(review.changes(tracks), key=lambda row: row.kind != "split"))
    counts = Counter(row.chip for row in rows)
    new = counts["new"]
    problems = list(notes)
    if new or review.folders:
        affected = review.scan_neighbors(tracks) if new else range(len(review.tracks))
        for index in sorted(affected):
            track = review.tracks[index]
            fields = [
                chip_text(key)
                for key in sorted(review.omitted.get(track.path, ()))
                if key not in {"split", "observer"}
            ]
            if index in review.apart and chip_text("album_artist") not in fields:
                fields.append(chip_text("album_artist"))
            if fields:
                problems.append(
                    msg.PLEX_SYNC_SCAN_RISK(track=track.title, fields=", ".join(fields))
                )
    sent = len(rows) - new
    summary: list[str] = []
    if counts["split"]:
        summary.append(msg.PLEX_SYNC_CONFIRM_MERGES(n=counts["split"]))
    if new:
        waits = msg.PLEX_SYNC_CONFIRM_NEW if review.sends else msg.PLEX_SYNC_CONFIRM_NEW_SCAN
        summary.append(waits(n=new))
    elif review.folders:
        summary.append(msg.PLEX_SYNC_CONFIRM_FOLDERS(n=review.folders))
    if counts["album_artist"] and review.sends:
        summary.append(msg.PLEX_SYNC_CONFIRM_MATCH())
    summary.append(msg.PLEX_SYNC_CONFIRM_ONLY())
    order = [*CHIPS, *(key for key in counts if key not in CHIPS)]
    only_scans = (not sent and not review.sends) or not rows
    return WriteConfirmationSpec(
        title=(
            msg.PLEX_SYNC_CONFIRM_SCAN(n=review.folders)
            if only_scans
            else msg.PLEX_SYNC_CONFIRM(n=len({t for row in rows for t in row.tracks}))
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
            *((msg.PLEX_SYNC_STEP_AGAIN(),) if chosen is not None else ()),
            *((msg.PLEX_SYNC_STEP_SCAN(),) if review.folders or new else ()),
            *((msg.PLEX_SYNC_STEP_SEND(),) if review.sends else ()),
            msg.PLEX_SYNC_STEP_READ(),
            msg.PLEX_SYNC_STEP_ACTIVITY(),
        ),
        confirm_label=(
            msg.PLEX_SYNC_CONFIRM_BUTTON_SCAN() if only_scans else msg.PLEX_SYNC_CONFIRM_BUTTON()
        ),
        problems=tuple(problems),
        unchanged=(msg.PLEX_SYNC_KEEPS_FILES(), msg.PLEX_SYNC_KEEPS_SETTINGS()),
        reversibility=" ".join(
            (msg.PLEX_SYNC_NO_UNDO(), *((msg.SCOPE_MERGES(),) if counts["split"] else ()))
        ),
        no_undo=bool(counts["split"] or counts["artwork"] or only_scans),
        item_heading=msg.PLEX_SYNC_TRACK_OR_ALBUM() if counts["split"] else "",
        eyebrow=msg.TOOL_PAGE_PLEX(),
        kind="change",
        scope=" · ".join(
            f"{chip_text(key)} {display_number(counts[key])}" for key in order if counts[key]
        ),
    )


__all__ = ["sync_confirmation"]
