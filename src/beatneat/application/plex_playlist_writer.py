"""One boundary for Plex entry writes. Only an immediate, exact Add reply earns IDs."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from typing import Any

from beatneat.application.plex_integration import PlexClient, PlexIntegrationError, PlexPlaylistItem
from beatneat.application.plex_playlist_repeats import exact_entry_id
from beatneat.ui.messages_tools_plex import PLAYLIST_ADD_UNCONFIRMED

Items = tuple[PlexPlaylistItem, ...]
Order = tuple[tuple[int, str], ...]
Mutation = Callable[..., Any]


def _direct(command: Mutation, *args: Any, **kwargs: Any) -> None:
    command(*args, **kwargs)


def identities(items: Items) -> Order:
    return tuple((item.playlist_item_id, item.rating_key) for item in items)


class RecordedEntries:
    """Only reviewed, journalled entries can be targeted. Never grant rights by song."""

    def __init__(self, recorded: Iterable[tuple[int, str]]) -> None:
        self._ids: set[int] = set()
        for entry, _ in recorded:
            if not exact_entry_id(entry) or entry in self._ids:
                raise PlexIntegrationError(PLAYLIST_ADD_UNCONFIRMED.text)
            self._ids.add(entry)

    def _require(self, entry: int) -> None:
        if not exact_entry_id(entry) or entry not in self._ids:
            raise PlexIntegrationError(PLAYLIST_ADD_UNCONFIRMED.text)

    def remove(self, client: PlexClient, key: str, entry: int, run: Mutation = _direct) -> None:
        self._require(entry)
        run(client.remove_playlist_item, key, entry)

    def move(
        self, client: PlexClient, key: str, entry: int, after: int | None, run: Mutation = _direct
    ) -> None:
        self._require(entry)
        if after is not None:
            self._require(after)
        run(client.move_playlist_item, key, entry, after_item_id=after)


class SongsNotAdded(PlexIntegrationError):
    """A confirmed reply omitted songs. It grants no authority over any entry."""

    def __init__(self, missing: tuple[str, ...]) -> None:
        super().__init__(PLAYLIST_ADD_UNCONFIRMED.text)
        self.missing = missing


def append_verified(
    client: PlexClient,
    key: str,
    machine: str,
    before: Sequence[tuple[int, str]],
    songs: tuple[str, ...],
    record: Callable[[Items], None],
    *,
    page: bool = False,
    run: Mutation = _direct,
) -> Items:
    """Use the last complete read as the preimage. Never reconcile a lost reply by guessing.

    A page's verified read also supplies the preimage for the next consecutive page.
    The caller has already persisted intent. Commit the IDs before returning control.
    """
    previous = tuple(before)
    RecordedEntries(previous)
    if not songs or (not page and len(songs) != 1):
        raise PlexIntegrationError(PLAYLIST_ADD_UNCONFIRMED.text)
    if page:
        run(client.add_playlist_items, key, songs, machine_identifier=machine)
    else:
        run(client.add_playlist_item, key, songs[0], machine_identifier=machine)
    if page and isinstance(client, PlexClient):
        rows = client.read_after_playlist_page(key, expected=len(previous) + len(songs))
    else:
        rows = client.list_playlist_items(key)
    actual = identities(rows)
    RecordedEntries(actual)
    if actual[: len(previous)] != previous:
        raise PlexIntegrationError(PLAYLIST_ADD_UNCONFIRMED.text)
    added = tuple(song for _, song in actual[len(previous) :])
    if added != songs:
        present = set(added)
        if page and added == tuple(song for song in songs if song in present):
            raise SongsNotAdded(tuple(song for song in songs if song not in present))
        raise PlexIntegrationError(PLAYLIST_ADD_UNCONFIRMED.text)
    record(rows)
    return rows
