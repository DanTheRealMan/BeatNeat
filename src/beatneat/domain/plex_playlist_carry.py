"""Rules for keeping a file's Plex playlist memberships when the file moves (0.7.45).

A Plex playlist entry points at one metadata item (a ``ratingKey``). When BeatNeat renames a
file during a write, replaces it (lossless conversion) or removes a duplicate copy, Plex's next
scan finds the old path missing and, with "Empty trash automatically after every scan" (the
default), deletes the old item. Plex then drops every playlist entry of that item, unless another
item carries the same agent guid (``plex://track/...``), in which case Plex relinks the same
``playlistItemID`` to it. The new file gets a new item that no playlist knows.

Example: curated entries were lost after writes that renamed files and removed a duplicate copy;
others survived only because Plex relinked them to another copy with the same guid.

These rules are pure:

- :func:`capture_memberships` records, before the file moves, every entry of one playlist that
  points at the moving item, with its position and its neighbours' ``playlistItemID`` values;
- :func:`plan_carry` decides, from the playlist as it is now, how the successor item (the
  renamed, converted or kept file's Plex item) takes that place: nothing to do (already in the
  playlist, or Plex relinked the entry), replace the stale entry in place, or insert after the
  nearest surviving neighbour.

A playlist never receives a second copy of an item it already holds: the playlist rule keeps the
first instance of a song and removes duplicates within one playlist only.
The Plex reads and writes live in ``automation/plex_playlist_operations``.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Final, Literal

# Neighbours recorded on each side of a captured entry. Several of them can disappear in the same
# batch (an album folder renamed track by track), so the nearest survivor anchors the insert.
NEIGHBOUR_COUNT: Final = 8

CarryAction = Literal["already_present", "relinked_by_plex", "replace_in_place", "insert"]


@dataclass(frozen=True, slots=True)
class PlaylistEntry:
    """One entry of a static Plex playlist, in playlist order."""

    playlist_item_id: int
    rating_key: str
    guid: str | None = None
    file_paths: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class PlaylistMembership:
    """One captured entry of a moving item: where it stood before the file moved."""

    playlist_key: str
    playlist_title: str
    playlist_item_id: int
    position: int
    rating_key: str
    guid: str | None
    before_item_ids: tuple[int, ...]
    after_item_ids: tuple[int, ...]

    def document(self) -> dict[str, object]:
        return {
            "playlist_key": self.playlist_key,
            "playlist_title": self.playlist_title,
            "playlist_item_id": self.playlist_item_id,
            "position": self.position,
            "rating_key": self.rating_key,
            "guid": self.guid,
            "before_item_ids": list(self.before_item_ids),
            "after_item_ids": list(self.after_item_ids),
        }


@dataclass(frozen=True, slots=True)
class CarryPlan:
    """How the successor takes the captured entry's place.

    ``anchor_item_id`` is the entry the successor is moved after; ``None`` with ``move_to_top``
    moves it to the first position, ``None`` without it leaves the appended entry at the end
    (``appended``: none of the recorded neighbours is still in the playlist).
    ``remove_item_id`` is the stale entry removed once the successor holds its place.
    ``existing_item_id``/``existing_rating_key`` name the entry that already holds the song
    (``already_present``: the successor's first entry; ``relinked_by_plex``: the relinked one).
    """

    action: CarryAction
    anchor_item_id: int | None = None
    move_to_top: bool = False
    remove_item_id: int | None = None
    appended: bool = False
    message: str = ""
    existing_item_id: int | None = None
    existing_rating_key: str | None = None


def capture_memberships(
    *,
    playlist_key: str,
    playlist_title: str,
    entries: Sequence[PlaylistEntry],
    rating_keys: Iterable[str],
) -> tuple[PlaylistMembership, ...]:
    """Every entry of ``entries`` that points at one of ``rating_keys``, with its neighbours."""

    wanted = frozenset(rating_keys)
    captured: list[PlaylistMembership] = []
    for index, entry in enumerate(entries):
        if entry.rating_key not in wanted:
            continue
        before = tuple(
            entries[position].playlist_item_id
            for position in range(index - 1, max(-1, index - 1 - NEIGHBOUR_COUNT), -1)
        )
        after = tuple(
            entries[position].playlist_item_id
            for position in range(index + 1, min(len(entries), index + 1 + NEIGHBOUR_COUNT))
        )
        captured.append(
            PlaylistMembership(
                playlist_key=playlist_key,
                playlist_title=playlist_title,
                playlist_item_id=entry.playlist_item_id,
                position=index + 1,
                rating_key=entry.rating_key,
                guid=entry.guid,
                before_item_ids=before,
                after_item_ids=after,
            )
        )
    return tuple(captured)


def plan_carry(
    membership: PlaylistMembership,
    current: Sequence[PlaylistEntry],
    successor_rating_key: str,
) -> CarryPlan:
    """Decide how ``successor_rating_key`` takes ``membership``'s place in ``current``."""

    present = next((entry for entry in current if entry.rating_key == successor_rating_key), None)
    if present is not None:
        return CarryPlan(
            "already_present",
            message="The playlist already holds the successor item; no second copy is added.",
            existing_item_id=present.playlist_item_id,
            existing_rating_key=present.rating_key,
        )
    by_id = {entry.playlist_item_id: entry for entry in current}
    original = by_id.get(membership.playlist_item_id)
    if original is not None:
        if original.rating_key == membership.rating_key:
            return CarryPlan(
                "replace_in_place",
                anchor_item_id=original.playlist_item_id,
                remove_item_id=original.playlist_item_id,
                message="The stale entry is still listed; the successor replaces it in place.",
            )
        return CarryPlan(
            "relinked_by_plex",
            message=(
                "Plex relinked the entry to another item with the same guid "
                f"(rating key {original.rating_key}); it is kept."
            ),
            existing_item_id=original.playlist_item_id,
            existing_rating_key=original.rating_key,
        )
    for item_id in membership.before_item_ids:
        if item_id in by_id:
            return CarryPlan(
                "insert",
                anchor_item_id=item_id,
                message="Inserted after the nearest surviving earlier entry.",
            )
    order = [entry.playlist_item_id for entry in current]
    for item_id in membership.after_item_ids:
        if item_id in by_id:
            index = order.index(item_id)
            if index == 0:
                return CarryPlan(
                    "insert",
                    move_to_top=True,
                    message="Inserted before the nearest surviving later entry (first position).",
                )
            return CarryPlan(
                "insert",
                anchor_item_id=order[index - 1],
                message="Inserted before the nearest surviving later entry.",
            )
    if membership.position == 1 or not membership.before_item_ids:
        return CarryPlan(
            "insert", move_to_top=True, message="Restored to the first position, as captured."
        )
    return CarryPlan(
        "insert",
        appended=True,
        message="None of the recorded neighbours is still listed; the successor was appended.",
    )
