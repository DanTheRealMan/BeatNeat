"""Plex artist items whose title or contents disagree with the tags (0.7.62): pure rules.

Plex groups tracks under artist items by their album-artist tag, and its online music agent can
then rename an item (the agent's "JA<U+0178>-Z" for files tagged "Jay<U+2010>Z") or file tracks
of another act under it ("Dan O'Day" holding Alan O'Day's "Undercover Angel"). The tool reported
these (``plex_artist_mismatch``) without repairing them. These rules classify one Plex artist
item from the identities of its tracks' files (the artist-name authority, 0.7.46: its canonical
spelling, user overrides first) and plan the least destructive Plex-side repair.

How the title relates to the identity of a group of tracks (:func:`title_relation`, strongest
first): ``exact`` (the canonical spelling); ``spelling`` (look-alikes, case, typography, "The",
"&", spacing: "alt-J" for "alt<U+2010>J", which Plex's ASCII reparenting route creates);
``inverted`` (the title is the tags' name as "Last, First": "Simpson, Jessica"); ``diacritics``
(the same letters: "JA<U+0178>-Z"); ``tag_spelling`` (exactly one of the tags' own spellings that is
not a spelling of the identity, a featured album-artist credit: Plex mirrors the tags);
``featured`` (a featured, "with" or accompaniment credit of the identity: "Perry Como with ...");
``alias`` (the local MusicBrainz alias graph names both as one artist); ``joint`` (the title and
the tracks' credit share an act: "Lil Peep" for "Lil Peep & XXXTENTACION", "Neil Young" in "Neil
Young & Crazy Horse", "Lloyd Price & His Band" and "Lloyd Price And His Orchestra"); ``partial``
(one name contains the other: "Ella Mai" in a damaged "[muzmo.ru] Ella Mai" tag, "Molly" in "Molly
McGuire"); ``tags_inverted`` (the tags write the title's name as "Last, First"); else ``none``
(another act).

Classes:

- ``ok``: one identity, title ``exact`` or ``tag_spelling`` (a featured album-artist tag is the
  tag unification's work, ``library.artist_names.unify``);
- ``title_differs``: one identity and a title related to it. Repair: set the canonical spelling
  (and sort title), locked so the agent keeps it; the agent match stays (the same act); when
  another item already holds the identity, re-file the tracks there instead. Not repaired here:
  ``alias``, ``partial``, ``tags_inverted`` and a diacritics title that is the act's MusicBrainz
  name (the tags are what differs: the artist-name review list), and ``joint`` (setting
  ``plex_artist_repair_joint_credits``);
- ``unrelated``: one identity the title does not name. Repair: re-file the tracks into the item
  that holds the identity, else remove the contradicting agent match (setting) and set the
  canonical spelling, locked;
- ``mixed``: several identities. Repair: re-file (by their tags) the tracks of identities the
  title does not name; tracks of an alias, a joint or partial credit or another credit of the
  title's act are left; then, when the title is another spelling of the home identity, set its
  canonical spelling;
- ``duplicate_items``: two or more items are named (``exact``, ``spelling``, ``inverted``,
  ``diacritics``) for one identity; they need a merge (0.7.63: ``plex.artists.merge``,
  ``domain/plex_artist_merge``; ``library.artist_names.unify`` merges the duplicates of the
  identities it writes); never renamed by a repair;
- ``unknown_tracks``: no track is a known inventory file; ``empty``: Plex lists no track.

An item named "Various Artists" (or "Unknown Artist") is never renamed or unmatched: tracks Plex
files in the Various Artists container against their tags are the misfiled-track lane's
(``plex.misfiled.list``, ``plex.sync``); only an item so named that holds no Various Artists track
at all (a stray one-track item next to the real container) has its tracks re-filed by their tags.
Nothing here reads or writes; ``application/plex_artist_audit`` and
``automation/plex_artist_repair_operations`` do.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, Literal, Protocol

from beatneat.domain.artist_names import (
    agent_artist_guid,
    artist_spelling_key,
    clean_spelling,
    has_lookalikes,
    loose_spelling_key,
    majority_spelling,
    repair_lookalikes,
    split_accompaniment,
    split_featured_credit,
)
from beatneat.domain.spelling_splits import is_billing_form

ItemClass = Literal[
    "ok",
    "title_differs",
    "unrelated",
    "mixed",
    "duplicate_items",
    "unknown_tracks",
    "empty",
]
Relation = Literal[
    "exact",
    "spelling",
    "inverted",
    "diacritics",
    "tag_spelling",
    "featured",
    "alias",
    "joint",
    "partial",
    "tags_inverted",
    "billing",
    "none",
]
StepKind = Literal["unmatch", "retitle", "refile"]
JointCreditPolicy = Literal["leave", "refile"]

CLASSES: Final[tuple[ItemClass, ...]] = (
    "ok",
    "title_differs",
    "unrelated",
    "mixed",
    "duplicate_items",
    "unknown_tracks",
    "empty",
)
# The classes an audit lists by default: every item that disagrees with its tags.
ATTENTION_CLASSES: Final[tuple[ItemClass, ...]] = (
    "title_differs",
    "unrelated",
    "mixed",
    "duplicate_items",
)
RELATIONS: Final[tuple[Relation, ...]] = (
    "exact",
    "spelling",
    "inverted",
    "diacritics",
    "tag_spelling",
    "featured",
    "alias",
    "joint",
    "partial",
    "tags_inverted",
    # 0.7.95 (ruling cg): the tags bill the act by a shorter name than the item's
    # title ("Nilsson" / "Harry Nilsson"), the release's own billing: under
    # artist_name_release_billing = release_credit the item is ok as it is.
    "billing",
    "none",
)
JOINT_CREDIT_POLICIES: Final[tuple[JointCreditPolicy, ...]] = ("leave", "refile")
# The order in which a relation names an identity more strongly (lower is stronger).
_STRENGTH: Final[Mapping[Relation, int]] = {name: index for index, name in enumerate(RELATIONS)}
# Relations under which the title names the identity itself (another spelling of it).
NAMING_RELATIONS: Final = frozenset({"exact", "spelling", "inverted", "diacritics"})
# Relations a repair may rename an item for (another spelling or credit of the same act).
_RETITLE_RELATIONS: Final = frozenset({"spelling", "inverted", "diacritics", "featured"})
# Relations that make the tags, not Plex, what differs.
_TAG_LANE_RELATIONS: Final[Mapping[str, str]] = {
    "alias": "title_is_alias",
    "partial": "partial_name",
    "tags_inverted": "tags_inverted_name",
}
# A partial name needs this many letters or digits on both sides ("Ella Mai" in "[muzmo.ru]
# Ella Mai", "Molly" in "Molly McGuire").
_PARTIAL_MINIMUM: Final = 4

GENERIC_ARTIST_NAMES: Final = frozenset(
    {
        "various artists",
        "various artist",
        "various",
        "va",
        "v.a.",
        "v/a",
        "unknown artist",
        "unknown",
        "[unknown artist]",
        "<unknown>",
        "multiple artists",
        "(multiple artists)",
        "vários artistas",
        "varios artistas",
        "artistes variés",
        "verschiedene interpreten",
        "aa.vv.",
        "assorted",
        "assorted artists",
    }
)
VARIOUS_ARTISTS_KEY: Final = "variousartists"
MAX_REPAIR_ITEMS: Final = 256

CLASS_MESSAGES: Final[Mapping[str, str]] = {
    "ok": "The title is the canonical spelling of its tracks' artist (or their own tag).",
    "title_differs": (
        "Every track belongs to one artist, and the title is another spelling or credit of it "
        "(often the online agent's styling or Plex's ASCII punctuation)."
    ),
    "unrelated": "Every track belongs to one artist the title does not name (another act).",
    "mixed": "Tracks of several artists share the item.",
    "duplicate_items": (
        "Two or more Plex items are named for this artist; they need a merge "
        "(plex.artists.merge, or library.artist_names.unify for the artists it writes)."
    ),
    "unknown_tracks": (
        "No track of the item is a file of the library inventory; nothing to compare."
    ),
    "empty": "Plex lists no track under the item.",
}

BLOCKER_MESSAGES: Final[Mapping[str, str]] = {
    "nothing_to_repair": "The item agrees with its tracks' tags.",
    "no_inventory_tracks": (
        "No track of the item is an inventory file; scan the library, then audit again."
    ),
    "duplicate_items": (
        "Several Plex items are named for this artist; merge them first (plex.artists.merge, "
        "or library.artist_names.unify for the artists it writes)."
    ),
    "various_artists_container": (
        "Various Artists (or Unknown Artist) is never renamed or unmatched; tracks Plex "
        "files in the Various Artists container against their tags appear in the list of "
        "misfiled tracks. Plex synchronization re-files them (a stray Various Artists "
        "item holding no Various Artists track is re-filed here)."
    ),
    "generic_tags": (
        "The tracks' album artist is a generic credit ('Unknown', '(Multiple Artists)'); set "
        "their tags first."
    ),
    "title_is_alias": (
        "The title is a MusicBrainz alias of the tracks' artist: Plex names the act as "
        "the agent does, and the tags use another name. Unify the tags from the "
        "artist-name review list or set an artist-name override."
    ),
    "partial_name": (
        "One name contains the other ('Ella Mai' in '[muzmo.ru] Ella Mai', 'Benny Goodman' in "
        "'The Benny Goodman Sextet'): one of them is a variant or a damaged tag. Review the tags "
        "(the artist-name review list) or set an artist-name override."
    ),
    "tags_inverted_name": (
        "The tags write the title's name as 'Last, First'; Plex's title is the name in order. "
        "Correct the tags (the artist-name review list) instead."
    ),
    "title_is_musicbrainz_name": (
        "The title differs from the tags only in diacritics and is the act's MusicBrainz name: "
        "the tags lack the diacritics. Unify the tags from the artist-name review list."
    ),
    "joint_credit": (
        "The title and the tracks' credit share an act through a joint credit ('&', "
        "'and', ',', '/'): Plex files a collaboration under one of its acts. The "
        "collaboration keeps its current credit. Edit the tags to change it."
    ),
    "identity_needs_decision": (
        "The artist-name authority has no canonical spelling for these tracks' artist (several "
        "Plex matches, or MusicBrainz names it differently); set an override first."
    ),
    "unknown_tracks_present": (
        "Plex lists tracks under the item that are not inventory files; renaming or unmatching "
        "the item would also rename them. Scan the library, then audit again."
    ),
    "title_locked": (
        "Plex's title of this item is locked (edited in Plex Web); the repair never overwrites "
        "a lock it did not set. Unlock it in Plex Web or set an artist-name override."
    ),
    "no_home_identity": (
        "The title names none (or several) of the artists whose tracks the item holds; "
        "re-file the tracks with Plex synchronization or set the tags."
    ),
    "foreign_tracks_are_aliases": (
        "The other tracks are credited to aliases, joint credits or other credits of the "
        "title's act; unify their tags from the artist-name review list instead."
    ),
    "refile_disabled": ("Re-filing tracks by their tags is off."),
    "album_missing": (
        "A track to re-file has no album tag; Plex re-files a track by album artist and album "
        "together."
    ),
    "canonical_has_lookalike": "A look-alike stand-in is never a canonical spelling.",
}


@dataclass(frozen=True, slots=True)
class RepairSettings:
    """The settings a repair plan follows (``plex_artist_repair_*``)."""

    lock_titles: bool = True
    unmatch_contradicting: bool = True
    refile_tracks: bool = True
    joint_credits: JointCreditPolicy = "leave"
    # 0.7.95 (ruling cg): artist_name_release_billing = release_credit (an item whose
    # tracks bill its act by a shorter name is ok).
    release_billing: bool = True

    def document(self) -> dict[str, object]:
        return {
            "plex_artist_repair_lock_titles": self.lock_titles,
            "plex_artist_repair_unmatch_contradicting": self.unmatch_contradicting,
            "plex_artist_repair_refile_tracks": self.refile_tracks,
            "plex_artist_repair_joint_credits": self.joint_credits,
            "artist_name_release_billing": (
                "release_credit" if self.release_billing else "plex_name"
            ),
        }


@dataclass(frozen=True, slots=True)
class IdentityRef:
    """One artist identity as the authority knows it (``key``: its spelling key)."""

    key: str
    canonical: str | None
    source: str | None = None
    status: str = "ok"
    musicbrainz_name: str | None = None
    musicbrainz_id: str | None = None
    generic: bool = False
    # 0.7.63: the identity's own Plex agent match (the authority's), for a merge's primary.
    plex_guid: str | None = None
    # 0.7.68: every MusicBrainz artist the identity's files map to (research evidence and the
    # authority's own id); more than one: the files may be two acts.
    musicbrainz_ids: tuple[str, ...] = ()

    def document(self) -> dict[str, Any]:
        return {
            "identity_id": f"k:{self.key}",
            "key": self.key,
            "canonical": self.canonical,
            "canonical_source": self.source,
            "status": self.status,
            "musicbrainz_name": self.musicbrainz_name,
            "generic": self.generic,
        }


@dataclass(frozen=True, slots=True)
class TrackFact:
    """One Plex track of an item and what its file's tags say.

    ``value`` is the album artist Plex should file the track under (the album-artist tag, or the
    track artist for a generic one, as ``plex.sync`` does; "Various Artists" for a song whose
    original release is a compilation). ``identity`` is ``None`` for a track the inventory does
    not know (``unknown_reason``).
    """

    rating_key: str
    path: str | None
    identity: str | None
    value: str | None
    album: str | None = None
    date: str | None = None
    album_rating_key: str | None = None
    unknown_reason: str | None = None
    artist_ids: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class IdentityGroup:
    """The tracks of one identity within an item, and how the title relates to it."""

    identity: IdentityRef
    tracks: tuple[TrackFact, ...]
    relation: Relation
    spellings: Mapping[str, int]

    @property
    def count(self) -> int:
        return len(self.tracks)

    def document(self, *, include_tracks: bool = False) -> dict[str, Any]:
        document: dict[str, Any] = {
            **self.identity.document(),
            "relation": self.relation,
            "track_count": self.count,
            "tag_spellings": [
                {"value": value, "tracks": count}
                for value, count in sorted(self.spellings.items(), key=lambda kv: (-kv[1], kv[0]))
            ],
            "paths": [track.path for track in self.tracks[:5] if track.path],
        }
        if include_tracks:
            document["track_rating_keys"] = sorted(
                (track.rating_key for track in self.tracks), key=rating_key_order
            )
        return document


@dataclass(frozen=True, slots=True)
class ItemFacts:
    """One Plex artist item: its title, agent guid and its tracks' facts."""

    rating_key: str
    title: str
    guid: str | None
    tracks: tuple[TrackFact, ...]
    album_count: int | None = None
    title_artist_ids: frozenset[str] = frozenset()

    @property
    def agent_guid(self) -> str | None:
        return agent_artist_guid(self.guid)

    @property
    def generic(self) -> bool:
        return is_generic_artist(self.title)


@dataclass(frozen=True, slots=True)
class Classification:
    """The class of one item, its identity groups, home identity and foreign groups."""

    item_class: ItemClass
    groups: tuple[IdentityGroup, ...]
    home: IdentityGroup | None
    foreign: tuple[IdentityGroup, ...]
    unknown: tuple[TrackFact, ...]
    reason: str

    @property
    def single(self) -> IdentityGroup | None:
        return self.groups[0] if len(self.groups) == 1 else None


@dataclass(frozen=True, slots=True)
class RefileTrack:
    """One track a repair re-files by its tags: the album artist and album Plex is sent (Plex's
    reparenting fields, as ``plex.sync`` sends them; nothing else of the track changes)."""

    rating_key: str
    path: str | None
    album_artist: str
    album: str
    identity: str
    album_rating_key: str | None = None

    def document(self) -> dict[str, Any]:
        return {
            "rating_key": self.rating_key,
            "path": self.path,
            "album_artist": self.album_artist,
            "album": self.album,
            "identity_id": f"k:{self.identity}",
            "album_rating_key_before": self.album_rating_key,
        }


@dataclass(frozen=True, slots=True)
class RepairStep:
    """One Plex change of a repair, in order."""

    kind: StepKind
    title: str | None = None
    title_sort: str | None = None
    lock: bool = True
    tracks: tuple[RefileTrack, ...] = ()
    target_rating_keys: tuple[str, ...] = ()

    def document(self) -> dict[str, Any]:
        if self.kind == "unmatch":
            return {"kind": "unmatch"}
        if self.kind == "retitle":
            return {
                "kind": "retitle",
                "title": self.title,
                "title_sort": self.title_sort,
                "lock": self.lock,
            }
        return {
            "kind": "refile",
            "track_count": len(self.tracks),
            "tracks": [track.document() for track in self.tracks],
            "target_rating_keys": list(self.target_rating_keys),
        }


@dataclass(frozen=True, slots=True)
class RepairPlan:
    """The steps that repair one item, or why it is not repaired here."""

    steps: tuple[RepairStep, ...]
    blockers: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    skipped_tracks: tuple[dict[str, Any], ...] = ()

    @property
    def repairable(self) -> bool:
        return bool(self.steps) and not self.blockers

    def step(self, kind: StepKind) -> RepairStep | None:
        return next((step for step in self.steps if step.kind == kind), None)

    @property
    def remedy(self) -> str:
        """``retitle``, ``unmatch+retitle``, ``refile``, ``refile+retitle`` or ``none``."""

        return "+".join(step.kind for step in self.steps) if self.repairable else "none"

    def document(self) -> dict[str, Any]:
        return {
            "repairable": self.repairable,
            "remedy": self.remedy,
            "steps": [step.document() for step in self.steps],
            "blockers": [
                {"code": code, "message": BLOCKER_MESSAGES.get(code, code)}
                for code in self.blockers
            ],
            "notes": list(self.notes),
            "skipped_tracks": list(self.skipped_tracks),
        }


def rating_key_order(value: str) -> tuple[int, int | str]:
    return (0, int(value)) if value.isdigit() else (1, value)


def is_generic_artist(value: str | None) -> bool:
    """Various Artists, Unknown Artist, (Multiple Artists) and their short forms."""

    return " ".join(str(value or "").split()).casefold() in GENERIC_ARTIST_NAMES


def sort_title(title: str) -> str:
    """Plex's sort form of a title: a leading "The " moves to the end ("8th Day, The")."""

    clean = clean_spelling(title)
    if clean[:4].casefold() == "the " and len(clean) > 4:
        return f"{clean[4:]}, {clean[:3]}"
    return clean


def planned_sort_title(
    current: str | None, title: str, *, current_title: str | None = None
) -> str | None:
    """The sort title a retitle sets, ``None`` to leave it (the item already sorts by it).

    Plex can hide a sort title equal to the name. Do not invent a value or lock when
    there is no separate sort form. A stale name revealed after the edit is checked
    on read-back and can be repaired separately.
    """

    wanted = sort_title(title)
    if current is None:
        if current_title is None or wanted == title:
            return None
        current = current_title
    return None if clean_spelling(current) == wanted else wanted


def stale_sort_title(title: str, sort: str | None, previous_title: str | None) -> bool:
    """0.7.63: the item sorts by the title a retitle replaced (a 0.7.62 retitle left an absent
    sort title, which was the previous title): ``sort`` is ``previous_title`` while the
    title's own sort form differs."""

    return (
        sort is not None
        and previous_title is not None
        and clean_spelling(sort) == clean_spelling(previous_title)
        and clean_spelling(sort) != sort_title(title)
        and clean_spelling(title) != clean_spelling(previous_title)
    )


# "&", "+", "/" (and its fraction-slash look-alike), "," and ";", or a spaced "and", "x", "vs".
_JOINT_SEPARATOR: Final = re.compile(
    r"\s*(?:&|\+|/|" + chr(0x2044) + r"|,|;)\s*|\s+(?:and|x|vs\.?)\s+", re.IGNORECASE
)
_INVERSION_TAIL: Final = re.compile(
    r"\A(?P<first>.+?)(?P<tail>\s+(?:&|and|with|feat\.?|featuring|ft\.?)\s+.+)?\Z", re.I
)


def _joint_keys(value: str) -> list[str]:
    """The loose keys (no diacritics) of the acts of a joint credit ("A & B", "A, B and C",
    "A / B"); empty for a single act."""

    parts = _JOINT_SEPARATOR.split(clean_spelling(repair_lookalikes(value)))
    keys = [loose_spelling_key(part) for part in parts if part and part.strip()]
    return [key for key in keys if key] if len(keys) > 1 else []


def credited_acts(value: str) -> set[str]:
    """The loose keys of every act a credit names: the acts of a joint credit, the primary act
    and the guest of a featured credit, the leader of an accompaniment credit."""

    acts = set(_joint_keys(value))
    credit = split_featured_credit(value)
    if credit is not None:
        for name in (credit.primary, credit.guest):
            acts.update(_joint_keys(name) or [loose_spelling_key(name)])
    accompaniment = split_accompaniment(value)
    if accompaniment is not None:
        acts.add(loose_spelling_key(accompaniment[0]))
    acts.discard("")
    return acts


def uninverted(value: str) -> str | None:
    """ "Gardner, Brother Dave" -> "Brother Dave Gardner"; "Harper, Ben & The Innocent
    Criminals" -> "Ben Harper & The Innocent Criminals"; ``None`` without one comma."""

    clean = clean_spelling(value)
    if clean.count(",") != 1:
        return None
    last, rest = (part.strip() for part in clean.split(",", 1))
    if not last or not rest or rest.casefold() in {"the", "jr.", "jr", "sr.", "sr", "inc."}:
        return None
    match = _INVERSION_TAIL.match(rest)
    if match is None:
        return None
    return f"{match.group('first')} {last}{match.group('tail') or ''}"


def title_relation(
    title: str,
    identity: IdentityRef,
    tag_spellings: Iterable[str],
    *,
    title_artist_ids: frozenset[str] = frozenset(),
    identity_artist_ids: frozenset[str] = frozenset(),
    release_billing: bool = False,
) -> Relation:
    """How the item's title names one identity (the strongest relation that holds).

    0.7.95 (``release_billing``, ruling cg): every tag spelling bills the act by a shorter name
    than the title (``spelling_splits.is_billing_form``): ``billing``."""

    clean = clean_spelling(title)
    spellings = [clean_spelling(value) for value in tag_spellings]
    if (
        release_billing
        and spellings
        and all(is_billing_form(spelling, clean) for spelling in spellings)
    ):
        return "billing"
    if identity.canonical is not None and clean == clean_spelling(identity.canonical):
        return "exact"
    key = artist_spelling_key(clean)
    if key and key == identity.key:
        return "spelling"
    in_order = uninverted(clean)
    if in_order is not None and artist_spelling_key(in_order) == identity.key:
        return "inverted"
    if key and loose_spelling_key(clean) == loose_spelling_key(identity.key):
        return "diacritics"
    if clean in spellings:
        return "tag_spelling"
    primaries: list[str] = []
    credit = split_featured_credit(clean)
    if credit is not None:
        primaries.append(credit.primary)
    accompaniment = split_accompaniment(clean)
    if accompaniment is not None:
        primaries.append(accompaniment[0])
    if any(artist_spelling_key(primary) == identity.key for primary in primaries):
        return "featured"
    if title_artist_ids and title_artist_ids & identity_artist_ids:
        return "alias"
    names = [*spellings, *([identity.canonical] if identity.canonical else [])]
    loose = loose_spelling_key(clean)
    own = loose_spelling_key(identity.key)
    title_acts = credited_acts(clean)
    identity_acts = set().union(*(credited_acts(name) for name in names)) if names else set()
    if loose and (loose in identity_acts or own in title_acts or bool(title_acts & identity_acts)):
        return "joint"
    if (
        len(loose) >= _PARTIAL_MINIMUM
        and len(own) >= _PARTIAL_MINIMUM
        and (loose in own or own in loose)
    ):
        return "partial"
    if key and any(
        (order := uninverted(name)) is not None and artist_spelling_key(order) == key
        for name in names
    ):
        return "tags_inverted"
    return "none"


def classify(
    item: ItemFacts,
    identities: Mapping[str, IdentityRef],
    *,
    release_billing: bool = False,
) -> Classification:
    """Classify one item from its tracks' identities (``duplicate_items`` needs every item:
    :func:`title_homes` and :func:`is_duplicate`). ``release_billing`` (0.7.95, ruling cg): an
    item whose tracks bill its act by a shorter name is ``ok``."""

    known = [track for track in item.tracks if track.identity is not None]
    unknown = tuple(track for track in item.tracks if track.identity is None)
    if not item.tracks:
        return Classification("empty", (), None, (), unknown, "Plex lists no track.")
    if not known:
        return Classification(
            "unknown_tracks", (), None, (), unknown, "No track is an inventory file."
        )
    by_identity: dict[str, list[TrackFact]] = {}
    for track in known:
        by_identity.setdefault(str(track.identity), []).append(track)
    groups: list[IdentityGroup] = []
    for key, tracks in by_identity.items():
        identity = identities.get(key) or IdentityRef(key=key, canonical=None, status="unknown")
        spellings = Counter(str(track.value) for track in tracks if track.value)
        artist_ids = {identity.musicbrainz_id} if identity.musicbrainz_id else set()
        artist_ids.update(artist_id for track in tracks for artist_id in track.artist_ids)
        relation = title_relation(
            item.title,
            identity,
            spellings,
            title_artist_ids=item.title_artist_ids,
            identity_artist_ids=frozenset(artist_ids),
            release_billing=release_billing,
        )
        if identity.generic != item.generic and relation != "none":
            # "Various Artists" never names a real act, nor a real act Various Artists.
            relation = "none"
        groups.append(IdentityGroup(identity, tuple(tracks), relation, dict(spellings)))
    groups.sort(key=lambda group: (_STRENGTH[group.relation], -group.count, group.identity.key))
    if len(groups) == 1:
        group = groups[0]
        if group.relation in {"exact", "tag_spelling", "billing"}:
            return Classification("ok", tuple(groups), group, (), unknown, group.relation)
        if group.relation == "none":
            return Classification("unrelated", tuple(groups), None, tuple(groups), unknown, "none")
        return Classification("title_differs", tuple(groups), group, (), unknown, group.relation)
    related = [
        group for group in groups if group.relation not in {"none", "joint", "partial", "billing"}
    ]
    home: IdentityGroup | None = None
    if related:
        best = _STRENGTH[related[0].relation]
        strongest = [group for group in related if _STRENGTH[group.relation] == best]
        home = strongest[0] if len(strongest) == 1 else None
    foreign = tuple(group for group in groups if group is not home)
    return Classification(
        "mixed",
        tuple(groups),
        home,
        foreign,
        unknown,
        "home" if home is not None else "no_home_identity",
    )


def title_keys(title: str) -> set[str]:
    """The artists a title spells (:func:`title_homes`)."""

    if is_generic_artist(title):
        return set()
    spelled = {artist_spelling_key(title)}
    in_order = uninverted(title)
    if in_order is not None:
        spelled.add(artist_spelling_key(in_order))
    return spelled - {""}


class TitledItem(Protocol):
    """An artist item as far as its title tells: its facts, or the item Plex listed."""

    @property
    def rating_key(self) -> str: ...

    @property
    def title(self) -> str: ...


def title_homes(items: Iterable[TitledItem]) -> dict[str, list[str]]:
    """Spelling key -> the items (rating keys) titled for it.

    An item is the home of the identity its title spells (look-alikes, case, typography, "The",
    "&", spacing), whatever tracks it holds; an inverted title ("Simpson, Jessica") is also the
    home of its name in order. Various Artists is nobody's home. A repair re-files tracks into an
    existing home instead of naming a second item after the same act.
    """

    homes: dict[str, list[str]] = {}
    for item in items:
        for key in title_keys(item.title):
            homes.setdefault(key, []).append(item.rating_key)
    for found in homes.values():
        found.sort(key=rating_key_order)
    return homes


def is_duplicate(classification: Classification, homes: Mapping[str, Sequence[str]]) -> bool:
    """One identity, a title that spells it, and another item titled for it too."""

    group = classification.single
    return (
        group is not None
        and classification.item_class in {"ok", "title_differs"}
        and group.relation in {"exact", "spelling"}
        and len(homes.get(group.identity.key, ())) > 1
    )


def as_duplicate(classification: Classification) -> Classification:
    return Classification(
        "duplicate_items",
        classification.groups,
        classification.home,
        classification.foreign,
        classification.unknown,
        "duplicate_items",
    )


def _canonical_for(group: IdentityGroup) -> str | None:
    identity = group.identity
    if identity.status not in {"ok", "unknown"}:
        return None
    if identity.canonical:
        return repair_lookalikes(clean_spelling(identity.canonical))
    return majority_spelling(Counter(group.spellings))


def plan_repair(
    item: ItemFacts,
    classification: Classification,
    *,
    settings: RepairSettings,
    homes: Mapping[str, Sequence[str]] | None = None,
    title_locked: bool = False,
    current_title_sort: str | None = None,
    title_sort_read: bool = False,
    stale_sort: str | None = None,
) -> RepairPlan:
    """The least destructive Plex-side repair of one classified item.

    ``homes`` (spelling key -> items titled for it, :func:`title_homes`) decides whether the
    tracks are re-filed into an existing item or the item is renamed after them.
    ``title_locked`` and ``current_title_sort`` come from a fresh read of the item (preview);
    ``title_sort_read`` distinguishes an absent sort from one not read yet.
    ``stale_sort`` (0.7.63) is the previous title
    an earlier retitle of this tool left as the sort title (:func:`stale_sort_title`): an item
    that agrees with its tags then has its sort title set to its title's sort form.
    """

    homes = homes or {}
    item_class = classification.item_class
    if item_class == "ok":
        if stale_sort is not None and not item.generic and not title_locked:
            return RepairPlan(
                (
                    RepairStep(
                        "retitle",
                        title=item.title,
                        title_sort=sort_title(item.title),
                        lock=settings.lock_titles,
                    ),
                ),
                notes=(
                    f"The item still sorts as its previous title {stale_sort!r} (a retitle "
                    "left the sort title); its sort title is set.",
                ),
            )
        return RepairPlan((), ("nothing_to_repair",))
    if item_class in {"empty", "unknown_tracks"}:
        return RepairPlan((), ("no_inventory_tracks",))
    if item_class == "duplicate_items":
        return RepairPlan((), ("duplicate_items",))
    if item.generic and item_class != "unrelated":
        return RepairPlan((), ("various_artists_container",))
    if item_class == "mixed":
        return _mixed_plan(
            item,
            classification,
            settings=settings,
            homes=homes,
            title_locked=title_locked,
            current_title_sort=current_title_sort,
            title_sort_read=title_sort_read,
        )
    group = classification.groups[0]
    relation = group.relation
    if relation == "joint" and settings.joint_credits == "refile":
        relation = "none"
    if group.identity.generic:
        if group.identity.key != VARIOUS_ARTISTS_KEY or item.generic:
            return RepairPlan((), ("generic_tags",))
        return _refile_plan(classification.groups, settings=settings, targets=())
    targets = [key for key in homes.get(group.identity.key, ()) if key != item.rating_key]
    if item.generic:
        # A "Various Artists" item that holds no Various Artists track at all (example: local
        # one-track items Plex created next to the real one) is not the Various Artists
        # container: its tracks are re-filed by their tags; it is never renamed or unmatched.
        return _refile_plan(classification.groups, settings=settings, targets=targets)
    if relation in _TAG_LANE_RELATIONS:
        return RepairPlan((), (_TAG_LANE_RELATIONS[relation],))
    if relation == "joint":
        return RepairPlan((), ("joint_credit",))
    if relation == "diacritics" and _title_is_musicbrainz_name(item.title, group):
        return RepairPlan((), ("title_is_musicbrainz_name",))
    if targets:
        return _refile_plan(classification.groups, settings=settings, targets=targets)
    return _retitle_plan(
        item,
        classification,
        group,
        settings=settings,
        unmatch=relation == "none" and item.agent_guid is not None,
        title_locked=title_locked,
        current_title_sort=current_title_sort,
        title_sort_read=title_sort_read,
    )


def _title_is_musicbrainz_name(title: str, group: IdentityGroup) -> bool:
    name = group.identity.musicbrainz_name
    return bool(name) and artist_spelling_key(name) == artist_spelling_key(title)


def _mixed_plan(
    item: ItemFacts,
    classification: Classification,
    *,
    settings: RepairSettings,
    homes: Mapping[str, Sequence[str]],
    title_locked: bool,
    current_title_sort: str | None,
    title_sort_read: bool,
) -> RepairPlan:
    home = classification.home
    if home is None:
        return RepairPlan((), ("no_home_identity",))
    movable = {"none", "joint"} if settings.joint_credits == "refile" else {"none"}
    refile: list[IdentityGroup] = []
    generic_left = False
    for group in classification.foreign:
        if group.relation not in movable:
            continue
        if group.identity.generic and group.identity.key != VARIOUS_ARTISTS_KEY:
            generic_left = True
            continue
        refile.append(group)
    notes: list[str] = []
    steps: list[RepairStep] = []
    skipped: tuple[dict[str, Any], ...] = ()
    blockers: list[str] = []
    if refile:
        plan = _refile_plan(refile, settings=settings, targets=())
        steps.extend(plan.steps)
        skipped = plan.skipped_tracks
        if not plan.steps:
            blockers.extend(plan.blockers)
    if len(refile) != len(classification.foreign):
        notes.append(
            "Tracks credited to an alias, a joint credit or another credit of the title's act "
            "stay (unify their tags from the artist-name review list)."
            if not generic_left
            else "Tracks with a generic album-artist credit stay (set their tags first)."
        )
    if home.relation in _RETITLE_RELATIONS and not (
        home.relation == "diacritics" and _title_is_musicbrainz_name(item.title, home)
    ):
        others = [key for key in homes.get(home.identity.key, ()) if key != item.rating_key]
        canonical = _canonical_for(home)
        if others:
            notes.append("The home artist has another Plex item; the title is left.")
        elif canonical is None or has_lookalikes(canonical):
            notes.append("The home artist has no canonical spelling; the title is left.")
        elif classification.unknown:
            notes.append(
                "The title is left: Plex lists tracks under the item that are not inventory "
                "files (scan the library, then audit again)."
            )
        elif title_locked:
            notes.append("The title is left: it is locked in Plex.")
        else:
            steps.append(
                RepairStep(
                    "retitle",
                    title=canonical,
                    title_sort=planned_sort_title(
                        current_title_sort,
                        canonical,
                        current_title=item.title if title_sort_read else None,
                    ),
                    lock=settings.lock_titles,
                )
            )
    if not steps:
        return RepairPlan(
            (),
            tuple(blockers) or ("foreign_tracks_are_aliases",),
            tuple(notes),
            skipped,
        )
    return RepairPlan(tuple(steps), (), tuple(notes), skipped)


def _retitle_plan(
    item: ItemFacts,
    classification: Classification,
    group: IdentityGroup,
    *,
    settings: RepairSettings,
    unmatch: bool,
    title_locked: bool,
    current_title_sort: str | None,
    title_sort_read: bool,
) -> RepairPlan:
    canonical = _canonical_for(group)
    if canonical is None:
        return RepairPlan((), ("identity_needs_decision",))
    if has_lookalikes(canonical):
        return RepairPlan((), ("canonical_has_lookalike",))
    blockers: list[str] = []
    if classification.unknown:
        blockers.append("unknown_tracks_present")
    if title_locked:
        blockers.append("title_locked")
    notes: list[str] = []
    steps: list[RepairStep] = []
    if unmatch and settings.unmatch_contradicting:
        steps.append(RepairStep("unmatch"))
    elif unmatch:
        notes.append(
            "The online agent's match names another act. With Wrong agent matches off, "
            "Plex keeps the match, poster and biography."
        )
    if item.agent_guid is not None and not settings.lock_titles and not steps:
        notes.append(
            "The title is not locked; the agent can rename the item again on its next refresh."
        )
    steps.append(
        RepairStep(
            "retitle",
            title=canonical,
            title_sort=planned_sort_title(
                current_title_sort, canonical, current_title=item.title if title_sort_read else None
            ),
            lock=settings.lock_titles,
        )
    )
    return RepairPlan(tuple(steps), tuple(blockers), tuple(notes))


def _refile_plan(
    groups: Sequence[IdentityGroup],
    *,
    settings: RepairSettings,
    targets: Sequence[str],
) -> RepairPlan:
    if not settings.refile_tracks:
        return RepairPlan((), ("refile_disabled",))
    tracks: list[RefileTrack] = []
    skipped: list[dict[str, Any]] = []
    for group in groups:
        for track in group.tracks:
            album = clean_spelling(track.album)
            value = clean_spelling(track.value)
            if not album or not value:
                skipped.append(
                    {"rating_key": track.rating_key, "path": track.path, "reason": "album_missing"}
                )
                continue
            tracks.append(
                RefileTrack(
                    rating_key=track.rating_key,
                    path=track.path,
                    album_artist=value,
                    album=album,
                    identity=group.identity.key,
                    album_rating_key=track.album_rating_key,
                )
            )
    if not tracks:
        return RepairPlan((), ("album_missing",), skipped_tracks=tuple(skipped))
    tracks.sort(key=lambda track: rating_key_order(track.rating_key))
    return RepairPlan(
        (RepairStep("refile", tracks=tuple(tracks), target_rating_keys=tuple(targets)),),
        skipped_tracks=tuple(skipped),
    )


@dataclass(slots=True)
class AuditCounts:
    """Counts of an audit: items per class, repairable items and their steps, blockers."""

    classes: Counter[str] = field(default_factory=Counter)
    repairable: Counter[str] = field(default_factory=Counter)
    remedies: Counter[str] = field(default_factory=Counter)
    steps: Counter[str] = field(default_factory=Counter)
    blockers: Counter[str] = field(default_factory=Counter)
    relations: Counter[str] = field(default_factory=Counter)
    tracks: Counter[str] = field(default_factory=Counter)
    refile_tracks: int = 0
    agent_matched: Counter[str] = field(default_factory=Counter)

    def add(self, item: ItemFacts, classification: Classification, plan: RepairPlan) -> None:
        item_class = classification.item_class
        self.classes[item_class] += 1
        self.tracks[item_class] += len(item.tracks)
        if item.agent_guid is not None:
            self.agent_matched[item_class] += 1
        if classification.single is not None and item_class != "ok":
            self.relations[classification.single.relation] += 1
        if plan.repairable:
            self.repairable[item_class] += 1
            self.remedies[f"{item_class}:{plan.remedy}"] += 1
            for step in plan.steps:
                self.steps[step.kind] += 1
                self.refile_tracks += len(step.tracks)
        for code in plan.blockers:
            if code != "nothing_to_repair":
                self.blockers[code] += 1

    def document(self) -> dict[str, Any]:
        return {
            "items": sum(self.classes.values()),
            "class_counts": {name: self.classes.get(name, 0) for name in CLASSES},
            "track_counts": {name: self.tracks.get(name, 0) for name in CLASSES},
            "agent_matched_counts": {
                name: self.agent_matched.get(name, 0) for name in CLASSES if name != "empty"
            },
            "repairable_counts": dict(sorted(self.repairable.items())),
            "repairable_items": sum(self.repairable.values()),
            "remedy_counts": dict(sorted(self.remedies.items())),
            "step_counts": dict(sorted(self.steps.items())),
            "refile_track_count": self.refile_tracks,
            "blocker_counts": dict(sorted(self.blockers.items())),
            "relation_counts": dict(sorted(self.relations.items())),
        }


__all__ = [
    "ATTENTION_CLASSES",
    "BLOCKER_MESSAGES",
    "CLASSES",
    "CLASS_MESSAGES",
    "GENERIC_ARTIST_NAMES",
    "JOINT_CREDIT_POLICIES",
    "MAX_REPAIR_ITEMS",
    "NAMING_RELATIONS",
    "RELATIONS",
    "VARIOUS_ARTISTS_KEY",
    "AuditCounts",
    "Classification",
    "IdentityGroup",
    "IdentityRef",
    "ItemClass",
    "ItemFacts",
    "JointCreditPolicy",
    "RefileTrack",
    "Relation",
    "RepairPlan",
    "RepairSettings",
    "RepairStep",
    "StepKind",
    "TrackFact",
    "as_duplicate",
    "classify",
    "credited_acts",
    "is_duplicate",
    "is_generic_artist",
    "plan_repair",
    "planned_sort_title",
    "rating_key_order",
    "sort_title",
    "stale_sort_title",
    "title_homes",
    "title_keys",
    "title_relation",
    "uninverted",
]
