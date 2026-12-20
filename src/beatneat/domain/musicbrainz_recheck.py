"""What changed on MusicBrainz since a track was matched (0.8.61).

Check matched tracks against MusicBrainz compares three things for each matched track:

* ``then``: what MusicBrainz said of the recording and its matched release at the last
  comparison: when the track was matched (the recording data research stored), or at the
  track's last check. It is always MusicBrainz's own data, never a proposal's values; a track
  without it gets no proposal and its check records it for the next time;
* ``now``: what MusicBrainz says today;
* ``current``: what the file carries now.

Both ``then`` and ``now`` pass through research's own value rules before they are compared
(``MusicBrainzFacts.album_display`` and ``artist_display``: the album title rule and the
featured-artist policy), so a proposal carries the value research would propose.

A field is proposed only when the file still carries MusicBrainz's value of then (spacing and
capitals aside, as Review compares) and MusicBrainz now says something else (spacing aside: a
correction of capitals counts). A field the file no longer carries as MusicBrainz said it (a
value typed in Review, a later tag edit, a value another rule chose) is never proposed, a field
MusicBrainz did not change is never proposed, and a value already offered for the field (a
proposal waiting or rejected) is not offered again: only a new change of MusicBrainz is.

The album follows research's album title, the release title or the release group's title,
whichever the file carries; the artist research's credit or MusicBrainz's own; the date the
release group's first release date or the release's own date, whichever the file carries, at
the file's precision (a year-only date stays a year).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import asdict, dataclass, replace
from datetime import timedelta
from typing import Any, Final, Literal

type RecheckField = Literal["title", "artist", "album", "date"]
type RecheckAge = Literal["every_match", "30_days", "90_days", "180_days", "365_days"]

FIELDS: Final[tuple[RecheckField, ...]] = ("title", "artist", "album", "date")
FIELD_NAMES: Final[Mapping[RecheckField, str]] = {
    "title": "title",
    "artist": "artist",
    "album": "album",
    "date": "release date",
}
AGE_DAYS: Final[Mapping[str, int | None]] = {
    "every_match": None,
    "30_days": 30,
    "90_days": 90,
    "180_days": 180,
    "365_days": 365,
}
# The date precisions a tag carries: a year, a month, a day.
_PRECISIONS: Final = (10, 7, 4)
# The provider-cache entries that remember each match's last check (key ``match:<candidate>``):
# when, MusicBrainz's data for the next check and the values offered so far. They are records,
# not cached answers, so no cache prune ever removes them (``ProviderCacheRepository``).
RECHECK_PROVIDER: Final = "musicbrainz-recheck"
# The fragment a re-check proposal's sentence ends with (``application/why_rules.py`` names it
# in Review's Why area) and the reason Review shows.
RECHECK_MARKER: Final = "changed on MusicBrainz since the track was matched v1"
RECHECK_REASON: Final = (
    "MusicBrainz changed this recording after the track was matched. Check the new values "
    "before you approve them."
)
# The raw MusicBrainz values a check keeps as the next check's ``then``.
_RAW_FIELDS: Final = (
    "title",
    "artist",
    "release_title",
    "release_group_title",
    "release_date",
    "first_release_date",
    "release_listed",
)
# The raw values each compared field follows.
_FIELD_SOURCES: Final[Mapping[RecheckField, tuple[str, ...]]] = {
    "title": ("title",),
    "artist": ("artist",),
    "album": ("release_title", "release_group_title"),
    "date": ("release_date", "first_release_date"),
}


def minimum_age(age: str) -> timedelta | None:
    """How old a match must be (None: every match)."""

    if age not in AGE_DAYS:
        raise ValueError(f"Unknown match age: {age}.")
    days = AGE_DAYS[age]
    return None if days is None else timedelta(days=days)


@dataclass(frozen=True, slots=True)
class MusicBrainzFacts:
    """What MusicBrainz says of one recording on its matched release.

    ``album_display`` and ``artist_display`` are the values research's rules make of them (the
    application fills them); None: the raw value stands."""

    title: str | None
    artist: str | None
    release_title: str | None = None
    release_group_title: str | None = None
    release_date: str | None = None
    first_release_date: str | None = None
    # Whether the matched release is still among the recording's releases.
    release_listed: bool = True
    album_display: str | None = None
    artist_display: str | None = None

    def raw(self) -> dict[str, Any]:
        """The raw values, as a check stores them for the next one."""

        values = asdict(self)
        return {name: values[name] for name in _RAW_FIELDS}

    @classmethod
    def from_raw(cls, document: Mapping[str, Any]) -> MusicBrainzFacts | None:
        """The facts a check stored (None: not a stored document)."""

        def text(name: str) -> str | None:
            value = document.get(name)
            return value if isinstance(value, str) and value.strip() else None

        if not isinstance(document, Mapping) or text("title") is None:
            return None
        return cls(
            title=text("title"),
            artist=text("artist"),
            release_title=text("release_title"),
            release_group_title=text("release_group_title"),
            release_date=text("release_date"),
            first_release_date=text("first_release_date"),
            release_listed=document.get("release_listed") is not False,
        )


@dataclass(frozen=True, slots=True)
class CurrentTags:
    """What the file carries now (the Library's record of it)."""

    title: str | None
    artist: str | None
    album: str | None
    date: str | None


@dataclass(frozen=True, slots=True)
class FieldChange:
    """One field MusicBrainz changed since the match: the file's value and the new one."""

    field: RecheckField
    current: str
    then: str
    proposed: str

    def sentence(self) -> str:
        name = FIELD_NAMES[self.field]
        return f"MusicBrainz now gives the {name} as “{self.proposed}” (it was “{self.then}”)."

    def document(self) -> dict[str, str]:
        return {
            "field": self.field,
            "current": self.current,
            "then": self.then,
            "proposed": self.proposed,
        }


@dataclass(frozen=True, slots=True)
class Comparison:
    """A track's comparison: the changes to propose, the changes offered before (not proposed
    again), and the fields whose difference stays open (the next ``then`` keeps their values)."""

    changes: tuple[FieldChange, ...]
    offered_before: tuple[FieldChange, ...]
    open_fields: frozenset[RecheckField]

    def baseline(self, then: MusicBrainzFacts, now: MusicBrainzFacts) -> MusicBrainzFacts:
        """The next check's ``then``: MusicBrainz now, except where a difference stays open."""

        kept = {
            source: getattr(then, source)
            for field in self.open_fields
            for source in _FIELD_SOURCES[field]
        }
        return replace(now, **kept, album_display=None, artist_display=None)

    def offered(self, before: Mapping[str, str]) -> dict[str, str]:
        """The values offered for each field so far, with this comparison's proposals."""

        return {**before, **{change.field: change.proposed for change in self.changes}}


def folded(value: str | None) -> str:
    """A value as Review compares it: spacing and capitals aside."""

    return " ".join((value or "").split()).casefold()


def spaced(value: str | None) -> str:
    """A value with its spacing normalized (capitals count)."""

    return " ".join((value or "").split())


def _changed_text(
    field: RecheckField,
    current: str | None,
    pairs: tuple[tuple[str | None, str | None], ...],
) -> FieldChange | None:
    """The first (then, now) pair whose then the file carries decides the field."""

    if not current:
        return None
    for then, now in pairs:
        if not then or folded(current) != folded(then):
            continue
        if not now or spaced(now) == spaced(then) or spaced(now) == spaced(current):
            return None
        return FieldChange(field, current, then, spaced(now))
    return None


def _album(
    current: CurrentTags, then: MusicBrainzFacts, now: MusicBrainzFacts
) -> FieldChange | None:
    if not now.release_listed:
        return None
    return _changed_text(
        "album",
        current.album,
        (
            (then.album_display, now.album_display),
            (then.release_title, now.release_title),
            (then.release_group_title, now.release_group_title),
        ),
    )


def _artist(
    current: CurrentTags, then: MusicBrainzFacts, now: MusicBrainzFacts
) -> FieldChange | None:
    return _changed_text(
        "artist",
        current.artist,
        ((then.artist_display, now.artist_display), (then.artist, now.artist)),
    )


def _precision(value: str) -> int | None:
    clean = value.strip()
    for length in _PRECISIONS:
        if len(clean) == length and clean[:4].isdigit():
            return length
    return None


def _date(
    current: CurrentTags, then: MusicBrainzFacts, now: MusicBrainzFacts
) -> FieldChange | None:
    if not now.release_listed or not current.date:
        return None
    precision = _precision(current.date)
    if precision is None:
        return None
    written = current.date.strip()
    for then_value, now_value in (
        (then.first_release_date, now.first_release_date),
        (then.release_date, now.release_date),
    ):
        if not then_value or len(then_value) < precision or then_value[:precision] != written:
            continue
        if not now_value or not now_value[:4].isdigit():
            return None
        proposed = now_value[:precision] if len(now_value) >= precision else now_value
        if proposed == written:
            return None
        return FieldChange("date", written, then_value[:precision], proposed)
    return None


def compare(
    current: CurrentTags,
    then: MusicBrainzFacts,
    now: MusicBrainzFacts,
    offered: Mapping[str, str] | None = None,
    own_fields: frozenset[str] = frozenset(),
) -> Comparison:
    """The fields MusicBrainz changed since ``then`` that the file still carries as they were
    (see the module), less the values ``offered`` before and the ``own_fields`` the reviewer's
    own decision supplied (never proposed over, not even a correction of capitals)."""

    before = offered or {}
    found = tuple(
        change
        for change in (
            _changed_text("title", current.title, ((then.title, now.title),)),
            _artist(current, then, now),
            _album(current, then, now),
            _date(current, then, now),
        )
        if change is not None and change.field not in own_fields
    )
    again = tuple(change for change in found if spaced(before.get(change.field)) == change.proposed)
    return Comparison(
        changes=tuple(change for change in found if change not in again),
        offered_before=again,
        open_fields=frozenset(change.field for change in found),
    )


def changes(
    current: CurrentTags, then: MusicBrainzFacts, now: MusicBrainzFacts
) -> tuple[FieldChange, ...]:
    """The fields MusicBrainz changed since the match that the file still carries as they were;
    empty when nothing changed."""

    return compare(current, then, now).changes


__all__ = [
    "AGE_DAYS",
    "FIELDS",
    "FIELD_NAMES",
    "RECHECK_MARKER",
    "RECHECK_PROVIDER",
    "RECHECK_REASON",
    "Comparison",
    "CurrentTags",
    "FieldChange",
    "MusicBrainzFacts",
    "RecheckAge",
    "RecheckField",
    "changes",
    "compare",
    "folded",
    "minimum_age",
    "spaced",
]
