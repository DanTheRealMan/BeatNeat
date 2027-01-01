"""Exact, verified changes to one static audio playlist's ordered entries."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from beatneat.application.plex_integration import (
    MAX_PLEX_PLAYLIST_ITEMS,
    PLAYLIST_APPEND_PAGE,
    PlexClient,
    PlexIntegrationError,
    PlexPlaylistItem,
)
from beatneat.application.plex_playlist_refill import SingleSteps, single_steps
from beatneat.application.plex_playlist_writer import RecordedEntries, append_verified, identities

# Storage threshold only. Longer orders are saved in several journal events.
MAX_STATIC_PLAYLIST_ITEMS = 500
MAX_NEW_PLAYLIST_ITEMS = MAX_PLEX_PLAYLIST_ITEMS


@dataclass(frozen=True, slots=True)
class PlaylistEdit:
    """An intent for one command, including the order it must leave behind."""

    kind: Literal["add", "remove", "move"]
    before: tuple[PlexPlaylistItem, ...]
    expected: tuple[PlexPlaylistItem | str, ...]
    rating_key: str
    entry_id: int | None = None
    after_id: int | None = None
    page: tuple[str, ...] = ()

    def matches_after(self, current: tuple[PlexPlaylistItem, ...]) -> bool:
        if len(current) != len(self.expected):
            return False
        if len({row.playlist_item_id for row in current}) != len(current):
            return False
        return self.kind != "add" and current == self.expected


class RepeatedPlaylistTracks(ValueError):
    """Plex's ordinary add-by-track operation cannot guarantee a second copy."""

    def __init__(self, keys: tuple[str, ...]) -> None:
        counts = Counter(keys)
        self.songs = sum(n > 1 for n in counts.values())
        self.extras = len(keys) - len(counts)
        super().__init__("Plex playlists with repeated tracks cannot be safely reconstructed.")


def validate_playlist_order(
    rating_keys: tuple[str, ...], *, new_list: bool = False, recipe: bool = False
) -> None:
    """Refuse lists Plex cannot be safely read back and reconstructed from identifiers."""
    maximum = MAX_PLEX_PLAYLIST_ITEMS
    if len(rating_keys) > maximum:
        raise ValueError(f"A playlist can have at most {maximum} tracks here.")
    if any(re.fullmatch(r"[1-9][0-9]{0,19}", key) is None for key in rating_keys):
        raise ValueError("A playlist track must have an exact numeric Plex rating key.")
    if len(set(rating_keys)) != len(rating_keys):
        raise RepeatedPlaylistTracks(rating_keys)


def playlist_steps(before: tuple[PlexPlaylistItem, ...], target: tuple[str, ...]) -> SingleSteps:
    """Keep the longest ordered run. Both orders must have distinct songs."""
    rows = identities(before)
    return single_steps(rows, [(None, key) for key in target], {key for _, key in rows})


def edit_static_playlist(
    client: PlexClient,
    playlist_key: str,
    machine_identifier: str,
    before: tuple[PlexPlaylistItem, ...],
    target: tuple[str, ...],
    record_intent: Callable[[PlaylistEdit], None],
    *,
    pages: bool = False,
    steps: SingleSteps | None = None,
    observed: Callable[[PlaylistEdit, tuple[PlexPlaylistItem, ...]], None],
) -> tuple[PlexPlaylistItem, ...]:
    """Apply one verified command at a time, preserving the identity of retained entries."""
    validate_playlist_order(tuple(entry.rating_key for entry in before))
    if pages and before:
        raise ValueError("Only a new, empty playlist can receive pages.")
    validate_playlist_order(target, new_list=pages)
    if client.list_playlist_items(playlist_key) != before:
        raise PlexIntegrationError("The playlist changed. Preview its current contents again.")

    def perform(edit: PlaylistEdit) -> tuple[PlexPlaylistItem, ...]:
        record_intent(edit)
        if edit.kind == "add":
            return append_verified(
                client,
                playlist_key,
                machine_identifier,
                identities(edit.before),
                edit.page or (edit.rating_key,),
                lambda rows: observed(edit, rows),
                page=bool(edit.page),
            )
        recorded = RecordedEntries(identities(edit.before))
        error: PlexIntegrationError | None = None
        try:
            if edit.kind == "remove" and edit.entry_id is not None:
                recorded.remove(client, playlist_key, edit.entry_id)
            elif edit.kind == "move" and edit.entry_id is not None:
                recorded.move(client, playlist_key, edit.entry_id, edit.after_id)
            else:
                raise ValueError("The playlist edit has no entry identity.")
        except PlexIntegrationError as exc:
            error = exc
        rows = client.list_playlist_items(playlist_key)
        if edit.matches_after(rows):
            return rows
        if error is not None and rows == edit.before:
            raise error
        raise PlexIntegrationError(
            "Plex returned a different playlist order. No further changes were made."
        ) from error

    current = before
    if pages:
        for start in range(0, len(target), PLAYLIST_APPEND_PAGE):
            page = target[start : start + PLAYLIST_APPEND_PAGE]
            current = perform(PlaylistEdit("add", current, (*current, *page), page[0], page=page))
        if current:
            actual = client.list_playlist_items(playlist_key)
            if len(actual) != len(current) or any(
                (a.playlist_item_id, a.rating_key) != (b.playlist_item_id, b.rating_key)
                for a, b in zip(actual, current, strict=True)
            ):
                raise PlexIntegrationError("Plex did not verify the complete playlist order.")
        return current
    if steps is not None or max(len(before), len(target)) > MAX_STATIC_PLAYLIST_ITEMS:
        steps = steps or playlist_steps(before, target)
        for entry in steps.removes:
            index = next(i for i, row in enumerate(current) if row.playlist_item_id == entry)
            current = perform(
                PlaylistEdit(
                    "remove",
                    current,
                    current[:index] + current[index + 1 :],
                    current[index].rating_key,
                    entry,
                )
            )
        retained = len(current)
        for start in range(0, len(steps.adds), PLAYLIST_APPEND_PAGE):
            chunk = steps.adds[start : start + PLAYLIST_APPEND_PAGE]
            current = perform(
                PlaylistEdit(
                    "add",
                    current,
                    (*current, *chunk),
                    chunk[0],
                    page=chunk if len(chunk) > 1 else (),
                )
            )
        aliases = dict(
            zip(steps.added, (row.playlist_item_id for row in current[retained:]), strict=True)
        )
        for entry, anchor in steps.moves:
            entry = aliases.get(entry, entry)
            after = None if anchor is None else aliases.get(anchor, anchor)
            index = next(i for i, row in enumerate(current) if row.playlist_item_id == entry)
            moving = current[index]
            rest = current[:index] + current[index + 1 :]
            place = (
                0
                if after is None
                else next(i + 1 for i, row in enumerate(rest) if row.playlist_item_id == after)
            )
            current = perform(
                PlaylistEdit(
                    "move",
                    current,
                    (*rest[:place], moving, *rest[place:]),
                    moving.rating_key,
                    entry,
                    after,
                )
            )
        if tuple(row.rating_key for row in current) != target:
            raise PlexIntegrationError("Plex did not verify the complete playlist order.")
        return current
    wanted = set(target)
    for index in range(len(current) - 1, -1, -1):
        item = current[index]
        if item.rating_key not in wanted:
            current = perform(
                PlaylistEdit(
                    "remove",
                    current,
                    current[:index] + current[index + 1 :],
                    item.rating_key,
                    item.playlist_item_id,
                )
            )

    for index, key in enumerate(target):
        source = next((i for i, item in enumerate(current) if item.rating_key == key), None)
        if source is None:
            current = perform(PlaylistEdit("add", current, (*current, key), key))
            source = len(current) - 1
        if source != index:
            item = current[source]
            remaining = current[:source] + current[source + 1 :]
            current = perform(
                PlaylistEdit(
                    "move",
                    current,
                    (*remaining[:index], item, *remaining[index:]),
                    key,
                    item.playlist_item_id,
                    current[index - 1].playlist_item_id if index else None,
                )
            )
    return current
