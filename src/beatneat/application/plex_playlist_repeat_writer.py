"""The narrow Plex writer for repeated playlist occurrences."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from beatneat.application.plex_integration import PlexClient, PlexIntegrationError
from beatneat.application.plex_playlist_repeats import exact_order
from beatneat.application.plex_playlist_writer import RecordedEntries, append_verified
from beatneat.ui.messages_tools_plex import PLAYLIST_ADD_UNCONFIRMED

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
            return False
        tail = self.before[-1]
        return order == (*self.before[: self.index], tail, *self.before[self.index : -1])

    def run(
        self,
        client: PlexClient,
        playlist_key: str,
        machine: str,
        record: Callable[[int], None] | None = None,
    ) -> PlaylistOrder:
        """Run only against the exact order whose intent has already been persisted."""
        if exact_order(client.list_playlist_items(playlist_key)) != self.before:
            raise PlexIntegrationError("The Plex playlist changed before the journaled edit.")
        if self.kind == "append":
            if record is None:
                raise ValueError(PLAYLIST_ADD_UNCONFIRMED.text)
            return exact_order(
                append_verified(
                    client,
                    playlist_key,
                    machine,
                    self.before,
                    (self.rating_key,),
                    lambda items: record(items[-1].playlist_item_id),
                )
            )
        recorded = RecordedEntries(self.before)
        error: PlexIntegrationError | None = None
        try:
            if self.kind == "remove":
                recorded.remove(client, playlist_key, self.before[self.index][0])
            else:
                after = self.before[self.index - 1][0] if self.index else None
                recorded.move(client, playlist_key, self.before[-1][0], after)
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
