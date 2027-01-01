"""0.9.11: a playlist that another program saved while BeatNeat was changing it stays so.

A change of songs (a Rename, tags, a conversion) also writes the playlists that name them. When a
player saves one of these playlists before the change has ended, the file is neither the version
from before nor BeatNeat's. Nothing may replace it, and waiting for one of the two would never end.
So the change ends for its songs and its other playlists, and says which playlist it left. An empty
name, a file that can't be read and a backup that isn't proven are different: they stay open.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from pathlib import Path

from beatneat.application.playlist_file_transactions import (
    _FILE_ERRORS,
    PlaylistSwap,
    PlaylistSwaps,
    leave_changed_playlists,
    playlist_backup,
    playlist_changed_elsewhere,
    require_playlist_backup,
    settle_review_playlist_swaps,
)
from beatneat.application.recovery_availability import check_read
from beatneat.db.engine import SessionFactory
from beatneat.db.playlist_versions import KeptPlaylist, record_kept_playlists


def without_saved_elsewhere(swaps: Iterable[PlaylistSwap]) -> tuple[PlaylistSwap, ...]:
    """The playlists that are still this change's to settle. One that can't be read raises."""

    return tuple(swap for swap in swaps if not playlist_changed_elsewhere(swap))


def settle_or_keep(
    factory: SessionFactory,
    swaps: Sequence[PlaylistSwap],
    operation_id: str,
    *,
    backups: Path,
    commit: bool,
) -> bool:
    """Bring the change's playlists to their new version (``commit``) or back to the old one, and
    leave those another program saved. ``backups``: the folder with the change's own copies.
    False: something isn't proven, so the change stays open."""

    try:
        ours = without_saved_elsewhere(swaps)
        kept = [
            KeptPlaylist(swap.edit.path, playlist_backup(backups, swap.edit))
            for swap in swaps
            if swap not in ours
        ]
        for swap in swaps:
            if swap not in ours:
                require_playlist_backup(swap.edit, playlist_backup(backups, swap.edit))
    except _FILE_ERRORS as error:
        check_read(error)
        return False
    if not settle_review_playlist_swaps(ours, operation_id, commit=commit):
        return False
    record_kept_playlists(factory, operation_id, kept)
    return True


def take_undo_back(
    factory: SessionFactory, swaps: PlaylistSwaps, operation_id: str, *, backups: Path
) -> bool:
    """:func:`settle_or_keep` for an Undo that failed: its playlists get this change's version
    again. As in every Undo, a playlist that is gone stays gone."""

    gone = {
        left.path
        for left in leave_changed_playlists(swaps, commit=False).left
        if left.code == "playlist_missing"
    }
    here = tuple(swap for swap in swaps if swap.edit.path not in gone)
    return settle_or_keep(factory, here, operation_id, backups=backups, commit=False)


__all__ = ["settle_or_keep", "take_undo_back", "without_saved_elsewhere"]
