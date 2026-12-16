"""Album-title identity shared by artwork ranking and reviewer-album searches (0.7.30).

The artwork ranking compared a provider's album title with the Review candidate's album through
``_album_title_key`` and ``_base_album_title`` (0.7.19). Since 0.7.30 the catalog searches for a
reviewer-supplied album (``review.approve_values``) match album titles the same way, and a main
title before a subtitle names the album too: the reviewer's "No Quarter" (Page & Plant, 1994) is
MusicBrainz's "No Quarter: Jimmy Page & Robert Plant Unledded", and "Aladdin: Original Motion
Picture Soundtrack" (1992) is the "Aladdin" soundtrack. Since 0.7.94 (part B) so does
the title a presenter's prefix introduces: MusicBrainz's "P. Diddy & Bad Boy Records Present... We
Invented the Remix" is Deezer's "We Invented The Remix".
"""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

_TRAILING_QUALIFIER = re.compile(
    r"\s*(?:\([^()]*\)|\[[^\[\]]*\]|-\s+(?:single|ep))\s*$", re.IGNORECASE
)
# A subtitle follows a colon or a spaced dash: "No Quarter: Jimmy Page & Robert Plant Unledded",
# "Golden Grass - Their Greatest Hits".
_SUBTITLE_SEPARATOR = re.compile(r"\s*:\s+|\s+[-\N{EN DASH}\N{EM DASH}]\s+")
# A 1960s album named for its hit: Sandy Posey's 1967 LP is "Sandy Posey Featuring "I Take It
# Back"" on Discogs, the reviewer's "I Take It Back".
_OPEN_QUOTES = "\"'" + chr(0x201C) + chr(0x2018)
_CLOSE_QUOTES = "\"'" + chr(0x201D) + chr(0x2019)
_FEATURED_HIT = re.compile(
    r"(?:^|\s)(?:featuring|including|introducing)\s+["
    + _OPEN_QUOTES
    + r"](?P<hit>.+?)["
    + _CLOSE_QUOTES
    + r"]\s*$",
    re.IGNORECASE,
)
# A subtitle that numbers a part of a series names another album of it ("Greatest Hits: Volume
# 2"), so its main title alone is not the album's.
_SERIES_SUBTITLE = re.compile(
    r"^(?:vol(?:ume)?|part|pt|disc|cd|chapter|book|no)\b\.?|^\d+$|^[ivxlc]+$", re.IGNORECASE
)
# 0.7.94 (part B): a presenter's prefix ("P. Diddy & Bad Boy Records Present... We
# Invented the Remix", "Bazmark Inq. Presents Something For Everybody", "Eminem Presents: The
# Re-Up"): the presented title names the album. A separator (colon, dash, ellipsis) may follow
# "Present(s)" and must follow "Present" ("The Present Tense" is no presenter's title); without
# one the presented title of "Presents" has two words or more and starts with a capital, a digit
# or a quote, not with a preposition ("Santa's Presents for You", "Christmas Presents From Elvis").
_PRESENTER = re.compile(
    r"^(?P<presenter>\S.*?)\s+(?P<verb>presents?)(?![\w'])\s*"
    r"(?P<separator>:|-|\N{EN DASH}|\N{EM DASH}|\.{2,}|\N{HORIZONTAL ELLIPSIS})?\s*"
    r"(?P<title>\S.*)$",
    re.IGNORECASE,
)
_PRESENTED_SERIES_PART = re.compile(
    r"^(?:(?:vol(?:ume)?|part|pt|disc|cd|chapter|book|no)\.?\s*(?:\d+|[ivxlc]+)|\d+)\s*$",
    re.IGNORECASE,
)
_PRESENTED_TITLE_START = re.compile(r"[A-Z0-9\"'\N{LEFT DOUBLE QUOTATION MARK}]")
_NOT_A_PRESENTED_TITLE = frozenset(
    {"for", "from", "of", "to", "by", "with", "and", "in", "on", "under", "at"}
)


@lru_cache(maxsize=16_384)
def album_title_key(value: str | None) -> str:
    """Case, accent, spacing and punctuation-free identity of an album title.

    "&" reads "and" and a leading "The" is dropped; spacing and punctuation are not identity:
    "S·P·Y·S" is "Spys", "The Letter/Neon Rainbow" is "The Letter / Neon Rainbow".
    """

    if not value:
        return ""
    folded = unicodedata.normalize("NFKD", value.casefold().replace("&", " and "))
    words = "".join(
        character if character.isalnum() else " "
        for character in folded
        if not unicodedata.combining(character)
    ).split()
    if words and words[0] == "the":
        words = words[1:]
    return "".join(words)


def base_album_title(title: str) -> str:
    """Strip trailing qualifiers: "Come Away with Me (Remastered)", "Paranoid - Single"."""

    stripped = title
    while True:
        shorter = _TRAILING_QUALIFIER.sub("", stripped).strip()
        if not shorter or shorter == stripped:
            return stripped
        stripped = shorter


def main_album_title(title: str) -> str | None:
    """The main title before a subtitle, or None when the title has no (non-series) subtitle.

    "No Quarter: Jimmy Page & Robert Plant Unledded" is "No Quarter"; "Greatest Hits: Volume 2"
    has a series subtitle and no main title of its own.
    """

    base = base_album_title(title)
    parts = _SUBTITLE_SEPARATOR.split(base, maxsplit=1)
    if len(parts) != 2:
        return None
    head, subtitle = parts[0].strip(), parts[1].strip()
    if not head or not subtitle or _SERIES_SUBTITLE.search(subtitle):
        return None
    return head


def presented_album_title(title: str | None) -> str | None:
    """The title a presenter's prefix introduces, or None (0.7.94, part B).

    "P. Diddy & Bad Boy Records Present... We Invented the Remix" is "We Invented the Remix"
    (MusicBrainz group 4d7f9341; Deezer's album is "We Invented The Remix"), "Bazmark Inq.
    Presents Something For Everybody (Music From The House Of Iona)" is "Something For Everybody
    (Music From The House Of Iona)" (Discogs master 278046, Baz Luhrmann's "Something for
    Everybody"). "Christmas Presents", "Santa's Presents for You" and "Music Presented by ..." have
    none.
    """

    clean = " ".join((title or "").split())
    match = _PRESENTER.match(clean)
    if match is None:
        return None
    presented = match.group("title").strip()
    words = base_album_title(presented).split()
    if match.group("separator") is None and (
        match.group("verb").casefold() != "presents"
        or len(words) < 2
        or not _PRESENTED_TITLE_START.match(presented)
        or words[0].strip("\"'").casefold() in _NOT_A_PRESENTED_TITLE
    ):
        return None
    if not album_title_key(base_album_title(presented)) or _PRESENTED_SERIES_PART.match(presented):
        # A presented "Volume 2" names a part of the presenter's series, not an album of its own.
        return None
    return presented


def album_title_keys(title: str | None) -> frozenset[str]:
    """Every key that names this album: the title, without trailing qualifiers, its main title,
    the hit it is named for and (0.7.94) the title a presenter's prefix introduces."""

    if not title:
        return frozenset()
    keys = {album_title_key(title), album_title_key(base_album_title(title))}
    main = main_album_title(title)
    if main is not None:
        keys.add(album_title_key(main))
    featured = _FEATURED_HIT.search(base_album_title(title))
    if featured is not None:
        keys.add(album_title_key(featured.group("hit")))
    presented = presented_album_title(title)
    if presented is not None:
        keys.update((album_title_key(presented), album_title_key(base_album_title(presented))))
        presented_main = main_album_title(presented)
        if presented_main is not None:
            keys.add(album_title_key(presented_main))
    keys.discard("")
    return frozenset(keys)


def album_titles_match(provider_title: str | None, album: str | None) -> bool:
    """A provider's album title names the same album as ``album`` (0.7.30).

    Exactly or without a trailing qualifier ("The Man With the Golden Gun (Original Motion
    Picture Soundtrack)"), by a main title before a subtitle, or by the quoted hit an album is
    named for ('Sandy Posey Featuring "I Take It Back"'), on either side. "The Kings Are Here
    and More" is not "The Kings Are Here", nor is the single "I Take It Back / The Boy I Love"
    the album "I Take It Back".
    """

    return bool(album_title_keys(provider_title) & album_title_keys(album))


# 0.7.71: a song title's leading parenthetical ("(We're Gonna) Rock Around the Clock") and a
# trailing one that names the song another way ("Rock!! (Rock Around The Clock)").
_LEADING_PARENTHETICAL = re.compile(r"^\s*\([^()]*\)\s*")
_TRAILING_PARENTHETICAL = re.compile(r"\(([^()]+)\)\s*$")


def song_title_keys(title: str | None) -> frozenset[str]:
    """Every key that names this song title (0.7.71).

    The album-title keys (a trailing qualifier, a leading "The", case and punctuation are not
    identity: "The Tennessee Waltz" is "Tennessee Waltz", "Louie, Louie" is "Louie Louie"),
    the title without a leading parenthetical ("(We're Gonna) Rock Around the Clock" is "Rock
    Around the Clock") and a trailing parenthetical that names the song another way ("Rock!!
    (Rock Around The Clock)").
    """

    if not title:
        return frozenset()
    keys = set(album_title_keys(title))
    without_leading = _LEADING_PARENTHETICAL.sub("", title).strip()
    if without_leading and without_leading != title.strip():
        keys.update(album_title_keys(without_leading))
    trailing = _TRAILING_PARENTHETICAL.search(title)
    if trailing is not None and trailing.start() > 0:
        keys.add(album_title_key(trailing.group(1)))
    keys.discard("")
    return frozenset(keys)


def song_titles_match(provider_title: str | None, song: str | None) -> bool:
    """A provider's title of one side names the same song as ``song`` (0.7.71)."""

    return bool(song_title_keys(provider_title) & song_title_keys(song))


def song_search_title(title: str) -> str:
    """The title a catalog search asks for (0.7.71): without a leading parenthetical, trailing
    qualifiers or a leading "The", so "(We're Gonna) Rock Around the Clock" and "The Tennessee
    Waltz" find every spelling of the song ("Rock Around The Clock", "Tennessee Waltz")."""

    core = base_album_title(_LEADING_PARENTHETICAL.sub("", title).strip()) or title.strip()
    words = core.split()
    if len(words) > 1 and words[0].casefold() == "the":
        core = " ".join(words[1:])
    return core


# Left/right/reversed single quotation marks and the prime read "'"; double ones read '"'.
_TYPOGRAPHIC_QUOTES = str.maketrans(
    {chr(code): "'" for code in (0x2018, 0x2019, 0x201B, 0x2032)}
    | {chr(code): '"' for code in (0x201C, 0x201D)}
)


def ascii_quotes(value: str) -> str:
    """Search typographic quotes as the ASCII ones catalogs index (0.7.30).

    The reviewer's "He Ain't Heavy, He's My Brother" was written with U+2019 apostrophes.
    """

    return value.translate(_TYPOGRAPHIC_QUOTES)
