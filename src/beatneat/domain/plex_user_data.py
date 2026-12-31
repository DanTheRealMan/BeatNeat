"""A removed duplicate's Plex user data and what carrying it to the kept copy does (0.7.98
part A).

Example (from Plex database backups and removal receipts): of several thousand removed duplicate
copies, a few dozen had Plex ratings or play history the kept copy did not share. Plex keys a
listener's rating, play count, last-played time and skips by the item's guid: copies matched to the
same ``plex://`` guid share them, while ``local://`` items and copies matched differently each keep
their own, and those rows went with the removed item (Plex's ``autoEmptyTrash`` is on). Collections
and labels are tags of the item itself, never shared.

:class:`PlexUserData` is what one item holds; :func:`plan_plex_carry` decides what the kept copy
(the *target*) receives from the removed copies:

* **rating** (``duplicate_copies_user_data_rating``): ``prefer_kept`` (default) keeps the target's
  rating when it has one, else takes the highest removed rating; ``prefer_highest`` the highest of
  all; ``prefer_removed`` the highest removed rating;
* **plays** (``duplicate_copies_user_data_play_counts``): ``add`` (default) adds the removed copies'
  play counts (one per distinct guid), ``highest`` raises the target's count to the largest,
  ``off`` carries none. Plex has no setter for a play count: the carry asks ``/:/scrobble`` once per
  play (at most :data:`MAX_SCROBBLES` per target) and Plex sets the target's last-played time to the
  carry's time (the removed copy's own time stays in the journal);
* **tags** (``duplicate_copies_user_data_tags``): ``user_added`` (default) carries collections and
  labels (always a listener's) and the moods and genres Plex marks as user-edited (the field is
  locked; a database backup cannot say, so from a backup only collections and labels);
  ``collections_labels``; ``all`` (every collection, label, mood and genre the target lacks);
  ``off``. Styles live on Plex albums and artists, not tracks, and are never carried;
* **skips**: Plex has no endpoint that adds skips; they are recorded and reported, not carried.

A removed copy whose guid equals the target's shares its rating and plays already: only its tags
are compared. Pure values; no I/O.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from typing import Any, Final

from beatneat.domain.listener_history import (
    PLAY_COUNT_POLICIES,
    RATING_POLICIES,
    choose_rating,
)
from beatneat.domain.listener_history import plays_to_add as _plays_to_add

CARRY_MODES: Final[tuple[str, ...]] = ("carry_or_refuse", "carry_best_effort", "off")
CARRY_MODE_LABELS: Final[Mapping[str, str]] = {
    "carry_or_refuse": "carry it, or refuse the group's removal with the reason",
    "carry_best_effort": "carry what can be carried; remove anyway and report the rest",
    "off": "do not read or carry user data",
}
TAG_POLICIES: Final[tuple[str, ...]] = ("user_added", "collections_labels", "all", "off")
TAG_POLICY_LABELS: Final[Mapping[str, str]] = {
    "user_added": "collections, labels and user-edited moods and genres",
    "collections_labels": "collections and labels only",
    "all": "every collection, label, mood and genre the kept copy lacks",
    "off": "no Plex tag is carried",
}
TARGET_POLICIES: Final[tuple[str, ...]] = ("playlist_target", "same_class")
TARGET_POLICY_LABELS: Final[Mapping[str, str]] = {
    "playlist_target": "the retained copy the playlist entries go to",
    "same_class": "the retained copy the removed copy was removed for",
}
TAG_KINDS: Final[tuple[str, ...]] = ("collection", "label", "mood", "genre")
ALWAYS_USER_KINDS: Final = frozenset({"collection", "label"})
MAX_SCROBBLES: Final = 1_000
MAX_TAG_TEXT: Final = 512


def _rating(value: object) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(str(value))
    except ValueError:
        return None
    if number != number or number <= 0:
        return None
    return min(10.0, round(number, 1))


def _count(value: object) -> int:
    if value is None or isinstance(value, bool):
        return 0
    try:
        number = int(float(str(value)))
    except ValueError:
        return 0
    return max(0, min(number, 100_000_000))


def epoch(value: object) -> int | None:
    """A Plex time (epoch seconds, or a database text ``YYYY-MM-DD HH:MM:SS``) as epoch seconds."""

    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        number = int(value)
        return number if number > 0 else None
    text = str(value).strip()
    if not text:
        return None
    if text.isdigit():
        number = int(text)
        return number if number > 0 else None
    try:
        parsed = datetime.fromisoformat(text.replace(" ", "T"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return int(parsed.timestamp())


def iso(value: int | None) -> str | None:
    return None if value is None else datetime.fromtimestamp(value, UTC).isoformat()


def _tags(value: object) -> dict[str, tuple[str, ...]]:
    tags: dict[str, tuple[str, ...]] = {}
    if not isinstance(value, Mapping):
        return tags
    for kind in TAG_KINDS:
        items = value.get(kind) or ()
        if not isinstance(items, list | tuple):
            continue
        cleaned: list[str] = []
        seen: set[str] = set()
        for item in items:
            text = " ".join(str(item).split())[:MAX_TAG_TEXT]
            if text and text.casefold() not in seen:
                seen.add(text.casefold())
                cleaned.append(text)
        if cleaned:
            tags[kind] = tuple(cleaned)
    return tags


@dataclass(frozen=True, slots=True)
class PlexUserData:
    """One Plex track item's user data: rating (0-10), plays, last played, skips, tags.

    ``locked`` is the tag kinds whose field Plex marks as user-edited (None: unknown, as in a
    database backup). ``source`` is ``plex`` (the server) or ``backup`` (a database backup)."""

    rating_key: str | None
    guid: str | None
    title: str | None = None
    user_rating: float | None = None
    view_count: int = 0
    last_viewed_at: int | None = None
    skip_count: int = 0
    last_skipped_at: int | None = None
    tags: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    locked: frozenset[str] | None = None
    source: str = "plex"
    account_id: int | None = None

    @classmethod
    def of(
        cls,
        *,
        rating_key: object,
        guid: object,
        title: object = None,
        user_rating: object = None,
        view_count: object = None,
        last_viewed_at: object = None,
        skip_count: object = None,
        last_skipped_at: object = None,
        tags: object = None,
        locked: frozenset[str] | None = None,
        source: str = "plex",
        account_id: int | None = None,
    ) -> PlexUserData:
        return cls(
            rating_key=None if rating_key is None else str(rating_key),
            guid=None if guid is None else str(guid),
            title=None if title is None else str(title)[:500],
            user_rating=_rating(user_rating),
            view_count=_count(view_count),
            last_viewed_at=epoch(last_viewed_at),
            skip_count=_count(skip_count),
            last_skipped_at=epoch(last_skipped_at),
            tags=_tags(tags),
            locked=locked,
            source=source,
            account_id=account_id,
        )

    def carried_kinds(self, policy: str) -> tuple[str, ...]:
        """The tag kinds of this item a carry under ``policy`` takes."""

        if policy == "off":
            return ()
        if policy == "collections_labels":
            return ("collection", "label")
        if policy == "all":
            return TAG_KINDS
        locked = self.locked or frozenset()
        return tuple(kind for kind in TAG_KINDS if kind in ALWAYS_USER_KINDS or kind in locked)

    def has_user_data(self, tag_policy: str = "user_added") -> bool:
        return bool(
            self.user_rating is not None
            or self.view_count > 0
            or self.skip_count > 0
            or any(self.tags.get(kind) for kind in self.carried_kinds(tag_policy))
        )

    def document(self) -> dict[str, Any]:
        return {
            "rating_key": self.rating_key,
            "guid": self.guid,
            "title": self.title,
            "user_rating": self.user_rating,
            "view_count": self.view_count,
            "last_viewed_at": self.last_viewed_at,
            "last_viewed": iso(self.last_viewed_at),
            "skip_count": self.skip_count,
            "last_skipped_at": self.last_skipped_at,
            "tags": {kind: list(values) for kind, values in self.tags.items()},
            "locked": None if self.locked is None else sorted(self.locked),
            "source": self.source,
            "account_id": self.account_id,
        }

    @classmethod
    def from_document(cls, value: object) -> PlexUserData:
        if not isinstance(value, Mapping):
            raise ValueError("The Plex user data document is invalid.")
        locked = value.get("locked")
        return cls.of(
            rating_key=value.get("rating_key"),
            guid=value.get("guid"),
            title=value.get("title"),
            user_rating=value.get("user_rating"),
            view_count=value.get("view_count"),
            last_viewed_at=value.get("last_viewed_at"),
            skip_count=value.get("skip_count"),
            last_skipped_at=value.get("last_skipped_at"),
            tags=value.get("tags"),
            locked=None if locked is None else frozenset(str(item) for item in locked),
            source=str(value.get("source") or "plex"),
            account_id=value.get("account_id")
            if isinstance(value.get("account_id"), int)
            else None,
        )


def _shares(target: PlexUserData | None, removed: PlexUserData) -> bool:
    return bool(
        target is not None
        and target.guid
        and removed.guid
        and target.guid.casefold() == removed.guid.casefold()
    )


@dataclass(frozen=True, slots=True)
class PlexCarryPlan:
    """What one target receives: a rating change, plays to add, tags to add (see the module)."""

    target_rating_key: str | None
    rating_before: float | None
    rating_after: float | None
    plays_to_add: int
    plays_capped: bool
    tags_to_add: Mapping[str, tuple[str, ...]]
    skips_not_carried: int
    shared: tuple[str, ...]
    sources: tuple[dict[str, Any], ...]
    tags_not_carried: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    @property
    def rating_changes(self) -> bool:
        return self.rating_after is not None and self.rating_after != self.rating_before

    @property
    def empty(self) -> bool:
        return not self.rating_changes and self.plays_to_add <= 0 and not self.tags_to_add

    @property
    def lost_without_carry(self) -> bool:
        """Something the removal would lose that a carry gives back."""

        return not self.empty

    def document(self) -> dict[str, Any]:
        return {
            "target_rating_key": self.target_rating_key,
            "rating": None
            if not self.rating_changes
            else {"before": self.rating_before, "after": self.rating_after},
            "plays_to_add": self.plays_to_add,
            "plays_capped": self.plays_capped,
            "tags_to_add": {kind: list(values) for kind, values in self.tags_to_add.items()},
            "tags_not_carried": {
                kind: list(values) for kind, values in self.tags_not_carried.items()
            },
            "skips_not_carried": self.skips_not_carried,
            "shared_identity": list(self.shared),
            "sources": list(self.sources),
            "empty": self.empty,
        }

    def authority(self) -> dict[str, Any]:
        return {
            "target": self.target_rating_key,
            "rating": [self.rating_before, self.rating_after] if self.rating_changes else None,
            "plays": self.plays_to_add,
            "tags": {kind: sorted(values) for kind, values in self.tags_to_add.items()},
        }


def plan_plex_carry(
    target: PlexUserData | None,
    removed: Sequence[tuple[str, PlexUserData]],
    *,
    rating_policy: str = "prefer_kept",
    play_count_policy: str = "add",
    tag_policy: str = "user_added",
) -> PlexCarryPlan:
    """What ``target`` receives from the removed copies (each with its path); see the module."""

    # 0.8.63: the rating and play choices are shared by every server (domain/listener_history).
    if rating_policy not in RATING_POLICIES:
        raise ValueError("The rating policy is prefer_kept, prefer_highest or prefer_removed.")
    if play_count_policy not in PLAY_COUNT_POLICIES:
        raise ValueError("The play count policy is add, highest or off.")
    if tag_policy not in TAG_POLICIES:
        raise ValueError(f"The tag policy is one of {', '.join(TAG_POLICIES)}.")
    shared: list[str] = []
    sources: list[dict[str, Any]] = []
    distinct: dict[str, PlexUserData] = {}
    skips = 0
    for path, data in removed:
        shares = _shares(target, data)
        if shares:
            shared.append(path)
        sources.append(
            {
                "path": path,
                "rating_key": data.rating_key,
                "guid": data.guid,
                "user_rating": data.user_rating,
                "view_count": data.view_count,
                "last_viewed": iso(data.last_viewed_at),
                "skip_count": data.skip_count,
                "shared_identity": shares,
                "source": data.source,
            }
        )
        if shares:
            continue
        key = (data.guid or f"item:{data.rating_key}:{path}").casefold()
        previous = distinct.get(key)
        if previous is None or (data.view_count, data.user_rating or 0) > (
            previous.view_count,
            previous.user_rating or 0,
        ):
            distinct[key] = data
    for data in distinct.values():
        skips += data.skip_count
    kept_rating = None if target is None else target.user_rating
    removed_ratings = [data.user_rating for data in distinct.values() if data.user_rating]
    best_removed = max(removed_ratings) if removed_ratings else None
    after = choose_rating(kept_rating, best_removed, rating_policy)
    kept_plays = 0 if target is None else target.view_count
    plays = _plays_to_add(
        kept_plays, [data.view_count for data in distinct.values()], play_count_policy
    )
    capped = plays > MAX_SCROBBLES
    plays = min(plays, MAX_SCROBBLES)
    present = {
        kind: {value.casefold() for value in (target.tags.get(kind, ()) if target else ())}
        for kind in TAG_KINDS
    }
    adding: dict[str, list[str]] = {}
    not_carried: dict[str, list[str]] = {}
    for _path, data in removed:
        carried = set(data.carried_kinds(tag_policy))
        for kind in TAG_KINDS:
            for value in data.tags.get(kind, ()):
                folded = value.casefold()
                if folded in present[kind]:
                    continue
                bucket = adding if kind in carried else not_carried
                if folded not in {item.casefold() for item in bucket.get(kind, [])}:
                    bucket.setdefault(kind, []).append(value)
    return PlexCarryPlan(
        target_rating_key=None if target is None else target.rating_key,
        rating_before=kept_rating,
        rating_after=after,
        plays_to_add=plays,
        plays_capped=capped,
        tags_to_add={kind: tuple(values) for kind, values in adding.items()},
        skips_not_carried=skips,
        shared=tuple(shared),
        sources=tuple(sources),
        tags_not_carried={kind: tuple(values) for kind, values in not_carried.items()},
    )


def plan_own_values(
    target: PlexUserData,
    path: str,
    held: PlexUserData,
    *,
    shared: bool = False,
    also: Sequence[tuple[str, PlexUserData]] = (),
) -> PlexCarryPlan:
    """0.9.10: what a restored song's item gets back of what it held itself (``held``, from its
    removal's record): only what Plex shows none of. A Plex that still knows the song keeps its own
    values, and so does a listener who rated or played it since.

    ``shared``: Plex shows the kept copy as the same track, so the rating and the plays that the
    kept copy has now are the song's own; only its tags can be missing."""

    locked = target.locked or frozenset()
    sources = []
    for source, data in ((path, held), *also):
        tags = {
            kind: tuple(data.tags[kind])
            for kind in data.carried_kinds("user_added")
            if data.tags.get(kind)
            and (kind not in locked if kind not in ALWAYS_USER_KINDS else not target.tags.get(kind))
        }
        own = replace(
            data,
            guid=None,
            user_rating=None if shared else data.user_rating,
            view_count=0 if shared or target.view_count else data.view_count,
            tags=tags,
        )
        sources.append((source, own))
    # Multiple paths of one Plex item are snapshots of the same history.
    return plan_plex_carry(
        target,
        sources,
        rating_policy="prefer_kept",
        play_count_policy="highest",
        tag_policy="user_added",
    )


def with_waiting(now: PlexUserData, waiting: PlexUserData) -> PlexUserData:
    """0.9.10: what a restored song's item holds, with what it still waits to get back."""

    return replace(
        now,
        user_rating=waiting.user_rating if now.user_rating is None else now.user_rating,
        view_count=now.view_count or waiting.view_count,
        last_viewed_at=now.last_viewed_at or waiting.last_viewed_at,
        tags={
            kind: tuple(now.tags.get(kind) or waiting.tags.get(kind) or ())
            for kind in TAG_KINDS
            if now.tags.get(kind) or waiting.tags.get(kind)
        },
        locked=(now.locked or frozenset()) | (waiting.locked or frozenset()),
    )


__all__ = [
    "ALWAYS_USER_KINDS",
    "CARRY_MODES",
    "CARRY_MODE_LABELS",
    "MAX_SCROBBLES",
    "TAG_KINDS",
    "TAG_POLICIES",
    "TAG_POLICY_LABELS",
    "TARGET_POLICIES",
    "TARGET_POLICY_LABELS",
    "PlexCarryPlan",
    "PlexUserData",
    "epoch",
    "iso",
    "plan_own_values",
    "plan_plex_carry",
    "with_waiting",
]
