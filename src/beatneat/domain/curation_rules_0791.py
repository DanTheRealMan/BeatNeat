"""Pure helpers of the curation rules for credits, file names, two-title LPs, placeholder dates,
extra tracks, long versions, classical excerpts and title songs.

* Rule (bn): an album artist is the act's plain name, without an orchestra or accompaniment
  credit ("Neil Sedaka", not "Neil Sedaka with Stan Applebaum and His Orchestra"):
  :func:`split_accompaniment`.
* Rule (bc): a file name that says "instrumental", "a cappella" or "acapella" while the tags name
  the vocal song: :func:`version_word`.
* A 12-track LP titled after two of its songs ("Tell Me / The Mountain's High") is no single:
  :func:`is_two_title_lp`.
* MusicBrainz placeholder dates: "1960-01-01" from a catalog import is a year, not a day:
  :func:`year_only_placeholder`.
* "Making of", interview, commentary and video tracks are never a song's candidates:
  :func:`is_extra_track`.
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Final

# ---- rule (bn): accompaniment credits ----------------------------------------------------------

# Words that make a "with ..." or "and his ..." remainder an accompaniment credit.
_ACCOMPANIMENT_NOUNS: Final = (
    r"orchestra|orch\.?|chorus|choir|singers|strings|ensemble|band|combo|rhythm section|trio|"
    r"quartet|quintet|sextet|septet|octet|accompaniment|conductor|conducted|players|"
    r"orchester|orquesta|orchestre"
)
# "with X (and His) Orchestra", "accompanied by ...", "orchestra conducted by ...".
_WITH_ACCOMPANIMENT: Final = re.compile(
    r"\s*(?:,\s*)?(?:\bwith\b|\bw/|\baccompanied by\b|\bacc\.? by\b|\bconducted by\b|"
    r"\bcond\.? by\b|\bbacked by\b)\s+(?P<rest>.+)$",
    re.IGNORECASE,
)
# "X and His Orchestra", "X & Her Singers", "X and Their Band".
_OWN_ACCOMPANIMENT: Final = re.compile(
    rf"\s+(?:and|&)\s+(?:his|her|their)\s+(?P<rest>(?:[\w'.-]+\s+){{0,3}}?(?:{_ACCOMPANIMENT_NOUNS})"
    r"\b.*)$",
    re.IGNORECASE,
)
_NOUN: Final = re.compile(rf"\b(?:{_ACCOMPANIMENT_NOUNS})\b|\b(?:his|her|their)\b", re.IGNORECASE)


# 0.8.65: remembered by value (the Review queue asks for the same credits on every row).
@lru_cache(maxsize=32_768)
def split_accompaniment(credit: str | None) -> tuple[str, str, bool] | None:
    """``(plain name, accompaniment, explicit)`` of a credit that names its accompaniment, else
    None.

    ``explicit`` is True for a "with ...", "accompanied by ..." or "conducted by ..." credit
    whose remainder names an orchestra, chorus, singers, strings, band or the like ("Neil Sedaka
    with Stan Applebaum and His Orchestra"); such a credit is never the act's own name. A credit
    of the act's own ensemble ("Count Basie and His Orchestra") is not explicit: many acts are
    named that way, so the plain name is used only where the Library or Plex already knows it.
    """

    value = " ".join((credit or "").split())
    if not value:
        return None
    found = _WITH_ACCOMPANIMENT.search(value)
    if found is not None and found.start() > 0 and _NOUN.search(found.group("rest")):
        plain = value[: found.start()].strip(" ,")
        if plain:
            return plain, found.group("rest").strip(), True
    own = _OWN_ACCOMPANIMENT.search(value)
    if own is not None and own.start() > 0:
        plain = value[: own.start()].strip(" ,")
        if plain:
            return plain, value[own.start() :].strip(), False
    return None


# ---- rule (bc): a version word in the file name ------------------------------------------------

_VERSION_WORD: Final = re.compile(
    r"\b(instrumental|a[\s-]?cappella|acapella|acappella|a[\s-]capella)\b", re.IGNORECASE
)


def version_word(text: str | None) -> str | None:
    """The "instrumental" or "a cappella" word a file name or title carries (normalized to
    "instrumental" / "a cappella"), else None (0.7.91, rule (bc))."""

    found = _VERSION_WORD.search(text or "")
    if found is None:
        return None
    return "instrumental" if found.group(1).casefold() == "instrumental" else "a cappella"


# ---- the AGREE shortcut: an LP titled after two songs ------------------------------------------

_TWO_SIDES: Final = re.compile(r"\s+/\s+")
# A single carries at most this many tracks (two sides, a maxi-single's mixes); more is an LP.
SINGLE_MAXIMUM_TRACKS: Final = 4


def is_two_title_lp(album: str | None, track_total: int | None) -> bool:
    """An album titled after two songs ("Tell Me / The Mountain's High", "98.6 / Ain't Gonna
    Lie") with more than four tracks: an LP, not a single (a review shortcut that
    took such LPs for singles is wrong)."""

    if not album or track_total is None or track_total <= SINGLE_MAXIMUM_TRACKS:
        return False
    return len([part for part in _TWO_SIDES.split(album.strip()) if part.strip()]) >= 2


# ---- MusicBrainz placeholder dates -------------------------------------------------------------

_PLACEHOLDER: Final = re.compile(r"^(?P<year>\d{4})-01-01$")


def year_only_placeholder(date: str | None) -> str | None:
    """The year of a "YYYY-01-01" date, which a catalog import writes for a year alone (MusicBrainz
    "1960-01-01", "1983-01-01"), else None (0.7.91)."""

    found = _PLACEHOLDER.match((date or "").strip())
    return None if found is None else found.group("year")


def without_placeholder(date: str | None) -> str | None:
    """``date`` with a "YYYY-01-01" placeholder reduced to its year (0.7.91)."""

    year = year_only_placeholder(date)
    return year if year is not None else date


# ---- extra tracks: "making of", interviews, commentary, videos ---------------------------------

_EXTRA_TRACK: Final = re.compile(
    r"\b(?:the\s+)?making[\s-]+of\b|\bbehind[\s-]+the[\s-]+(?:scenes|song|music)\b|"
    r"\binterview\b|\bcommentary\b|\b(?:music\s+)?video\b|\bepk\b|\bdocumentary\b|"
    r"\bin[\s-]+conversation\b|\bspoken\s+introduction\b|\btrack[\s-]+by[\s-]+track\b",
    re.IGNORECASE,
)


def is_extra_track(title: str | None, disambiguation: str | None = None) -> bool:
    """A "making of", interview, commentary, documentary or video track, never a song's
    candidate (for example "Underage Thinking" must not be researched as a later album's
    'making of' track). A song whose own title names such a word ("Video Killed the Radio Star",
    "Interview" by a band) is judged by the file's title too: see
    :func:`names_extra_track_the_song_does_not`."""

    return bool(_EXTRA_TRACK.search(title or "") or _EXTRA_TRACK.search(disambiguation or ""))


def names_extra_track_the_song_does_not(
    candidate_title: str | None, candidate_disambiguation: str | None, song_title: str | None
) -> bool:
    """The candidate is an extra track (``is_extra_track``) while the file's song title names no
    such word ("The Making of Underage Thinking" for "Underage Thinking"; "Video Killed the Radio
    Star" stays a candidate of itself)."""

    return is_extra_track(candidate_title, candidate_disambiguation) and not is_extra_track(
        song_title
    )


# ---- long versions, classical excerpts and title songs (rules (bo)-(bt)) ------------------------

# Rule (bs): a long version of a song (not a remix): "(Long Version)", "(Long Mix)", "[Extended
# Version]", "(12\" Version)", "(Full Length Version)", "(Long Cut)".
_LONG_VERSION: Final = re.compile(
    r"[\(\[][^\)\]]*\b(?:long(?:\s+(?:version|mix|cut|edit))?|extended\s+version|"
    r"full[\s-]+length(?:\s+version)?|12\s*(?:\"|\u201d|''|-?\s*inch)\s*(?:version|single)?)\b"
    r"[^\)\]]*[\)\]]",
    re.IGNORECASE,
)


def names_long_version(text: str | None) -> bool:
    """A delimited qualifier names a long version ("Der Kommissar (Long Version)"); rule (bs)."""

    return bool(_LONG_VERSION.search(text or ""))


# Rule (bt): a classical excerpt: a work's movement, chorus or aria (title words, a catalogue
# number), by a classical performer (an orchestra, choir or ensemble), a classical composer, or
# a file whose genre says classical.
_CLASSICAL_TITLE: Final = re.compile(
    r"\b(?:chorus|symphon(?:y|ie)|concerto|sonata|overture|aria|requiem|cantata|oratorio|"
    r"prelude|fugue|nocturne|[eé]tude|minuet|menuetto|adagio|allegro|andante|largo|scherzo|"
    r"rondo|serenade|intermezzo|toccata|gloria|kyrie|ave\s+maria|hallelujah|messiah|"
    r"canon\s+in\s+d|ode\s+to\s+joy|bolero|op\.?\s*\d+|bwv\s*\d+|hwv\s*\d+|k\.\s*\d+)\b",
    re.IGNORECASE,
)
_CLASSICAL_PERFORMER: Final = re.compile(
    r"\b(?:orchestra|orchestre|orchester|philharmoni[ac]|symphony|sinfonia|chamber|choir|"
    r"chorale|chorus|ensemble|quartet|consort|camerata|academy\s+of|tabernacle|"
    r"handel|bach|mozart|beethoven|vivaldi|haydn|brahms|tchaikovsky|chopin|schubert|"
    r"mendelssohn|verdi|puccini|wagner|dvo[rř][aá]k|pachelbel|grieg|debussy|ravel|elgar|"
    r"holst|rachmaninoff|stravinsky|mahler|bizet|rossini|strauss|liszt|schumann|purcell|"
    r"albinoni|offenbach|saint-sa[eë]ns|orff|barber|copland)\b",
    re.IGNORECASE,
)


def is_classical_excerpt(
    title: str | None, artist: str | None = None, genre: str | None = None
) -> bool:
    """A classical excerpt (rule (bt)): a work's movement, chorus or aria by its title, and a
    classical performer or composer in the credit or title, or a classical genre ("Hallelujah
    Chorus" by the Mormon Tabernacle Choir or by Handel)."""

    text = title or ""
    if not _CLASSICAL_TITLE.search(text):
        return False
    return bool(
        "classical" in (genre or "").casefold()
        or _CLASSICAL_PERFORMER.search(artist or "")
        or _CLASSICAL_PERFORMER.search(text)
    )


# Rule (bo): the films of the James Bond series, whose title songs (by pop performers) sit on
# soundtracks credited to the score's composer (John Barry, George Martin, David Arnold ...).
JAMES_BOND_FILMS: Final = (
    "Dr. No",
    "From Russia with Love",
    "Goldfinger",
    "Thunderball",
    "You Only Live Twice",
    "On Her Majesty's Secret Service",
    "Diamonds Are Forever",
    "Live and Let Die",
    "The Man with the Golden Gun",
    "The Spy Who Loved Me",
    "Moonraker",
    "For Your Eyes Only",
    "Octopussy",
    "Never Say Never Again",
    "A View to a Kill",
    "The Living Daylights",
    "Licence to Kill",
    "GoldenEye",
    "Tomorrow Never Dies",
    "The World Is Not Enough",
    "Die Another Day",
    "Casino Royale",
    "Quantum of Solace",
    "Skyfall",
    "Spectre",
    "No Time to Die",
)


__all__ = [
    "JAMES_BOND_FILMS",
    "SINGLE_MAXIMUM_TRACKS",
    "is_classical_excerpt",
    "is_extra_track",
    "is_two_title_lp",
    "names_extra_track_the_song_does_not",
    "names_long_version",
    "split_accompaniment",
    "version_word",
    "without_placeholder",
    "year_only_placeholder",
]
