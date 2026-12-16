"""Pure helpers of the curation rules for near-match mixes, split singles, acoustic and live
versions, hits compilations and placeholder values. No I/O.

* (bu) a soundtrack mix whose fingerprint is close to, but does not match, the album version:
  :func:`is_near_match` (a Chromaprint bit error over 0.15, the match threshold, and at most 0.30)
  and :func:`similar_length`;
* (bw) a single split between two acts: :func:`split_single_acts`;
* (by) an acoustic or live re-recording's album or title: :func:`names_acoustic_or_live`;
* a Various Artists hits, budget or reissue compilation title:
  :func:`is_hits_compilation_title`.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from typing import Final, Protocol

from beatneat.domain.chromaprint import MATCH_BIT_ERROR_RATE, MIN_OVERLAP_ITEMS

# Rule (bu): two fingerprints of one recording differ in under 15 % of their bits
# (``MATCH_BIT_ERROR_RATE``); another recording of the song in 30 % or more. Between them lies
# another mix of the same recording (for example 0.15-0.30 for the Days of
# Thunder "Knockin' on Heaven's Door" against the Use Your Illusion II copy).
NEAR_MATCH_MAXIMUM_BIT_ERROR: Final = 0.30
# A mix of the album recording runs about as long: the lengths differ by at most this share.
NEAR_MATCH_LENGTH_SHARE: Final = 0.08


def is_near_match(bit_error_rate: float | None, overlap_items: int | None = None) -> bool:
    """A fingerprint comparison close to, but not, a match (rule (bu)): a bit error rate over
    ``MATCH_BIT_ERROR_RATE`` and at most ``NEAR_MATCH_MAXIMUM_BIT_ERROR`` over at least
    ``MIN_OVERLAP_ITEMS`` aligned items (when the overlap is known)."""

    if bit_error_rate is None:
        return False
    if overlap_items is not None and overlap_items < MIN_OVERLAP_ITEMS:
        return False
    return MATCH_BIT_ERROR_RATE < bit_error_rate <= NEAR_MATCH_MAXIMUM_BIT_ERROR


def similar_length(first: float | None, second: float | None) -> bool:
    """Two lengths within ``NEAR_MATCH_LENGTH_SHARE`` of the longer one (rule (bu))."""

    if first is None or second is None or first <= 0 or second <= 0:
        return False
    return abs(first - second) <= max(first, second) * NEAR_MATCH_LENGTH_SHARE


class _CreditedRelease(Protocol):
    @property
    def primary_type(self) -> str | None: ...

    @property
    def artist_credit(self) -> str | None: ...

    @property
    def artist_credit_names(self) -> tuple[str, ...] | None: ...


_SPLIT_CREDIT: Final = re.compile(r"\s+/\s+")
_VARIOUS: Final = frozenset({"various artists", "various artist", "various"})


def _key(value: str) -> str:
    folded = "".join(
        character if character.isalnum() else " "
        for character in unicodedata.normalize("NFKD", value.casefold())
        if not unicodedata.combining(character)
    )
    words = folded.split()
    if words and words[0] == "the":
        words = words[1:]
    return " ".join(words)


def split_single_acts(release: _CreditedRelease) -> tuple[str, ...] | None:
    """The acts of a single split between acts (rule (bw)), A-side first, or None.

    A Single or EP whose credit names two or more acts joined by " / " (MusicBrainz's split
    credit: "Victor Young and His Singing Strings / Bing Crosby"), or whose credit names are
    two and its credit joins them with " / ". A Various Artists credit is no split."""

    if (release.primary_type or "").casefold() not in {"single", "ep"}:
        return None
    credit = " ".join((release.artist_credit or "").split())
    if not credit or _key(credit) in _VARIOUS or " / " not in credit:
        return None
    parts = tuple(part.strip() for part in _SPLIT_CREDIT.split(credit) if part.strip())
    if len(parts) < 2 or any(_key(part) in _VARIOUS for part in parts):
        return None
    return parts


def split_single_act_of(acts: Sequence[str], recording_artist: str | None) -> str | None:
    """The act of ``acts`` the recording's credit names (its own side), or None."""

    if not recording_artist:
        return None
    wanted = _key(recording_artist)
    if not wanted:
        return None
    for act in acts:
        key = _key(act)
        if key and (key == wanted or key.startswith(f"{wanted} ") or wanted.startswith(f"{key} ")):
            return act
    return None


# Rule (by): an acoustic, unplugged or live album or take.
_ACOUSTIC_OR_LIVE: Final = re.compile(
    r"\b(?:unplugged|acoustic(?:ally)?|stripped|live|in\s+concert|sessions?)\b", re.IGNORECASE
)


def names_acoustic_or_live(text: str | None) -> bool:
    """An album or recording title naming an acoustic, unplugged or live version (rule (by)):
    "Unplugged", "Acoustic Sessions", "Live at ...", "(acoustic)"."""

    return bool(_ACOUSTIC_OR_LIVE.search(text or ""))


# Finding 4: a Various Artists hits, budget or reissue compilation: a decade ("Pure 80's", "The
# 60s"), a chart or series brand ("Now", "Hits", "Smash", "Top 40", "Pure"), a budget or reissue
# wording ("Classics", "Gold", "Essential", "Ultimate", "Legends", "Favourites", "Remember").
_HITS_COMPILATION_TITLE: Final = re.compile(
    r"\b(?:(?:19|20)?\d0['\u2019]?s|hits?|now|pure|smash(?:es)?|top\s+\d+|chart|classics?|"
    r"gold(?:en)?|essential|ultimate|legends?|favou?rites?|remember|greatest|anthems?|"
    r"collection|decade|jukebox|oldies|revival|platinum|mega|massive|number\s+ones?)\b",
    re.IGNORECASE,
)


def is_hits_compilation_title(title: str | None) -> bool:
    """A Various Artists compilation title of a hits, budget or reissue series : "Pure
    80's", "Now 12", "Smash Hits", "Gold Classics"."""

    return bool(_HITS_COMPILATION_TITLE.search(unicodedata.normalize("NFKC", title or "")))


# Placeholder values some approved copies carry. MusicBrainz's
# "[standalone recordings]" release, Picard's "[non-album tracks]", an unknown album; the Unix
# epoch as a date. They are missing values, never an album or a date two copies agree on.
#
# 0.7.93: only the full epoch date ("1970-01-01", also with a time of day) and the zero dates
# are placeholders. The year "1970" alone is a real release year (Clarence Carter "Patches",
# Five Stairsteps "O-o-h Child"): treating it as a placeholder would drop the date of every 1970
# song as evidence in matching and the contradictions audit. "1970-01" is kept too.
_PLACEHOLDER_ALBUMS: Final = frozenset(
    {
        "[standalone recordings]",
        "[non-album tracks]",
        "[unknown]",
        "[no album]",
        "unknown album",
        "-",
    }
)
_PLACEHOLDER_DATES: Final = frozenset({"1970-01-01", "0000", "0000-00", "0000-00-00"})
# An epoch timestamp: "1970-01-01T00:00:00Z", "1970-01-01 00:00:00".
_EPOCH_TIMESTAMP: Final = re.compile(r"^1970-01-01[T ]00:00(?::00(?:\.0+)?)?(?:Z|[+-]00:?00)?$")


def is_placeholder_album(album: str | None) -> bool:
    """An empty album or a placeholder ("[Standalone Recordings]", "[non-album tracks]")."""

    return " ".join((album or "").split()).casefold() in _PLACEHOLDER_ALBUMS | {""}


def is_placeholder_date(date: str | None) -> bool:
    """A placeholder date: the full Unix epoch date ("1970-01-01", or an epoch timestamp) or
    zeros. The year "1970" and the month "1970-01" are real dates (0.7.93). An empty date is
    missing too but is no placeholder value."""

    value = " ".join((date or "").split())
    return value in _PLACEHOLDER_DATES or bool(_EPOCH_TIMESTAMP.match(value))


def without_placeholder_album(album: str | None) -> str | None:
    """``album``, or None for an empty or placeholder album."""

    return None if is_placeholder_album(album) else album


def without_placeholder_date(date: str | None) -> str | None:
    """``date``, or None for a placeholder or empty date."""

    return None if not (date or "").strip() or is_placeholder_date(date) else date


__all__ = [
    "NEAR_MATCH_LENGTH_SHARE",
    "NEAR_MATCH_MAXIMUM_BIT_ERROR",
    "is_hits_compilation_title",
    "is_near_match",
    "is_placeholder_album",
    "is_placeholder_date",
    "names_acoustic_or_live",
    "similar_length",
    "split_single_act_of",
    "split_single_acts",
    "without_placeholder_album",
    "without_placeholder_date",
]
