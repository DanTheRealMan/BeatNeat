"""The MusicBrainz release identity a written file carries: the rules (0.7.50), no I/O.

Taggers such as MusicBrainz Picard write the release a file came from into the file:
the release ("MusicBrainz Album Id"), its release group, the release track, the album artist,
the disc id and companions such as the release type, status, country, barcode and catalog
number. They are *release-scoped*: they describe one release. The recording id (and AcoustID)
describe the recording and the artist ids the credited artists.

Until 0.7.50 no metadata write managed them, so a track moved from a Various Artists compilation
to the artist's original album kept the compilation's release, which Plex's agent, Picard and
the 0.7.44 keep-separate rules (release groups) trust. Every write that sets the album identity
now plans them with :func:`plan_release_identity`:

* the approved candidate carries a MusicBrainz release context and the written album is that
  release (the approval did not keep the current album): the context's identifiers are written;
  release-scoped identifiers it does not know are removed when the release changes;
* the album changes (title, or album-artist identity) without a MusicBrainz release context:
  every release-scoped identifier is removed; the recording id is kept;
* the album does not change: release-scoped identifiers are left alone, unless the context names
  the release the file already carries (missing ones are then filled in).

Artist ids are kept only while the artist credit is unchanged (or set from the context when the
written artist is the context's credit); album-artist ids likewise for the album artist.

The values a write manages are :class:`MusicBrainzTags` (``None``: not managed, the file keeps
what it has; a tuple: exactly these values, ``()`` removes the field). What a file carries is
:class:`MusicBrainzIdentifiers`. Reading and writing them per container lives in
``audio/release_identity``.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, fields
from typing import Any, Final, Literal, cast

from beatneat.domain.artist_names import artist_spelling_key

# Every identifier and companion a write may manage, in a stable order.
FIELDS: Final[tuple[str, ...]] = (
    "album_id",
    "release_group_id",
    "release_track_id",
    "album_artist_ids",
    "artist_ids",
    "recording_id",
    "disc_id",
    "album_type",
    "album_status",
    "release_country",
    "barcode",
    "catalog_number",
    "asin",
)
# Identifiers that describe one release (the album a file is on). The album-artist ids are
# release-scoped too, but follow the album artist (see ``plan_release_identity``).
RELEASE_SCOPED: Final[frozenset[str]] = frozenset(
    {
        "album_id",
        "release_group_id",
        "release_track_id",
        "album_artist_ids",
        "disc_id",
        "album_type",
        "album_status",
        "release_country",
        "barcode",
        "catalog_number",
        "asin",
    }
)
# Release-scoped fields that describe the edition only (never known from research): removed
# when the release changes.
EDITION_FIELDS: Final[tuple[str, ...]] = (
    "release_track_id",
    "disc_id",
    "barcode",
    "catalog_number",
    "asin",
)
UUID_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "album_id",
        "release_group_id",
        "release_track_id",
        "album_artist_ids",
        "artist_ids",
        "recording_id",
    }
)
# Fields whose values are split on "/", ";" and NUL (Picard's multi-value separators).
MULTI_VALUED: Final[frozenset[str]] = frozenset({"album_artist_ids", "artist_ids", "album_type"})
FIELD_LABELS: Final[dict[str, str]] = {
    "album_id": "MusicBrainz release (album) id",
    "release_group_id": "MusicBrainz release group id",
    "release_track_id": "MusicBrainz release track id",
    "album_artist_ids": "MusicBrainz album artist id(s)",
    "artist_ids": "MusicBrainz artist id(s)",
    "recording_id": "MusicBrainz recording (track) id",
    "disc_id": "MusicBrainz disc id",
    "album_type": "MusicBrainz release type",
    "album_status": "MusicBrainz release status",
    "release_country": "MusicBrainz release country",
    "barcode": "Barcode",
    "catalog_number": "Catalog number",
    "asin": "Amazon ASIN",
}
# MusicBrainz's special purpose artist "Various Artists".
VARIOUS_ARTISTS_ID: Final = "89ad4ac3-39f7-470e-963a-56509c546377"
_VARIOUS_ARTISTS_KEY: Final = artist_spelling_key("Various Artists")

_UUID: Final = re.compile(r"\A[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z")
_SPLIT: Final = re.compile(r"[;/\x00]")
_TYPE_TOKEN: Final = re.compile(r"\A[a-z][a-z0-9 -]{0,39}\Z")
_COUNTRY: Final = re.compile(r"\A[A-Z]{2,3}\Z")
_MAX_TEXT: Final = 200
_MAX_VALUES: Final = 32

type PlanRule = Literal[
    "release_context",
    "same_release",
    "album_changed",
    "album_unchanged",
    "not_managed",
]


def canonical_uuid(value: object) -> str | None:
    """A lowercase MusicBrainz UUID, or ``None`` for anything else."""

    if not isinstance(value, str):
        return None
    candidate = value.strip().casefold()
    return candidate if _UUID.match(candidate) else None


def normalize_values(field: str, values: Iterable[object]) -> tuple[str, ...]:
    """The values of one field as a file or a provider spells them, normalized for comparing.

    UUID fields keep lowercase UUIDs only; release types are lowercase tokens; the country is
    uppercase; every other text is stripped. Multi-valued fields (and every UUID field, whose
    values never contain the separators) are split on "/", ";" and NUL. Order is kept and
    duplicates dropped.
    """

    if field not in FIELDS:
        raise ValueError(f"Unknown MusicBrainz field: {field}")
    split = field in MULTI_VALUED or field in UUID_FIELDS
    found: list[str] = []
    for value in values:
        if value is None:
            continue
        text = value.decode("utf-8", "replace") if isinstance(value, bytes) else str(value)
        parts = _SPLIT.split(text) if split else text.split("\x00")
        for part in parts:
            clean = part.strip()
            if not clean:
                continue
            if field in UUID_FIELDS:
                uuid = canonical_uuid(clean)
                if uuid is None:
                    continue
                clean = uuid
            elif field in {"album_type", "album_status"}:
                clean = clean.casefold()
            elif field == "release_country":
                clean = clean.upper()
            if clean not in found:
                found.append(clean)
    return tuple(found)


@dataclass(frozen=True, slots=True)
class MusicBrainzIdentifiers:
    """Every MusicBrainz identifier and release companion one file carries (``()``: none)."""

    album_id: tuple[str, ...] = ()
    release_group_id: tuple[str, ...] = ()
    release_track_id: tuple[str, ...] = ()
    album_artist_ids: tuple[str, ...] = ()
    artist_ids: tuple[str, ...] = ()
    recording_id: tuple[str, ...] = ()
    disc_id: tuple[str, ...] = ()
    album_type: tuple[str, ...] = ()
    album_status: tuple[str, ...] = ()
    release_country: tuple[str, ...] = ()
    barcode: tuple[str, ...] = ()
    catalog_number: tuple[str, ...] = ()
    asin: tuple[str, ...] = ()

    @classmethod
    def from_values(cls, values: Mapping[str, Iterable[object]]) -> MusicBrainzIdentifiers:
        return cls(**{name: normalize_values(name, values.get(name, ())) for name in FIELDS})

    def value(self, field: str) -> tuple[str, ...]:
        return tuple(getattr(self, field))

    @property
    def first_album_id(self) -> str | None:
        return self.album_id[0] if self.album_id else None

    @property
    def first_release_group_id(self) -> str | None:
        return self.release_group_id[0] if self.release_group_id else None

    def has_release_scoped(self) -> bool:
        return any(self.value(name) for name in RELEASE_SCOPED)

    def is_empty(self) -> bool:
        return not any(self.value(name) for name in FIELDS)

    def document(self) -> dict[str, list[str]]:
        """The fields the file carries (empty fields left out)."""

        return {name: list(self.value(name)) for name in FIELDS if self.value(name)}


@dataclass(frozen=True, slots=True)
class MusicBrainzTags:
    """The MusicBrainz identifiers one write manages (0.7.50).

    ``None`` leaves a field as the file has it; a tuple is exactly what the written file
    carries afterwards (``()`` removes every value and every tagger alias of the field). The
    metadata transaction writes and verifies only the managed fields.
    """

    album_id: tuple[str, ...] | None = None
    release_group_id: tuple[str, ...] | None = None
    release_track_id: tuple[str, ...] | None = None
    album_artist_ids: tuple[str, ...] | None = None
    artist_ids: tuple[str, ...] | None = None
    recording_id: tuple[str, ...] | None = None
    disc_id: tuple[str, ...] | None = None
    album_type: tuple[str, ...] | None = None
    album_status: tuple[str, ...] | None = None
    release_country: tuple[str, ...] | None = None
    barcode: tuple[str, ...] | None = None
    catalog_number: tuple[str, ...] | None = None
    asin: tuple[str, ...] | None = None

    def __post_init__(self) -> None:
        for name in FIELDS:
            values = getattr(self, name)
            if values is None:
                continue
            if not isinstance(values, tuple) or len(values) > _MAX_VALUES:
                raise ValueError(f"MusicBrainz {name} must be a bounded tuple or None.")
            if name not in MULTI_VALUED and len(values) > 1:
                raise ValueError(f"MusicBrainz {name} takes at most one value.")
            for value in values:
                if not isinstance(value, str) or not _valid_value(name, value):
                    raise ValueError(f"MusicBrainz {name} has an invalid value: {value!r}")
            if len(set(values)) != len(values):
                raise ValueError(f"MusicBrainz {name} repeats a value.")
        if not self.managed_fields():
            raise ValueError("MusicBrainzTags must manage at least one field.")

    def value(self, field: str) -> tuple[str, ...] | None:
        return cast("tuple[str, ...] | None", getattr(self, field))

    def managed_fields(self) -> tuple[str, ...]:
        return tuple(name for name in FIELDS if getattr(self, name) is not None)

    def document(self) -> dict[str, list[str]]:
        """The managed fields only, as the manifest stores them."""

        return {name: list(values) for name in FIELDS if (values := self.value(name)) is not None}

    @classmethod
    def from_document(cls, document: object) -> MusicBrainzTags:
        """Rebuild from :meth:`document` (exact keys and lists of text only)."""

        if not isinstance(document, dict) or not document or not set(document) <= set(FIELDS):
            raise ValueError("Invalid MusicBrainz managed-values document.")
        values: dict[str, tuple[str, ...]] = {}
        for name, items in document.items():
            if not isinstance(items, list) or any(not isinstance(item, str) for item in items):
                raise ValueError("Invalid MusicBrainz managed-values document.")
            values[name] = tuple(items)
        return cls(**values)

    @classmethod
    def from_changes(cls, changes: Mapping[str, tuple[str, ...]]) -> MusicBrainzTags | None:
        """The managed values of a plan (``None`` when nothing is managed)."""

        if not changes:
            return None
        return cls(**{name: tuple(values) for name, values in changes.items()})

    def applied_to(self, current: MusicBrainzIdentifiers) -> MusicBrainzIdentifiers:
        """What the file carries after this write."""

        return MusicBrainzIdentifiers(
            **{
                name: current.value(name) if (values := self.value(name)) is None else values
                for name in FIELDS
            }
        )

    def matches(self, actual: MusicBrainzIdentifiers) -> bool:
        """Whether a file carries exactly the managed values (the staged-copy verification)."""

        return all(actual.value(name) == self.value(name) for name in self.managed_fields())

    def changes(self, current: MusicBrainzIdentifiers) -> list[dict[str, Any]]:
        """Each managed field whose value changes: ``field``, ``label``, ``from``, ``to``."""

        return [
            {
                "field": name,
                "label": FIELD_LABELS[name],
                "from": list(current.value(name)),
                "to": list(values),
                "action": "remove" if not values else "set",
            }
            for name in FIELDS
            if (values := self.value(name)) is not None and values != current.value(name)
        ]


def _valid_value(field: str, value: str) -> bool:
    if not value or value != value.strip() or "\x00" in value or len(value) > _MAX_TEXT:
        return False
    if field in UUID_FIELDS:
        return _UUID.match(value) is not None
    if field == "album_type":
        return _TYPE_TOKEN.match(value) is not None
    if field == "album_status":
        return _TYPE_TOKEN.match(value) is not None
    if field == "release_country":
        return _COUNTRY.match(value) is not None
    return True


@dataclass(frozen=True, slots=True)
class ReleaseContext:
    """The MusicBrainz release an approved candidate came from, as its evidence names it.

    ``artist_ids`` are the recording's credited artists (in credit order) and
    ``artist_names`` their credited and canonical names (to tell whether the written artist is
    that credit); ``album_artist_ids`` the release's artist only when the evidence proves it.
    ``album_type``, ``album_status`` and ``release_country`` come from the recording's release
    entry for exactly this release.
    """

    release_id: str | None
    release_group_id: str | None
    recording_id: str | None = None
    artist_ids: tuple[str, ...] = ()
    artist_names: tuple[str, ...] = ()
    album_artist_ids: tuple[str, ...] = ()
    album_type: tuple[str, ...] = ()
    album_status: str | None = None
    release_country: str | None = None
    release_title: str | None = None
    release_group_title: str | None = None
    candidate_provider: str | None = None
    candidate_id: str | None = None

    @property
    def has_release(self) -> bool:
        return self.release_id is not None or self.release_group_id is not None

    def document(self) -> dict[str, Any]:
        return {
            "release_id": self.release_id,
            "release_group_id": self.release_group_id,
            "recording_id": self.recording_id,
            "artist_ids": list(self.artist_ids),
            "album_artist_ids": list(self.album_artist_ids),
            "album_type": list(self.album_type),
            "album_status": self.album_status,
            "release_country": self.release_country,
            "release_title": self.release_title,
            "release_group_title": self.release_group_title,
            "candidate_provider": self.candidate_provider,
            "candidate_id": self.candidate_id,
        }


@dataclass(frozen=True, slots=True)
class ReleaseIdentityPlan:
    """What one write does to the file's MusicBrainz identifiers, and why."""

    rule: PlanRule
    tags: MusicBrainzTags | None
    reason: str
    current: MusicBrainzIdentifiers
    context: ReleaseContext | None = None

    @property
    def expected(self) -> MusicBrainzIdentifiers:
        return self.current if self.tags is None else self.tags.applied_to(self.current)

    def document(self) -> dict[str, Any]:
        return {
            "rule": self.rule,
            "reason": self.reason,
            "current": self.current.document(),
            "written": self.expected.document(),
            "changes": [] if self.tags is None else self.tags.changes(self.current),
            "managed": None if self.tags is None else self.tags.document(),
            "release_context": None if self.context is None else self.context.document(),
        }


def plan_release_identity(
    current: MusicBrainzIdentifiers,
    *,
    context: ReleaseContext | None,
    album_from_context: bool,
    album_changed: bool,
    artist_changed: bool | None,
    album_artist_changed: bool | None,
    written_artist_matches_context: bool = False,
    written_album_artist: str | None = None,
) -> ReleaseIdentityPlan:
    """Plan the MusicBrainz identifiers of one write.

    ``album_from_context``: the approved candidate carries a MusicBrainz release context
    (``context.has_release``) and the written album is that release, i.e. the approval did
    not keep the current album. ``album_changed``: the written album title, or the album
    artist's identity, differs from the file's. ``artist_changed`` / ``album_artist_changed``:
    whether the written credit's identity differs from the file's (``None``: unknown, e.g. for
    an audit of an earlier write, which then keeps the ids unless the context proves them).
    ``written_artist_matches_context``: the written artist is the context recording's credit,
    so its artist ids are the written artist's. ``written_album_artist``: the album artist the
    write leaves; the Various Artists id of a former compilation is stale unless it is "Various
    Artists" too.

    The plan manages a field only when its value changes (``tags`` is ``None`` when nothing
    changes); the manifest of a write that changes nothing keeps its pre-0.7.50 identity.
    """

    desired: dict[str, tuple[str, ...]] = {}
    various = artist_spelling_key(written_album_artist) == _VARIOUS_ARTISTS_KEY
    if context is not None and context.has_release and album_from_context:
        same_release = _same_release(current, context)
        release_changed = not same_release
        if context.release_id is not None:
            desired["album_id"] = (context.release_id,)
        elif release_changed and current.album_id:
            # A release group alone: the file's release is no edition of it (or unknown).
            desired["album_id"] = ()
        if context.release_group_id is not None:
            desired["release_group_id"] = (context.release_group_id,)
        elif release_changed and current.release_group_id:
            desired["release_group_id"] = ()
        if context.recording_id is not None:
            desired["recording_id"] = (context.recording_id,)
        for name in EDITION_FIELDS:
            if release_changed:
                desired[name] = ()
        for name, known in (
            ("album_type", context.album_type),
            ("album_status", (context.album_status,) if context.album_status else ()),
            ("release_country", (context.release_country,) if context.release_country else ()),
        ):
            if known:
                desired[name] = tuple(known)
            elif release_changed:
                desired[name] = ()
        if context.album_artist_ids:
            desired["album_artist_ids"] = context.album_artist_ids
        elif release_changed and _album_artist_ids_stale(
            current, album_artist_changed, written_various=various
        ):
            desired["album_artist_ids"] = ()
        _plan_artist_ids(desired, current, context, artist_changed, written_artist_matches_context)
        rule: PlanRule = "same_release" if same_release else "release_context"
        reason = (
            "The approved candidate's MusicBrainz release is the release this file already "
            "carries; missing identifiers are filled in."
            if same_release
            else "The written album is the approved candidate's MusicBrainz release: its "
            "identifiers are written and identifiers of the file's former release are removed."
        )
    elif album_changed:
        for name in RELEASE_SCOPED - {"album_artist_ids"}:
            desired[name] = ()
        if _album_artist_ids_stale(current, album_artist_changed, written_various=various):
            desired["album_artist_ids"] = ()
        _plan_artist_ids(desired, current, None, artist_changed, False)
        if context is not None and context.recording_id is not None:
            desired["recording_id"] = (context.recording_id,)
        rule = "album_changed"
        reason = (
            "The album changes and no MusicBrainz release backs the written album: the "
            "identifiers of the file's former release are removed (the recording id is kept)."
        )
    else:
        if (
            context is not None
            and context.has_release
            and _same_release(current, context)
            and context.release_id is not None
        ):
            for name, known in (
                ("release_group_id", _optional(context.release_group_id)),
                ("album_type", context.album_type),
                ("album_status", _optional(context.album_status)),
                ("release_country", _optional(context.release_country)),
                ("album_artist_ids", context.album_artist_ids),
            ):
                if known and not current.value(name):
                    desired[name] = tuple(known)
        if context is not None and context.recording_id is not None:
            desired["recording_id"] = (context.recording_id,)
        _plan_artist_ids(desired, current, context, artist_changed, written_artist_matches_context)
        rule = "album_unchanged"
        reason = "The album does not change: the release identifiers are left as the file has them."
    changes: dict[str, tuple[str, ...]] = {}
    for name, values in desired.items():
        # A value research stored that a tag cannot hold exactly is unknown, not written.
        clean = tuple(value for value in dict.fromkeys(values) if _valid_value(name, value))
        if name not in MULTI_VALUED:
            clean = clean[:1]
        if values and not clean:
            continue
        if current.value(name) != clean:
            changes[name] = clean
    return ReleaseIdentityPlan(
        rule=rule,
        tags=MusicBrainzTags.from_changes(changes),
        reason=reason,
        current=current,
        context=context,
    )


def _optional(value: str | None) -> tuple[str, ...]:
    return () if value is None else (value,)


def _same_release(current: MusicBrainzIdentifiers, context: ReleaseContext) -> bool:
    if context.release_id is not None:
        return current.album_id == (context.release_id,)
    return context.release_group_id is not None and current.release_group_id == (
        context.release_group_id,
    )


def _album_artist_ids_stale(
    current: MusicBrainzIdentifiers, changed: bool | None, *, written_various: bool
) -> bool:
    """The album-artist ids of a former release no longer describe the album artist.

    The Various Artists id of a former compilation is stale once the album artist is not
    "Various Artists"; any other id is stale when the album artist's identity changed
    (``None``, unknown for an audit of an earlier write: kept).
    """

    if not current.album_artist_ids:
        return False
    if VARIOUS_ARTISTS_ID in current.album_artist_ids and not written_various:
        return True
    return bool(changed)


def _plan_artist_ids(
    desired: dict[str, tuple[str, ...]],
    current: MusicBrainzIdentifiers,
    context: ReleaseContext | None,
    artist_changed: bool | None,
    written_artist_matches_context: bool,
) -> None:
    if context is not None and context.artist_ids and written_artist_matches_context:
        desired["artist_ids"] = context.artist_ids
    elif artist_changed and current.artist_ids:
        desired["artist_ids"] = ()


def album_artist_ids_from_credit(
    context_artist_ids: tuple[str, ...],
    context_artist_keys: Iterable[str],
    written_album_artist_key: str,
) -> tuple[str, ...]:
    """The album-artist ids the evidence proves: a single-artist credit that is the album artist.

    The release's own artist credit is not part of the research evidence. When the recording
    has exactly one credited artist and the written album artist is that artist (by spelling
    identity of the credited or canonical name), the album artist id is that artist's id.
    """

    if len(context_artist_ids) != 1 or not written_album_artist_key:
        return ()
    return context_artist_ids if written_album_artist_key in set(context_artist_keys) else ()


def field_names() -> tuple[str, ...]:
    return tuple(field.name for field in fields(MusicBrainzTags))


__all__ = [
    "EDITION_FIELDS",
    "FIELDS",
    "FIELD_LABELS",
    "MULTI_VALUED",
    "RELEASE_SCOPED",
    "UUID_FIELDS",
    "VARIOUS_ARTISTS_ID",
    "MusicBrainzIdentifiers",
    "MusicBrainzTags",
    "PlanRule",
    "ReleaseContext",
    "ReleaseIdentityPlan",
    "album_artist_ids_from_credit",
    "canonical_uuid",
    "field_names",
    "normalize_values",
    "plan_release_identity",
]
