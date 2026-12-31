"""0.9.10: what Plex holds now for the songs and kept copies a restore's Undo touches.

A restore gives a song its place back. From then on the listener can rate and play it. When the
Undo moves the song away again, that newer rating and those plays must not vanish with it:

* :class:`PlexNow` reads the items of the songs and the kept copies (read-only, each once);
* :func:`given_since` compares a song's item with what it held when it was removed;
* :class:`KeptItem` follows one kept copy's item through the planned steps, oldest first, so two
  removals that gave to one copy are given back in the order they first happened;
* :func:`add_since` puts a song's newer data on top, by the saved user-data settings.

Pure values, but for :class:`PlexNow`. The caller journals and writes.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final, Literal

from beatneat.db.repositories import normalize_path as _key
from beatneat.domain.listener_history import choose_rating
from beatneat.domain.listener_history import plays_to_add as _plays_to_add
from beatneat.domain.plex_user_data import MAX_SCROBBLES, TAG_KINDS, PlexUserData

if TYPE_CHECKING:
    from beatneat.automation.service import AutomationService
    from beatneat.config import UserSettings

# The id of the carry that gives one song's newer data, before the journal names it.
SINCE_PREFIX: Final = "since:"

type Tags = Mapping[str, tuple[str, ...]]


class PlexNow:
    """The Plex items this Undo needs, each read once."""

    def __init__(self, service: AutomationService, settings: UserSettings) -> None:
        self._service = service
        self.enabled = settings.plex_enabled
        self.unreadable = False
        self._keys: dict[str, str | None] = {}
        self._items: dict[str, PlexUserData | None] = {}

    def load(self, *, keys: Sequence[str] = (), paths: Sequence[Path] = ()) -> bool:
        """Read what is not known yet; False when Plex can't be read."""

        from beatneat.automation.duplicate_user_data_operations import _rating_keys

        new_paths = {_key(path): str(path) for path in paths if _key(path) not in self._keys}
        if not new_paths and all(key in self._items for key in keys):
            return True
        if self.unreadable:
            return False
        try:
            settings, client, mapper = self._service._configured_plex()
            if new_paths:
                found = _rating_keys(
                    client, mapper, str(settings.plex_library_key or ""), list(new_paths.values())
                )
                self._keys.update({path: found.get(path) for path in new_paths})
            read = [*keys, *(self._keys[path] or "" for path in new_paths)]
            wanted = [key for key in dict.fromkeys(read) if key and key not in self._items]
            if wanted:
                items = {str(item.rating_key): item for item in client.read_user_data(wanted)}
                self._items.update({key: items.get(key) for key in wanted})
        except Exception:  # any failure to read: what Plex holds is unknown
            self.unreadable = True
            return False
        return True

    def by_key(self, key: str) -> PlexUserData | None:
        return self._items.get(key)

    def by_path(self, path: Path) -> PlexUserData | None:
        key = self._keys.get(_key(path))
        return None if key is None else self._items.get(key)


@dataclass(frozen=True, slots=True)
class SinceRestore:
    """The rating, plays and tags a song got in Plex that its removal's record does not hold."""

    rating: float | None = None
    plays: int = 0
    tags: Tags = field(default_factory=dict)

    @property
    def empty(self) -> bool:
        return self.rating is None and self.plays <= 0 and not self.tags

    def text(self) -> str:
        """In plain words: ``rating 10, 13 plays, collection Road Trip``."""

        parts = [] if self.rating is None else [f"rating {self.rating:g}"]
        if self.plays:
            parts.append(f"{self.plays:,} play{'' if self.plays == 1 else 's'}")
        parts += [f"{kind} {', '.join(values)}" for kind, values in self.tags.items()]
        return ", ".join(parts)

    def document(self, path: Path) -> dict[str, Any]:
        return {
            "path": str(path),
            "rating": self.rating,
            "plays": self.plays,
            "plex_tags": {kind: list(values) for kind, values in self.tags.items()},
        }


def _lacks(values: Sequence[str], held: Sequence[str]) -> tuple[str, ...]:
    have = {value.casefold() for value in held}
    return tuple(value for value in values if value.casefold() not in have)


def same_item(first: PlexUserData, second: PlexUserData) -> bool:
    """Plex shows both files as one track: they share its rating, plays and tags."""

    return bool(first.guid and second.guid and first.guid.casefold() == second.guid.casefold())


def still_given(applied: Mapping[str, Any], now: PlexUserData) -> Literal["stands", "gone", "part"]:
    """Whether Plex still holds what a carry put on ``now``.

    Taking a carry back starts with the rating, then the plays, then the tags, and the journal
    says so after the last of them. A power cut in between leaves a carry that the journal still
    calls given. ``part``: some of it is gone, and what is left can't be told exactly."""

    there: list[bool] = []
    gone: list[bool] = []
    rating = applied.get("rating")
    if isinstance(rating, Mapping):
        there.append(now.user_rating != rating.get("before"))
        gone.append(now.user_rating == rating.get("before"))
    if added := int(applied.get("plays_added") or 0):
        before = int(applied.get("view_count_before") or 0)
        there.append(now.view_count >= before + added)
        gone.append(now.view_count == before)
    for kind, info in (applied.get("tags") or {}).items():
        if isinstance(info, Mapping) and (
            values := [str(item) for item in info.get("added") or ()]
        ):
            lacks = _lacks(values, now.tags.get(str(kind), ()))
            there.append(not lacks)
            gone.append(len(lacks) == len(values))
    if not there or there[0]:
        return "stands"
    return "gone" if all(gone) else "part"


def given_since(now: PlexUserData, before: PlexUserData | None) -> SinceRestore:
    """What ``now`` holds beyond ``before``. A new Plex item starts from nothing."""

    if before is None or (before.guid and now.guid and not same_item(before, now)):
        before = PlexUserData(rating_key=None, guid=None)
    tags = {
        kind: new
        for kind in now.carried_kinds("user_added")
        if (new := _lacks(now.tags.get(kind, ()), before.tags.get(kind, ())))
    }
    return SinceRestore(
        rating=now.user_rating if now.user_rating != before.user_rating else None,
        plays=max(0, now.view_count - before.view_count),
        tags=tags,
    )


def without(
    item: PlexUserData, applied: Mapping[str, Any], undone: Mapping[str, Any]
) -> PlexUserData:
    """``item`` as it was before the restore took a carry back from it."""

    rating = applied.get("rating")
    taken = undone.get("tags_taken_back")
    tags = dict(item.tags)
    for kind, values in (taken if isinstance(taken, Mapping) else {}).items():
        tags[str(kind)] = _lacks(tags.get(str(kind), ()), [str(value) for value in values])
    user_rating = item.user_rating
    if (
        undone.get("rating_taken_back")
        and isinstance(rating, Mapping)
        and user_rating == rating.get("after")
    ):
        user_rating = rating.get("before")
    return replace(
        item,
        user_rating=user_rating,
        view_count=max(0, item.view_count - int(undone.get("plays_taken_back") or 0)),
        tags=tags,
    )


def everything(applied: Mapping[str, Any]) -> dict[str, Any]:
    """The ``undone`` of a carry that was taken back whole."""

    return {
        "rating_taken_back": isinstance(applied.get("rating"), Mapping),
        "plays_taken_back": int(applied.get("plays_added") or 0),
        "tags_taken_back": {
            str(kind): [str(value) for value in info.get("added") or ()]
            for kind, info in (applied.get("tags") or {}).items()
            if isinstance(info, Mapping)
        },
    }


def without_own(
    now: PlexUserData, held: PlexUserData | None, applied: Mapping[str, Any]
) -> tuple[PlexUserData, PlexUserData | None]:
    """``now`` and ``held`` without the song's own values, which Plex got again after the restore
    (``applied``): they came with the song, so they are nothing new since."""

    own = everything(applied)
    tags = own["tags_taken_back"]
    now = without(now, applied, own)
    if held is not None:
        held = replace(
            held,
            user_rating=None if own["rating_taken_back"] else held.user_rating,
            view_count=0 if own["plays_taken_back"] else held.view_count,
            tags={kind: _lacks(held.tags[kind], tags.get(kind, ())) for kind in held.tags},
        )
    return now, held


@dataclass(slots=True)
class KeptItem:
    """One kept copy's Plex item after the steps planned so far."""

    now: PlexUserData
    # Its rating comes from a song's newer data, not from Plex or an earlier carry.
    newer_rating: bool = False


@dataclass(slots=True)
class Step:
    """What one carry gives a kept copy: the parts of its ``PlexCarryPlan``."""

    rating: float | None = None
    plays: int = 0
    tags: dict[str, tuple[str, ...]] = field(default_factory=dict)
    capped: bool = False

    def apply_to(self, item: PlexUserData) -> PlexUserData:
        return replace(
            item,
            user_rating=item.user_rating if self.rating is None else self.rating,
            view_count=item.view_count + self.plays,
            tags={
                kind: (*item.tags.get(kind, ()), *self.tags.get(kind, ()))
                for kind in TAG_KINDS
                if item.tags.get(kind) or self.tags.get(kind)
            },
        )


def give_again(
    kept: KeptItem, applied: Mapping[str, Any], undone: Mapping[str, Any], rating_policy: str
) -> tuple[Step, bool]:
    """What the restore took back, to be given again; whether the listener's own newer rating of
    the kept copy stays instead."""

    step = Step(plays=int(undone.get("plays_taken_back") or 0))
    rating = applied.get("rating")
    changed = False
    if undone.get("rating_taken_back") and isinstance(rating, Mapping):
        held, after = kept.now.user_rating, rating.get("after")
        if kept.newer_rating:
            chosen = choose_rating(held, after, rating_policy)
            step.rating = chosen if chosen != held else None
        elif held == rating.get("before"):
            step.rating = after
        else:
            changed = held != after
    taken = undone.get("tags_taken_back")
    for kind, values in (taken if isinstance(taken, Mapping) else {}).items():
        new = _lacks([str(value) for value in values], kept.now.tags.get(str(kind), ()))
        if new:
            step.tags[str(kind)] = new
    return step, changed


def add_since(
    step: Step,
    kept: KeptItem,
    song: PlexUserData,
    since: SinceRestore,
    *,
    before: PlexUserData | None,
    settings: UserSettings,
) -> SinceRestore:
    """Add one song's newer data to ``step`` by the saved settings; what they leave behind.

    A rating that replaces the one this same song gave needs no choice: it is the listener's newer
    word on one recording. Any other meeting of two ratings follows the rating setting."""

    left_rating, left_plays = None, 0
    if since.rating is not None:
        held = kept.now.user_rating if step.rating is None else step.rating
        own = step.rating is not None and before is not None and step.rating == before.user_rating
        wanted = (
            since.rating
            if own
            else choose_rating(held, since.rating, settings.duplicate_copies_user_data_rating)
        )
        if wanted != held:
            step.rating = wanted
            kept.newer_rating = True
        elif held != since.rating:
            left_rating = since.rating
    policy = settings.duplicate_copies_user_data_play_counts
    if since.plays:
        if policy == "add":
            more = since.plays
        else:
            more = _plays_to_add(kept.now.view_count + step.plays, [song.view_count], policy)
        room = max(0, MAX_SCROBBLES - step.plays)
        step.capped = step.capped or more > room
        step.plays += min(more, room)
        left_plays = since.plays if policy == "off" else max(0, more - room)
    carried = set(song.carried_kinds(settings.duplicate_copies_user_data_tags))
    left_tags: dict[str, tuple[str, ...]] = {}
    for kind, values in since.tags.items():
        held_tags = (*kept.now.tags.get(kind, ()), *step.tags.get(kind, ()))
        if new := _lacks(values, held_tags):
            if kind in carried:
                step.tags[kind] = (*step.tags.get(kind, ()), *new)
            else:
                left_tags[kind] = new
    return SinceRestore(left_rating, left_plays, left_tags)


__all__ = [
    "SINCE_PREFIX",
    "KeptItem",
    "PlexNow",
    "SinceRestore",
    "Step",
    "add_since",
    "give_again",
    "given_since",
    "same_item",
    "without",
    "without_own",
]
