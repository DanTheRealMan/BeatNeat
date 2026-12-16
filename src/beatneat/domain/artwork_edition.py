"""Edition facts the 0.7.69 cover ranking reads from titles and archive comments (roadmap 4).

Pure rules, no I/O:

* ``explicitness_from_text``: a release, track or file name that names its edition as clean
  ("Clean Version", "(Edited)", "[Censored]") or explicit ("Explicit", "Dirty", "Uncensored").
* ``sticker_comment``: a Cover Art Archive comment that marks the scan as carrying a sticker,
  an obi strip or a hype sticker ("front with hype sticker", "obi", "stickered shrinkwrap"),
  unless the comment says it is without one ("front without obi").
* ``single_titled``: a release title that names the song itself (the A-side, "A / B"), the
  usual title of a single.
* ``single_release_kind`` (0.7.70, roadmap 13): whether a release is a single, an EP or a
  release before 1970, for which artwork discovery asks the linked Discogs releases and
  searches Discogs for the song's 7-inch and 78 rpm releases.
"""

from __future__ import annotations

import re
from typing import Final, Literal

from beatneat.domain.album_title import album_title_key, base_album_title

type EditionAdvisory = Literal["explicit", "clean"]
# 0.7.70: the release kinds whose covers are a single's own sleeve or label.
type SingleReleaseKind = Literal["single", "ep", "pre_1970"]

PRE_LP_LAST_YEAR: Final = 1969
_STORE_SINGLE_TITLE = re.compile(r"\s(?:-|\N{EN DASH})\s+single\s*$|\(\s*single\s*\)\s*$", re.I)
_STORE_EP_TITLE = re.compile(r"\s(?:-|\N{EN DASH})\s+ep\s*$|\(\s*ep\s*\)\s*$", re.I)

# An edition qualifier: "(Clean)", "[Clean Version]", "- Edited", "Clean Edit", "(Censored)".
_CLEAN_EDITION = re.compile(
    r"(?<![\w'])(?:clean(?:ed)?(?:\s+(?:version|edit(?:ion)?|lp|album))?|edited(?:\s+version)?|"
    r"censored(?:\s+version)?|radio[- ]safe)(?![\w'])",
    re.IGNORECASE,
)
_EXPLICIT_EDITION = re.compile(
    r"(?<![\w'])(?:explicit(?:\s+(?:version|content|lyrics|edition))?|dirty(?:\s+version)?|"
    r"uncensored|parental advisory)(?![\w'])",
    re.IGNORECASE,
)
# A clean-edition word inside a title only counts as a qualifier: in parentheses or brackets,
# after a dash, or as the whole value (a MusicBrainz disambiguation: "clean").
_QUALIFIER = re.compile(r"\(([^()]*)\)|\[([^\[\]]*)\]|\s[-\N{EN DASH}\N{EM DASH}]\s+(.+)$")

# A sticker, obi or hype sticker on the scanned item.
_STICKER = re.compile(
    r"(?<![\w'])(?:(?:hype|promo(?:tional)?|price|barcode)\s+)?(?:sticker(?:s|ed)?|"
    r"obi(?:\s+strip)?|hype|shrink[- ]?wrap(?:ped)?|price[- ]?(?:tag|mark))(?![\w'])",
    re.IGNORECASE,
)
# Words that say the scan is without one: "front without obi", "no sticker", "sticker removed".
_WITHOUT = re.compile(
    r"(?<![\w'])(?:without|w/o|no|sans|minus|removed|before)(?![\w'])", re.IGNORECASE
)
_REMOVED_AFTER = re.compile(r"^\s*(?:removed|taken off|peeled off)\b", re.IGNORECASE)
_WITHOUT_WINDOW: Final = 3


def explicitness_from_text(*values: str | None) -> EditionAdvisory | None:
    """The edition a title, disambiguation or file name names: "clean", "explicit" or None.

    A whole value ("clean", a MusicBrainz disambiguation) or a qualifier ("Album (Clean)",
    "Song [Explicit Version]", "Album - Edited") counts; a word of the title itself does not
    ("Clean Up Woman"). The first value that names an edition decides; within one value a clean
    qualifier wins over an explicit one.
    """

    for value in values:
        if not value or not value.strip():
            continue
        text = " ".join(value.split())
        candidates = [text] if _whole_qualifier(text) else []
        candidates.extend(
            next(group for group in match.groups() if group is not None)
            for match in _QUALIFIER.finditer(text)
        )
        for part in candidates:
            if _CLEAN_EDITION.search(part):
                return "clean"
            if _EXPLICIT_EDITION.search(part):
                return "explicit"
    return None


def _whole_qualifier(text: str) -> bool:
    """``text`` is only an edition word or two ("clean", "explicit version", "edited")."""

    return bool(
        len(text.split()) <= 3
        and (
            (_CLEAN_EDITION.fullmatch(text.strip()) is not None)
            or (_EXPLICIT_EDITION.fullmatch(text.strip()) is not None)
        )
    )


def sticker_comment(comment: str | None) -> bool:
    """A Cover Art Archive comment marks a sticker, obi or hype sticker on the scanned item.

    "front with hype sticker", "Obi", "stickered shrinkwrap", "price tag" count; "front
    without obi", "no sticker", "sticker removed" do not.
    """

    if not comment or not comment.strip():
        return False
    for match in _STICKER.finditer(comment):
        before = comment[: match.start()].split()[-_WITHOUT_WINDOW:]
        if any(_WITHOUT.fullmatch(word.strip(",.;:()[]")) for word in before):
            continue
        if _REMOVED_AFTER.match(comment[match.end() :]):
            continue
        return True
    return False


def single_titled(release_title: str | None, song_title: str | None) -> bool:
    """A release titled as the song: "Let the Little Girl Dance", "A-Side / B-Side", "Song -
    Single"; the usual title of a single."""

    if not release_title or not song_title:
        return False
    song = album_title_key(base_album_title(song_title))
    if not song:
        return False
    base = base_album_title(release_title)
    sides = [part for part in re.split(r"\s+/\s+|\s*/\s*(?=[A-Z])", base) if part.strip()]
    return any(album_title_key(side) == song for side in (base, *sides[:1]))


# Two sides are named "A / B" (spaced, so "AC/DC" and "Either/Or" are one title).
_SIDES: Final = re.compile(r"\s+/\s+")


def a_side_title(album: str | None) -> str | None:
    """The A-side of a release titled "A-Side / B-Side" (0.7.87), else None.

    Example: Discogs knew "Lonely Pup (In a Christmas Shop)" (Parlophone
    45-R 4708) and "Till the End of Time" (Decca 18699) by their A-side; the search for the
    single's full "A / B" title found nothing.
    """

    if not album or not album.strip():
        return None
    sides = [part.strip() for part in _SIDES.split(album.strip()) if part.strip()]
    if len(sides) < 2 or album_title_key(sides[0]) == album_title_key(album):
        return None
    return sides[0]


def single_release_kind(
    *,
    release_types: tuple[str, ...] | list[str] = (),
    album: str | None = None,
    title: str | None = None,
    year: int | None = None,
) -> SingleReleaseKind | None:
    """ "single", "ep" or "pre_1970" for a release whose own sleeve or label artwork discovery
    asks Discogs for (0.7.70), else None.

    The MusicBrainz primary type decides when research stored one (a Single, an EP); without
    one a store's "- Single"/"- EP" title or a release titled as the song is a single. Any
    release dated before 1970 counts too (a 78 or a pre-LP single is often catalogued as an
    album). An Album group is never a single, however it is titled.
    """

    primary = str(next(iter(release_types), "") or "").strip().casefold()
    if primary == "single":
        return "single"
    if primary == "ep":
        return "ep"
    if not primary and album:
        if _STORE_SINGLE_TITLE.search(album) or single_titled(album, title):
            return "single"
        if _STORE_EP_TITLE.search(album):
            return "ep"
    if year is not None and year <= PRE_LP_LAST_YEAR:
        return "pre_1970"
    return None


__all__ = [
    "PRE_LP_LAST_YEAR",
    "EditionAdvisory",
    "SingleReleaseKind",
    "a_side_title",
    "explicitness_from_text",
    "single_release_kind",
    "single_titled",
    "sticker_comment",
]
