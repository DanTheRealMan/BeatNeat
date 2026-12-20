"""Exact, verified changes to one static audio playlist's ordered entries."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, Protocol

from beatneat.application.plex_integration import (
    PLAYLIST_APPEND_PAGE,
    PlexIntegrationError,
    PlexPlaylistItem,
)

MAX_STATIC_PLAYLIST_ITEMS = 500
MAX_NEW_PLAYLIST_ITEMS = 10_000


class PlaylistItemsClient(Protocol):
    def list_playlist_items(self, playlist_rating_key: str) -> tuple[PlexPlaylistItem, ...]: ...

    def add_playlist_item(
        self, playlist_rating_key: str, rating_key: str, *, machine_identifier: str
    ) -> None: ...

    def remove_playlist_item(self, playlist_rating_key: str, playlist_item_id: int) -> None: ...

    def move_playlist_item(
        self, playlist_rating_key: str, playlist_item_id: int, *, after_item_id: int | None
    ) -> None: ...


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
        old_ids = {entry.playlist_item_id for entry in self.before}
        return all(
            item.rating_key == expected and item.playlist_item_id not in old_ids
            if isinstance(expected, str)
            else item == expected
            for item, expected in zip(current, self.expected, strict=True)
        )


def validate_playlist_order(rating_keys: tuple[str, ...], *, new_list: bool = False) -> None:
    """Refuse lists Plex cannot be safely read back and reconstructed from identifiers."""
    maximum = MAX_NEW_PLAYLIST_ITEMS if new_list else MAX_STATIC_PLAYLIST_ITEMS
    if len(rating_keys) > maximum:
        raise ValueError(f"A playlist can have at most {maximum} tracks here.")
    if any(re.fullmatch(r"[1-9][0-9]{0,19}", key) is None for key in rating_keys):
        raise ValueError("A playlist track must have an exact numeric Plex rating key.")
    if len(set(rating_keys)) != len(rating_keys):
        raise ValueError("Plex playlists with repeated tracks cannot be safely reconstructed.")


def edit_static_playlist(
    client: PlaylistItemsClient,
    playlist_key: str,
    machine_identifier: str,
    before: tuple[PlexPlaylistItem, ...],
    target: tuple[str, ...],
    record_intent: Callable[[PlaylistEdit], None],
    *,
    append_page: Callable[[tuple[str, ...]], None] | None = None,
    read_page: Callable[[int, int], tuple[PlexPlaylistItem, ...]] | None = None,
    observed: Callable[[PlaylistEdit, tuple[PlexPlaylistItem, ...]], None] | None = None,
) -> tuple[PlexPlaylistItem, ...]:
    """Apply one verified command at a time, preserving the identity of retained entries."""
    validate_playlist_order(tuple(entry.rating_key for entry in before))
    if append_page is not None and before:
        raise ValueError("Only a new, empty playlist can receive pages.")
    validate_playlist_order(target, new_list=append_page is not None)
    if client.list_playlist_items(playlist_key) != before:
        raise PlexIntegrationError("The playlist changed. Preview its current contents again.")

    def perform(edit: PlaylistEdit) -> tuple[PlexPlaylistItem, ...]:
        record_intent(edit)
        error: PlexIntegrationError | None = None
        try:
            if edit.page and append_page is not None:
                append_page(edit.page)
            elif edit.kind == "add":
                client.add_playlist_item(
                    playlist_key, edit.rating_key, machine_identifier=machine_identifier
                )
            elif edit.kind == "remove" and edit.entry_id is not None:
                client.remove_playlist_item(playlist_key, edit.entry_id)
            elif edit.kind == "move" and edit.entry_id is not None:
                client.move_playlist_item(playlist_key, edit.entry_id, after_item_id=edit.after_id)
            else:
                raise ValueError("The playlist edit has no entry identity.")
        except PlexIntegrationError as exc:
            error = exc
        rows = (
            edit.before + read_page(len(edit.before), len(edit.page))
            if edit.page and read_page is not None
            else client.list_playlist_items(playlist_key)
        )
        if observed is not None:
            observed(edit, rows)
        if edit.matches_after(rows):
            return rows
        if error is not None and rows == edit.before:
            raise error
        raise PlexIntegrationError(
            "Plex returned a different playlist order. No further changes were made."
        ) from error

    current = before
    if append_page is not None:
        for start in range(0, len(target), PLAYLIST_APPEND_PAGE):
            page = target[start : start + PLAYLIST_APPEND_PAGE]
            current = perform(PlaylistEdit("add", current, (*current, *page), page[0], page=page))
        if read_page is not None:
            actual = client.list_playlist_items(playlist_key)
            if len(actual) != len(current) or any(
                (a.playlist_item_id, a.rating_key) != (b.playlist_item_id, b.rating_key)
                for a, b in zip(actual, current, strict=True)
            ):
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
