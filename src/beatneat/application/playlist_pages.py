"""Verified, interruptible changes to long static playlists."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from hashlib import sha256
from itertools import takewhile
from typing import Any

from beatneat.application.batch_planning import plan_digest
from beatneat.application.plex_integration import (
    PLAYLIST_APPEND_PAGE,
    PlexClient,
    PlexIntegrationError,
    PlexPlaylistItem,
)
from beatneat.application.plex_playlist_writer import (
    Items,
    RecordedEntries,
    append_verified,
    identities,
)


class PlaylistStopped(Exception):
    """A journaled change was stopped between requests."""


def _extend(prefix: str, row: PlexPlaylistItem) -> str:
    return plan_digest((prefix, row.rating_key, row.playlist_item_id, row.guid, row.file_paths))


_EMPTY = sha256(b"").hexdigest()


def _prefixes(rows: Sequence[PlexPlaylistItem]) -> list[str]:
    values = [_EMPTY]
    for row in rows:
        values.append(_extend(values[-1], row))
    return values


def recorded_page(details: Mapping[str, Any], rows: tuple[PlexPlaylistItem, ...]) -> bool:
    """An unfinished removal can leave an exact prefix. An unfinished Add proves nothing."""
    start = int(details["offset"])
    if len(rows) < start or len({row.playlist_item_id for row in rows}) != len(rows):
        return False
    if "removing" in details:
        delta = len(rows) - start
        proof = details["removing"]
        return bool(delta < len(proof) and _prefixes(rows)[-1] == proof[delta])
    return len(rows) == start and _prefixes(rows)[-1] == details["prefix"]


def refill(
    client: PlexClient,
    key: str,
    machine: str,
    before: tuple[PlexPlaylistItem, ...],
    target: tuple[str, ...],
    *,
    record: Callable[[dict[str, Any]], None],
    check_count: Callable[[int], None],
    position: Callable[[int, int, str], None] | None,
    cancelled: Callable[[], bool],
) -> tuple[PlexPlaylistItem, ...]:
    """Keep the identical prefix. Remove only reviewed entry IDs from the end, then add
    in bounded pages. Never use a whole-list deletion to clear a playlist.
    """
    keep = sum(
        1
        for _ in takewhile(
            lambda pair: pair[0].rating_key == pair[1], zip(before, target, strict=False)
        )
    )
    total = len(before) + len(target) - 2 * keep
    done = 0

    def progress(note: str) -> None:
        if position is not None:
            position(done, total, note)

    def stop() -> None:
        if cancelled():
            raise PlaylistStopped

    stop()
    if client.list_playlist_items(key) != before:
        raise PlexIntegrationError("The playlist changed before the first part.")
    proofs = _prefixes(before)
    recorded = RecordedEntries(identities(before))
    current = list(before)
    while len(current) > keep:
        stop()
        end = len(current)
        start = max(keep, end - PLAYLIST_APPEND_PAGE)
        check_count(end)
        if client.playlist_item_page(key, offset=start, limit=end - start) != before[start:end]:
            raise PlexIntegrationError("The playlist changed before this part.")
        record({"offset": start, "removing": proofs[start : end + 1]})
        while len(current) > start:
            stop()
            item = current[-1]
            progress(item.title or "Removing the last entry.")
            recorded.remove(client, key, item.playlist_item_id)
            current.pop()
            done += 1
        check_count(start)
        if start and client.playlist_item_page(key, offset=start - 1, limit=1) != (current[-1],):
            raise PlexIntegrationError("Plex did not confirm the end of the playlist.")
        record({"offset": start, "prefix": proofs[start]})
    prefix = proofs[keep]
    if (
        len(before) > keep
        and keep < len(target)
        and client.list_playlist_items(key) != tuple(current)
    ):
        raise PlexIntegrationError("The playlist changed before the first part.")

    def received(items: Items) -> None:
        nonlocal prefix
        added = items[len(current) :]
        for row in added:
            prefix = _extend(prefix, row)
        record({"offset": len(items), "prefix": prefix, "added": identities(added)})
        current.extend(added)

    for start in range(keep, len(target), PLAYLIST_APPEND_PAGE):
        stop()
        check_count(start)
        page = target[start : start + PLAYLIST_APPEND_PAGE]
        progress("Adding songs to the playlist.")
        record({"offset": start, "prefix": prefix, "adding": page})
        stop()
        rows = append_verified(
            client, key, machine, identities(tuple(current)), page, received, page=True
        )
        check_count(len(current))
        done += len(page)
        progress(rows[-1].title or "Checking the playlist.")
    actual = client.list_playlist_items(key)
    if tuple(current) != actual:
        raise PlexIntegrationError("Plex did not verify the complete playlist order.")
    progress("Checked the complete playlist.")
    return actual
