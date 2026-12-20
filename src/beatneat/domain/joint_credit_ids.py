"""Joint credits whose MusicBrainz ids name one member (0.7.99).

Example: ``Eric Burdon & War - Spill the Wine.m4a`` has the album artist "Eric
Burdon & War" but its "MusicBrainz Album Artist Id" and "MusicBrainz Artist Id" are War's alone
(3e6bbdb8...). Plex matches an album's artist by that id, so after every resync it files the album
under "War", and ``plex.check`` keeps reporting ``album_artist: file "Eric Burdon & War", plex
"War"`` with a resync that cannot hold. Rule (cj): a joint album's album artist is
the joint credit, so the file's name is right; its ids are incomplete.

* :func:`joint_acts`: the acts an album-artist name joins ("&", "and", "with", "+", "/", "x",
  ",", ";", "vs" between act names; a featured guest ("feat.", "ft.") is not a member), the
  existing artist-credit splitting of ``domain/spelling_splits``;
* :func:`diagnose`: ``id_names_one_member`` when the name joins two or more acts, the stored ids
  cover fewer acts than it names, and (for ``plex.check``) Plex's artist is one of the members;
  a stored id whose MusicBrainz name is the whole credit (an act named "Simon & Garfunkel") is no
  joint credit at all;
* :func:`full_credit_ids`: the full credit's ids in the credit's order, from a MusicBrainz artist
  credit (a release's or recording's) or a reviewer's names -> ids; the stored id must be one of
  them.

Pure values; nothing here reads a file or asks MusicBrainz.

0.8.0. The same "Spill the Wine" was a misdiagnosis. MusicBrainz credits the release "Eric Burdon
Declares 'War'" to ONE artist, War (3e6bbdb8...), under the credited name "Eric Burdon & War": the
file's id is right and Plex shows the artist entity's own name. :func:`credited_name` tells that
case apart before :func:`diagnose` is asked: a credit (the release's, its release group's, the
recording's) whose single entry for a stored id is credited as the whole album artist (rule bd: the
credited name is the file's name) is ``credited_name``, not a joint credit.

0.8.1. A library-wide audit found many ``id_names_one_member`` files that were false, of two
kinds.

* A possessive or generic tail was split as an act: "Percy Faith and His Orchestra", "Willie
  Nelson & Family", "Mickey Mouse & Friends", "Mickey Mouse And The Gang". :func:`is_non_act_tail`
  names such a tail (one starting with "His", "Her" or "Their"; or, a leading "The" aside, only
  "Orchestra", "Gang", "Chorus", "Choir" or "Strings"; or only "Family", "Friends", "Company",
  "Co", "Others", "Guests" or "Special Guests"), and :func:`credit_acts` keeps it with the act
  before it ("Percy Faith and His Orchestra" is one act) under ``non_act_tails`` (the default;
  False is 0.8.0's split). "Band" is no such tail: "The Band" is an act and "the Silver Bullet
  Band" a group's name (MusicBrainz tells those, below).
* A group MusicBrainz holds as ONE artist was split ("Neil Young & Crazy Horse", "Bob Seger & the
  Silver Bullet Band", "Sugarloaf / Jerry Corbetta"): :func:`whole_credit_artist` finds, among a
  MusicBrainz artist search's candidates (:class:`NamedArtist`), one whose name or alias is the
  whole credit (:func:`same_credit`: "&", "and", "+", "with", "/", "," alike). When the stored id
  is that artist the file names one act; when it is another artist the file stays a finding that
  names the whole-credit artist as the likely right id.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from beatneat.domain.plex_agent_mismatch import musicbrainz_id
from beatneat.domain.spelling_splits import joint_credit_acts, spelling_key

_FEATURED: Final = re.compile(r"\s+(?:feat(?:uring)?[.\u2024]?|ft[.\u2024]?)\s+", re.IGNORECASE)
DIAGNOSIS: Final = "id_names_one_member"
# 0.8.1: the tails that name no act of their own (see the module).
_POSSESSIVES: Final = frozenset({"his", "her", "their"})
# A leading "The" may go with these ("Mickey Mouse And The Gang") ...
_GENERIC_GROUP_TAILS: Final = frozenset({"orchestra", "gang", "chorus", "choir", "strings"})
# ... but not with these ("The Family" was a band of its own).
_GENERIC_TAILS: Final = frozenset(
    {"family", "friends", "company", "co", "others", "guests", "special guests"}
)
_WORDS: Final = re.compile(r"[^\W_]+")
# 0.8.1: the joiners :func:`same_credit` treats alike.
_JOINERS: Final = re.compile(r"\s*(?:&|\+|/|,|;|\band\b|\bwith\b|\bvs\b\.?)\s*", re.IGNORECASE)
# 0.8.1: why a joint-looking credit names one act.
NON_ACT_TAIL: Final = "non_act_tail"
ARTIST_NAME: Final = "musicbrainz_artist_name"
ARTIST_ALIAS: Final = "musicbrainz_artist_alias"


def is_non_act_tail(part: str | None) -> bool:
    """0.8.1: a credit's later part that names no act of its own: a
    possessive ("His Orchestra", "Her Friends", "Their Band") or a generic word ("Orchestra",
    "Friends", "Family", "The Gang"); see the module."""

    words = _WORDS.findall((part or "").casefold())
    if not words:
        return False
    if words[0] in _POSSESSIVES:
        return True
    text = " ".join(words)
    if text in _GENERIC_TAILS:
        return True
    if words[0] == "the":
        text = " ".join(words[1:])
    return text in _GENERIC_GROUP_TAILS


def primary_credit(name: str | None) -> str:
    """0.8.1: the credit without its featured guest ("feat.", "ft."),
    spaces collapsed ("" for no name)."""

    if not name or not name.strip():
        return ""
    return _FEATURED.split(" ".join(name.split()), maxsplit=1)[0].strip()


def _merged(text: str, parts: Sequence[str]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """The acts of ``text`` (split into ``parts``), each non-act tail kept with the act before
    it, joiner and all; and the tails."""

    spans: list[tuple[int, int]] = []
    cursor = 0
    for part in parts:
        start = text.find(part, cursor)
        if start < 0:  # a part that cannot be placed: the split as it is
            return tuple(parts), ()
        spans.append((start, start + len(part)))
        cursor = start + len(part)
    acts: list[tuple[int, int]] = []
    tails: list[str] = []
    for part, span in zip(parts, spans, strict=True):
        if acts and is_non_act_tail(part):
            acts[-1] = (acts[-1][0], span[1])
            tails.append(part)
        else:
            acts.append(span)
    return tuple(text[start:end] for start, end in acts), tuple(tails)


def credit_acts(name: str | None, *, non_act_tails: bool = True) -> tuple[str, ...]:
    """0.8.1: every act a credit names, its featured guest left out
    (one entry for one act, ``()`` for no name). ``non_act_tails``: a non-act tail stays with
    the act before it ("Percy Faith and His Orchestra" is one act); False splits it (0.8.0)."""

    primary = primary_credit(name)
    if not primary:
        return ()
    parts = joint_credit_acts(primary)
    if not parts:
        return (primary,)
    if not non_act_tails:
        return parts
    return _merged(primary, parts)[0]


def non_act_tail_parts(name: str | None) -> tuple[str, ...]:
    """0.8.1: the credit's later parts that name no act ("His
    Orchestra" of "Percy Faith and His Orchestra")."""

    primary = primary_credit(name)
    parts = joint_credit_acts(primary)
    return _merged(primary, parts)[1] if parts else ()


def joint_acts(name: str | None, *, non_act_tails: bool = True) -> tuple[str, ...]:
    """The acts a credit joins (two or more), its featured guest left out; else ``()``.

    0.8.1: under ``non_act_tails`` (default) a possessive or generic
    tail is no act ("Willie Nelson & Family" names one act: ``()``); False splits it (0.8.0)."""

    acts = credit_acts(name, non_act_tails=non_act_tails)
    return acts if len(acts) >= 2 else ()


def same_act(left: str | None, right: str | None) -> bool:
    """Two spellings of one act's name (case, accents, punctuation, a leading "The")."""

    key = spelling_key(left)
    return bool(key) and key == spelling_key(right)


def act_leader(act: str | None) -> str | None:
    """0.8.1: the act an act billed with non-act tails is led by
    ("Percy Faith" of "Percy Faith and His Orchestra"), else None."""

    parts = joint_credit_acts(act)
    if len(parts) >= 2 and all(is_non_act_tail(part) for part in parts[1:]):
        return parts[0]
    return None


def names_act(name: str | None, act: str | None) -> bool:
    """0.8.1: ``name`` names ``act``: the same act, or the leader of an
    act billed with non-act tails ("Bob Wills" for "Bob Wills & His Texas Playboys")."""

    return same_act(name, act) or same_act(name, act_leader(act))


def credit_key(value: str | None) -> str:
    """0.8.1: :func:`spelling_key` with the joiners alike ("&",
    "and", "+", "with", "/", ",", ";", "vs")."""

    return spelling_key(_JOINERS.sub(" and ", " ".join((value or "").split())))


def same_credit(left: str | None, right: str | None) -> bool:
    """0.8.1: two spellings of one whole credit ("Neil Young With
    Crazy Horse" / "Neil Young & Crazy Horse")."""

    key = credit_key(left)
    return bool(key) and key == credit_key(right)


def clean_ids(values: Iterable[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(clean for value in values if (clean := musicbrainz_id(value))))


@dataclass(frozen=True, slots=True)
class JointCreditDiagnosis:
    """A joint credit whose stored MusicBrainz ids name fewer acts than it does."""

    album_artist: str
    acts: tuple[str, ...]
    stored_ids: tuple[str, ...]
    plex_artist: str | None = None
    member: str | None = None
    id_names: Mapping[str, str] = field(default_factory=dict)

    @property
    def missing_acts(self) -> tuple[str, ...]:
        """The acts no stored id names (when the ids' names are known), else all but Plex's."""

        named = [name for name in self.id_names.values()]
        if named:
            return tuple(act for act in self.acts if not any(names_act(n, act) for n in named))
        return tuple(act for act in self.acts if not same_act(act, self.member))

    def document(self) -> dict[str, Any]:
        return {
            "code": DIAGNOSIS,
            "album_artist": self.album_artist,
            "acts": list(self.acts),
            "stored_ids": list(self.stored_ids),
            "stored_id_names": dict(self.id_names),
            "plex_artist": self.plex_artist,
            "member": self.member,
            "missing_acts": list(self.missing_acts),
            "message": (
                f"The album artist {self.album_artist!r} is a joint credit of "
                f"{len(self.acts)} acts, but the file's MusicBrainz ids name "
                f"{len(self.stored_ids)}"
                + (f" ({', '.join(self.id_names.values())})" if self.id_names else "")
                + (
                    f"; Plex matches the album by that id and files it under {self.plex_artist!r}"
                    if self.plex_artist
                    else ""
                )
                + ". A resync cannot hold: the ids need every member of the credit."
            ),
        }


def diagnose(
    album_artist: str | None,
    stored_ids: Sequence[str],
    *,
    plex_artist: str | None = None,
    require_plex_member: bool = False,
    id_names: Mapping[str, str] | None = None,
    non_act_tails: bool = True,
) -> JointCreditDiagnosis | None:
    """``id_names_one_member`` (see the module), else None.

    ``require_plex_member`` (``plex.check``): Plex's artist must be one of the credit's acts.
    ``id_names`` (MusicBrainz's name of each stored id, when known): a stored id named as the
    whole credit means one act whose name joins words ("Simon & Garfunkel"), not a joint credit.
    0.8.1: ``non_act_tails`` as :func:`joint_acts`'s; an act billed
    with non-act tails is named by its leader too ("Bob Wills" for "Bob Wills & His Texas
    Playboys").
    """

    acts = joint_acts(album_artist, non_act_tails=non_act_tails)
    if not album_artist or len(acts) < 2:
        return None
    ids = clean_ids(stored_ids)
    if not ids or len(ids) >= len(acts):
        return None
    names = {key: value for key, value in (id_names or {}).items() if key in ids and value}
    if any(same_act(name, album_artist) for name in names.values()):
        return None
    if names and not all(any(names_act(name, act) for act in acts) for name in names.values()):
        # A stored id names another act altogether: not this pattern (another check's).
        return None
    member = next((act for act in acts if names_act(plex_artist, act)), None)
    if require_plex_member and member is None:
        return None
    return JointCreditDiagnosis(
        album_artist=" ".join(album_artist.split()),
        acts=acts,
        stored_ids=ids,
        plex_artist=plex_artist,
        member=member,
        id_names=names,
    )


@dataclass(frozen=True, slots=True)
class CreditName:
    """One credited name with its MusicBrainz artist id (a credit's entry, or a reviewer's)."""

    name: str
    artist_id: str
    artist_name: str | None = None


CREDITED_NAME: Final = "credited_name"


@dataclass(frozen=True, slots=True)
class CreditedNameDiagnosis:
    """0.8.0: a stored id that a MusicBrainz credit names with the album artist as
    its credited name (one artist credited under a joint-looking name)."""

    album_artist: str
    artist_id: str
    credited_name: str
    artist_name: str | None
    source: str
    plex_artist: str | None = None

    def document(self) -> dict[str, Any]:
        entity = self.artist_name or self.artist_id
        return {
            "code": CREDITED_NAME,
            "album_artist": self.album_artist,
            "artist_id": self.artist_id,
            "artist_name": self.artist_name,
            "credited_name": self.credited_name,
            "source": self.source,
            "plex_artist": self.plex_artist,
            "message": (
                f"MusicBrainz credits this {_SOURCE_WORDS.get(self.source, 'credit')} to one "
                f"artist, {entity} ({self.artist_id}), under the credited name "
                f"{self.credited_name!r}: the file's MusicBrainz id is right and the album "
                "artist keeps the credited name (Credited name or performer)"
                + (
                    f"; Plex shows the artist's own name, {self.plex_artist!r}"
                    if self.plex_artist
                    else ""
                )
                + ". Not a joint credit: no id is missing."
            ),
        }


_SOURCE_WORDS: Final[Mapping[str, str]] = {
    "musicbrainz_release_credit": "release",
    "musicbrainz_release-group_credit": "release group",
    "musicbrainz_recording_credit": "recording",
    "research_store": "recording",
}


def credited_name(
    album_artist: str | None,
    stored_ids: Sequence[str],
    credits: Sequence[tuple[str, Sequence[CreditName]]],
    *,
    plex_artist: str | None = None,
) -> CreditedNameDiagnosis | None:
    """``credited_name`` when one of ``credits`` (source, entries) names a stored id with the
    whole album artist as its credited name (see the module), else None.

    The entry for that id must carry the album artist's whole name: a credit that names every
    member separately ("Eric Burdon" + " & " + "War") is a joint credit
    (:func:`full_credit_ids`), never this."""

    if not album_artist or not album_artist.strip():
        return None
    ids = set(clean_ids(stored_ids))
    if not ids:
        return None
    for source, credit in credits:
        for entry in credit:
            clean = musicbrainz_id(entry.artist_id)
            if clean is None or clean not in ids or not same_act(entry.name, album_artist):
                continue
            return CreditedNameDiagnosis(
                album_artist=" ".join(album_artist.split()),
                artist_id=clean,
                credited_name=entry.name,
                artist_name=entry.artist_name,
                source=source,
                plex_artist=plex_artist,
            )
    return None


@dataclass(frozen=True, slots=True)
class NamedArtist:
    """0.8.1: one MusicBrainz artist with the names it goes by (a
    candidate of an artist search)."""

    artist_id: str
    name: str | None
    aliases: tuple[str, ...] = ()
    score: int | None = None
    disambiguation: str | None = None


@dataclass(frozen=True, slots=True)
class WholeCreditArtist:
    """0.8.1: one MusicBrainz artist whose name or alias is the whole
    (joint-looking) credit."""

    album_artist: str
    artist_id: str
    artist_name: str | None
    matched_by: str
    matched_name: str
    score: int | None = None
    disambiguation: str | None = None
    others: tuple[str, ...] = ()

    @property
    def reason(self) -> str:
        """``musicbrainz_artist_name`` or ``musicbrainz_artist_alias``."""

        return ARTIST_NAME if self.matched_by == "name" else ARTIST_ALIAS

    def names_stored(self, stored_ids: Sequence[str]) -> bool:
        return self.artist_id in set(clean_ids(stored_ids))

    def document(self) -> dict[str, Any]:
        return {
            "artist_id": self.artist_id,
            "artist_name": self.artist_name,
            "matched_by": self.matched_by,
            "matched_name": self.matched_name,
            "reason": self.reason,
            "score": self.score,
            "disambiguation": self.disambiguation,
            "other_artist_ids": list(self.others),
            "source": "musicbrainz_artist_search",
        }

    def finding_document(self) -> dict[str, Any]:
        """The whole-credit artist of a finding whose stored id is another artist."""

        entity = self.artist_name or self.artist_id
        how = "name" if self.matched_by == "name" else f"alias {self.matched_name!r}"
        return {
            **self.document(),
            "message": (
                f"One MusicBrainz artist, {entity} ({self.artist_id}), carries the whole credit "
                f"{self.album_artist!r} as its {how}, but the file's id names another artist "
                "(one member): that artist's id is likely the right one, rather than every "
                "member's."
            ),
        }

    def single_act_document(self) -> dict[str, Any]:
        """The single act a stored id names (the audit's ``single_act_artist``)."""

        entity = self.artist_name or self.artist_id
        how = "name" if self.matched_by == "name" else f"alias {self.matched_name!r}"
        return {
            **self.document(),
            "message": (
                f"The file's MusicBrainz id is one artist, {entity} ({self.artist_id}), whose "
                f"{how} is the whole credit {self.album_artist!r}: one act, not a joint credit."
            ),
        }

    def credited_name_document(self, *, plex_artist: str | None = None) -> dict[str, Any]:
        """``plex.check``'s ``credited_name`` (code and fields as
        :class:`CreditedNameDiagnosis`'s): one artist known by the album artist's name."""

        entity = self.artist_name or self.artist_id
        how = "name" if self.matched_by == "name" else f"alias {self.matched_name!r}"
        return {
            "code": CREDITED_NAME,
            "album_artist": self.album_artist,
            "artist_id": self.artist_id,
            "artist_name": self.artist_name,
            "credited_name": self.album_artist,
            "source": self.reason,
            "single_act_reason": self.reason,
            "matched_name": self.matched_name,
            "plex_artist": plex_artist,
            "message": (
                f"MusicBrainz holds the album artist {self.album_artist!r} as one artist, "
                f"{entity} ({self.artist_id}), by its {how}: the file's MusicBrainz id is that "
                "artist"
                + (f"; Plex shows the artist's own name, {plex_artist!r}" if plex_artist else "")
                + ". Not a joint credit: no id is missing."
            ),
        }


def whole_credit_artist(
    album_artist: str | None,
    candidates: Sequence[NamedArtist],
    *,
    stored_ids: Sequence[str] = (),
) -> WholeCreditArtist | None:
    """0.8.1: the candidate whose name (else alias) is the whole
    credit (its featured guest left out; :func:`same_credit`), else None.

    A stored id's artist comes first; then a name before an alias, then the search's order (its
    score). An artist named as one act of the credit ("The Velvet Underground" of "The Velvet
    Underground & Nico") is never one."""

    whole = primary_credit(album_artist)
    if not whole:
        return None
    stored = set(clean_ids(stored_ids))
    # (stored id first, name before alias, search order), id, candidate, matched by, name
    found: list[tuple[tuple[int, int, int], str, NamedArtist, str, str]] = []
    for position, candidate in enumerate(candidates):
        identity = musicbrainz_id(candidate.artist_id)
        if identity is None:
            continue
        if same_credit(candidate.name, whole):
            matched_by, matched = "name", str(candidate.name)
        else:
            alias = next((value for value in candidate.aliases if same_credit(value, whole)), None)
            if alias is None:
                continue
            matched_by, matched = "alias", alias
        order = (0 if identity in stored else 1, 0 if matched_by == "name" else 1, position)
        found.append((order, identity, candidate, matched_by, matched))
    if not found:
        return None
    found.sort(key=lambda row: row[0])
    _order, best_id, best, matched_by, matched = found[0]
    others = tuple(dict.fromkeys(row[1] for row in found[1:] if row[1] != best_id))
    return WholeCreditArtist(
        album_artist=" ".join(str(album_artist).split()),
        artist_id=best_id,
        artist_name=best.name,
        matched_by=matched_by,
        matched_name=matched,
        score=best.score,
        disambiguation=best.disambiguation,
        others=others,
    )


def full_credit_ids(
    acts: Sequence[str],
    stored_ids: Sequence[str],
    credit: Sequence[CreditName],
) -> tuple[tuple[str, ...] | None, tuple[str, ...]]:
    """The credit's ids for every act, in the acts' order, and the acts left unresolved.

    An act is resolved by a credited name or its artist's name of the same spelling (0.8.1:
    or of its leader, for an act billed with non-act tails). ``None``
    (with the unresolved acts) when an act stays unresolved or the stored ids are not all among
    the resolved ones (the credit is another release's)."""

    resolved: list[str] = []
    missing: list[str] = []
    for act in acts:
        found = next(
            (
                entry
                for entry in credit
                if same_act(entry.name, act) or same_act(entry.artist_name, act)
            ),
            None,
        )
        if found is None:
            found = next(
                (
                    entry
                    for entry in credit
                    if names_act(entry.name, act) or names_act(entry.artist_name, act)
                ),
                None,
            )
        clean = None if found is None else musicbrainz_id(found.artist_id)
        if clean is None:
            missing.append(act)
            continue
        if clean not in resolved:
            resolved.append(clean)
    if missing:
        return None, tuple(missing)
    if not set(clean_ids(stored_ids)) <= set(resolved):
        return None, ()
    return tuple(resolved), ()


__all__ = [
    "ARTIST_ALIAS",
    "ARTIST_NAME",
    "CREDITED_NAME",
    "DIAGNOSIS",
    "NON_ACT_TAIL",
    "CreditName",
    "CreditedNameDiagnosis",
    "JointCreditDiagnosis",
    "NamedArtist",
    "WholeCreditArtist",
    "act_leader",
    "clean_ids",
    "credit_acts",
    "credit_key",
    "credited_name",
    "diagnose",
    "full_credit_ids",
    "is_non_act_tail",
    "joint_acts",
    "names_act",
    "non_act_tail_parts",
    "primary_credit",
    "same_act",
    "same_credit",
    "whole_credit_artist",
]
