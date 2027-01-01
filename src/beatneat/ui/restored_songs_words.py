"""What became of restored songs in Plex, in words (0.9.10). Every page says the same."""

from __future__ import annotations

from collections.abc import Mapping
from itertools import chain
from typing import Any

from beatneat.ui import messages_write_safety as batch
from beatneat.ui import review_messages as msg


def file_counts_words(result: Mapping[str, Any]) -> str:
    counts = result.get("file_counts")
    if not isinstance(counts, Mapping):
        return ""
    words = batch.FILE_COUNTS(
        failed=int(counts["failed"]),
        skipped=int(counts["skipped"]),
        left=int(counts["not_started"]),
    )
    if counts["not_started"] and (
        result.get("file_run") == "restore" or result.get("preview_required")
    ):
        words += " " + batch.FILE_AGAIN()
    return words


def restored_songs_words(result: Mapping[str, Any]) -> str:
    """What Plex shows of the songs that a restore brought back, or what they still wait for
    ("": Plex is off, or not known)."""

    songs = result.get("plex_songs")
    if not isinstance(songs, Mapping):
        return ""
    count, waiting = int(songs.get("song_count") or 0), int(songs.get("waiting_count") or 0)
    if songs.get("status") == "waiting":
        text = msg.DUP_RESTORE_PLEX_FOLLOW if songs.get("follows_count") else msg.DUP_RESTORE_PLEX
        return str(text(n=waiting))
    if songs.get("status") == "incomplete":
        return str(msg.DUP_RESTORE_PLEX_NOT_ALL(n=int(songs.get("not_all_count") or 0)))
    if songs.get("status") == "shown":
        own = songs.get("with_values_count")
        return str((msg.DUP_RESTORE_PLEX_OWN if own else msg.DUP_RESTORE_PLEX_SHOWN)(n=count))
    return ""


def kept_copies_keep_values(result: Mapping[str, Any]) -> bool:
    """Whether a copy that was kept still has what the removal gave it."""

    undone = (result.get("user_data_carry_undo"), result.get("metadata_carry_undo"))
    return any(
        item.get("result") == "undo_failed" or item.get("status") == "failed"
        for item in chain.from_iterable(each or () for each in undone)
        if isinstance(item, Mapping)
    )


__all__ = ["file_counts_words", "kept_copies_keep_values", "restored_songs_words"]
