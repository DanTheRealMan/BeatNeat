"""Approvals that wrote other values than their candidate (0.8.x, unreleased; part C).

Example: Herman's Hermits "There's a Kind of Hush" carried a Various Artists
album ("Heartbreakers, Vol. 2", 1997). Research had proposed the right original album ("There's a
Kind of Hush All Over the World", 1967), and Full Auto recorded its approval against that
candidate, but the approval's values were the file's own compilation values: Full Auto's
identity-only route (moderate evidence, ``full_auto_moderate_evidence`` =
``apply_confident_fields``) writes the title, artist and composer research is sure of and keeps
the album, album artist, date, genre, producer and publisher it is not. Apply then marked the
candidate applied, so the album never went to Review. Since 0.8.x such an approval is recorded as
what it is (``KEPT_RELEASE_PROVIDER``) and Apply leaves the candidate a proposal; the approvals
recorded before are found by ``review.approval_divergence.audit``.

This module is the audit's pure part: it compares what an approval wrote (its decision's values,
and the file's album artist while the file still carries the written album) with its candidate's
values in title, artist, album, album artist and date, and classifies the difference:

``owner_values``
    a manual approval: the reviewer's own values (Keep current, values supplied in Review).
    Manual approvals are exempt from every album recheck; they are counted, never listed for
    repair.
``punctuation_only``
    every difference is punctuation, capitals, diacritics or look-alike characters (U+2236 RATIO
    for a colon, U+2044 FRACTION SLASH for a slash, typographic quotes and dashes, "&" for
    "and").
``legitimate``
    the written values are right by the current rules: the candidate's album is a compilation (no
    rule moves a track onto one), the file is on the earlier of two artist albums, the written
    album is the candidate's album under its base title, a soundtrack the song first appeared on
    (ruling al, or ``album_choice_va_original_later_album`` = ``keep_va_original``), a single
    much earlier than the candidate's album (``album_choice_single_much_later_album``), or only
    the title or artist the evidence left in doubt was kept.
``genuine``
    the file carries another album than the candidate and the rules choose the candidate: a
    compilation (or a Various Artists album that is no proven original) against the act's album
    or single, a later artist album against an earlier one, a single against the album the rules
    take (``album_choice_single_later_album``), a soundtrack that came after the act's album, or a
    reissue date kept on the candidate's own album. Only these go back to Review.
``unclear``
    the rules cannot order them without a person: two compilations, missing dates, a soundtrack
    against a later artist album (whether that album counts depends on its editions, ruling a).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final, Literal

from beatneat.application.album_spelling import related_acts
from beatneat.application.release_policy import (
    HITS_COMPILATION_LEAD_MARKER,
    VA_ORIGINAL_MARKER,
    looks_like_compilation_title,
    looks_like_soundtrack_title,
)
from beatneat.domain.album_title import album_title_key, base_album_title
from beatneat.domain.automatic_album_guards import single_release
from beatneat.domain.curation_rules_0792 import is_hits_compilation_title
from beatneat.domain.duplicate_copies import compilation_series
from beatneat.domain.identification import (
    KEPT_RELEASE_PROVIDER,
    MANUAL_VALUES_PROVIDER,
    carries_exact_values,
)

DivergenceClass = Literal["genuine", "legitimate", "punctuation_only", "unclear", "owner_values"]
CLASSES: Final[tuple[DivergenceClass, ...]] = (
    "genuine",
    "legitimate",
    "punctuation_only",
    "unclear",
    "owner_values",
)
FIELDS: Final = ("title", "artist", "album", "album_artist", "date")
AlbumRole = Literal["compilation", "va_original", "single", "artist_album"]
Level = Literal["punctuation", "different"]
_VARIOUS: Final = frozenset({"various artists", "various artist", "various"})
# Look-alike characters and what they stand for (code points, so no look-alike is in the source).
_LOOKALIKES: Final = str.maketrans(
    {
        **{chr(code): ":" for code in (0x2236,)},  # RATIO
        **{chr(code): "/" for code in (0x2044, 0x2215)},  # FRACTION and DIVISION SLASH
        **{chr(code): "-" for code in (0x2010, 0x2011, 0x2012, 0x2013, 0x2014, 0x2015)},
        **{chr(code): "'" for code in (0x2018, 0x2019, 0x201B, 0x2032)},
        **{chr(code): '"' for code in (0x201C, 0x201D, 0x201E, 0x2033)},
        chr(0x2024): ".",  # ONE DOT LEADER (a leading dot written as U+2024)
        chr(0x2026): "...",
        chr(0x00A0): " ",
    }
)
_NOT_WORD: Final = re.compile(r"[\W_]+")
_AMPERSAND: Final = re.compile(r"\s*&\s*")

# The sentences a proposal reopened for Review ends with (``review.approval_divergence.reopen``),
# and the plain reasons Review's Why area shows for them (``application/why_rules.py``).
REOPEN_COMPILATION_MARKER: Final = "reopened after an automatic approval kept a compilation v1"
REOPEN_KEPT_ALBUM_MARKER: Final = "reopened after an automatic approval kept another album v1"
REOPEN_COMPILATION_REASON: Final = (
    "An earlier automatic approval wrote the file's old compilation album instead of this proposal."
)
REOPEN_KEPT_ALBUM_REASON: Final = (
    "An earlier automatic approval kept the file's old album instead of this proposal."
)

# The plain reasons the audit gives each row (no rule codes).
REASONS: Final[Mapping[str, str]] = {
    "owner_values": "A manual approval: the reviewer's own values, which no recheck changes.",
    "punctuation_only": "Only punctuation, capitals or look-alike characters differ.",
    "candidate_compilation": (
        "The proposal's album is a compilation; the rules never move a track onto one."
    ),
    "same_base_album": "The file is on the proposal's own album under its base title.",
    "earlier_artist_album": "The file is on an earlier album of the act than the proposal.",
    "soundtrack_first": "The file is on the soundtrack the song first appeared on.",
    "va_original_kept": (
        "The file is on the soundtrack or compilation the song first appeared on, which the "
        "settings keep over a later artist album."
    ),
    "single_much_earlier": (
        "The file is on the act's single, much earlier than the proposal's album, which the "
        "settings keep."
    ),
    "single_before_album_kept": (
        "The file is on the act's single, which the settings keep over the later album."
    ),
    "identity_in_doubt": (
        "Only the title or artist the evidence left in doubt was kept from the file."
    ),
    "written_compilation": (
        "An earlier automatic approval wrote the file's old compilation album instead of this "
        "proposal."
    ),
    "later_artist_album": (
        "An earlier automatic approval kept a later album of the act instead of this proposal's "
        "earlier one."
    ),
    "single_takes_album": (
        "An earlier automatic approval kept the single instead of the album the rules take."
    ),
    "album_before_single": (
        "An earlier automatic approval kept a later single instead of the album released first."
    ),
    "soundtrack_after_album": (
        "An earlier automatic approval kept a soundtrack that came after the act's own album."
    ),
    "reissue_date_kept": (
        "An earlier automatic approval kept a reissue's date instead of the album's original date."
    ),
    "va_original_first": (
        "An earlier automatic approval kept a later artist album instead of the soundtrack or "
        "compilation the song first appeared on, which the settings keep."
    ),
    "first_artist_album_kept": (
        "The file is on the act's own album, which the rules take over an earlier soundtrack or "
        "compilation."
    ),
    "both_compilations": "Both albums are compilations; a person decides.",
    "soundtrack_later_album": (
        "The file is on a soundtrack and the proposal is a later artist album; whether that album "
        "counts depends on its editions, so a person decides."
    ),
    "dates_unknown": "The albums cannot be ordered without their dates; a person decides.",
    "exact_values": "The approval named exact values of a reviewer or a twin; a person decides.",
    "album_artist_only": "Only the album artist differs; a person decides.",
    "other": "The rules cannot order these albums; a person decides.",
}


@dataclass(frozen=True, slots=True)
class Values:
    """One side of the comparison."""

    title: str | None = None
    artist: str | None = None
    album: str | None = None
    album_artist: str | None = None
    date: str | None = None

    def document(self) -> dict[str, str | None]:
        return {
            "title": self.title,
            "artist": self.artist,
            "album": self.album,
            "album_artist": self.album_artist,
            "date": self.date,
        }


@dataclass(frozen=True, slots=True)
class Policy:
    """The album-choice settings the classification reads (their defaults are the rules')."""

    va_original_later_album: str = "first_artist_album"
    single_later_album: str = "later_album"
    single_much_later_album: str = "keep_single"
    much_later_album_years: int = 5
    album_before_single: str = "album"


@dataclass(frozen=True, slots=True)
class Classification:
    divergence_class: DivergenceClass
    reason: str
    fields: dict[str, Level] = field(default_factory=dict)
    written_role: AlbumRole | None = None
    candidate_role: AlbumRole | None = None

    @property
    def reason_text(self) -> str:
        return REASONS.get(self.reason, self.reason)


def folded(value: str | None) -> str:
    """A value with punctuation, capitals, diacritics and look-alike characters folded away."""

    text = unicodedata.normalize("NFKC", value or "").translate(_LOOKALIKES)
    text = unicodedata.normalize("NFKD", text.casefold())
    text = "".join(character for character in text if not unicodedata.combining(character))
    text = _AMPERSAND.sub(" and ", text)
    return _NOT_WORD.sub("", text)


def year(value: str | None) -> int | None:
    text = (value or "").strip()
    return int(text[:4]) if len(text) >= 4 and text[:4].isdigit() else None


def various(value: str | None) -> bool:
    return " ".join((value or "").split()).casefold() in _VARIOUS


def text_level(written: str | None, candidate: str | None) -> Level | None:
    """None when the two are the same; punctuation-level or a real difference otherwise. A
    missing candidate value claims nothing."""

    if not (candidate or "").strip():
        return None
    if (written or "") == (candidate or ""):
        return None
    if not (written or "").strip():
        return "different"
    return "punctuation" if folded(written) == folded(candidate) else "different"


def date_level(written: str | None, candidate: str | None) -> Level | None:
    """Dates compare by their year: a more or less precise date of the same year is the same."""

    wanted = year(candidate)
    if wanted is None:
        return None
    return None if year(written) == wanted else "different"


def album_artist_level(written: str | None, candidate: str | None) -> Level | None:
    if not (candidate or "").strip() or not (written or "").strip():
        return None
    if (written or "") == (candidate or ""):
        return None
    if various(written) != various(candidate):
        return "different"
    if folded(written) == folded(candidate) or related_acts(written, candidate):
        return "punctuation"
    return "different"


def album_role(
    album: str | None,
    album_artist: str | None,
    *,
    title: str | None = None,
    summary: str | None = None,
) -> AlbumRole | None:
    """The role of an album in the album-choice rules, from its title, album artist and (for a
    candidate) research's markers: ``compilation``, ``va_original`` (a soundtrack or cast album,
    or research's Various Artists original), ``single`` or ``artist_album``."""

    if not (album or "").strip():
        return None
    text = album or ""
    notes = (summary or "").casefold()
    if HITS_COMPILATION_LEAD_MARKER.casefold() in notes:
        return "compilation"
    is_various = various(album_artist)
    if compilation_series(text) is not None or looks_like_compilation_title(
        text, soundtrack_titles=False
    ):
        return "compilation"
    if is_various and is_hits_compilation_title(text):
        return "compilation"
    if looks_like_soundtrack_title(text) or (is_various and VA_ORIGINAL_MARKER.casefold() in notes):
        return "va_original"
    if is_various:
        # A Various Artists album research proved no original of: a compilation.
        return "compilation"
    if single_release(album=text):
        return "single"
    song = album_title_key(base_album_title((title or "").split("(")[0].split("[")[0]))
    if song and album_title_key(base_album_title(text)) == song:
        return "single"
    return "artist_album"


def candidate_album_artist(
    album_artist: str | None, artist: str | None, role: AlbumRole | None
) -> str | None:
    """The album artist a candidate implies when research recorded none: the act for its own
    album or single, Various Artists for a soundtrack or compilation original."""

    if (album_artist or "").strip():
        return album_artist
    if role in {"artist_album", "single"}:
        return artist
    if role == "va_original":
        return "Various Artists"
    return None


def compare(written: Values, candidate: Values) -> dict[str, Level]:
    """The fields whose written value differs from the candidate's, with the level."""

    levels: dict[str, Level | None] = {
        "title": text_level(written.title, candidate.title),
        "artist": text_level(written.artist, candidate.artist),
        "album": text_level(written.album, candidate.album),
        "album_artist": album_artist_level(written.album_artist, candidate.album_artist),
        "date": date_level(written.date, candidate.date),
    }
    return {name: level for name, level in levels.items() if level is not None}


def classify(
    *,
    origin: str,
    decision_provider: str,
    candidate_provider: str,
    written: Values,
    candidate: Values,
    candidate_summary: str | None = None,
    policy: Policy | None = None,
) -> Classification | None:
    """The class of one approval's divergence (see the module), or None when the written values
    are the candidate's."""

    rules = policy or Policy()
    written_role = album_role(written.album, written.album_artist, title=written.title)
    candidate_role = album_role(
        candidate.album, candidate.album_artist, title=candidate.title, summary=candidate_summary
    )
    implied = Values(
        title=candidate.title,
        artist=candidate.artist,
        album=candidate.album,
        album_artist=candidate_album_artist(
            candidate.album_artist, candidate.artist, candidate_role
        ),
        date=candidate.date,
    )
    levels = compare(written, implied)
    if not levels:
        return None

    def result(divergence_class: DivergenceClass, reason: str) -> Classification:
        return Classification(divergence_class, reason, levels, written_role, candidate_role)

    if origin == "manual" or decision_provider == MANUAL_VALUES_PROVIDER:
        return result("owner_values", "owner_values")
    real = {name for name, level in levels.items() if level == "different"}
    if not real:
        return result("punctuation_only", "punctuation_only")
    if carries_exact_values(candidate_provider) and decision_provider != KEPT_RELEASE_PROVIDER:
        return result("unclear", "exact_values")
    if "album" not in real:
        if real <= {"title", "artist"}:
            return result("legitimate", "identity_in_doubt")
        if "date" in real:
            kept, wanted = year(written.date), year(candidate.date)
            if kept is not None and wanted is not None and wanted < kept:
                return result("genuine", "reissue_date_kept")
            return result("unclear", "dates_unknown" if kept is None else "other")
        return result("unclear", "album_artist_only")
    if album_title_key(base_album_title(written.album or "")) == album_title_key(
        base_album_title(candidate.album or "")
    ):
        kept, wanted = year(written.date), year(candidate.date)
        if kept is not None and wanted is not None and wanted < kept:
            return result("genuine", "reissue_date_kept")
        return result("legitimate", "same_base_album")
    kept_year, wanted_year = year(written.date), year(candidate.date)
    if candidate_role == "compilation":
        if written_role == "compilation":
            return result("unclear", "both_compilations")
        return result("legitimate", "candidate_compilation")
    if written_role == "compilation":
        return result("genuine", "written_compilation")
    if written_role == "va_original":
        if candidate_role == "va_original":
            return result("unclear", "other")
        if kept_year is None or wanted_year is None:
            return result("unclear", "dates_unknown")
        if wanted_year < kept_year:
            return result("genuine", "soundtrack_after_album")
        if wanted_year == kept_year:
            return result("legitimate", "soundtrack_first")
        if rules.va_original_later_album == "keep_va_original":
            return result("legitimate", "va_original_kept")
        return result("unclear", "soundtrack_later_album")
    if kept_year is None or wanted_year is None:
        return result("unclear", "dates_unknown")
    if written_role == "single" and candidate_role == "artist_album":
        if wanted_year < kept_year:
            return result(
                "genuine" if rules.album_before_single == "album" else "unclear",
                "album_before_single",
            )
        if wanted_year - kept_year > rules.much_later_album_years:
            if rules.single_much_later_album == "keep_single":
                return result("legitimate", "single_much_earlier")
            return result("genuine", "single_takes_album")
        if rules.single_later_album == "original_single":
            return result("legitimate", "single_before_album_kept")
        return result("genuine", "single_takes_album")
    if written_role == "artist_album" and candidate_role in {"artist_album", "single"}:
        if wanted_year < kept_year:
            return result("genuine", "later_artist_album")
        if wanted_year > kept_year:
            return result("legitimate", "earlier_artist_album")
        return result("unclear", "other")
    if written_role == "artist_album" and candidate_role == "va_original":
        if wanted_year >= kept_year:
            return result("legitimate", "earlier_artist_album")
        if rules.va_original_later_album == "keep_va_original":
            return result("genuine", "va_original_first")
        return result("legitimate", "first_artist_album_kept")
    return result("unclear", "other")


def policy_from(settings: object) -> Policy:
    """The classification's policy from saved settings (any object with the fields)."""

    return Policy(
        va_original_later_album=str(
            getattr(settings, "album_choice_va_original_later_album", "first_artist_album")
        ),
        single_later_album=str(getattr(settings, "album_choice_single_later_album", "later_album")),
        single_much_later_album=str(
            getattr(settings, "album_choice_single_much_later_album", "keep_single")
        ),
        much_later_album_years=int(getattr(settings, "album_choice_much_later_album_years", 5)),
        album_before_single=str(getattr(settings, "album_choice_album_before_single", "album")),
    )


__all__ = [
    "CLASSES",
    "FIELDS",
    "REASONS",
    "REOPEN_COMPILATION_MARKER",
    "REOPEN_COMPILATION_REASON",
    "REOPEN_KEPT_ALBUM_MARKER",
    "REOPEN_KEPT_ALBUM_REASON",
    "Classification",
    "Policy",
    "Values",
    "album_role",
    "classify",
    "compare",
    "folded",
    "policy_from",
]
