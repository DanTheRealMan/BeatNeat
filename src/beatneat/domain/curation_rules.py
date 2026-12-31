"""Value lists of the curation rules for dates, spellings and Various Artists, pure and without I/O.

* Rule (ak) (``album_choice_date_source_order``): the order of the sources whose release date
  wins when the sources disagree (:func:`date_source_order`).
* Rule (af) (``artist_name_preferred_spellings``): the band's preferred spelling of its name
  ("98°", not "98 Degrees"), as "variant = preferred" pairs (:func:`preferred_spellings`).
* Rule (ag) (``album_choice_charity_ensemble``): the charity ensembles whose recordings keep album
  artist Various Artists (:data:`CHARITY_ENSEMBLES`, :func:`is_charity_ensemble`).
* The split-repair scope (``plex_various_artists_convention_albums``): the convention albums a
  library files under Various Artists by design ("Comedy", "Test Tones").
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from typing import Final

from beatneat.domain.name_lists import split_names

# ---- rule (ak): the date sources -----------------------------------------------------------------

# musicbrainz: MusicBrainz's own date of the album (its release group's first release);
# catalog_consensus: two or more independent catalogs agreeing on one year within two years
# (0.7.8); discogs, wikidata (Wikipedia's structured data), apple (Apple Music), deezer: that
# catalog's own date of the album.
DATE_SOURCES: Final = ("musicbrainz", "catalog_consensus", "discogs", "wikidata", "apple", "deezer")
DEFAULT_DATE_SOURCE_ORDER: Final = ("musicbrainz", "catalog_consensus")
# The legacy order: only an agreement of catalogs overrides MusicBrainz; else Review.
LEGACY_DATE_SOURCE_ORDER: Final = ("catalog_consensus",)
# A catalog source's provider key in the catalog answers (``WikidataOriginalAlbumMatch``).
DATE_SOURCE_PROVIDER_KEYS: Final = {
    "discogs": "discogs",
    "wikidata": "wikidata",
    "apple": "itunes",
    "deezer": "deezer",
}


def date_source_order(value: str | Iterable[str]) -> tuple[str, ...]:
    """The sources of ``album_choice_date_source_order``, in order, each once.

    Comma-separated names (case and spaces ignored; "itunes" means apple, "wikipedia" wikidata);
    an empty order lets every disagreement wait for Review.
    """

    parts = value.replace(";", ",").split(",") if isinstance(value, str) else list(value)
    aliases = {"itunes": "apple", "apple music": "apple", "wikipedia": "wikidata"}
    order: list[str] = []
    for part in parts:
        name = "_".join(str(part).casefold().split()).replace("-", "_")
        if not name:
            continue
        name = aliases.get(name.replace("_", " "), name)
        if name not in DATE_SOURCES:
            raise ValueError(
                f"Unknown date source {part!r}: use musicbrainz, catalog_consensus, discogs, "
                "wikidata, apple or deezer."
            )
        if name in order:
            raise ValueError(f"The date source {name!r} is named twice.")
        order.append(name)
    return tuple(order)


# ---- rule (af): preferred spellings --------------------------------------------------------------

_PAIR_SEPARATOR = re.compile(r"\s*(?:=>|=)\s*")
MAX_PREFERRED_SPELLINGS: Final = 64


def preferred_spellings(value: str) -> tuple[tuple[str, str], ...]:
    """The (variant, preferred) pairs of ``artist_name_preferred_spellings``.

    "98 Degrees = 98°; The Beatles = Beatles": pairs separated by
    semicolons or new lines, each "variant = preferred" (1-200 characters each side, no control
    characters), each variant once; at most 64 pairs. Empty: no preferred spelling.
    """

    pairs: list[tuple[str, str]] = []
    seen: set[str] = set()
    for raw in re.split(r"[;\n]", value or ""):
        entry = " ".join(raw.split())
        if not entry:
            continue
        parts = _PAIR_SEPARATOR.split(entry, maxsplit=1)
        if len(parts) != 2 or not parts[0].strip() or not parts[1].strip():
            raise ValueError(
                f"A preferred spelling is 'variant = preferred' (e.g. 98 Degrees = 98°): {entry!r}."
            )
        variant, preferred = (" ".join(part.split()) for part in parts)
        for name in (variant, preferred):
            if len(name) > 200 or any(ord(character) < 32 for character in name):
                raise ValueError(f"An artist name is 1-200 characters: {name!r}.")
        folded = variant.casefold()
        if folded in seen:
            raise ValueError(f"The variant {variant!r} is named twice.")
        seen.add(folded)
        pairs.append((variant, preferred))
    if len(pairs) > MAX_PREFERRED_SPELLINGS:
        raise ValueError(f"At most {MAX_PREFERRED_SPELLINGS} preferred spellings may be named.")
    return tuple(pairs)


def preferred_spellings_text(pairs: Iterable[tuple[str, str]]) -> str:
    return "; ".join(f"{variant} = {preferred}" for variant, preferred in pairs)


# ---- rule (ag): charity ensembles ----------------------------------------------------------------

# Ensembles of many artists recorded for a charity (MusicBrainz credits the recording to the
# ensemble): USA for Africa "We Are the World" (1985), Band Aid "Do They Know It's Christmas?"
# (1984) and its successors, Artists United Against Apartheid "Sun City" (1985), Hear 'n Aid
# "Stars" (1986), Ferry Aid "Let It Be" (1987), Voices That Care (1991), Artists for Haiti "We
# Are the World 25 for Haiti" (2010) ... Names that are also ordinary bands' (Northern Lights)
# are left to album_choice_charity_ensemble_names.
CHARITY_ENSEMBLES: Final = (
    "USA for Africa",
    "U.S.A. for Africa",
    "Band Aid",
    "Band Aid II",
    "Band Aid 20",
    "Band Aid 30",
    "Artists United Against Apartheid",
    "Hear 'n Aid",
    "Ferry Aid",
    "Voices That Care",
    "Artists for Haiti",
    "Helping Haiti",
    "Artists Against AIDS Worldwide",
    "Artists for Grenfell",
    "Rock Aid Armenia",
)


def name_list(value: str, *, label: str, maximum: int = 64) -> tuple[str, ...]:
    """Names separated by commas or semicolons, or one per line (``name_lists``): 1-120 characters
    each, named once, at most ``maximum``."""

    names: list[str] = []
    for part in split_names(value):
        name = " ".join(part.split())
        if not name:
            continue
        if len(name) > 120 or any(ord(character) < 32 for character in name):
            raise ValueError(f"A {label} is 1-120 characters: {name!r}.")
        if name.casefold() in {existing.casefold() for existing in names}:
            raise ValueError(f"The {label} {name!r} is named twice.")
        names.append(name)
    if len(names) > maximum:
        raise ValueError(f"At most {maximum} {label}s may be named.")
    return tuple(names)


def _ensemble_key(value: str | None) -> str:
    text = unicodedata.normalize("NFKD", value or "").casefold()
    text = "".join(character for character in text if not unicodedata.combining(character))
    text = text.replace("&", " and ")
    return "".join(character for character in text if character.isalnum())


_BUILT_IN_KEYS: Final = frozenset(_ensemble_key(name) for name in CHARITY_ENSEMBLES)


def is_charity_ensemble(credit: str | None, extra: Iterable[str] = ()) -> bool:
    """The credit (its primary act, before a featured guest) is a charity ensemble."""

    if not credit:
        return False
    primary = re.split(r"\s+(?:feat\.?|ft\.?|featuring|with)\s+", credit, maxsplit=1, flags=re.I)
    key = _ensemble_key(primary[0])
    if not key:
        return False
    return key in _BUILT_IN_KEYS or key in {_ensemble_key(name) for name in extra}


# ---- rule (ac): the order of a multi-artist credit -----------------------------------------------

_CREDIT_NAME_SPLIT = re.compile(r"\s*(?:,|&|\+|/|\band\b|\bwith\b|\bx\b)\s*", re.IGNORECASE)


def credit_names(value: str | None) -> tuple[str, ...]:
    """The names a joined credit lists ("George Michael & Elton John" -> both), folded for
    comparison; one name for a credit without a joiner."""

    parts = [" ".join(part.casefold().split()) for part in _CREDIT_NAME_SPLIT.split(value or "")]
    return tuple(part for part in parts if part)


def reordered_credit(left: str | None, right: str | None) -> bool:
    """The two credits list the same two or more names in another order (0.7.90, rule (ac)):
    "Elton John & George Michael" and "George Michael & Elton John"."""

    first, second = credit_names(left), credit_names(right)
    return len(first) >= 2 and first != second and sorted(first) == sorted(second)


# ---- the split-repair scope: convention albums filed under Various Artists ----------------------

DEFAULT_CONVENTION_ALBUMS: Final = ("Comedy", "Test Tones")


def convention_album_key(value: str | None) -> str:
    return " ".join((value or "").casefold().split())


__all__ = [
    "CHARITY_ENSEMBLES",
    "DATE_SOURCES",
    "DATE_SOURCE_PROVIDER_KEYS",
    "DEFAULT_CONVENTION_ALBUMS",
    "DEFAULT_DATE_SOURCE_ORDER",
    "LEGACY_DATE_SOURCE_ORDER",
    "MAX_PREFERRED_SPELLINGS",
    "convention_album_key",
    "credit_names",
    "date_source_order",
    "is_charity_ensemble",
    "name_list",
    "preferred_spellings",
    "preferred_spellings_text",
    "reordered_credit",
]
