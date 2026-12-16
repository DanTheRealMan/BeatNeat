"""Artist, date and venue evidence for a live show's cover search."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from typing import Final
from urllib.parse import urlsplit

from beatneat.providers.representative_sources import artist_key
from beatneat.providers.wikimedia import (
    CommonsImage,
    license_allowed,
    license_class,
    wikimedia_image_url_permitted,
)

_DATE: Final = r"\d{4}-\d{2}-\d{2}"
_DATED_VENUE: Final = re.compile(
    rf"^(?P<first>{_DATE})(?:\s*[:\u2013\u2014,]\s*|\s+-\s+|\s+)(?P<after>.+)$"
    rf"|^(?P<before>.+?)(?:\s*,\s*|\s+\()(?P<last>{_DATE})\)?$"
)
_VENUE_PREFIX: Final = re.compile(r"^(?:live|recorded) at\s+", re.IGNORECASE)
_GENERIC_VENUES: Final = frozenset({"bootleg", "concert", "live", "live set", "unknown venue"})
_GENERIC_ACTS: Final = frozenset({"various", "various artists", "unknown", "unknown artist", "va"})
_POSTER_WORD: Final = r"(?:poster|flyer|handbill)"
_POSTER_MENTION: Final = re.compile(rf"\b{_POSTER_WORD}\b", re.IGNORECASE)
_LISTED_DATE: Final = (
    rf"(?:{_DATE}|\d{{1,2}} [A-Za-z]{{3,9}} \d{{4}}|[A-Za-z]{{3,9}} \d{{1,2}},? \d{{4}})"
)
_POSTER_LISTINGS: Final = (
    re.compile(
        rf"^(?:a |the )?(?:concert |show )?{_POSTER_WORD} (?:for|advertising) "
        rf"(?P<act>.+?) at (?P<venue>.+?) (?:on |, ?)(?P<day>{_LISTED_DATE})[.!]?$",
        re.IGNORECASE,
    ),
    re.compile(
        rf"^(?P<act>.+?) [-\u2013\u2014] (?P<venue>.+?) [-\u2013\u2014] "
        rf"(?P<day>{_LISTED_DATE}) (?:concert |show )?{_POSTER_WORD}$",
        re.IGNORECASE,
    ),
    re.compile(
        rf"^(?P<act>.+?) at (?P<venue>.+?) \((?P<day>{_LISTED_DATE})\) "
        rf"(?:concert |show )?{_POSTER_WORD}$",
        re.IGNORECASE,
    ),
)
_DATE_MENTION: Final = re.compile(rf"\b{_LISTED_DATE}\b")
_EVENT_SUFFIX: Final = re.compile(r"\s+(?:concert|show|performance)$", re.IGNORECASE)
_MONTHS: Final = (
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
)
_MONTH_NUMBER: Final = {
    name: index for index, month in enumerate(_MONTHS, start=1) for name in (month, month[:3])
}


@dataclass(frozen=True, slots=True)
class ShowPosterQuery:
    """A complete show identity. An album's release year cannot stand in for the show date."""

    act: str
    date: str
    venue: str

    @classmethod
    def from_album(cls, *, act: str | None, album: str | None) -> ShowPosterQuery | None:
        artist = " ".join((act or "").split())
        title = " ".join((album or "").split())
        if not artist or artist_key(artist) in _GENERIC_ACTS or not artist_key(artist):
            return None
        if len(artist) > 100 or len(title) > 500 or any(char in artist + title for char in "/\\"):
            return None
        match = _DATED_VENUE.fullmatch(title)
        if match is None:
            return None
        try:
            day = date.fromisoformat(match["first"] or match["last"])
        except ValueError:
            return None
        place = (match["after"] or match["before"]).partition(",")[0].strip()
        venue = _VENUE_PREFIX.sub("", place).strip()
        if (
            not venue
            or len(venue) > 100
            or not artist_key(venue)
            or artist_key(venue) in _GENERIC_VENUES
        ):
            return None
        return cls(artist, day.isoformat(), venue)

    def matches(self, *, act: str, date: str, venue: str) -> bool:
        """Only the named act at the dated venue identifies this show."""
        return (
            date == self.date
            and artist_key(act) == artist_key(self.act)
            and artist_key(venue) == artist_key(self.venue)
        )

    def search_text(self) -> str:
        """Only show facts are sent. The exact full date is checked in the returned record."""
        act = self.act.replace('"', " ")
        venue = self.venue.replace('"', " ")
        return f'"{act}" "{venue}" {self.date[:4]} poster'


def eligible_show_posters(
    query: ShowPosterQuery, images: Iterable[CommonsImage], licence_policy: str
) -> tuple[CommonsImage, ...]:
    """Compatible Commons poster records whose listed event agrees with the named show."""
    records = []
    for image in images:
        title = image.title.removeprefix("File:").rsplit(".", 1)[0].replace("_", " ")
        fields = tuple(
            clean
            for text in (title, image.description or "")
            if (clean := " ".join(text.split())) and len(clean) <= 500
        )
        listings = tuple(facts for text in fields if (facts := _listed_show(text)) is not None)
        records.append((image, fields, listings))
    act, venue = artist_key(query.act), artist_key(query.venue)
    other_acts = {
        name
        for _, _, listings in records
        for facts in listings
        if (name := artist_key(facts["act"])) and name != act
    }
    matching = []
    for image, fields, listings in records:
        if not _compatible_licence(image, licence_policy) or any(
            not query.matches(**facts) for facts in listings
        ):
            continue
        days = [_mentioned_dates(text) for text in fields]
        keys = [f" {artist_key(text)} " for text in fields]
        if any(day != query.date for dates in days for day in dates) or any(
            f" {other} " in key for other in other_acts for key in keys
        ):
            continue
        if any(
            _POSTER_MENTION.search(text)
            and f" {act} " in key
            and f" {venue} " in key
            and query.date in dates
            for text, key, dates in zip(fields, keys, days, strict=True)
        ):
            matching.append(image)
    return tuple(matching)


def _listed_show(text: str) -> dict[str, str] | None:
    for pattern in _POSTER_LISTINGS:
        match = pattern.fullmatch(text)
        if match is not None and (day := _date_key(match["day"])) is not None:
            act = _EVENT_SUFFIX.sub("", match["act"])
            if act != match["act"] and act.casefold().startswith(("a ", "an ")):
                act = act.partition(" ")[2]
            venue = match["venue"].partition(",")[0].strip()
            return {"act": act, "date": day, "venue": venue}
    return None


def _mentioned_dates(text: str) -> set[str]:
    return {
        day
        for match in _DATE_MENTION.finditer(text)
        if (day := _date_key(match.group())) is not None
    }


def _date_key(text: str) -> str | None:
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        pass
    pieces = text.replace(",", "").split()
    if len(pieces) != 3:
        return None
    first, second, year = pieces
    day, month = (first, second) if first.isdecimal() else (second, first)
    try:
        return date(int(year), _MONTH_NUMBER[month.casefold()], int(day)).isoformat()
    except (KeyError, ValueError):
        return None


def _compatible_licence(image: CommonsImage, policy: str) -> bool:
    if (
        not image.license_name
        or license_class(None, image.license_name, non_free=False) != image.license_class
        or not license_allowed(image.license_class, policy)
        or (image.restrictions or "").strip().casefold() not in {"", "none"}
        or not wikimedia_image_url_permitted(image.image_url)
    ):
        return False
    if not commons_poster_page_permitted(image.description_url):
        return False
    if image.license_class in {"attribution", "share_alike"}:
        family = "by" if image.license_class == "attribution" else "by-sa"
        return bool(image.author) and bool(
            re.fullmatch(
                rf"https://creativecommons\.org/licenses/{family}/[1-4]\.[05]/?",
                image.license_url or "",
            )
        )
    return image.attribution_required is not True


def commons_poster_page_permitted(url: str) -> bool:
    """A direct HTTPS link to the Commons file's source page."""

    try:
        page = urlsplit(url)
    except ValueError:
        return False
    return (
        page.scheme == "https"
        and page.netloc == "commons.wikimedia.org"
        and page.path.startswith("/wiki/File:")
        and len(page.path) > len("/wiki/File:")
        and not page.query
        and not page.fragment
    )


def commons_poster_license_url(image: CommonsImage) -> str | None:
    """The accepted licence link for a poster that already passed eligibility."""

    if image.license_class == "cc0":
        return "https://creativecommons.org/publicdomain/zero/1.0/"
    if image.license_class == "public_domain":
        return "https://creativecommons.org/publicdomain/mark/1.0/"
    return image.license_url


def poster_license_link_permitted(url: str) -> bool:
    return bool(
        re.fullmatch(
            r"https://creativecommons\.org/"
            r"(?:licenses/(?:by|by-sa)/[1-4]\.[05]|publicdomain/(?:mark|zero)/1\.0)/?",
            url,
        )
    )
