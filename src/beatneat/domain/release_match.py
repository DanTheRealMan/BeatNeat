"""Whether a file's tags already name a candidate's release (0.7.69, roadmap 7).

A review kept almost every Various Artists original whose tags already named the release of its
Review or rank-1 candidate, but an exact comparison failed on typography and a one-day date:
"Waiting To Exhale<U+2236> Original Soundtrack Album" 1995-11-14 against MusicBrainz's "Waiting to
Exhale: Original Soundtrack Album" 1995-11-13. These rules fold what does not
change the release:

* ``same_release_title``: the album titles' identity (``album_title_key``: case, accents,
  spacing and punctuation, "&"/"and", a leading "The"), after look-alike punctuation (U+2236
  RATIO and the others the tool repairs) and typographic quotes are read as their real
  characters, and "Vol."/"Vol"/"Volume" read alike;
* ``release_dates_agree``: two full dates at most one day apart, or the same year when either
  is only a year (and the same month when both name one).
"""

from __future__ import annotations

import re
from datetime import date, timedelta

from beatneat.domain.album_title import album_title_key
from beatneat.domain.artist_names import repair_lookalikes

_VOLUME = re.compile(r"(?<![\w])vol(?:ume)?\.?(?=\s*[\w])", re.IGNORECASE)
_TYPOGRAPHIC_QUOTES = str.maketrans(
    {chr(code): "'" for code in (0x2018, 0x2019, 0x201B, 0x2032, 0x02BC)}
    | {chr(code): '"' for code in (0x201C, 0x201D)}
)
_DATE = re.compile(r"^(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?")
_ONE_DAY = timedelta(days=1)


def release_title_key(value: str | None) -> str:
    """The folded identity of a release title (see the module docstring)."""

    if not value:
        return ""
    text = repair_lookalikes(value).translate(_TYPOGRAPHIC_QUOTES)
    return album_title_key(_VOLUME.sub("volume ", text))


def same_release_title(left: str | None, right: str | None) -> bool:
    """Both titles name the same release once typography is folded."""

    key = release_title_key(left)
    return bool(key) and key == release_title_key(right)


def release_dates_agree(file_date: str | None, release_date: str | None) -> bool:
    """The file's date names the release's date: within one day, or the same year (month).

    A release without a date contradicts nothing; a file without one names no date.
    """

    release = _parts(release_date)
    if release is None:
        return True
    tagged = _parts(file_date)
    if tagged is None:
        return False
    if tagged[0] is not None and release[0] is not None:
        return abs(tagged[0] - release[0]) <= _ONE_DAY
    year_left, month_left = tagged[1], tagged[2]
    year_right, month_right = release[1], release[2]
    if year_left != year_right:
        return False
    return month_left is None or month_right is None or month_left == month_right


def _parts(value: str | None) -> tuple[date | None, int, int | None] | None:
    match = _DATE.match((value or "").strip())
    if match is None:
        return None
    year = int(match.group(1))
    month = int(match.group(2)) if match.group(2) else None
    day = int(match.group(3)) if match.group(3) else None
    full: date | None = None
    if month is not None and day is not None:
        try:
            full = date(year, month, day)
        except ValueError:
            full = None
    return full, year, month


__all__ = ["release_dates_agree", "release_title_key", "same_release_title"]
