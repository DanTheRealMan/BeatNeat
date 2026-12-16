"""The album artist of an artist album from the release's own credit (0.7.94, part B,
A7; ``album_artist_joint_track_credit``).

Reviewers used to write album artists by hand where a track's joint credit had become the album
artist of an artist album: Queen & David Bowie for Hot Space ("Under Pressure"), Diana Ross &
Lionel Richie, a duo credit on a sampler. The album artist of an artist album is the release's own
artist credit (MusicBrainz's release credit); the track's joint credit stays the track artist.
A release credited to both acts (a duet album) keeps the joint credit; a soundtrack or compilation
(Various Artists, 0.7.92) and a split single (ruling bw) follow their own rules.

:func:`release_credit_album_artist` decides from plain values, so research (a
``MusicBrainzRelease``) and a write (the stored recording payload,
:func:`payload_release_credit_album_artist`) give the same answer. No I/O.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from functools import lru_cache
from typing import Any, Final

from beatneat.domain.artist_names import artist_spelling_key

# What joins two acts in one credit ("Queen & David Bowie", "Diana Ross and Lionel Richie",
# "Run-D.M.C. x Aerosmith", "A feat. B", "A, B & C"). " / " is a split release (ruling bw).
_JOINT: Final = re.compile(
    r"\s+(?:&|\+|and|with|x|vs\.?|feat\.?|featuring|ft\.?|duet\s+with)\s+|\s*,\s+",
    re.IGNORECASE,
)
_VARIOUS: Final = frozenset({"various artists", "various artist", "various"})
_NOT_ARTIST_ALBUM: Final = frozenset(
    {"soundtrack", "compilation", "dj-mix", "mixtape/street", "interview"}
)


# 0.8.65: remembered by value (the Review queue asks for the same credits on every row).
@lru_cache(maxsize=32_768)
def credit_names(credit: str | None) -> tuple[str, ...]:
    """The acts a credit names, in order ("Queen & David Bowie": Queen, David Bowie)."""

    text = " ".join((credit or "").split())
    if not text:
        return ()
    return tuple(part.strip() for part in _JOINT.split(text) if part and part.strip())


def is_joint_credit(credit: str | None, names: Sequence[str] = ()) -> bool:
    """A credit naming two or more acts (by its credited names when known)."""

    return len(tuple(names) or credit_names(credit)) >= 2


def _key(value: str) -> str:
    return artist_spelling_key(value) or " ".join(value.casefold().split())


def release_credit_album_artist(
    *,
    release_credit: str | None,
    primary_type: str | None,
    secondary_types: Iterable[str],
    recording_credit: str | None,
    release_names: Sequence[str] = (),
    recording_names: Sequence[str] = (),
) -> str | None:
    """The release's own credit as the album artist, or None to keep today's album artist.

    The release is an artist album (primary type Album, no soundtrack or compilation type, not
    Various Artists, no " / " split credit), the track's credit names two or more acts, and the
    release credits fewer acts, each one of the track's (Queen for "Queen & David Bowie"). A
    release crediting as many acts as the track (a duet album) keeps the joint credit: None."""

    credit = " ".join((release_credit or "").split())
    if not credit or credit.casefold() in _VARIOUS or " / " in credit:
        return None
    if (primary_type or "").casefold() != "album":
        return None
    if {kind.casefold() for kind in secondary_types} & _NOT_ARTIST_ALBUM:
        return None
    track = tuple(recording_names) or credit_names(recording_credit)
    if len(track) < 2:
        return None
    released = tuple(release_names) or credit_names(credit)
    if not released or len(released) >= len(track):
        return None
    track_keys = {_key(name) for name in track}
    if all(_key(name) in track_keys for name in released):
        return credit
    return None


def joint_album_artist(
    *,
    release_credit: str | None,
    primary_type: str | None,
    secondary_types: Iterable[str],
    release_names: Sequence[str],
    recording_credit: str | None,
    recording_names: Sequence[str] = (),
) -> str | None:
    """0.7.95 (ruling cj): the joint credit of a joint album, or None.

    A joint album is an artist album (primary type Album, no soundtrack or compilation type,
    not Various Artists, no " / " split credit) that MusicBrainz credits to two or more artists
    (``release_names``: the credit's artist names; "Diana Ross & The Supremes" is one artist, so
    the credit's text is never split for this), and the track is by one of them or by all
    (its credited names are among the release's). Its album artist is the whole credit."""

    credit = " ".join((release_credit or "").split())
    names = tuple(" ".join(name.split()) for name in release_names if name and name.strip())
    if len(names) < 2 or not credit or credit.casefold() in _VARIOUS or " / " in credit:
        return None
    if (primary_type or "").casefold() != "album":
        return None
    if {kind.casefold() for kind in secondary_types} & _NOT_ARTIST_ALBUM:
        return None
    release_keys = {_key(name) for name in names}
    track = tuple(recording_names) or ((recording_credit,) if recording_credit else ())
    if not track:
        return None
    if _key(" ".join((recording_credit or "").split())) == _key(credit):
        return credit
    if all(_key(name) in release_keys for name in track):
        return credit
    return None


def payload_joint_album_artist(
    payload: Mapping[str, Any] | None, entry: Mapping[str, Any] | None
) -> str | None:
    """:func:`joint_album_artist` from a stored recording payload and its release entry.

    Research stores the release's artist names since 0.7.95. For an older payload (the release
    credit stored since 0.7.92, no names) a release credited exactly as the recording, whose
    credit names two or more artists, credits those same artists: their names stand in."""

    if payload is None or entry is None:
        return None
    names = entry.get("artist_credit_names")
    if isinstance(names, list) and len(names) < 2:
        return None
    credit = entry.get("artist_credit")
    if not isinstance(credit, str):
        return None
    identities = payload.get("artist_identities") or ()
    recording_names = tuple(
        str(identity.get("credited_name"))
        for identity in identities
        if isinstance(identity, dict) and isinstance(identity.get("credited_name"), str)
    )
    recording_credit = payload.get("artist_credit")
    if not isinstance(names, list):
        if not (
            isinstance(recording_credit, str)
            and len(recording_names) >= 2
            and _key(" ".join(recording_credit.split())) == _key(" ".join(credit.split()))
        ):
            return None
        names = list(recording_names)
    return joint_album_artist(
        release_credit=credit,
        primary_type=entry.get("primary_type")
        if isinstance(entry.get("primary_type"), str)
        else None,
        secondary_types=tuple(
            kind for kind in entry.get("secondary_types") or () if isinstance(kind, str)
        ),
        release_names=tuple(name for name in names if isinstance(name, str)),
        recording_credit=recording_credit if isinstance(recording_credit, str) else None,
        recording_names=recording_names,
    )


def payload_release_credit_album_artist(
    payload: Mapping[str, Any] | None, entry: Mapping[str, Any] | None
) -> str | None:
    """:func:`release_credit_album_artist` from a stored MusicBrainz recording payload and its
    release entry (research since 0.7.92 stores the release's credit; an older payload gives
    None)."""

    if payload is None or entry is None:
        return None
    credit = entry.get("artist_credit")
    if not isinstance(credit, str):
        return None
    identities = payload.get("artist_identities") or ()
    names = tuple(
        str(identity.get("credited_name"))
        for identity in identities
        if isinstance(identity, dict) and isinstance(identity.get("credited_name"), str)
    )
    recording_credit = payload.get("artist_credit")
    return release_credit_album_artist(
        release_credit=credit,
        primary_type=entry.get("primary_type")
        if isinstance(entry.get("primary_type"), str)
        else None,
        secondary_types=tuple(
            kind for kind in entry.get("secondary_types") or () if isinstance(kind, str)
        ),
        recording_credit=recording_credit if isinstance(recording_credit, str) else None,
        recording_names=names,
    )


__all__ = [
    "credit_names",
    "is_joint_credit",
    "joint_album_artist",
    "payload_joint_album_artist",
    "payload_release_credit_album_artist",
    "release_credit_album_artist",
]
