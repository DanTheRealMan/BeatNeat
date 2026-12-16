"""Which retained copy a removed duplicate's playlist entries point to (0.7.89): pure rules.

When duplicates are removed, every playlist entry that points to a removed copy is repaired to
point to a retained copy: by default the highest-quality (lossless) one, optionally the smaller
lossy one.

Since 0.7.85 a duplicates removal can keep two copies of a song (the best lossless and the best
lossy copy, ``duplicate_copies_keep_per_format_class``), and a whole album's copy can stay beside a
better loose copy (0.7.66). The 0.7.45 playlist carry gave a removed copy's entries to the copy it
was removed in favour of: the kept copy of its own format class (``same_class``). Setting
``duplicate_copies_playlist_target`` now chooses among the retained copies:

- ``lossless`` (default): the best retained lossless copy (the quality model ranks the copies;
  the one the removal named for this copy wins within its class, so an album rule's choice
  stands), else the copy it was removed in favour of;
- ``lossy``: the best retained lossy copy (the smaller file), likewise, else that copy;
- ``same_class``: the copy it was removed in favour of (0.7.85-0.7.88).

A retained copy of the wanted class always wins over the fallback. The rules know paths, format
classes and ranks only; ``automation/duplicate_copy_operations`` and
``automation/playlist_repair_operations`` feed them.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Literal

PlaylistTarget = Literal["lossless", "lossy", "same_class"]
PLAYLIST_TARGETS: Final[tuple[str, ...]] = ("lossless", "lossy", "same_class")
PLAYLIST_TARGET_DEFAULT: Final = "lossless"
PLAYLIST_TARGET_LABELS: Final[dict[str, str]] = {
    "lossless": "the best retained lossless copy (highest quality)",
    "lossy": "the best retained lossy copy (smaller file)",
    "same_class": "the retained copy of the removed copy's own format class",
}


@dataclass(frozen=True, slots=True)
class RetainedCopy:
    """One copy a removal kept: its path, its format class and its place in the group's ranking
    (0 = the best; a copy without a known rank sorts after the ranked ones)."""

    path: str
    format_class: str
    rank: int | None = None

    def document(self) -> dict[str, object]:
        return {"path": self.path, "format_class": self.format_class, "rank": self.rank}


@dataclass(frozen=True, slots=True)
class TargetChoice:
    """The chosen copy and why (``reason``: ``wanted_class``, ``named_successor``,
    ``fallback_successor``, ``fallback_best``)."""

    path: str | None
    reason: str
    policy: str

    def document(self) -> dict[str, object]:
        return {"path": self.path, "reason": self.reason, "policy": self.policy}


def _key(path: str) -> str:
    return path.replace("/", "\\").casefold()


def _ordered(retained: Sequence[RetainedCopy]) -> list[RetainedCopy]:
    unique: dict[str, RetainedCopy] = {}
    for copy in retained:
        unique.setdefault(_key(copy.path), copy)
    indexed = list(enumerate(unique.values()))
    indexed.sort(
        key=lambda pair: (
            pair[1].rank is None,
            pair[1].rank if pair[1].rank is not None else 0,
            pair[0],
        )
    )
    return [copy for _index, copy in indexed]


def choose_playlist_target(
    policy: str,
    *,
    successor: str | None,
    retained: Sequence[RetainedCopy],
    removed_class: str | None = None,
) -> TargetChoice:
    """The retained copy a removed copy's playlist entries go to.

    ``successor`` is the copy the removal named for this removed copy (the album rules' choice,
    else the kept copy of its own class); ``retained`` the group's kept copies; ``removed_class``
    the removed copy's own format class (``same_class`` without a named successor).
    """

    if policy not in PLAYLIST_TARGETS:
        raise ValueError("Choose a listed option for Duplicate copies: playlist target.")
    ordered = _ordered(retained)
    by_key = {_key(copy.path): copy for copy in ordered}
    named = by_key.get(_key(successor)) if successor else None
    if policy == "same_class":
        if successor:
            return TargetChoice(successor, "named_successor", policy)
        own = [copy for copy in ordered if copy.format_class == removed_class]
        if own:
            return TargetChoice(own[0].path, "wanted_class", policy)
        return TargetChoice(ordered[0].path if ordered else None, "fallback_best", policy)
    wanted = [copy for copy in ordered if copy.format_class == policy]
    if wanted:
        if named is not None and named.format_class == policy:
            return TargetChoice(named.path, "wanted_class", policy)
        return TargetChoice(wanted[0].path, "wanted_class", policy)
    if successor:
        return TargetChoice(successor, "fallback_successor", policy)
    return TargetChoice(ordered[0].path if ordered else None, "fallback_best", policy)


__all__ = [
    "PLAYLIST_TARGETS",
    "PLAYLIST_TARGET_DEFAULT",
    "PLAYLIST_TARGET_LABELS",
    "PlaylistTarget",
    "RetainedCopy",
    "TargetChoice",
    "choose_playlist_target",
]
