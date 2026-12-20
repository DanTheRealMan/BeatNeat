"""Pure helpers of the curation rules for demo albums, score cues, BBC sessions, radio edits and
B-sides collections. No I/O.

* (bz) an act's own demo album: :func:`is_demo_title`, :func:`is_demo_release`,
  :func:`replaces_songs` (a later album carrying most of the demo's songs);
* (ca) a score cue: :func:`film_key`, :func:`names_score`;
* (cb) an archival BBC recording: :func:`is_bbc_title`, :func:`within_one_year`;
* (cd) a radio edit: :func:`names_radio_edit`;
* (cf) a B-sides collection: :func:`is_b_sides_title`.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from datetime import date
from typing import Final, Protocol

# Rule (bz): a demo album's title ("Demos 2004", "The Demos", "Demo Tape", "Demo 1999").
_DEMO_TITLE: Final = re.compile(r"\bdemos?\b|\bdemo\s+tapes?\b", re.IGNORECASE)
# Rule (bz): the share of the demo album's songs a later album must carry to replace it.
REPLACED_SONG_SHARE: Final = 0.5
# Rule (cb): a BBC album ("BBC Sessions", "Live at the BBC", "At the Beeb", "The Peel Sessions").
_BBC_TITLE: Final = re.compile(
    r"\bbbc\b|\bbeeb\b|\bpeel\s+sessions?\b|\bradio\s+1\s+sessions?\b|\bmaida\s+vale\b",
    re.IGNORECASE,
)
# Rule (cd): a radio edit, radio version, single edit or single version.
_RADIO_EDIT: Final = re.compile(r"\b(?:radio|single)\s+(?:edit|version|mix)\b", re.IGNORECASE)
# Rule (cf): a B-sides collection ("B-Sides", "The B Sides", "Rarities", "Odds & Sods").
_B_SIDES_TITLE: Final = re.compile(
    r"\bb[\s-]?sides?\b|\brarities\b|\bodds\s*(?:&|and|n)\s*sods\b|\bflip\s*sides?\b",
    re.IGNORECASE,
)
# Rule (ca): a score album's title.
_SCORE_TITLE: Final = re.compile(r"\bscore\b", re.IGNORECASE)
# Soundtrack wording a film key drops ("Original Motion Picture Soundtrack", "Music From").
_SOUNDTRACK_WORDS: Final = re.compile(
    r"\b(?:original|motion|picture|soundtrack|score|music|from|inspired|by|the|film|movie|"
    r"ost|songs?|and|of|o\s*s\s*t|television|series|tv|selections?|highlights?|album|"
    r"expanded|deluxe|edition)\b",
    re.IGNORECASE,
)


def _fold(value: str) -> str:
    return "".join(
        character if character.isalnum() else " "
        for character in unicodedata.normalize("NFKD", value.casefold())
        if not unicodedata.combining(character)
    )


def is_demo_title(title: str | None) -> bool:
    """A title naming demos ("Demos 2004", "The Demo Tape")."""

    return bool(_DEMO_TITLE.search(title or ""))


class _TypedRelease(Protocol):
    @property
    def title(self) -> str: ...

    @property
    def release_group_title(self) -> str | None: ...

    @property
    def primary_type(self) -> str | None: ...

    @property
    def secondary_types(self) -> tuple[str, ...]: ...


def is_demo_release(release: _TypedRelease) -> bool:
    """An act's demo album (rule (bz)): MusicBrainz's secondary type Demo, or an Album or EP
    titled as demos."""

    secondary = {kind.casefold() for kind in release.secondary_types}
    if "demo" in secondary:
        return True
    if (release.primary_type or "album").casefold() not in {"album", "ep"}:
        return False
    return is_demo_title(release.title) or is_demo_title(release.release_group_title)


def _song_key(title: str) -> str:
    base = re.split(r"\s*[\(\[]", title, maxsplit=1)[0]
    return " ".join(_fold(base).split())


def replaces_songs(demo_titles: Iterable[str], album_titles: Iterable[str]) -> bool:
    """A later album carries at least ``REPLACED_SONG_SHARE`` of the demo album's songs (rule
    (bz): a later regular album replaces it with the same songs). Titles compare without a
    bracketed qualifier ("(Demo)", "(2004 version)"), case and punctuation."""

    demo = {key for title in demo_titles if (key := _song_key(title))}
    album = {key for title in album_titles if (key := _song_key(title))}
    if not demo:
        return False
    return len(demo & album) >= REPLACED_SONG_SHARE * len(demo)


def is_bbc_title(title: str | None) -> bool:
    """A BBC session album's title (rule (cb))."""

    return bool(_BBC_TITLE.search(title or ""))


def names_radio_edit(text: str | None) -> bool:
    """A title or file name naming a radio edit, radio version, single edit or single version
    (rule (cd))."""

    return bool(_RADIO_EDIT.search(text or ""))


def is_b_sides_title(title: str | None) -> bool:
    """A B-sides or rarities collection's title (rule (cf))."""

    return bool(_B_SIDES_TITLE.search(title or ""))


def names_score(title: str | None) -> bool:
    """A score album's title (rule (ca): "Original Score", "Original Motion Picture Score")."""

    return bool(_SCORE_TITLE.search(title or ""))


def film_key(title: str | None) -> str:
    """The film a soundtrack title names, without the soundtrack wording ("Top Gun: Original
    Motion Picture Soundtrack" and "Top Gun (Original Score)" both "top gun")."""

    folded = _fold(title or "")
    return " ".join(_SOUNDTRACK_WORDS.sub(" ", folded).split())


def same_film(left: str | None, right: str | None) -> bool:
    """Two soundtrack titles name the same film (rule (ca))."""

    first, second = film_key(left), film_key(right)
    if not first or not second:
        return False
    return first == second or first.startswith(f"{second} ") or second.startswith(f"{first} ")


def _parts(value: str | None) -> tuple[int, ...] | None:
    match = re.fullmatch(r"(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?", (value or "").strip())
    if match is None:
        return None
    return tuple(int(part) for part in match.groups() if part is not None)


def within_one_year(first: str | None, second: str | None) -> bool | None:
    """Whether ``second`` came at most a year after ``first`` (rule (cb)), at the precision both
    dates share: 365 days for two full dates, 12 months for two months, one calendar year for
    years. A ``second`` before ``first`` is within. None when either date is missing."""

    left, right = _parts(first), _parts(second)
    if left is None or right is None:
        return None
    shared = min(len(left), len(right))
    if shared >= 3:
        try:
            gap = (date(*right[:3]) - date(*left[:3])).days
        except ValueError:
            return None
        return gap <= 365
    if shared == 2:
        return (right[0] * 12 + right[1]) - (left[0] * 12 + left[1]) <= 12
    return right[0] - left[0] <= 1


__all__ = [
    "REPLACED_SONG_SHARE",
    "film_key",
    "is_b_sides_title",
    "is_bbc_title",
    "is_demo_release",
    "is_demo_title",
    "names_radio_edit",
    "names_score",
    "replaces_songs",
    "same_film",
    "within_one_year",
]
