"""Pure helpers of the curation rules for dates, titles, copies and versions, and of the
contradictions audit. No I/O.

* dates (rules (at), (ak), (df)): :func:`date_parts`, :func:`date_precision`, :func:`dates_agree`,
  :func:`more_precise`, :func:`implausible_date_reason` (a promotional, placeholder or lone
  outlier date), :func:`same_month`;
* titles (rule (de)): :func:`is_other_script_stylization`, :func:`printed_title`;
* copies (rules (cy), (cz), (dc)): :func:`is_album_rip`, :func:`is_tape_rip_length`,
  :func:`names_remaster`;
* versions (rules (cw), (cx), (da)): :func:`names_twelve_inch`, :func:`names_remix_version`,
  :func:`same_recordings`.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence
from datetime import date
from typing import Final

from beatneat.domain.album_title import album_title_key, song_title_keys
from beatneat.domain.artist_names import repair_lookalikes

# ---- dates (rules (at), (ak), (df)) --------------------------------------------------------------

# MusicBrainz release statuses that never date an album (rule (x): promotional pressings are no
# proof; a bootleg or pseudo-release is no edition).
NON_ORIGINAL_STATUSES: Final = frozenset({"promotion", "bootleg", "pseudo-release", "cancelled"})
# Countries of a catalog import's placeholder ("XW" worldwide, "XE" Europe, none).
PLACEHOLDER_COUNTRIES: Final = frozenset({"", "xw", "xe"})
# Rule (df): a lone earliest edition this many days before every other official edition is an
# outlier (a season); MusicBrainz's date then needs another source's support.
LONE_OUTLIER_DAYS: Final = 90
_DATE: Final = re.compile(r"\A(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?")


def date_parts(value: str | None) -> tuple[int, ...] | None:
    """(year,), (year, month) or (year, month, day) of an ISO date; "YYYY-01-01" is a catalog
    import's placeholder for the year alone (0.7.91) and reads as (year,); None when invalid."""

    match = _DATE.match(" ".join((value or "").split()))
    if match is None:
        return None
    year = int(match.group(1))
    if year < 1000:
        return None
    if match.group(2) is None:
        return (year,)
    month = int(match.group(2))
    if not 1 <= month <= 12:
        return (year,)
    if match.group(3) is None:
        return (year, month)
    day = int(match.group(3))
    if not 1 <= day <= 31:
        return (year, month)
    if month == 1 and day == 1:
        return (year,)
    return (year, month, day)


def date_precision(value: str | None) -> int:
    """0 (none), 1 (year), 2 (month) or 3 (day); a "YYYY-01-01" placeholder is a year."""

    parts = date_parts(value)
    return 0 if parts is None else len(parts)


def dates_agree(first: str | None, second: str | None) -> bool:
    """Whether two dates agree at the precision both share (both must be dated)."""

    left, right = date_parts(first), date_parts(second)
    if left is None or right is None:
        return False
    shared = min(len(left), len(right))
    return left[:shared] == right[:shared]


def more_precise(own: str | None, other: str | None) -> bool:
    """Whether ``own`` agrees with ``other`` and is more precise (rule (at): a precise date is
    never cut to a bare year)."""

    return dates_agree(own, other) and date_precision(own) > date_precision(other)


def same_month(first: str | None, second: str | None) -> bool:
    """Both dated to at least the month and in the same month (rule (dg))."""

    left, right = date_parts(first), date_parts(second)
    return (
        left is not None
        and right is not None
        and len(left) >= 2
        and len(right) >= 2
        and left[:2] == right[:2]
    )


def _period_end(parts: tuple[int, ...]) -> date | None:
    """The last day a date of this precision can mean (a year: 31 December)."""

    try:
        if len(parts) >= 3:
            return date(parts[0], parts[1], parts[2])
        if len(parts) == 2:
            following = date(parts[0] + (parts[1] == 12), parts[1] % 12 + 1, 1)
            return date.fromordinal(following.toordinal() - 1)
        return date(parts[0], 12, 31)
    except ValueError:
        return None


def _period_start(parts: tuple[int, ...]) -> date | None:
    try:
        return date(parts[0], parts[1] if len(parts) > 1 else 1, parts[2] if len(parts) > 2 else 1)
    except ValueError:
        return None


def implausible_date_reason(
    value: str | None,
    *,
    status: str | None,
    country: str | None,
    raw_value: str | None = None,
    other_official_dates: Iterable[str | None] = (),
    supported: bool = False,
    outlier_days: int | None = LONE_OUTLIER_DAYS,
) -> str | None:
    """Why a MusicBrainz release date does not look right (rule (df)), or None.

    * ``promotion``: the release is a promotion, bootleg, pseudo-release or cancelled (rule (x));
    * ``placeholder``: a "YYYY-01-01" (``raw_value``) of a release without a country or released
      worldwide or in Europe, while every other official edition is dated in a later year (This
      Is Me...Then's no-country 2001-01-01 before the 2002-11-19 US release; the Romantics'
      1979-01-01 worldwide entry);
    * ``lone_outlier``: the only edition of its date, at least ``outlier_days`` (from the end of
      its year or month) before every other official edition, and no other source supports it
      (``supported``): Kelly Clarkson's Breakaway "2003" (one edition) against 2004-11-30.
      ``outlier_days`` None skips this test: by the dates alone an outlier looks like an
      original release with only later reissues, so it needs another source's contradiction.
    """

    if (status or "").casefold() in NON_ORIGINAL_STATUSES:
        return "promotion"
    parts = date_parts(value)
    if parts is None:
        return None
    others = [found for other in other_official_dates if (found := date_parts(other)) is not None]
    raw = " ".join((raw_value or value or "").split())
    if (
        re.fullmatch(r"\d{4}-01-01", raw)
        and (country or "").casefold() in PLACEHOLDER_COUNTRIES
        and others
        and min(other[0] for other in others) > parts[0]
    ):
        return "placeholder"
    if supported or not others or outlier_days is None:
        return None
    end = _period_end(parts)
    starts = sorted(start for other in others if (start := _period_start(other)) is not None)
    if end is None or not starts or starts[0] <= end:
        return None
    if (starts[0] - end).days >= outlier_days:
        return "lone_outlier"
    return None


# ---- identity (rule (cv)) ----------------------------------------------------------------------

# Rule (cv): a recording and the file run within this many seconds of each other (the length
# matches), and an AcoustID match this strong names the recording (the fingerprint matches).
LENGTH_MATCH_SECONDS: Final = 3.0
FINGERPRINT_MATCH_MINIMUM_SCORE: Final = 0.90


def length_agrees(recording_ms: int | None, file_seconds: float | None) -> bool:
    """Whether a recording's length and the file's agree within :data:`LENGTH_MATCH_SECONDS`
    (rule (cv))."""

    if recording_ms is None or file_seconds is None or recording_ms <= 0 or file_seconds <= 0:
        return False
    return abs(recording_ms / 1000.0 - file_seconds) <= LENGTH_MATCH_SECONDS


# ---- titles (rule (de)) ------------------------------------------------------------------------


def _letters(value: str) -> list[str]:
    return [character for character in value if character.isalpha()]


def _is_latin(character: str) -> bool:
    try:
        return "LATIN" in unicodedata.name(character)
    except ValueError:
        return False


def is_other_script_stylization(title: str | None, readable: str | None) -> bool:
    """``title`` is written in another script (Greek, Cyrillic, ...) than the Latin
    ``readable`` title of the same album: Ministry's "ΚΕΦΑΛΗΞΘ" for "Psalm 69"."""

    letters = _letters(title or "")
    other = _letters(readable or "")
    if not letters or not other:
        return False
    latin = sum(1 for character in letters if _is_latin(character))
    readable_latin = sum(1 for character in other if _is_latin(character))
    return latin * 2 < len(letters) and readable_latin * 2 > len(other)


def printed_title(title: str | None, *, group_title: str | None = None) -> str | None:
    """The album title as printed on the decided original edition (rule (de)): ``title`` with
    look-alike characters written as the real ones; a stylization in another script takes the
    readable release-group title; None without a title."""

    clean = " ".join(unicodedata.normalize("NFC", title or "").split())
    group = " ".join(unicodedata.normalize("NFC", group_title or "").split())
    if not clean:
        return repair_lookalikes(group) if group else None
    if group and is_other_script_stylization(clean, group):
        return repair_lookalikes(group)
    return repair_lookalikes(clean)


# ---- copies (rules (cy), (cz), (dc)) -------------------------------------------------------------

# Rule (cy): a complete album rip holds at least this many files of one album, and at least half
# of its folder's audio files.
ALBUM_RIP_MINIMUM_FILES: Final = 5
ALBUM_RIP_MINIMUM_SHARE: Final = 0.5
# Rule (cz): an approved copy this many seconds longer than its twin is a radio or tape rip
# started and stopped by hand (half a second either way for the decoders' rounding).
TAPE_RIP_SECONDS: Final = (4.0, 6.0)
TAPE_RIP_ROUNDING: Final = 0.5
_REMASTER: Final = re.compile(r"\bre-?master(?:ed|ing)?\b|\bdigitally\s+remastered\b", re.I)


def _fold(value: str | None) -> str:
    return " ".join(
        "".join(
            character if character.isalnum() else " "
            for character in unicodedata.normalize(
                "NFKD", repair_lookalikes(value or "").casefold()
            )
            if not unicodedata.combining(character)
        ).split()
    )


def is_album_rip(
    folder: Sequence[tuple[str | None, str | None]], album: str | None, album_artist: str | None
) -> bool:
    """Whether ``album`` by ``album_artist`` is a complete rip of its folder (rule (cy)):
    :data:`ALBUM_RIP_MINIMUM_FILES` or more of the folder's ``(album, album_artist)`` rows share
    the album and album artist, and they are at least half of the folder."""

    key = album_title_key(album)
    artist = _fold(album_artist)
    if not key or not folder:
        return False
    same = sum(
        1
        for row_album, row_artist in folder
        if album_title_key(row_album) == key and _fold(row_artist) == artist
    )
    return same >= ALBUM_RIP_MINIMUM_FILES and same >= ALBUM_RIP_MINIMUM_SHARE * len(folder)


def is_tape_rip_length(longer: float | None, shorter: float | None) -> bool:
    """Whether ``longer`` runs 4-6 seconds (half a second either way) longer than ``shorter``
    (rule (cz))."""

    if longer is None or shorter is None:
        return False
    low, high = TAPE_RIP_SECONDS
    difference = longer - shorter
    return low - TAPE_RIP_ROUNDING <= difference <= high + TAPE_RIP_ROUNDING


def names_remaster(*texts: str | None) -> bool:
    """Whether a title, album or edition names a remaster ("(2011 Remaster)", "Remastered",
    "Digitally Remastered"): rule (dc)'s quality evidence."""

    return any(_REMASTER.search(text or "") for text in texts)


# ---- versions (rules (cw), (cx), (da)) -----------------------------------------------------------

_TWELVE_INCH: Final = re.compile(r"\b12\s*(?:\"|”|''|-?\s*inch)|\bmaxi[\s-]?single\b", re.I)
_REMIX_VERSION: Final = re.compile(r"\bre-?mix(?:ed)?\b|\bmix\)|\bmix\]", re.I)
# Rule (da): the share of the independent debut's songs the later major-label album must carry.
SAME_RECORDINGS_SHARE: Final = 0.5


def names_twelve_inch(*texts: str | None) -> bool:
    """A 12-inch or maxi single's title or disambiguation (rule (cw))."""

    return any(_TWELVE_INCH.search(text or "") for text in texts)


def names_remix_version(title: str | None) -> bool:
    """A track title naming a remix ("Won't Back Down (Remix)", "Live Wire (Dance Mix)"): rule
    (cx)'s album version an album titles a remix."""

    return bool(_REMIX_VERSION.search(title or ""))


def same_recordings(first: Iterable[str], second: Iterable[str]) -> bool:
    """Whether the album ``second`` carries at least half of the songs of ``first`` (by title):
    the independent debut a major-label album replaced with the same recordings (rule (da))."""

    songs = {min(keys) for title in first if (keys := song_title_keys(title))}
    later = {key for title in second for key in song_title_keys(title)}
    if not songs:
        return False
    return len(songs & later) >= SAME_RECORDINGS_SHARE * len(songs)


__all__ = [
    "ALBUM_RIP_MINIMUM_FILES",
    "ALBUM_RIP_MINIMUM_SHARE",
    "FINGERPRINT_MATCH_MINIMUM_SCORE",
    "LENGTH_MATCH_SECONDS",
    "LONE_OUTLIER_DAYS",
    "NON_ORIGINAL_STATUSES",
    "PLACEHOLDER_COUNTRIES",
    "SAME_RECORDINGS_SHARE",
    "TAPE_RIP_SECONDS",
    "date_parts",
    "date_precision",
    "dates_agree",
    "implausible_date_reason",
    "is_album_rip",
    "is_other_script_stylization",
    "is_tape_rip_length",
    "length_agrees",
    "more_precise",
    "names_remaster",
    "names_remix_version",
    "names_twelve_inch",
    "printed_title",
    "same_month",
    "same_recordings",
]
