"""A removed copy's places in JRiver's static playlists go to the kept copy (0.8.64, phase 2).

Pure values; no I/O. A JRiver static playlist holds library entries by key, in order, and may
hold one entry more than once. When a removed duplicate copy's old entry sits in a playlist, its
places go to the kept copy's entry **at the same positions**. As for Plex's playlist repair, a
playlist never gets a second copy of the kept entry: when it holds that entry already (or an
earlier place just received it), the removed copy's place is dropped instead.

A change is ``[position, from_key, to_key]`` (``to_key`` ``None``: the place is dropped), with
positions counted from 0 in the playlist as it was read. :func:`apply_changes` checks each
``from_key`` is still at its position, so a playlist changed since the plan is refused rather
than edited at the wrong place. :func:`keys_digest` is the playlist's identity in a preview: the
send reads the playlist again and refuses it when the digest differs.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from typing import Final

type Change = tuple[int, int, int | None]
MAX_CHANGES_PER_PLAYLIST: Final = 1_000
# The report's plain line wherever Smartlists are listed: their rules are never read.
SMARTLIST_NOTE: Final = "Smartlist rules aren't read; check rules that name a folder yourself."


class PlaylistChanged(ValueError):
    """The playlist no longer holds the planned entry at the planned position."""


def keys_digest(keys: Sequence[int]) -> str:
    """A playlist's ordered keys as one SHA-256 digest (its identity in a preview)."""

    return hashlib.sha256(",".join(str(key) for key in keys).encode("ascii")).hexdigest()


def plan_changes(keys: Sequence[int], targets: Mapping[int, int | None]) -> list[Change]:
    """The changes that give each place of a key in ``targets`` to its target, in order.

    ``targets`` maps a removed copy's old key to the kept copy's key, or to ``None`` when the
    kept copy has no JRiver entry (such a place is left as it is: it is reported). A target the
    playlist holds already, or one an earlier place just received, drops the place instead."""

    present = {key for key in keys if key not in targets}
    changes: list[Change] = []
    for position, key in enumerate(keys):
        if key not in targets:
            continue
        target = targets[key]
        if target is None:
            continue
        if target in present:
            changes.append((position, key, None))
        else:
            changes.append((position, key, target))
            present.add(target)
    return changes


def apply_changes(keys: Sequence[int], changes: Sequence[Sequence[int | None]]) -> list[int]:
    """``keys`` after ``changes`` (see the module); refused when a planned key moved."""

    by_position: dict[int, int | None] = {}
    for change in changes:
        position, before, after = change
        if (
            not isinstance(position, int)
            or not isinstance(before, int)
            or position < 0
            or position >= len(keys)
            or keys[position] != before
            or position in by_position
        ):
            raise PlaylistChanged("The playlist no longer holds that entry at that place.")
        by_position[position] = after
    result: list[int] = []
    for position, key in enumerate(keys):
        if position not in by_position:
            result.append(key)
            continue
        replacement = by_position[position]
        if replacement is not None:
            result.append(replacement)
    return result


def is_prefix(current: Sequence[int], wanted: Sequence[int]) -> bool:
    """Whether ``current`` is the start of ``wanted``: a rebuild cut off after its Clear and
    some of its AddFiles."""

    return len(current) <= len(wanted) and list(wanted[: len(current)]) == list(current)


__all__ = [
    "MAX_CHANGES_PER_PLAYLIST",
    "SMARTLIST_NOTE",
    "Change",
    "PlaylistChanged",
    "apply_changes",
    "is_prefix",
    "keys_digest",
    "plan_changes",
]
