"""Exact occurrence identities for one static Plex playlist."""

from __future__ import annotations

import re
from typing import TypedDict, TypeGuard

from beatneat.application.plex_integration import PlexPlaylistItem


class Occurrence(TypedDict):
    position: int
    playlist_item_id: int


class OrderedOccurrence(Occurrence):
    rating_key: str
    title: str | None
    artist: str | None


class RepeatGroup(TypedDict):
    rating_key: str
    occurrences: list[Occurrence]


def ordered_occurrences(entries: tuple[PlexPlaylistItem, ...]) -> list[OrderedOccurrence]:
    return [
        OrderedOccurrence(
            position=index,
            playlist_item_id=item.playlist_item_id,
            rating_key=item.rating_key,
            title=item.title,
            artist=item.artist,
        )
        for index, item in enumerate(entries, start=1)
    ]


def exact_rating_key(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,19}", value) is not None


def exact_entry_id(value: object) -> TypeGuard[int]:
    return type(value) is int and 0 < value < 2**63


def exact_order(entries: tuple[PlexPlaylistItem, ...]) -> tuple[tuple[int, str], ...]:
    entry_ids: set[int] = set()
    order: list[tuple[int, str]] = []
    for entry in entries:
        entry_id = entry.playlist_item_id
        if not exact_entry_id(entry_id) or entry_id in entry_ids:
            raise ValueError("Each playlist item needs an exact, distinct Plex entry ID.")
        if not exact_rating_key(entry.rating_key):
            raise ValueError("A playlist track must have an exact numeric Plex rating key.")
        entry_ids.add(entry_id)
        order.append((entry_id, entry.rating_key))
    return tuple(order)


def repeat_groups(entries: tuple[PlexPlaylistItem, ...]) -> list[RepeatGroup]:
    """Group exact track identities in first-appearance order with one-based positions."""
    occurrences: dict[str, list[Occurrence]] = {}
    for position, (entry_id, rating_key) in enumerate(exact_order(entries), start=1):
        occurrences.setdefault(rating_key, []).append(
            Occurrence(position=position, playlist_item_id=entry_id)
        )
    return [
        RepeatGroup(rating_key=key, occurrences=positions)
        for key, positions in occurrences.items()
        if len(positions) > 1
    ]
