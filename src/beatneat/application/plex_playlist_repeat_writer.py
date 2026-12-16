"""The narrow Plex writer for repeated playlist occurrences."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from beatneat.application.plex_integration import PlexIntegrationError
from beatneat.application.plex_playlist_repeats import exact_order
from beatneat.application.static_plex_playlist import PlaylistItemsClient

# Keeps complete before and recovery orders within the append-only event size limit.
MAX_REPEAT_EDIT_ENTRIES = 500
PlaylistOrder = tuple[tuple[int, str], ...]
StepKind = Literal["remove", "append", "move_tail"]


@dataclass(frozen=True, slots=True)
class RepeatStep:
    """A durable intent for removing an entry, appending a key or moving the new tail."""

    kind: StepKind
    before: PlaylistOrder
    index: int
    rating_key: str

    def __post_init__(self) -> None:
        if self.kind == "append":
            valid = self.index == len(self.before)
        elif self.kind == "remove":
            valid = (
                0 <= self.index < len(self.before) and self.before[self.index][1] == self.rating_key
            )
        else:
            valid = 0 <= self.index < len(self.before) - 1 and self.before[-1][1] == self.rating_key
        if not valid:
            raise ValueError("The Plex repeat command has an invalid target position.")

    def matches_after(self, order: PlaylistOrder) -> bool:
        if self.kind == "remove":
            return order == self.before[: self.index] + self.before[self.index + 1 :]
        if self.kind == "append":
            return (
                len(order) == len(self.before) + 1
                and order[:-1] == self.before
                and order[-1][1] == self.rating_key
            )
        tail = self.before[-1]
        return order == (*self.before[: self.index], tail, *self.before[self.index : -1])

    def run(
        self,
        client: PlaylistItemsClient,
        playlist_key: str,
        machine: str,
    ) -> PlaylistOrder:
        """Run only against the exact order whose intent has already been persisted."""
        if exact_order(client.list_playlist_items(playlist_key)) != self.before:
            raise PlexIntegrationError("The Plex playlist changed before the journaled edit.")
        error: PlexIntegrationError | None = None
        try:
            if self.kind == "remove":
                client.remove_playlist_item(playlist_key, self.before[self.index][0])
            elif self.kind == "append":
                client.add_playlist_item(playlist_key, self.rating_key, machine_identifier=machine)
            else:
                after = self.before[self.index - 1][0] if self.index else None
                client.move_playlist_item(playlist_key, self.before[-1][0], after_item_id=after)
        except PlexIntegrationError as exc:
            error = exc
        observed = exact_order(client.list_playlist_items(playlist_key))
        if self.matches_after(observed):
            return observed
        if error is not None and observed == self.before:
            raise error
        raise PlexIntegrationError(
            "Plex returned a different order after the journaled edit."
        ) from error
