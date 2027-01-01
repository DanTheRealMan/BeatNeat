"""Broken album reports and playlist repair previews for DuplicateMaintenanceDialog."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import PureWindowsPath
from typing import Any, Final

from beatneat.ui import review_messages as msg
from beatneat.ui.credit_details import code_text
from beatneat.ui.duplicate_details import (
    ALBUM_STATUS_LABELS,
    album_status,
    kept_kind,
)
from beatneat.ui.tool_common import entries, mapping
from beatneat.ui.tool_run import (
    ActionOutcome,
    PreviewOutcome,
)
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec

# A playlist repair's confirmation lists at most this many entries (the Results tab has them all).
PLAYLIST_ROWS: Final = 200
# How the kept copy is chosen, every criterion in order (DOC-3; the retired window's introduction
# said it): the first line of the Results tab after an audit.
RANKING: Final = (
    "How the kept copy is chosen: lossless before lossy (the best lossless and the best lossy "
    "copy are both kept), then by default the audio-quality profile (file errors, missing audio, "
    "transcode signs, resolution, bit rate with VBR preferred, encoder, audio level, each within "
    "a tie band; the Basic model compares the bit rate, then the integrity audit); on a tie the "
    "copy in the preferred folder, then the copy whose folder fits its own tags, then the copy "
    "with reviewed tags, then the standard name, then the shorter path. A copy in a whole album "
    "is never removed for a loose copy, and of two whole copies of an album the better album is "
    "kept whole."
)


def broken_albums_outcome(
    result: Mapping[str, Any], *, listed_below: bool = False
) -> ActionOutcome:
    """0.7.66: the whole albums past removals broke, as the Results tab's lines."""

    summary = mapping(result.get("summary"))
    kinds = mapping(summary.get("by_kept_kind"))
    broken = int(summary.get("albums_broken") or 0)
    title = msg.DUP_ALBUMS_BROKEN_BY(
        n=broken,
        removals=msg.DUP_ALBUMS_REMOVALS(n=int(summary.get("removals_breaking") or 0)),
        loose=int(kinds.get("loose") or 0),
        same=int(kinds.get("album_same") or 0),
    )
    message = (
        title
        + " · "
        + msg.DUP_ALBUMS_COUNTS(
            again=int(summary.get("albums_whole_again") or 0),
            broken=int(summary.get("albums_still_broken") or 0),
            removed=int(summary.get("albums_removed_whole") or 0),
        )
    )
    superseded = int(summary.get("removals_superseded") or 0)
    if superseded:
        # 0.7.68: a position is judged by its latest removal.
        message += " · " + msg.DUP_ALBUMS_SUPERSEDED(n=superseded)
    lines = [message]
    order = tuple(ALBUM_STATUS_LABELS)
    listed = sorted(
        entries(result.get("items")),
        key=lambda album: (
            order.index(str(album.get("status"))) if album.get("status") in order else len(order)
        ),
    )
    for album in listed:
        status = str(album.get("status") or "")
        lines.append(
            "  "
            + msg.DUP_ALBUMS_ALBUM(
                status=album_status(status),
                album=str(album.get("album")),
                artist=str(album.get("album_artist")),
                folder=str(album.get("folder")),
            )
        )
        removals = entries(album.get("removals"))
        if status == "removed_whole":
            latest = [entry for entry in removals if not entry.get("superseded")]
            kept = sorted(
                {str(mapping(entry.get("kept_album")).get("folder") or "") for entry in latest}
                - {""}
            )
            earlier = len(removals) - len(latest)
            tracks = msg.DUP_ALBUMS_TRACKS(
                n=len(latest), folder=", ".join(kept) or msg.DUP_ALBUMS_OTHER_FOLDER()
            )
            if earlier:
                tracks += "; " + msg.DUP_ALBUMS_EARLIER(n=earlier)
            lines.append("    " + tracks)
            continue
        for entry in removals:
            position = mapping(entry.get("position"))
            state = (
                msg.DUP_ALBUMS_THEN()
                if entry.get("superseded")
                else msg.DUP_PAST_RESTORED()
                if entry.get("restored")
                else msg.DUP_ALBUMS_PRESENT()
                if entry.get("present_now")
                else msg.DUP_ALBUMS_RESTORABLE()
                if entry.get("restorable")
                else msg.DUP_ALBUMS_OUT()
            )
            lines.append(
                "    "
                + msg.DUP_ALBUMS_TRACK(
                    track=str(position.get("track")),
                    path=str(entry.get("path")),
                    state=state,
                    operation=str(entry.get("operation_id")),
                    kept=str(entry.get("kept_path")),
                    kind=kept_kind(entry),
                )
            )
    listing = msg.DUP_ALBUMS_BELOW if listed_below else msg.DUP_ALBUMS_LISTED
    return ActionOutcome(listing(summary=title), tuple(lines))


def playlist_repair_preview(preview: Mapping[str, Any]) -> PreviewOutcome:
    """0.7.89: the playlist entries of removed copies and their one confirmation."""

    counts = mapping(preview.get("counts"))
    changes = entries(preview.get("items"))
    stale = int(counts.get("stale_entries") or 0)
    message = msg.DUP_PLAYLIST_SUMMARY(
        n=stale,
        lists=msg.DUP_PLAYLIST_PLAYLISTS(n=int(counts.get("playlists") or 0)),
        replace=int(counts.get("replace") or 0),
        stale=int(counts.get("remove_stale") or 0),
        missing=int(counts.get("target_not_in_plex") or 0),
        none=int(counts.get("no_retained_copy") or 0),
    )
    policy = str(preview.get("policy_label"))
    label = {
        "lossless": msg.DUP_PLAYLIST_LOSSLESS,
        "lossy": msg.DUP_PLAYLIST_LOSSY,
        "same_class": msg.DUP_PLAYLIST_SAME,
    }.get(str(preview.get("policy")))
    if label is not None and policy == label.text:
        policy = label()
    lines = [msg.DUP_PLAYLIST_PREVIEW(policy=policy, summary=message)]
    actions = {
        "replace": msg.DUP_PLAYLIST_REPLACE,
        "remove_stale": msg.DUP_PLAYLIST_STALE,
        "target_not_in_plex": msg.DUP_PLAYLIST_MISSING,
        "no_retained_copy": msg.DUP_PLAYLIST_NONE,
    }
    for change in changes:
        action = actions.get(str(change.get("action")))
        lines.append(
            "  "
            + msg.DUP_PLAYLIST_CHANGE(
                title=str(change.get("playlist_title")),
                position=str(change.get("position")),
                source=str(change.get("removed_path")),
                target=str(change.get("target_path")),
                action=action() if action else code_text(change.get("action")),
            )
        )
    if not changes or not preview.get("confirmation_id"):
        return PreviewOutcome(None, 0, msg.DUP_PLAYLIST_EMPTY(summary=message), lines=tuple(lines))
    title = msg.DUP_PLAYLIST_TITLE(n=len(changes))
    effects = str(preview.get("effects") or "")
    if effects == msg.DUP_PLAYLIST_EFFECTS.text:
        effects = msg.DUP_PLAYLIST_EFFECTS()
    spec = WriteConfirmationSpec(
        title=title,
        kind="change",
        eyebrow=msg.DUP_MAINT_PLEX(),
        summary=f"{message}. {effects}".strip(),
        rows=tuple(
            ChangeRow(
                str(change.get("playlist_title") or msg.DUP_PLAYLIST_DEFAULT()),
                msg.DUP_PLAYLIST_ENTRY(position=str(change.get("position"))),
                PureWindowsPath(str(change.get("removed_path") or "")).name or None,
                PureWindowsPath(str(change.get("target_path") or "")).name or None,
                tooltip=f"{change.get('removed_path')} → {change.get('target_path')}",
            )
            for change in changes[:PLAYLIST_ROWS]
        ),
        steps=(
            msg.DUP_PLAYLIST_CHECK(),
            msg.DUP_PLAYLIST_POINT(),
            msg.DUP_PLAYLIST_RECORD(),
        ),
        problems=(
            (msg.DUP_PLAYLIST_ROWS(count=PLAYLIST_ROWS),) if len(changes) > PLAYLIST_ROWS else ()
        ),
        unchanged=(msg.DUP_PLAYLIST_MEDIA(), msg.DUP_PLAYLIST_OTHER()),
        confirm_label=title,
    )
    return PreviewOutcome(
        spec,
        len(changes),
        msg.DUP_PLAYLIST_PLANNED(summary=message),
        context={"confirmation_id": str(preview.get("confirmation_id"))},
        lines=tuple(lines),
    )


__all__ = ["RANKING", "broken_albums_outcome", "playlist_repair_preview"]
