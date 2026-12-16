"""The edition check of a cover pinned to a self-titled album (0.7.96, part A).

Example: an earlier review pinned the 1993 album's front (Discogs
R-486950, "Duran Duran", known as The Wedding Album) for Duran Duran's 1981 debut "Duran Duran". A
self-titled album shares its title with every other self-titled album of the act, so a title match
says nothing about the edition: a reviewed Discogs cover of a self-titled album must come from a
release (or master) of the album's own year, within a year (a later country's first pressing), or
of the year of the decided release itself (a remaster that reprints the original front). The
check reads the Discogs release or master the pin names (``image_id // 100``; ``99`` is a
master's image) through the cached release gateway; when the year cannot be read the pin is kept.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any, Final, Protocol

from beatneat.providers.discogs_release import DISCOGS_RELEASE_LOOKUP_ERRORS

# A later country's first pressing of the same album is usually dated a year later.
SELF_TITLED_COVER_YEAR_TOLERANCE: Final = 1
# Discogs image ids are the release (or master) id times 100 plus a suffix: the image's index,
# 98 for a single-search image (still a release), 99 for a master's image.
_MASTER_IMAGE_SUFFIX: Final = 99
_YEAR = re.compile(r"^(\d{4})")
_LEADING_ARTICLE = re.compile(r"^(?:the|a|an)\s+", re.IGNORECASE)
_NOT_WORD = re.compile(r"[\W_]+", re.UNICODE)


class _Year(Protocol):
    @property
    def year(self) -> int | None: ...


class DiscogsYears(Protocol):
    """The part of ``DiscogsReleaseGateway`` the check reads."""

    def release(self, release_id: int) -> _Year | None: ...

    def master(self, master_id: int) -> _Year | None: ...


@dataclass(frozen=True, slots=True)
class DiscogsPin:
    kind: str  # "release" or "master"
    identity: int


def _key(value: str | None) -> str:
    text = _LEADING_ARTICLE.sub("", (value or "").strip())
    return _NOT_WORD.sub("", text.casefold())


def is_self_titled(album: str | None, acts: Iterable[str | None]) -> bool:
    """Whether the album's title is one of the acts' names ("Duran Duran" by Duran Duran; "The
    Cars" by The Cars; "Weezer" by Weezer), ignoring case, a leading article and punctuation."""

    title = _key(album)
    return bool(title) and any(title == _key(act) for act in acts if act)


def discogs_pin(provider_key: object, image_id: object) -> DiscogsPin | None:
    """The Discogs release or master a pinned Discogs image belongs to, else None."""

    if provider_key != "discogs" or not isinstance(image_id, int) or isinstance(image_id, bool):
        return None
    identity, suffix = divmod(image_id, 100)
    if identity <= 0:
        return None
    return DiscogsPin("master" if suffix == _MASTER_IMAGE_SUFFIX else "release", identity)


def year_of(value: str | None) -> int | None:
    match = _YEAR.match((value or "").strip())
    return None if match is None else int(match.group(1))


def edition_matches(
    pin_year: int, album_years: Sequence[int], *, tolerance: int = SELF_TITLED_COVER_YEAR_TOLERANCE
) -> bool:
    return any(abs(pin_year - year) <= tolerance for year in album_years)


def self_titled_cover_check(
    *,
    album: str | None,
    acts: Sequence[str | None],
    dates: Sequence[str | None],
    provider_key: object,
    image_id: object,
    gateway: DiscogsYears | None,
) -> dict[str, Any] | None:
    """The refused check of a Discogs pin onto a self-titled album of another year, else None.

    ``dates`` are the album's original date and the decided release's own date. Nothing is
    refused when the album is not self-titled, the pin is no Discogs image, the album's year or
    the pin's year is unknown, or the lookup fails.
    """

    pin = discogs_pin(provider_key, image_id)
    if pin is None or gateway is None or not is_self_titled(album, acts):
        return None
    album_years = sorted({year for year in (year_of(value) for value in dates) if year})
    if not album_years:
        return None
    try:
        facts = (
            gateway.master(pin.identity) if pin.kind == "master" else gateway.release(pin.identity)
        )
    except DISCOGS_RELEASE_LOOKUP_ERRORS:
        return None
    pin_year = None if facts is None else facts.year
    if pin_year is None or edition_matches(pin_year, album_years):
        return None
    return {
        "discovery": "self_titled_edition",
        "result": "year_mismatch",
        "discogs": f"{pin.kind}/{pin.identity}",
        "discogs_year": pin_year,
        "album_years": album_years,
    }


def self_titled_cover_refusal(album: str | None, check: dict[str, Any]) -> str:
    years = ", ".join(str(year) for year in check.get("album_years", []))
    return (
        f"The reviewed cover comes from Discogs {check.get('discogs')} of "
        f"{check.get('discogs_year')}, but the self-titled album {album!r} is of {years}: a "
        "self-titled album's cover must come from its own edition; no cover was embedded."
    )


__all__ = [
    "SELF_TITLED_COVER_YEAR_TOLERANCE",
    "DiscogsPin",
    "DiscogsYears",
    "discogs_pin",
    "edition_matches",
    "is_self_titled",
    "self_titled_cover_check",
    "self_titled_cover_refusal",
    "year_of",
]
