"""Privacy-safe filename/proposal agreement policy and aggregate diagnostics."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path
from typing import Final, Literal, cast

from beatneat.application.known_genres import is_known_genre
from beatneat.application.metadata_comparison import metadata_values_differ
from beatneat.application.release_policy import (
    ORIGINAL_ALBUM_VERIFICATION_MARKER,
    fold_latin_diacritics,
    looks_like_compilation_title,
    proposal_requires_original_album_recheck,
    title_is_catalog_identifier,
    title_is_number_code,
)
from beatneat.domain.artist_alphabet import same_artist_in_another_alphabet
from beatneat.domain.artist_credit import primary_artist_credit
from beatneat.domain.duration import duration_integrity_tolerance_seconds
from beatneat.domain.identification import CandidateProposal, CandidateRecord, ReviewQueueItem
from beatneat.domain.naming_parts import names_a_year, names_without_year, without_leading_year
from beatneat.domain.upload_labels import without_upload_labels

FilenameAgreement = Literal[
    "no_explicit_filename",
    "agrees",
    "title_conflict",
    "artist_conflict",
    "title_and_artist_conflict",
]

# 0.9.2: also "02-07 - ", the disc and the track as BeatNeat writes them.
_LEADING_TRACK_NUMBER = re.compile(r"^\s*(?:\d{1,2}-\d{1,3}\s+-\s+|\d{1,3}(?:[._]\s*|\s+-\s+))")
# A file manager's duplicate-copy marker is not part of the song title (0.7.18): this library's
# "Artist - Title-Copy(1).mp3" and Windows Explorer's "Artist - Title - Copy (2).mp3". A title
# that merely ends in the word ("Carbon Copy") has neither the hyphen nor the separator form.
_DUPLICATE_COPY_SUFFIX = re.compile(
    r"(?:-\s*copy\s*\(\d{1,3}\)|\s+-\s+copy(?:\s*\(\d{1,3}\))?)\s*$", re.IGNORECASE
)
_NUMBERED_TITLE_COMPONENT = re.compile(r"^\s*\d{1,3}(?:[._-]\s*|\s+)(?P<title>.+)$")
# A track number followed only by whitespace ("15 Title - Artist"), not "15 - " or "15.".
_BARE_TRACK_NUMBER_PREFIX = re.compile(r"^\s*\d{1,3}\s+(?![-\N{EN DASH}\N{EM DASH}.\s])")
_POSSIBLE_FILENAME_SPACING = re.compile(r"[\s_\[(]")
_IDENTITY_SEPARATOR = re.compile(r"\s+[-\N{EN DASH}\N{EM DASH}]\s+")
_BRACKETED_SUFFIX = re.compile(r"\s*[\[(]([^\])]+)[\])]\s*$")
_IDENTITY_VARIANTS = (
    "radio edit",
    "radio version",
    "single version",
    "dj edit",
    "dj mix",
    "club mix",
    "extended",
    "remix",
    "instrumental",
    "clean",
    "explicit",
    "live",
    "remaster",
    "long cut",
    "short version",
)
FILENAME_IDENTITY_THRESHOLD = 0.72
RESEARCH_FOUND_SAME_SONG = "Research again found the same song."


@dataclass(frozen=True, slots=True)
class FilenameProposalAssessment:
    """Agreement between one unambiguous local filename and one proposed identity."""

    state: FilenameAgreement
    title_similarity: float
    artist_similarity: float
    matched_artist_alias: str | None = None

    @property
    def agrees(self) -> bool:
        return self.state in {"no_explicit_filename", "agrees"}


@dataclass(frozen=True, slots=True)
class ProposalQualityAudit:
    """Aggregate-only quality report that never exposes paths or metadata values."""

    ready_metadata_changes: int
    explicit_filename_cues: int
    filename_agreements: int
    filename_conflicts: int
    title_conflicts: int
    artist_conflicts: int
    title_and_artist_conflicts: int
    high_confidence_conflicts: int
    without_explicit_filename: int
    providers_with_conflicts: tuple[tuple[str, int], ...]
    album_recheck_required: int
    missing_album: int
    compilation_album_risks: int
    unverified_original_album: int
    ready_proposal_conflicts: int
    providers_with_album_risks: tuple[tuple[str, int], ...]

    @property
    def filename_conflict_percent(self) -> float:
        if self.explicit_filename_cues == 0:
            return 0.0
        return round(100 * self.filename_conflicts / self.explicit_filename_cues, 2)


def explicit_filename_identity(
    path: Path, *, preserve_variant: bool = False
) -> tuple[str, str] | None:
    """Parse unambiguous Artist-Title and Artist-Album-Track-Title filenames.

    Multiple separators remain ambiguous unless the trailing component carries an explicit
    track number. This admits a common album-rip filename without guessing at ordinary titles
    that happen to contain dashes.
    """

    identity = _filename_identity(path.stem, preserve_variant)
    return None if identity is None else (identity[0], identity[1])


def song_in_filename(text: str) -> str:
    """``text`` of a file name without what a name puts before the song: its track number
    ("07 - ", "02-07 - ") and the album's year ("1969 - "), in either order."""

    text = _LEADING_TRACK_NUMBER.sub("", text).strip()
    undated = without_leading_year(text)
    return text if undated == text else _LEADING_TRACK_NUMBER.sub("", undated).strip()


def without_bracketed_genre(title: str) -> str:
    """``title`` without a genre a naming pattern wrote after it: "Hello [Pop]" is "Hello"."""

    suffix = _BRACKETED_SUFFIX.search(title)
    if suffix is None or not is_known_genre(suffix.group(1)):
        return title
    return title[: suffix.start()].strip() or title


@lru_cache(maxsize=16_384)
def _filename_identity(
    stem: str, preserve_variant: bool, *, year_as_artist: bool = False
) -> tuple[str, str, tuple[str, ...]] | None:
    """The artist, the title and the parts of a file name. A leading year ("1969 - Title") is the
    album's, written by a naming pattern (0.9.2), except with ``year_as_artist``."""

    # Upload label removal can introduce whitespace at a bracket. Otherwise a stem
    # without whitespace or underscores can never contain a spaced identity separator.
    if _POSSIBLE_FILENAME_SPACING.search(stem) is None:
        return None
    raw_stem = _filename_stem(stem).replace("_", " ")
    stem = _LEADING_TRACK_NUMBER.sub("", raw_stem).strip()
    if not year_as_artist and (undated := without_leading_year(stem)) != stem:
        raw_stem = undated
        stem = _LEADING_TRACK_NUMBER.sub("", undated).strip()
    parts = tuple(part.strip() for part in _IDENTITY_SEPARATOR.split(stem))
    if len(parts) == 2 and _BARE_TRACK_NUMBER_PREFIX.match(raw_stem):
        # "15 Summertime Girls - Y&T" and "14 Joey Dee - Peppermint Twist" both occur in
        # compilation rips: with a bare track number the component order is unknowable
        # from the name alone, and guessing produced an artist like "15 Summertime Girls"
        # that contradicted correct tags. Treat the filename as uninformative instead.
        return None
    if len(parts) == 2:
        artist, title = parts
    elif len(parts) >= 3:
        artist = parts[0]
        numbered = _NUMBERED_TITLE_COMPONENT.match(parts[-1])
        if numbered is not None:
            title = numbered.group("title").strip()
        elif 1 <= len(parts[-2]) <= 3 and parts[-2].isdecimal() and int(parts[-2]) > 0:
            title = parts[-1]
        elif len(parts) == 3 and names_a_year(parts[1]):
            title = parts[2]  # "The Alders - 1969 - Low Tide", as a naming pattern writes it
        else:
            return None
    else:
        return None
    if not artist or not title:
        return None
    if not preserve_variant and title.endswith((")", "]")):
        suffix = _BRACKETED_SUFFIX.search(title)
        if suffix is not None:
            suffix_value = suffix.group(1).strip().casefold()
            if (suffix_value.isdigit() and len(suffix_value) == 4) or any(
                variant in suffix_value for variant in _IDENTITY_VARIANTS
            ):
                title = title[: suffix.start()].strip()
    return artist, title, parts


def filename_stem_without_copy_marker(path: Path) -> str:
    """The filename stem without a trailing duplicate-copy marker such as "-Copy(1)" (0.7.18).

    Research used to search MusicBrainz for "Dance or Die-Copy(1)" and found nothing, and the
    marker made short titles ("Monster-Copy(1)") conflict with every correct proposal.

    0.8.x (unreleased): nor the upload's video labels ("(Official Video)", "[Official
    Visualiser]", "(Lyric Video)", "_H264_AAC_360p": ``domain.upload_labels``), which made
    "EMERALD EYES (Official Video)" conflict with the fingerprint's "EMERALD EYES". Version
    markers ("(Live)", "(Radio Edit)", "(Demo)" ...) stay.
    """

    return _filename_stem(path.stem)


@lru_cache(maxsize=16_384)
def _filename_stem(stem: str) -> str:
    stripped = _DUPLICATE_COPY_SUFFIX.sub("", stem).rstrip()
    cleaned = without_upload_labels(stripped or stem)
    if cleaned == stripped:
        return stripped or stem
    stripped = _DUPLICATE_COPY_SUFFIX.sub("", cleaned).rstrip()
    return stripped or cleaned or stem


_FEATURED_CREDIT_TAIL = re.compile(
    r"\s*(?:[\(\[]\s*(?:feat\.?|featuring|ft\.?)\s+[^\)\]]+[\)\]]|"
    r"\s(?:feat\.?|featuring|ft\.)\s+.+)\s*$",
    re.IGNORECASE,
)


def without_featured_credit(title: str) -> str:
    """``title`` without a trailing featured credit ("Hush (feat. Ellie Goulding)": "Hush")."""

    stripped = _FEATURED_CREDIT_TAIL.sub("", title).strip()
    return stripped or title


def filename_declares_variant(path: Path) -> bool:
    """Return whether the filename explicitly declares a known alternate recording version."""

    match = _BRACKETED_SUFFIX.search(filename_stem_without_copy_marker(path).replace("_", " "))
    return bool(
        match
        and any(variant in match.group(1).strip().casefold() for variant in _IDENTITY_VARIANTS)
    )


def assess_filename_proposal(
    path: Path,
    *,
    title: str,
    artist: str,
    album: str | None = None,
    current_title: str | None = None,
    current_artist: str | None = None,
    current_album: str | None = None,
    artist_aliases: tuple[str, ...] = (),
    aliases_match: Callable[[str, str], bool] | None = None,
) -> FilenameProposalAssessment:
    """Classify an identity proposal against an explicit filename cue."""

    raw_stem = path.stem
    identity = _filename_identity(raw_stem, False)
    if without_leading_year(raw_stem) != raw_stem:
        # 0.9.2: an act may be named like a year; the proposal then says so too.
        dated = _filename_identity(raw_stem, False, year_as_artist=True)
        if (
            dated is not None
            and artist_identity_similarity(dated[0], artist) >= FILENAME_IDENTITY_THRESHOLD
        ):
            identity = dated
    if identity is None or (
        # "Low Tide - 1969" for the song "Low Tide": a naming pattern wrote the year last.
        names_a_year(identity[1])
        and identity_similarity(identity[0], title) >= FILENAME_IDENTITY_THRESHOLD
    ):
        return FilenameProposalAssessment("no_explicit_filename", 0.0, 0.0)
    filename_artist, filename_title, parts = identity
    expected_album = _normalized_identity(album)
    if expected_album and "_" in raw_stem:
        # Unlike the filename identity, an album prefix requires the original separators.
        stem = _filename_stem(raw_stem)
        parts = tuple(_IDENTITY_SEPARATOR.split(_LEADING_TRACK_NUMBER.sub("", stem).strip()))
    album_track_prefix = bool(
        expected_album
        and len(parts) == 3
        and _normalized_identity(parts[0]) == expected_album
        and parts[1].strip().isdecimal()
        and (
            _normalized_identity(current_album) == expected_album
            or any(
                _normalized_identity(name) == expected_album
                for name in names_without_year(path.parent.name)
            )
        )
        and _normalized_identity(current_artist) == _normalized_identity(artist)
    )
    title_similarity = identity_similarity(filename_title, title)
    if title_similarity < FILENAME_IDENTITY_THRESHOLD:
        # 0.9.2: "Hello [Pop]" for the song "Hello": a naming pattern wrote the genre last.
        title_similarity = max(
            title_similarity, identity_similarity(without_bracketed_genre(filename_title), title)
        )
    if title_similarity < FILENAME_IDENTITY_THRESHOLD:
        # 0.8.x (unreleased): a featured credit in either title names a performer, not
        # another song ("Hush (feat. Ellie Goulding)" against MusicBrainz's "Hush", credited to
        # "Muse feat. Ellie Goulding"); the featured-artist setting decides where it is written.
        title_similarity = max(
            title_similarity,
            identity_similarity(
                without_featured_credit(filename_title), without_featured_credit(title)
            ),
        )
    artist_similarity = (
        1.0 if album_track_prefix else artist_identity_similarity(filename_artist, artist)
    )
    matched_alias = None
    if artist_similarity < FILENAME_IDENTITY_THRESHOLD and (
        any(
            _normalized_identity(filename_artist) == _normalized_identity(alias)
            for alias in artist_aliases
        )
        or (aliases_match is not None and aliases_match(filename_artist, artist))
    ):
        artist_similarity = 1.0
        matched_alias = filename_artist
    if (
        expected_album
        and len(parts) == 2
        and _normalized_identity(filename_title) == expected_album
        and artist_similarity >= FILENAME_IDENTITY_THRESHOLD
        and _normalized_identity(current_title) != expected_album
        and not title_is_placeholder(current_title)
        and identity_similarity(current_title or "", title) >= FILENAME_IDENTITY_THRESHOLD
    ):
        title_similarity = 1.0
    title_matches = title_similarity >= FILENAME_IDENTITY_THRESHOLD
    artist_matches = artist_similarity >= FILENAME_IDENTITY_THRESHOLD
    if title_matches and not artist_matches and is_known_genre(filename_artist):
        # 0.9.2: "Pop - Hello": the genre stands where another name has the artist.
        return FilenameProposalAssessment("no_explicit_filename", 0.0, 0.0)
    state: FilenameAgreement
    if title_matches and artist_matches:
        state = "agrees"
    elif not title_matches and not artist_matches:
        state = "title_and_artist_conflict"
    elif not title_matches:
        state = "title_conflict"
    else:
        state = "artist_conflict"
    return FilenameProposalAssessment(state, title_similarity, artist_similarity, matched_alias)


def repeats_researched_song(candidate: CandidateProposal, previous: CandidateRecord | None) -> bool:
    """Recognition repeated a prior lead of the same file, regardless of styling."""
    if previous is None:
        return False
    if candidate.provider_recording_id and previous.provider_recording_id:
        linked = candidate.provider == previous.provider or (
            "musicbrainz" in candidate.provider.casefold()
            and "musicbrainz" in previous.provider.casefold()
        )
        return linked and candidate.provider_recording_id == previous.provider_recording_id
    return _normalized_identity(candidate.title) == _normalized_identity(
        previous.title
    ) and _normalized_identity(candidate.artist) == _normalized_identity(previous.artist)


def audit_ready_proposals(items: tuple[ReviewQueueItem, ...]) -> ProposalQualityAudit:
    """Audit Ready metadata proposals without returning any identifying track data."""

    ready = tuple(
        item
        for item in items
        if item.review_state == "required"
        and item.candidate_status == "proposed"
        and item.effective_change_state == "metadata_changes"
    )
    assessments = tuple(
        (
            item,
            assess_review_filename(item),
        )
        for item in ready
    )
    conflicts = tuple(
        (item, assessment)
        for item, assessment in assessments
        if assessment.state not in {"no_explicit_filename", "agrees"}
    )
    provider_counts = Counter(item.provider for item, _assessment in conflicts)
    album_risks = tuple(
        item
        for item, _assessment in assessments
        if proposal_requires_original_album_recheck(
            item.proposed_album,
            item.reason,
            provider=item.provider,
        )
    )
    album_provider_counts = Counter(item.provider for item in album_risks)
    conflicting_rows = {item for item, _assessment in conflicts}
    conflicting_rows.update(album_risks)
    return ProposalQualityAudit(
        ready_metadata_changes=len(ready),
        explicit_filename_cues=sum(
            assessment.state != "no_explicit_filename" for _item, assessment in assessments
        ),
        filename_agreements=sum(assessment.state == "agrees" for _item, assessment in assessments),
        filename_conflicts=len(conflicts),
        title_conflicts=sum(
            assessment.state == "title_conflict" for _item, assessment in assessments
        ),
        artist_conflicts=sum(
            assessment.state == "artist_conflict" for _item, assessment in assessments
        ),
        title_and_artist_conflicts=sum(
            assessment.state == "title_and_artist_conflict" for _item, assessment in assessments
        ),
        high_confidence_conflicts=sum(item.confidence_score >= 0.80 for item, _ in conflicts),
        without_explicit_filename=sum(
            assessment.state == "no_explicit_filename" for _item, assessment in assessments
        ),
        providers_with_conflicts=tuple(sorted(provider_counts.items())),
        album_recheck_required=len(album_risks),
        missing_album=sum(
            item.proposed_album is None or item.proposed_album.strip() in {"", "-", "—"}
            for item in album_risks
        ),
        compilation_album_risks=sum(
            bool(item.proposed_album and looks_like_compilation_title(item.proposed_album))
            for item in album_risks
        ),
        unverified_original_album=sum(
            item.provider == "musicbrainz-deep-research"
            and ORIGINAL_ALBUM_VERIFICATION_MARKER not in item.reason
            for item in album_risks
        ),
        ready_proposal_conflicts=len(conflicting_rows),
        providers_with_album_risks=tuple(sorted(album_provider_counts.items())),
    )


def ready_filename_conflicts(items: tuple[ReviewQueueItem, ...]) -> tuple[ReviewQueueItem, ...]:
    """Return exact current Ready rows whose proposals conflict with explicit filenames."""

    return tuple(
        item
        for item in items
        if item.review_state == "required"
        and item.candidate_status == "proposed"
        and item.effective_change_state == "metadata_changes"
        and proposal_has_filename_identity_conflict(item)
    )


def assess_review_filename(item: ReviewQueueItem) -> FilenameProposalAssessment:
    alias = item.filename_artist_alias
    if item.filename_identity is not None:
        state, title_similarity, artist_similarity = item.filename_identity
        return FilenameProposalAssessment(
            cast(FilenameAgreement, state), title_similarity, artist_similarity, alias
        )
    return assess_filename_proposal(
        Path(item.path),
        title=item.proposed_title,
        artist=item.researched_artist or item.proposed_artist,
        album=item.proposed_album,
        current_title=item.current_title,
        current_artist=item.current_artist,
        current_album=item.current_album,
        artist_aliases=(alias,) if alias else (),
    )


def proposal_has_filename_identity_conflict(item: ReviewQueueItem) -> bool:
    """Return whether a proposal contradicts an explicit file name."""
    return not assess_review_filename(item).agrees


def ready_proposal_conflicts(items: tuple[ReviewQueueItem, ...]) -> tuple[ReviewQueueItem, ...]:
    """Return Ready rows requiring filename or original-album revalidation."""

    return tuple(
        item
        for item in items
        if item.review_state == "required"
        and item.candidate_status == "proposed"
        and item.effective_change_state == "metadata_changes"
        and (
            proposal_has_filename_identity_conflict(item)
            or proposal_requires_original_album_recheck(
                item.proposed_album,
                item.reason,
                provider=item.provider,
            )
        )
    )


def identity_similarity(left: str | None, right: str | None) -> float:
    normalized_left = _normalized_identity(left)
    normalized_right = _normalized_identity(right)
    if not normalized_left or not normalized_right:
        return 0.0
    if normalized_left == normalized_right:
        return 1.0
    return SequenceMatcher(None, normalized_left, normalized_right).ratio()


def lenient_title_similarity(left: str | None, right: str | None) -> float:
    """``identity_similarity`` that tolerates spellings of the same song title.

    Tags and catalogs spell one song differently: "Girls Just Wanna Have Fun" / "Want to",
    "Boys Of Summer" / "The Boys of Summer", "Orinoco Flow (Sail Away)" / "Orinoco Flow".
    A trailing bracket that names a version (live, remix, edit ...) is never dropped, so a
    live or remixed recording still differs from the studio title.
    """

    base = identity_similarity(left, right)
    if base >= 0.90 or not left or not right:
        return base
    return max(
        base,
        max(
            SequenceMatcher(None, a, b).ratio()
            for a in _lenient_title_forms(left)
            for b in _lenient_title_forms(right)
        ),
    )


_TITLE_ALTERNATE = re.compile(r"\s*[\(\[]([^\(\)\[\]]{2,60})[\)\]]\s*$")
_TITLE_VERSION_WORDS = re.compile(
    r"\b(?:live|remix|mix|edit|version|demo|acoustic|instrumental|karaoke|medley|reprise|"
    r"remaster(?:ed)?|mono|stereo|extended|radio|dub|session|take|"
    # 0.7.9: "(softmix)", "(original)", "(US version)", "(Spanish version)", "(outtake version)"
    r"softmix|original|alternate|outtake|unplugged|a\s?cappella|spanish|english|"
    r"german|french|italian)\b|\b12\s*(?:\u2033|\"|\'\'|-?\s*inch)",
    re.IGNORECASE,
)
_TITLE_YEAR_QUALIFIER = re.compile(r"[\(\[][^\)\]]*\b(?:19|20)\d\d\b[^\)\]]*[\)\]]")
_TITLE_TYPOGRAPHIC_DASH = re.compile("[\u2010\u2011\u2012]")
_TITLE_PUNCTUATION = re.compile(r"[^\w\s]")
_TITLE_PART_NUMBER = re.compile(r"\bpart\s*([ivx]+|\d+)\b", re.IGNORECASE)
_TITLE_SEGMENT_SPLIT = re.compile(r"\s+/\s+|\s*[\u2044\u2215]\s*")


def title_qualifier_names_version(label: str) -> bool:
    """A bracketed title qualifier that names another version of the song (0.7.24).

    "live", "remix", "radio version", "2011 remaster", "Spanish version" ... do; an alternate
    title ("Bang a Gong (Get It On)") or an annotation ("Jamaica Farewell (Based On Traditional
    Aire)") does not.
    """

    return bool(_TITLE_VERSION_WORDS.search(label))


def title_segments(title: str) -> tuple[str, ...]:
    """The parts of a combined tracklist title ("Holiday / Boulevard of Broken Dreams")."""

    return tuple(part.strip() for part in _TITLE_SEGMENT_SPLIT.split(title) if part.strip())


def _title_key(value: str) -> str:
    folded = unicodedata.normalize("NFKC", value).casefold().replace("&", " and ")
    return " ".join(re.sub(r"[^\w\s]", " ", folded).split())


def research_title_in_doubt(
    current_title: str | None,
    proposed_title: str | None,
    proposed_album: str | None,
    *,
    filename_title: str | None = None,
    local_seconds: float | None = None,
    expected_seconds: float | None = None,
) -> bool:
    """A researched title that may be worse than the file's own, so an automatic write keeps it.

    Examples: "Pink Cadillac" -> "Pink Cadillac (Turbo mix)" and
    "(5.1 mix)" (version wording added), "Shout, Part I" -> "Part II" (another part),
    "Medley: ..." prefixes, and "Stranger In Paradise" -> "Strangers in Paradise", a MusicBrainz
    recording typo that the proposal's own single title ("... / Stranger in Paradise") refutes.

    0.7.19 also compares the words: see ``_title_words_in_doubt``.
    ``filename_title`` is the title the file's own name spells (``filename_title_hint``); it
    decides whether an added or replaced word is a correction or damage. Dropping a year, a
    featured-guest note or a label of the album's default cut ("(Album Version)", "(Explicit
    Version)", "(LP Version)", "(Main Version)") is never in doubt.

    0.7.20: with the file's local (decoded) length and the proposal's expected
    length, a title that names the proposed title plus another segment on a materially longer
    file is a medley and is kept (``medley_title_in_doubt``), even when the filename spells
    only the proposed title.

    0.7.23: the file's title plus only a sequel suffix names a later recording
    (``sequel_title_in_doubt``: "88 Lines About 44 Women 2", "Stone Free Again").
    0.8.37 (limitation ID-24): a medley written with a slash ("Chicago / We Can Change the
    World", "Medley: A / B") whose one song is the proposal is in doubt without any length
    evidence (``explicit_medley_title``), and the file name's medley is read before the equal
    titles return: a tag already shortened to the proposal does not shorten the name too.
    """

    if proposed_title and (
        explicit_medley_title(current_title, proposed_title)
        or explicit_medley_title(filename_title, proposed_title)
    ):
        return True
    if not current_title or not proposed_title or current_title.strip() == proposed_title.strip():
        return False
    if medley_title_in_doubt(
        current_title,
        proposed_title,
        filename_title=filename_title,
        local_seconds=local_seconds,
        expected_seconds=expected_seconds,
    ):
        return True
    if sequel_title_in_doubt(current_title, proposed_title, filename_title=filename_title):
        return True
    if proposed_title.rstrip().endswith("*") and not current_title.rstrip().endswith("*"):
        return True  # "It's Raining Men*" (0.7.9)
    if _title_key(current_title) == _title_key(proposed_title):
        return _title_restyle_is_worse(current_title.strip(), proposed_title.strip())
    if _TITLE_YEAR_QUALIFIER.search(proposed_title) and not _TITLE_YEAR_QUALIFIER.search(
        current_title
    ):
        return True  # "Black Magic (2020)" (0.7.9)
    # "Together Again (1998)", "It's Goin' Down (Explicit Version)": labels the research title
    # rightly leaves out (0.7.19).
    current_core = _without_droppable_qualifiers(current_title, proposed_title)
    words = {match.group(0).casefold() for match in _TITLE_VERSION_WORDS.finditer(current_core)}
    proposed_words = {
        match.group(0).casefold() for match in _TITLE_VERSION_WORDS.finditer(proposed_title)
    }
    if words != proposed_words:
        return True
    parts = {match.group(1).casefold() for match in _TITLE_PART_NUMBER.finditer(current_title)}
    proposed_parts = {
        match.group(1).casefold() for match in _TITLE_PART_NUMBER.finditer(proposed_title)
    }
    if parts != proposed_parts:
        return True
    if proposed_album:
        segments = {_title_key(segment) for segment in _TITLE_SEGMENT_SPLIT.split(proposed_album)}
        if _title_key(current_title) in segments and _title_key(proposed_title) not in segments:
            return True
    return _title_words_in_doubt(current_core, proposed_title, filename_title)


# Bracketed labels a research title rightly leaves out (0.7.19): the album's default cut
# ("It's Goin' Down (Explicit Version)") or a featured guest the credit carries.
# A year note without version wording ("Together Again (1998)", "(Mulan, 1998)") is dropped too;
# a single, radio, clean, live or remaster label names another version and stays.
_DROPPABLE_TITLE_LABEL = re.compile(
    r"(?:album|lp|main|explicit|dirty|uncensored)\s+version|explicit|"
    r"(?:feat\.?|featuring|ft\.?)\s+.+",
    re.IGNORECASE,
)
_TITLE_YEAR = re.compile(r"\b(?:19|20)\d\d\b")
_TRAILING_FEATURED_CREDIT = re.compile(r"\s+(?:feat\.?|featuring|ft\.)\s+.+$", re.IGNORECASE)
_TITLE_BRACKET_GROUP = re.compile(r"[\(\[]([^\(\)\[\]]+)[\)\]]")
_TITLE_SLASH_SEGMENT = re.compile(r"\s*[/\u2044\u2215].*$")
_TITLE_APOSTROPHES = re.compile("['\u2018\u2019\u2032\u02bc`\u00b4]")
# Typographic forms of one mark: a restyle that only swaps them loses nothing (0.7.19).
_TITLE_MARK_FORMS = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u2032": "'",
        "\u02bc": "'",
        "`": "'",
        "\u00b4": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2033": '"',
        "\u2010": "-",
        "\u2011": "-",
        "\u2012": "-",
        "\u2013": "-",
        "\u2014": "-",
        "\u2212": "-",
        "\u2026": "...",
        "\u2044": "/",
        "\u2215": "/",
        "\u2236": ":",
    }
)
# A replaced word this close to the old one is a spelling fix ("Charred"/"Charmed",
# "Freedome"/"Freedom"); "U"/"You" and "On"/"in" are different words.
_TITLE_SPELLING_FIX_RATIO = 0.80


# A segment written after an explicit separator ("Chicago / We Can Change the World", "Chicago:
# ...", "Chicago (We Can ...)") may be a single word; run-on text needs two content words.
_TITLE_SEGMENT_SEPARATOR = re.compile(r"[/:;+(\[\u2044\u2215]|\s[-\u2013\u2014]\s")
_FEATURED_WORD = re.compile(r"\b(?:feat|featuring|ft)\b")


# 0.7.23: the suffix of a later remake or sequel of a song, compared as ``_title_key`` text: a bare
# number ("88 Lines About 44 Women 2", a 1993 remake), "Again" ("Stone Free Again", 1975),
# "Revisited", "Redux", "Reloaded", "Returns", "(Re-recorded)" and "2.0". A part designation
# ("Another Brick in the Wall, Part 2", "(Part One)") names a part of the song and is not one.
_SEQUEL_TITLE_SUFFIX = re.compile(
    r"[2-9]|ii|iii|iv|again|revisited|redux|reloaded|returns|re recorded|2 0"
)


def sequel_title_in_doubt(
    current_title: str | None,
    proposed_title: str | None,
    *,
    filename_title: str | None = None,
) -> bool:
    """The proposed title is the file's title plus only a sequel suffix (0.7.23).

    Research proposed "88 Lines About 44 Women 2" (a 1993 remake) for "88 Lines About 44 Women"
    and "Stone Free Again" (1975) for "Stone Free": another, later recording whose title and
    release the identity route wrote. The file's title, or the title its filename spells, plus
    one ``_SEQUEL_TITLE_SUFFIX`` is in doubt; a filename that spells the proposed title itself
    says the file is that recording, so the title is then a correction.
    """

    if not current_title or not proposed_title:
        return False
    proposed = _title_key(proposed_title)
    witnesses = [_title_key(current_title)]
    if filename_title:
        if _title_key(filename_title) == proposed:
            return False
        witnesses.append(_title_key(filename_title))
    if proposed in witnesses:
        return False
    return any(
        base
        and proposed.startswith(base + " ")
        and _SEQUEL_TITLE_SUFFIX.fullmatch(proposed[len(base) + 1 :]) is not None
        for base in witnesses
    )


_MEDLEY_PREFIX = re.compile(r"^\s*medley\s*[:\-\u2013\u2014]\s*", re.IGNORECASE)
# A slash and its look-alikes in file names (fraction slash, division slash, full-width slash).
_MEDLEY_SLASH = re.compile(r"\s*[/\u2044\u2215\uff0f]\s*")


def explicit_medley_title(witness: str | None, proposed: str | None) -> bool:
    """``witness`` is a medley written with a slash, and one of its songs is ``proposed``
    (0.8.37, limitation ID-24).

    "Chicago / We Can Change the World" and "Medley: Chicago / We Can Change the World" name two
    songs; the proposal "Chicago" names one of them, so a write would shorten the title and the
    file's name to one song. Each part must read as a title (a word of two letters or more, not
    only digits), so "24/7" is no medley; version labels are left out first.
    """

    if not witness or not proposed:
        return False
    core = _MEDLEY_PREFIX.sub("", _without_version_labels(witness))
    parts = [part for part in _MEDLEY_SLASH.split(core) if part.strip()]
    titled = [
        part
        for part in parts
        if any(len(word) >= 2 and not word.isdigit() for word in _title_words(part))
    ]
    if len(parts) < 2 or len(titled) < 2:
        return False
    key = _title_key(_without_version_labels(proposed))
    return bool(key) and key != _title_key(core) and any(_title_key(part) == key for part in parts)


def medley_title_in_doubt(
    current_title: str | None,
    proposed_title: str | None,
    *,
    filename_title: str | None,
    local_seconds: float | None,
    expected_seconds: float | None,
) -> bool:
    """A medley or suite whose proposed title would drop part of the name (0.7.20).

    Example: Graham Nash "Chicago We Can Change The World" (241 s, a box-set medley) was
    proposed as the album's 171 s "Chicago". In doubt when the local (decoded) length is
    materially longer than the proposal's expected length (the shared duration-anomaly
    tolerance) and the current title or the filename's title names the proposed title plus
    another title-like segment (``title_names_another_segment``).
    """

    if (
        not proposed_title
        or local_seconds is None
        or expected_seconds is None
        or expected_seconds <= 0
        or local_seconds - expected_seconds
        <= duration_integrity_tolerance_seconds(expected_seconds)
    ):
        return False
    return title_names_another_segment(current_title, proposed_title) or (
        title_names_another_segment(filename_title, proposed_title)
    )


def title_names_another_segment(witness: str | None, proposed: str | None) -> bool:
    """``witness`` names the proposed title plus another title-like segment (0.7.20).

    "Chicago We Can Change The World", "Chicago / We Can Change the World" and "Chicago (We
    Can Change the World)" name "Chicago" and more: the proposed title's words open or close
    the witness. Version, year and default-cut labels ("(Radio Edit)", "(Album Version)",
    "(Remastered 2009)", "- 2009 Remaster"), featured credits and part numbers are not another
    segment; the qualifier rules of ``research_title_in_doubt`` decide those.
    """

    if not witness or not proposed:
        return False
    witness_core = _without_version_labels(witness)
    witness_words = _title_words(witness_core)
    proposed_words = _title_words(_without_version_labels(proposed))
    size = len(proposed_words)
    if not size or len(witness_words) <= size:
        return False
    if witness_words[:size] == proposed_words:
        extra = witness_words[size:]
    elif witness_words[-size:] == proposed_words:
        extra = witness_words[:-size]
    else:
        return False
    segment = " ".join(extra)
    if (
        _TITLE_VERSION_WORDS.search(segment)
        or _TITLE_YEAR.search(segment)
        or _TITLE_PART_NUMBER.search(segment)
        or _FEATURED_WORD.search(segment)
    ):
        return False
    content = [
        word
        for word in extra
        if word not in _TITLE_FUNCTION_WORDS and not word.isdigit() and len(word) >= 2
    ]
    return len(content) >= (1 if _TITLE_SEGMENT_SEPARATOR.search(witness_core) else 2)


def _without_version_labels(title: str) -> str:
    """The title without bracketed version, year or default-cut labels and a featured credit."""

    def drop(match: re.Match[str]) -> str:
        label = match.group(1).strip()
        if (
            _DROPPABLE_TITLE_LABEL.fullmatch(label)
            or _TITLE_VERSION_WORDS.search(label)
            or _TITLE_YEAR.search(label)
        ):
            return " "
        return match.group(0)

    core = _TRAILING_FEATURED_CREDIT.sub("", _TITLE_BRACKET_GROUP.sub(drop, title))
    return " ".join(core.split())


def _without_droppable_qualifiers(current: str, proposed: str) -> str:
    """The current title without the droppable labels that the proposed title does not carry."""

    proposed_key = f" {_title_key(proposed)} "

    def drop(match: re.Match[str]) -> str:
        label = match.group(1).strip()
        droppable = _DROPPABLE_TITLE_LABEL.fullmatch(label) or (
            _TITLE_YEAR.search(label) and not _TITLE_VERSION_WORDS.search(label)
        )
        if not droppable or f" {_title_key(label)} " in proposed_key:
            return match.group(0)
        return " "

    core = _TITLE_BRACKET_GROUP.sub(drop, current)
    if not _TRAILING_FEATURED_CREDIT.search(proposed):
        core = _TRAILING_FEATURED_CREDIT.sub("", core)
    return " ".join(core.split())


def _title_words(value: str) -> list[str]:
    """Title words for comparison: accents, case, apostrophes, "&" and "wanna" folded."""

    folded = _TITLE_APOSTROPHES.sub("", fold_latin_diacritics(value).casefold())
    text = " ".join(re.sub(r"[^\w\s]", " ", folded.replace("&", " and ")).split())
    for pattern, replacement in _TITLE_COLLOQUIAL:
        text = pattern.sub(replacement, text)
    return text.split()


def _title_words_in_doubt(current: str, proposed: str, filename_title: str | None) -> bool:
    """Word-level damage that the version and part checks miss (0.7.19).

    In doubt:

    * a bracketed subtitle none of whose words survive ("Just My Imagination (Running Away with
      Me)" -> "Just My Imagination");
    * with a filename that names the song, a word the filename keeps but the research drops
      ("When I See U" -> "You", "Micky and Minnie on a ..." -> "in a"), or an added word the
      filename lacks ("(MC5 Cover clean)", "(Quad)", "Do You Know?/The Pink Pong Son");
    * without one, a dropped or replaced word ("On" -> "in") and an added word other than
      "the", "of", "and" ... A replacement one or two letters away is a spelling fix and is
      written ("Semi-Charred Life" -> "Semi-Charmed Life").

    A filename that spells the research title makes the change a correction: "Jack White -
    Freedom At 21" writes "Freedom at 21" over the tag's "Freedome At 21", and "Wet Willie -
    Everything That 'Cha Do (Will Come Back To You)" writes the full title over a truncated tag.
    Spacing ("Bad Fish" / "Badfish"), punctuation, case and accents never count.
    """

    current_words, proposed_words = _title_words(current), _title_words(proposed)
    if "".join(current_words) == "".join(proposed_words):
        return False
    proposed_set = set(proposed_words)
    removed = set(current_words) - proposed_set
    added = proposed_set - set(current_words)
    if not removed and not added:
        return False
    for group in _TITLE_BRACKET_GROUP.finditer(current):
        subtitle = set(_title_words(group.group(1))) - _TITLE_FUNCTION_WORDS
        if subtitle and not subtitle & proposed_set:
            return True
    if not removed and _completes_title(current_words, added, proposed):
        # A tag cut short ("Love Sneakin' Up" -> "Love Sneakin' Up on You", "The Most Wonderful
        # Time of the Year" -> "It's the Most ..."): the research title contains the file's
        # words in order and adds plain words, not a bracketed or slash-joined part.
        return False
    if (
        filename_title
        and max(
            identity_similarity(filename_title, current),
            identity_similarity(filename_title, proposed),
        )
        >= FILENAME_IDENTITY_THRESHOLD
    ):
        # The filename is the file's second witness: when it agrees with the tags against the
        # research, the tags are kept; when it spells the research title, that is a correction.
        witness = set(_title_words(filename_title))
        return bool(removed & witness or (added - witness) - _TITLE_FUNCTION_WORDS)
    fixed_old: set[str] = set()
    fixed_new: set[str] = set()
    for old in sorted(removed):
        for new in sorted(added - fixed_new):
            if (
                min(len(old), len(new)) >= 3
                and SequenceMatcher(None, old, new).ratio() >= _TITLE_SPELLING_FIX_RATIO
            ):
                fixed_old.add(old)
                fixed_new.add(new)
                break
    return bool(removed - fixed_old or (added - fixed_new) - _TITLE_FUNCTION_WORDS)


def _completes_title(current_words: list[str], added: set[str], proposed: str) -> bool:
    """The proposal is the current title with plain words added around it, in order."""

    plain = _title_words(_TITLE_SLASH_SEGMENT.sub("", _TITLE_BRACKET_GROUP.sub(" ", proposed)))
    size = len(current_words)
    return bool(
        size
        and added <= set(plain)
        and any(plain[start : start + size] == current_words for start in range(len(plain)))
    )


def filename_title_hint(path: Path) -> str | None:
    """The song title the filename spells, if it names one (0.7.19).

    "Artist - Title.mp3" gives its title with any version suffix; a bare "07 Title.mp3" gives
    the title after the track number. A name with several separators and no track number is
    ambiguous and gives nothing. Callers still compare the result with the titles, so an
    unrelated name ("Track 05") does not count.
    """

    identity = explicit_filename_identity(path, preserve_variant=True)
    if identity is not None:
        return identity[1]
    stem = song_in_filename(filename_stem_without_copy_marker(path).replace("_", " "))
    if _IDENTITY_SEPARATOR.search(stem):
        return None
    numbered = _NUMBERED_TITLE_COMPONENT.match(stem)
    title = numbered.group("title").strip() if numbered is not None else stem
    return title or None


# The filename and tag titles are different songs below this similarity (the 0.7.9 rule for an
# "Artist - Title" filename, ``lenient_title_similarity``).
FILENAME_TAG_TITLE_CONFLICT_THRESHOLD = 0.60
# A bracketed or braced extra of a title: "Title {From X}", "Title [Ballroom Version]".
_TITLE_EXTRA = re.compile(r"\s*[\(\[\{][^\(\)\[\]\{\}]*[\)\]\}]")
# The text inside one bracketed or braced part of a title (0.7.27).
_TITLE_EXTRA_TEXT = re.compile(r"[\(\[\{]([^\(\)\[\]\{\}]*)[\)\]\}]")
# A part designation, numbered or spelled ("(Part 2)", "(Part II)", "(Part Two)"): no song name.
_SUBTITLE_PART = re.compile(
    r"\bpart\s*(?:[ivx]+|\d+|one|two|three|four|five|six|seven|eight|nine|ten)\b",
    re.IGNORECASE,
)
# Names a rip or device gives a file: they spell no song title.
_GENERIC_FILENAME_TITLE = re.compile(
    r"(?:track|audio\s*track|audiotrack|piste|pista|titel|title|song|untitled|unknown|"
    r"new\s+recording|recording|audio|sound|voice|file|music|mp3)?[\s_.-]*\d*",
    re.IGNORECASE,
)


def filename_title_names_another_song(filename_title: str | None, tag_title: str | None) -> bool:
    """A title-only filename names another song than the file's tags (0.7.23).

    ``filename_title`` is the title a "NN Title" or bare "Title" filename spells
    (``filename_title_hint``); an "Artist - Title" filename is ``assess_filename_proposal``'s.
    "05 Cowboy Up.mp3" (an album rip's track 5) carried track 1's tags, Toby Keith "Should've
    Been a Cowboy", and research agreed with the tags. The 0.7.9 rule, "the filename and the
    tags name different songs, so only the fingerprint decides", needed an "Artist - Title"
    filename; a title-only filename counts too when its title shares little with the tags'
    title (below FILENAME_TAG_TITLE_CONFLICT_THRESHOLD).

    Not a conflict: a generic name ("Track 05", "01"), bracketed or braced extras on either
    side ("Title {From X}", "Title [Ballroom Version]"), one title inside the other (a medley or
    segment filename, a subtitle, the act's name added without a separator), and one title that
    is the other's bracketed subtitle (0.7.27, ``title_is_the_others_subtitle``).
    """

    if not filename_title or not tag_title:
        return False
    filename_core = " ".join(_TITLE_EXTRA.sub(" ", filename_title).split()) or filename_title
    tag_core = " ".join(_TITLE_EXTRA.sub(" ", tag_title).split()) or tag_title
    if _GENERIC_FILENAME_TITLE.fullmatch(filename_core) or not any(
        character.isalpha() for character in filename_core
    ):
        return False
    filename_words = _title_words(filename_core)
    tag_words = _title_words(tag_core)
    if not filename_words or not tag_words:
        return False
    if _contains_words(filename_words, tag_words) or _contains_words(tag_words, filename_words):
        return False
    if title_is_the_others_subtitle(filename_title, tag_title):
        return False
    return (
        max(
            lenient_title_similarity(filename_core, tag_core),
            lenient_title_similarity(filename_title, tag_title),
        )
        < FILENAME_TAG_TITLE_CONFLICT_THRESHOLD
    )


def title_is_the_others_subtitle(first: str | None, second: str | None) -> bool:
    """One title, without its own bracketed parts, is a bracketed subtitle of the other (0.7.27).

    "The Train.mp3" in Night Magic - Dance carried Quad City DJ's "C'mon 'N' Ride It (The
    Train)": the filename spells the song's subtitle, so it is the same song, and the 0.7.23
    title rule held it as another song. Either way round ("C'mon 'N' Ride It (The Train).mp3"
    tagged "The Train"), after ``_title_words`` normalisation and a leading "The", "A" or "An".

    A part that names no song is no subtitle: a version, year or default-cut label ("(Live)",
    "(1998)", "(Album Version)"), a featured credit, a part number or a name without letters.
    Two titles that only share a bracketed part ("A (From Movie)", "B (From Movie)") are not
    the same song.
    """

    if not first or not second:
        return False
    first_core = _subtitle_key(_TITLE_EXTRA.sub(" ", first))
    second_core = _subtitle_key(_TITLE_EXTRA.sub(" ", second))
    return bool(
        (first_core and first_core in _song_subtitles(second))
        or (second_core and second_core in _song_subtitles(first))
    )


def _song_subtitles(title: str) -> set[tuple[str, ...]]:
    """The bracketed parts of ``title`` that name a song, as ``_subtitle_key`` keys."""

    subtitles: set[tuple[str, ...]] = set()
    for match in _TITLE_EXTRA_TEXT.finditer(title):
        label = " ".join(match.group(1).split())
        if (
            not any(character.isalpha() for character in label)
            or title_qualifier_names_version(label)
            or _DROPPABLE_TITLE_LABEL.fullmatch(label)
            or _TITLE_YEAR.search(label)
            or _SUBTITLE_PART.search(label)
            or _FEATURED_WORD.search(label.casefold())
        ):
            continue
        key = _subtitle_key(label)
        if key:
            subtitles.add(key)
    return subtitles


def _subtitle_key(value: str) -> tuple[str, ...]:
    """``_title_words`` without a leading article, for comparing a title with a subtitle."""

    words = _title_words(value)
    if len(words) > 1 and words[0] in {"the", "a", "an"}:
        words = words[1:]
    return tuple(words)


def bare_numbered_filename_parts(path: Path) -> tuple[str, str] | None:
    """The two names of a "NN A - B" filename, in filename order (0.7.26).

    A track number followed by a space and then one "A - B" pair ("04 Jack Ely - Louie,
    Louie.mp3"). ``explicit_filename_identity`` gives no identity for it, since the order is
    unknowable ("15 Summertime Girls - Y&T" is Title - Artist, "14 Joey Dee - Peppermint Twist"
    Artist - Title), and ``filename_title_hint`` none either. Not this form: "NN - Title", "NN.
    Artist - Title" (an explicit identity), a name with more separators, and chart-style
    prefixes ("1998-011-Artist-Title", "030(16) - Artist - Title").
    """

    raw_stem = filename_stem_without_copy_marker(path).replace("_", " ")
    prefix = _BARE_TRACK_NUMBER_PREFIX.match(raw_stem)
    if prefix is None:
        return None
    parts = [part.strip() for part in _IDENTITY_SEPARATOR.split(raw_stem[prefix.end() :].strip())]
    if len(parts) != 2 or not all(parts):
        return None
    return parts[0], parts[1]


def filename_names_another_act_and_song(
    path: Path, *, title: str | None, artist: str | None
) -> bool:
    """A "NN A - B" filename names another act and another song than the tags (0.7.26).

    "04 Jack Ely - Louie, Louie.mp3" carried its sibling track's tags, The Drifters "Please
    Stay", and research agreed with the tags. The 0.7.9 rule (an "Artist - Title" filename naming
    another song than the tags) needs an explicit identity, and 0.7.23's title-only rule
    (``filename_title_names_another_song``) a name without "A - B"; with a bare track number
    neither fired. Whichever way round the two names come (``bare_numbered_filename_parts``),
    neither names the tags' act (``artist_identity_similarity`` below
    FILENAME_IDENTITY_THRESHOLD) and neither names their song
    (``filename_title_names_another_song``). A filename whose artist or title agrees with the
    tags after normalization, in either position, is not a conflict; nor is one whose title is
    the tags' bracketed subtitle, or the reverse (0.7.27, ``title_is_the_others_subtitle``).
    """

    parts = bare_numbered_filename_parts(path)
    if parts is None or not title or not artist:
        return False
    return all(
        artist_identity_similarity(part, artist) < FILENAME_IDENTITY_THRESHOLD
        and filename_title_names_another_song(part, title)
        for part in parts
    )


def filename_segments_name_another_act_and_song(
    path: Path, *, title: str | None, artist: str | None
) -> bool:
    """A file name of three or more " - " parts, none naming the tags' act or song (0.7.83).

    "Comedy - South Park - (Big Gay Al) - Back That Ass Up.mp3" carried Al Green "Back Up
    Train" (held re-review #9), and a strong proposal of Al Green's 1967 album agreed with the
    tags. ``explicit_filename_identity`` and ``filename_title_hint`` give nothing for a name with
    several separators (its order is unknowable), so no file-name rule fired. Here no part names
    the tags' act (``artist_identity_similarity`` below FILENAME_IDENTITY_THRESHOLD) and every
    part names another song (``filename_title_names_another_song``); a leading track number is
    ignored. A part that names the act or the song ("030(16) - Artist - Title", "Show - Act -
    Song") is no conflict, nor is a part without letters.
    """

    if not title or not artist:
        return False
    stem = song_in_filename(filename_stem_without_copy_marker(path).replace("_", " "))
    parts = [
        part.strip(" ()[]{}") for part in _IDENTITY_SEPARATOR.split(stem) if part.strip(" ()[]{}")
    ]
    if len(parts) < 3:
        return False
    return all(
        artist_identity_similarity(part, artist) < FILENAME_IDENTITY_THRESHOLD
        and filename_title_names_another_song(part, title)
        for part in parts
    )


def title_is_placeholder(value: str | None) -> bool:
    """A placeholder title ("Track01", "Track 10", "Untitled", "Piste 3"): no song (0.7.83)."""

    text = " ".join((value or "").split())
    return bool(text) and _PLACEHOLDER_TITLE.fullmatch(text) is not None


# 0.7.28: the 0.7.9 rule's title test is ``filename_tags_name_different_songs``. Spellings one
# word of a title takes in tags and catalogs ("U" / "You", "Tonite" / "Tonight", "Pt." / "Part",
# roman and arabic part numbers): the same word, never a replaced one.
_TITLE_WORD_EQUIVALENTS = {
    "u": "you",
    "ya": "you",
    "ur": "your",
    "r": "are",
    "luv": "love",
    "nite": "night",
    "tonite": "tonight",
    "thru": "through",
    "til": "until",
    "till": "until",
    "cause": "because",
    "cuz": "because",
    "coz": "because",
    "cos": "because",
    "da": "the",
    "tha": "the",
    "dis": "this",
    "dat": "that",
    "dem": "them",
    "em": "them",
    "wit": "with",
    "o": "oh",
    "ok": "okay",
    "mr": "mister",
    "dr": "doctor",
    "st": "saint",
    "pt": "part",
    "xmas": "christmas",
    "lil": "little",
    "ol": "old",
    "ole": "old",
    "vs": "versus",
    "2": "to",
    "two": "to",
    "too": "to",
    "4": "for",
    "four": "for",
    "i": "1",
    "ii": "2",
    "iii": "3",
    "iv": "4",
    "one": "1",
    "three": "3",
    "five": "5",
}
# A replaced word this close to the other is the same word misspelt ("Melody" / "Melodie",
# "Hopking" / "Hopkins"); "Heal" / "We", "Pain" / "Magic" are different words.
_SAME_WORD_RATIO = 0.75
# English contraction endings: "We've" is "We" in a tag that drops the contraction.
_CONTRACTION_ENDINGS = ("ve", "re", "ll", "d", "s", "m")


def filename_tags_name_different_songs(
    tag_title: str | None,
    proposed_title: str | None,
    *,
    material_duration_anomaly: bool = False,
) -> bool:
    """The 0.7.9 rule's test: the tags' title names another song than the proposal (0.7.28).

    The rule applies when an explicit "Artist - Title" filename agrees with the proposal: when the
    tags name another song, only the fingerprint can tell which one the audio is. Before 0.7.28 it
    fired below FILENAME_TAG_TITLE_CONFLICT_THRESHOLD lenient title similarity only, and "Michael
    Jackson - Heal the World.mp3" (a 1985 chart-hits folder), tagged USA For Africa "We
    Are The World", scored 0.80: the shared "the World" carried it, and Full Auto would have written
    Michael Jackson's title, artist and *Dangerous* over the 1985 charity single. Now a title that
    replaces a word of the other is another song too (``titles_name_different_songs``).

    With ``material_duration_anomaly`` (the local length fits the proposal's recording badly: an
    edit, extended or medley anomaly), a title that is not plainly the same song (lenient
    similarity below 0.90, not one title inside the other, not the other's bracketed subtitle)
    is another song as well: the length breaks the tie.

    A blank tag title shares nothing with the proposal and keeps its 0.7.9 verdict (another
    song: the filename is the only witness, so the fingerprint decides).
    """

    if not proposed_title:
        return False
    if (
        tag_title
        and not material_duration_anomaly
        and titles_differ_by_performer_credit(tag_title, proposed_title)
    ):
        # 0.7.85: "Rock of Ages With the Jordanaires" is "Rock of Ages" when the
        # file's length fits the proposal's recording.
        return False
    similarity = lenient_title_similarity(tag_title, proposed_title)
    if similarity < FILENAME_TAG_TITLE_CONFLICT_THRESHOLD:
        return True
    if not tag_title:
        return False
    if titles_name_different_songs(tag_title, proposed_title):
        return True
    return bool(
        material_duration_anomaly
        and similarity < 0.90
        and not _titles_nest(tag_title, proposed_title)
    )


# 0.7.85: a performer credit a title carries after the song's name: "(featuring Ne-Yo)",
# "w/ The Mike Curb Congregation" (a credit by its words), and "With the Jordanaires", "and His
# Orchestra" (a credit only after a name of two words or more: "Dancing With Myself" is a song).
_TRAILING_CREDIT = re.compile(
    r"\s*[\(\[]?\s*(?:feat\.?|featuring|ft\.?|w/)\s+[^\(\)\[\]]+[\)\]]?\s*$",
    re.IGNORECASE,
)
_TRAILING_ACCOMPANIMENT = re.compile(
    r"\s*[\(\[]?\s*(?:with|and\s+his|&\s+his|and\s+her|&\s+her)\s+[^\(\)\[\]]+[\)\]]?\s*$",
    re.IGNORECASE,
)


def _without_performer_credit(title: str) -> list[str]:
    for pattern, minimum in ((_TRAILING_CREDIT, 1), (_TRAILING_ACCOMPANIMENT, 2)):
        core = pattern.sub("", title).strip()
        if core != title.strip():
            words = _title_words(core)
            if len(words) >= minimum:
                return words
    return _title_words(title)


def titles_differ_by_performer_credit(first: str, second: str) -> bool:
    """0.7.85: one title is the other plus a performer credit after the song's name ("Rock of
    Ages With the Jordanaires" / "Rock of Ages"): the same song. The words left
    must be the other title's words, in order (``_title_words``)."""

    first_words = _without_performer_credit(first)
    second_words = _without_performer_credit(second)
    if first_words == _title_words(first) and second_words == _title_words(second):
        return False
    return bool(first_words) and first_words == second_words


def titles_name_different_songs(first: str | None, second: str | None) -> bool:
    """Each title has a word the other lacks: they name different songs (0.7.28).

    "We Are The World" / "Heal the World" and "King of Pain" / "A Kind of Magic" share words
    but replace others, so they are different songs whatever their character similarity.
    Compared: ``_title_words`` (case, accents, apostrophes, "&"/"and", "wanna"), without "the",
    "of", "and" and the other function words, with the title's bracketed or braced parts and
    without them. The same song:

    * a word only added or dropped on one side ("(Remastered)", "(Album Version)", a subtitle in
      brackets, "The Boys of Summer" / "Boys of Summer", a trailing "feat." credit);
    * one title inside the other or the other's bracketed subtitle (0.7.27);
    * a word spelt another way: ``_TITLE_WORD_EQUIVALENTS`` ("U"/"You", "Pt."/"Part", "I"/"1"),
      a misspelling (``_SAME_WORD_RATIO``: "Melody"/"Melodie", "Rene"/"René"), a contraction
      ("We've"/"We") or a word cut short at the end of a tag ("Merry Little Chri");
    * spacing ("Everyday" / "Every Day", "Blacksnake" / "Black Snake");
    * numbers alone ("Part 1" / "Part 2", "Calabria 2007" / "2008"): another part or version is
      the doubtful-title and version rules' business, not another song;
    * a censored spelling ("D***head" for "Dickhead", with any asterisk character, or "F#ck"):
      each run of asterisks or "#" stands for any letters.
    """

    if not first or not second:
        return False
    if _titles_nest(first, second):
        return False
    if _censored_title_spells(first, second) or _censored_title_spells(second, first):
        return False
    return all(
        _replaces_a_word(first_words, second_words)
        for first_words in _title_word_forms(first)
        for second_words in _title_word_forms(second)
    )


# 0.7.33: a version, edit or remaster label after a spaced dash ("Layla - 2011 Remaster",
# "Hello - Single Version"), as stores write it instead of in brackets; a featured credit, also
# as "ft" without its period or in an open bracket; a part designation ("Part One", "Pt. 2",
# "Pt1"); and number words, which compare as the digits that ``title_words_differ`` ignores.
_TITLE_DASH_LABEL = re.compile(r"\s+[-\u2013\u2014]\s+(?P<label>[^-\u2013\u2014]+)$")
_TITLE_FEATURED_TAIL = re.compile(r"\s+[\(\[]?(?:feat\.?|featuring|ft\.?)\s+.*$", re.IGNORECASE)
_TITLE_PART_DESIGNATION = re.compile(
    r"\b(?:part|pt\.?)\s*(?:[ivx]+|\d+|one|two|three|four|five|six|seven|eight|nine|ten)\b",
    re.IGNORECASE,
)
_TITLE_NUMBER_WORDS = {
    "zero": "0",
    "six": "6",
    "seven": "7",
    "eight": "8",
    "nine": "9",
    "ten": "10",
    "eleven": "11",
    "twelve": "12",
    "thirteen": "13",
    "fourteen": "14",
    "fifteen": "15",
    "sixteen": "16",
    "seventeen": "17",
    "eighteen": "18",
    "nineteen": "19",
    "twenty": "20",
    "thirty": "30",
    "forty": "40",
    "fifty": "50",
    "sixty": "60",
    "seventy": "70",
    "eighty": "80",
    "ninety": "90",
    "hundred": "100",
}


def title_words_differ(current: str | None, proposed: str | None) -> bool:
    """The proposed title differs from the file's by words: perhaps another song (0.7.33).

    Example: Eric Clapton "Blue Eyes Blue" (1999) went strong for "There's One in Every
    Crowd" (1975) on the strength of "Pretty Blue Eyes". The album route kept the file's title
    (it was in doubt) and still wrote the other song's album. ``titles_name_different_songs``
    needs a word on both sides; here only "Pretty" is new.

    The same title, whatever its spelling:

    * case, punctuation, apostrophes, diacritics, spacing ("Hot For Teacher" / "Hot for
      Teacher", "Everyday" / "Every Day") and "&" for "and";
    * a word spelt another way (``_TITLE_WORD_EQUIVALENTS``: "Till Ya" / "'Til You"), a
      misspelling (``_SAME_WORD_RATIO``), a contraction, a word cut short at the tag's end;
    * a featured credit, and a bracketed or dash-separated label of a version, edit, remaster,
      year or the album's default cut ("(Remastered 2009)", "- Single Version", "(Radio Edit)");
    * brackets around words both titles have ("(I'll Give You) Money" / "I'll Give You Money"),
      and a bracketed part only one title has ("(I Can't Get No) Satisfaction" /
      "Satisfaction", "Orinoco Flow (Sail Away)");
    * "the", "of", "and" and the other function words, numbers alone, written or spelt
      ("Freedom" / "Freedom 90", "7 Days" / "Seven Days"), and a part designation ("C'mon and
      Swim, Part One"), which the part and version rules judge.

    Any other added, dropped or replaced word is a difference.
    """

    if not current or not proposed:
        return False
    if titles_differ_by_performer_credit(current, proposed):
        # 0.7.85: "Rock of Ages With the Jordanaires" is "Rock of Ages".
        return False
    current_forms = _title_content_forms(current)
    proposed_forms = _title_content_forms(proposed)
    if not current_forms or not proposed_forms:
        return False
    return all(
        _title_word_difference(current_words, proposed_words)
        for current_words in current_forms
        for proposed_words in proposed_forms
    )


def _title_content_forms(title: str) -> list[list[str]]:
    """A title's words without its labels, with its other bracketed parts and without them."""

    core = _TITLE_FEATURED_TAIL.sub("", _without_version_labels(title))
    label = _TITLE_DASH_LABEL.search(core)
    if label is not None and (
        _TITLE_VERSION_WORDS.search(label.group("label"))
        or _TITLE_YEAR.search(label.group("label"))
        or _DROPPABLE_TITLE_LABEL.fullmatch(label.group("label").strip())
    ):
        core = core[: label.start()]
    core = _TITLE_PART_DESIGNATION.sub(" ", core)
    forms: list[list[str]] = []
    for value in (core, " ".join(_TITLE_EXTRA.sub(" ", core).split())):
        words = _title_words(value)
        if words and words not in forms:
            forms.append(words)
    return forms


def _title_word_difference(current: list[str], proposed: list[str]) -> bool:
    """A content word of one title that the other does not spell (0.7.33)."""

    if "".join(current) == "".join(proposed):
        return False  # spacing and punctuation alone: "SOS" / "S.O.S."
    current, proposed = _title_word_spellings(current), _title_word_spellings(proposed)
    if "".join(current) == "".join(proposed):
        return False
    current_content = [word for word in current if word not in _TITLE_FUNCTION_WORDS]
    proposed_content = [word for word in proposed if word not in _TITLE_FUNCTION_WORDS]
    if _unmatched_words(current_content, proposed_content, last=current[-1]):
        return True
    # The file's last word may be cut short at the end of its tag ("Merry Little Chri").
    cut_short = current[-1] if len(current[-1]) >= 2 else None
    return any(
        not (cut_short and word.startswith(cut_short))
        for word in _unmatched_words(proposed_content, current_content, last="")
    )


def _title_word_spellings(words: list[str]) -> list[str]:
    """Each word as its usual spelling (``_TITLE_WORD_EQUIVALENTS``) or its number's digits."""

    return [
        _TITLE_NUMBER_WORDS.get(word, _TITLE_WORD_EQUIVALENTS.get(word, word)) for word in words
    ]


def credit_renames_act(current: str | None, proposed: str | None) -> bool:
    """``proposed`` names the act otherwise than ``current`` (0.7.33).

    Examples (identity route): "The Supremes" -> "Diana Ross and The Supremes" (the 1966
    single is credited to The Supremes), "The Raiders" -> "Paul Revere & The Raiders" (1971),
    "P!Nk" -> "Pink". Not a rename: case, punctuation (dropped, so "P!nk" reads "Pnk" and
    "M.G.'s" reads "MGs"), diacritics, spacing, "&" / "+" / "and", a leading "The" and a
    featured credit (the primary acts are compared: "Toby Keith Feat. Willie Nelson" / "Toby
    Keith").
    """

    current_key = _act_name_key(current)
    proposed_key = _act_name_key(proposed)
    return bool(current_key and proposed_key and current_key != proposed_key)


def _act_name_key(credit: str | None) -> str:
    text = " ".join((credit or "").split())
    if not text:
        return ""
    folded = fold_latin_diacritics(primary_artist_credit(text)).casefold()
    words = re.sub(r"[^\w\s]", "", re.sub(r"\s*[&+]\s*", " and ", folded)).split()
    if len(words) > 1 and words[0] == "the":
        words = words[1:]
    return "".join(words)


def credits_name_same_act_or_restyle(current: str | None, proposed: str | None) -> bool:
    """The two credits name one act, perhaps under another name (0.7.33).

    ``tags_name_another_act``'s same-act test (spelling and style, a featured guest, an
    accompaniment, duet and joint credits, one credit's words inside the other's, number words:
    "Matchbox 20" / "Matchbox Twenty"), or a credit style that differs only in case ("P!Nk" /
    "Pink": "!" stands for "i"). A MusicBrainz alias needs the provider alias graph, which
    callers add. A credit that names no act (``tag_artist_names_no_act``) names no act to
    rename.
    """

    current_value = " ".join((current or "").split())
    proposed_value = " ".join((proposed or "").split())
    if not current_value or not proposed_value or tag_artist_names_no_act(current_value):
        return False
    return not tags_name_another_act(current_value, proposed_value) or (
        credit_style_key(current_value).casefold() == credit_style_key(proposed_value).casefold()
    )


# Marks a tag or catalog uses to censor a word: "D***head" (also with U+2217, U+2731 or U+FF0A
# asterisks), "F#ck" (0.7.28).
_CENSOR_MARKS = re.compile("[*#\N{ASTERISK OPERATOR}\N{HEAVY ASTERISK}\N{FULLWIDTH ASTERISK}]+")
_CENSOR_SPLIT = re.compile(
    r"(\s+|[*#\N{ASTERISK OPERATOR}\N{HEAVY ASTERISK}\N{FULLWIDTH ASTERISK}]+)"
)
_CENSOR_PUNCTUATION = re.compile(
    r"[^\w\s*#\N{ASTERISK OPERATOR}\N{HEAVY ASTERISK}\N{FULLWIDTH ASTERISK}]"
)


def _censored_title_spells(censored: str, plain: str) -> bool:
    """``censored`` is ``plain`` with letters of a word replaced by asterisks or "#"."""

    if not _CENSOR_MARKS.search(censored):
        return False

    def fold(value: str) -> str:
        text = _TITLE_APOSTROPHES.sub("", value.casefold()).replace("&", " and ")
        return " ".join(_CENSOR_PUNCTUATION.sub(" ", text).split())

    pattern = "".join(
        r"\w*" if _CENSOR_MARKS.fullmatch(part) else r"\s+" if part.isspace() else re.escape(part)
        for part in _CENSOR_SPLIT.split(fold(fold_latin_diacritics(censored)))
        if part
    )
    return re.fullmatch(pattern, fold(fold_latin_diacritics(plain))) is not None


def _titles_nest(first: str, second: str) -> bool:
    """One title is the other's words in order, or the other's bracketed subtitle."""

    first_words = _title_words(" ".join(_TITLE_EXTRA.sub(" ", first).split()) or first)
    second_words = _title_words(" ".join(_TITLE_EXTRA.sub(" ", second).split()) or second)
    if not first_words or not second_words:
        return True
    return (
        _contains_words(first_words, second_words)
        or _contains_words(second_words, first_words)
        or title_is_the_others_subtitle(first, second)
    )


def _title_word_forms(title: str) -> tuple[list[str], ...]:
    """The title's words with its bracketed parts and without them (and its "feat." credit)."""

    forms: list[list[str]] = []
    core = _TRAILING_FEATURED_CREDIT.sub("", " ".join(_TITLE_EXTRA.sub(" ", title).split()))
    for value in (title, core):
        words = [_TITLE_WORD_EQUIVALENTS.get(word, word) for word in _title_words(value)]
        if words and words not in forms:
            forms.append(words)
    return tuple(forms)


def _replaces_a_word(first: list[str], second: list[str]) -> bool:
    """Each word list has a content word the other lacks, and not only a respelling."""

    if "".join(first) == "".join(second):
        return False
    first_content = [word for word in first if word not in _TITLE_FUNCTION_WORDS]
    second_content = [word for word in second if word not in _TITLE_FUNCTION_WORDS]
    if not first_content or not second_content:
        return False
    first_only = _unmatched_words(first_content, second_content, last=first[-1])
    second_only = _unmatched_words(second_content, first_content, last=second[-1])
    if not first_only or not second_only:
        return False
    return (
        SequenceMatcher(None, "".join(first_only), "".join(second_only)).ratio()
        < _TITLE_SPELLING_FIX_RATIO
    )


def _unmatched_words(words: list[str], others: list[str], *, last: str) -> list[str]:
    """``words`` with letters that no word of ``others`` spells, however written."""

    unmatched: list[str] = []
    for word in words:
        if not any(character.isalpha() for character in word):
            continue
        if any(
            word == other
            or (
                min(len(word), len(other)) >= 3
                and SequenceMatcher(None, word, other).ratio() >= _SAME_WORD_RATIO
            )
            or any(
                longer == shorter + ending
                for longer, shorter in ((word, other), (other, word))
                for ending in _CONTRACTION_ENDINGS
            )
            or (word == last and len(word) >= 2 and other.startswith(word))
            for other in others
        ):
            continue
        unmatched.append(word)
    return unmatched


# Artist tags that name no act (0.7.28): a compilation's placeholder or an unknown credit.
_GENERIC_ARTIST_TAGS = frozenset(
    {
        "various artists",
        "various artist",
        "various",
        "va",
        "v a",
        "unknown artist",
        "unknown",
        "artist",
        "no artist",
        "track",
    }
)
# Credit words that name no act of their own, when comparing an act's words (0.7.28).
_ACT_FILLER_WORDS = frozenset(
    {"the", "and", "feat", "featuring", "ft", "with", "presents", "introducing", "s", "his", "her"}
)
_ACT_NUMBER_WORDS = {
    "0": "zero",
    "1": "one",
    "2": "two",
    "3": "three",
    "4": "four",
    "5": "five",
    "6": "six",
    "7": "seven",
    "8": "eight",
    "9": "nine",
    "10": "ten",
    "20": "twenty",
    "30": "thirty",
    "40": "forty",
    "50": "fifty",
    "100": "hundred",
}
_WHOLLY_BRACKETED = re.compile(r"\s*[\(\[\{<][^\(\)\[\]\{\}<>]*[\)\]\}>]\s*")
# 0.7.31: an upload or download source's label in the artist tag, not an act ("DJ Upload",
# "www.example.com", "[muzmo.ru] Ella Mai").
_SOURCE_LABEL_ARTIST = re.compile(
    r"\b(?:uploads?|uploaded|uploader|downloads?|downloaded)\b|\bwww\.|"
    r"\.(?:com|net|org|ru|info)\b",
    re.IGNORECASE,
)


def tag_artist_names_no_act(tag_artist: str | None) -> bool:
    """The artist tag names no act at all (0.7.28; source labels 0.7.31).

    A blank tag, "Various Artists", "Unknown Artist" and the like, a tag wholly in brackets
    ("[Christmas Music]"), one without Latin letters ("坂本九" for Kyu Sakamoto), which a Latin
    credit cannot be compared with, or an upload or download source's label ("DJ Upload",
    "www.example.com").
    """

    tag = " ".join((tag_artist or "").split())
    return bool(
        not tag
        or _normalized_identity(tag) in _GENERIC_ARTIST_TAGS
        or _WHOLLY_BRACKETED.fullmatch(tag)
        or not re.search("[a-z]", fold_latin_diacritics(tag).casefold())
        or _SOURCE_LABEL_ARTIST.search(tag)
    )


# 0.7.37: values a tagger or an old automatic write leaves where no real value was known. A
# compilation's "Various Artists" is a real album artist, never a track artist.
_VARIOUS_ARTIST_TAGS = frozenset({"various artists", "various artist", "various", "va", "v a"})
_PLACEHOLDER_ALBUMS = frozenset({"unknown album", "unknown", "untitled", "no album", "album"})
# A rip's or device's name for a track: no song title (``_GENERIC_FILENAME_TITLE`` without its
# words that are also real song titles, "Music", "Song", "Sound", and without a bare number).
_PLACEHOLDER_TITLE = re.compile(
    r"(?:track|audio\s*track|audiotrack|untitled|unknown|piste|pista|titel)(?:[\s_.-]*\d+)?",
    re.IGNORECASE,
)
# A drive, a backslash or an audio file extension: a path or a file name, not a tag value.
_PATH_LIKE_VALUE = re.compile(
    r"^[a-z]:[\\/]|\\|\.(?:mp3|m4a|mp4|aac|flac|wav|wma|ogg|opus|ape|mp2|shn)$", re.IGNORECASE
)
DoubtfulValueField = Literal["title", "artist", "album", "album_artist"]


def doubtful_written_value(
    field: DoubtfulValueField,
    value: str | None,
    *,
    title: str | None = None,
    paths: tuple[Path, ...] = (),
) -> str | None:
    """Why a title, artist, album or album artist is no real value, or ``None`` (0.7.37).

    Example: a Full Auto of the v0.6 era wrote the barcode "884501289993" as Run
    With Bulls' album, and v0.7.36 let a byte-identical copy follow it. The check Full Auto
    applies to every researched album (``title_is_catalog_identifier``: a GTIN with a valid
    check digit) and, for values already written, a bare number code
    (``title_is_number_code``: 8 digits for an album, 12 for a title or credit, so "1985",
    "90125", "311" and "1-800-273-8255" stay names), a placeholder ("Unknown Album", "Unknown
    Artist", "Track 05"; a track artist that is "Various Artists"), a file path or file name
    (a drive, a backslash, ".mp3"), or the file's own composite name (``paths``): a value that
    is a stem naming an artist and a title ("Run With Bulls - Jealousy") or starting with a
    track number ("05. Aqualung"), unless it is the ``title`` of an album or credit. A file
    named after its act alone ("aerosmith.mp3" for Aerosmith) is no doubt. The returned text
    completes '<field> "<value>" ...'.
    """

    text = " ".join((value or "").split())
    if not text:
        return None
    if title_is_catalog_identifier(text):
        return "is a barcode-like catalog identifier (a GTIN with a valid check digit)"
    if title_is_number_code(text, minimum_digits=8 if field == "album" else 12):
        return "is only a number code (a barcode or catalog number)"
    identity = _normalized_identity(text)
    if field == "artist" and identity in _GENERIC_ARTIST_TAGS:
        return "is a placeholder, not an act"
    if field == "album_artist" and identity in _GENERIC_ARTIST_TAGS - _VARIOUS_ARTIST_TAGS:
        return "is a placeholder, not an act"
    if field == "album" and identity in _PLACEHOLDER_ALBUMS:
        # Also Plex's "[Unknown Album]": the brackets are punctuation.
        return "is a placeholder, not an album"
    if field == "title" and _PLACEHOLDER_TITLE.fullmatch(text):
        return "is a placeholder, not a song title"
    if _PATH_LIKE_VALUE.search(text):
        return "is a file path or file name"
    for path in paths:
        composite = explicit_filename_identity(path) is not None or bool(
            _LEADING_TRACK_NUMBER.match(filename_stem_without_copy_marker(path))
        )
        if not composite:
            continue
        for stem in dict.fromkeys((path.stem, filename_stem_without_copy_marker(path))):
            if metadata_values_differ(text, stem):
                continue
            if field == "title" or title is None or metadata_values_differ(text, title):
                return f'is the file name "{path.name}"'
    return None


# Full Auto's source-version safety (0.6.36): words that name a performance or version of a
# recording. Word boundaries: "Deliver" and "Lively" are not live evidence. Shared with the
# written-twin version check (0.7.39).
_SOURCE_VERSION_WORDS = (
    r"broadcast|concert|live|demo|remix|acoustic|session|sessions|redux|"
    r"re[-\s]?record(?:ed|ing|ings)|alternate|alternative|version|edit|mix|"
    r"instrumental|karaoke|mono|stereo|clean|explicit|outtakes?|extended|"
    r"take\s+\d+|long\s+cut|short\s+cut"
)
_SOURCE_VERSION_WORD = re.compile(rf"\b(?:{_SOURCE_VERSION_WORDS})\b", re.IGNORECASE)
# In a title or a file name's title only a delimited qualifier counts: "Live and Let Die" and
# "Take Five" are songs, "Centerfield [live]" and "Soulshine (Radio Edit)" are versions.
_SOURCE_VERSION_QUALIFIER = re.compile(
    r"(?:\(|\[|\s[-\u2013\u2014]\s)\s*[^)\]]*" + rf"\b(?:{_SOURCE_VERSION_WORDS})\b",
    re.IGNORECASE,
)
# A separately mixed release can have a named qualifier rather than the word "mix" ("Let It
# Be... Naked"). Only a delimited suffix counts: "Naked" or "Naked and True" are titles.
_NAKED_QUALIFIER = re.compile(
    r"(?:\.{3}|\u2026|\(|\[|\s[-\u2013\u2014]\s)\s*naked\s*[)\]]?"
    r"(?:\s*\((?:\d{4}\s+)?remaster(?:ed)?\))?\s*$",
    re.IGNORECASE,
)
# One name per family of version words, so "Sessions" keeps a "session" and a remix album keeps
# a "mix" (0.7.39).
_VERSION_WORD_FAMILIES = {
    "sessions": "session",
    "outtakes": "outtake",
    "alternative": "alternate",
    "rerecorded": "rerecord",
    "rerecording": "rerecord",
    "rerecordings": "rerecord",
    "remix": "mix",
    "longcut": "cut",
    "shortcut": "cut",
    "concert": "live",
}


def album_names_source_version(album: str | None) -> bool:
    """The file's album names a performance or version (Full Auto source-version safety)."""

    text = album or ""
    return bool(
        _SOURCE_VERSION_WORD.search(text) or _NAKED_QUALIFIER.search(" ".join(text.split()))
    )


def title_qualifier_names_source_version(title: str | None) -> bool:
    """A delimited qualifier of a title names a performance or version ("Song [live]")."""

    text = title or ""
    return bool(
        _SOURCE_VERSION_QUALIFIER.search(text) or _NAKED_QUALIFIER.search(" ".join(text.split()))
    )


def source_version_words(text: str | None) -> frozenset[str]:
    """The version-word families anywhere in ``text`` ("Live Scenes From New York": live)."""

    value = text or ""
    words = {_version_family(match.group(0)) for match in _SOURCE_VERSION_WORD.finditer(value)}
    if _NAKED_QUALIFIER.search(" ".join(value.split())):
        words.add("naked")
    return frozenset(words)


def qualifier_version_words(title: str | None) -> frozenset[str]:
    """The version-word families in the delimited qualifiers of a title (0.7.39)."""

    value = title or ""
    match = _SOURCE_VERSION_QUALIFIER.search(value)
    words: set[str] = set()
    if match is not None:
        words |= source_version_words(value[match.start() :]) - {"naked"}
    if _NAKED_QUALIFIER.search(" ".join(value.split())):
        words.add("naked")
    return frozenset(words)


def _version_family(word: str) -> str:
    key = re.sub(r"[^a-z]", "", word.casefold())
    return _VERSION_WORD_FAMILIES.get(key, key)


def tags_name_another_act(
    tag_artist: str | None, proposed_artist: str | None, *, tag_title: str | None = None
) -> bool:
    """The file's artist tag names another act than ``proposed_artist`` (0.7.28).

    "Dan Hill - Lose Control.mp3" in a 2005 chart-hits folder is tagged Missy Elliott Feat.
    Ciara & Fatman Scoop: another act than Dan Hill. Not another act:

    * no act (``tag_artist_names_no_act``): a blank tag, "Various Artists", "Unknown Artist" and
      the like, a tag wholly in brackets, one without Latin letters, or a source label ("DJ
      Upload"), also when the tags' title credits the proposed act in brackets ("Rhythm Is A
      Dancer (Snap!)" by "DJ Upload");
    * the same act: ``credits_name_same_act`` (spelling, credit style, a featured guest added or
      dropped, an accompaniment, a duet credit that keeps the act),
      ``artist_identity_similarity`` at FILENAME_IDENTITY_THRESHOLD or above, one credit's
      words inside the other's ("Jimi Hendrix" / "The Jimi Hendrix Experience", "Santana" /
      "Carlos Santana", "Matchbox 20" / "Matchbox Twenty"), an act's initials for its name ("JD
      & Da Brat" / "Jermaine Dupri feat. Da Brat & Usher"), or two joint credits led by the same
      act ("John Mayall & Eric Clapton" / "John Mayall & The Bluesbreakers").

    0.7.31: a tags' title that credits the proposed act in brackets no longer exempts a real act
    in the artist tag (``tag_title`` is accepted and not read). With another act there it is the
    sign of a cover: "Kenny G - Forever In Love.mp3" tagged Todd Nystrom & Spectrum "Forever In
    Love (Kenny G)" on "The Look Of Love: Music For Your Wedding" (1994) went strong for Kenny
    G's "Breathless" (1992); the bracket names the original act, the tag artist the act that
    covered it. Only the fingerprint can tell which recording the file is.

    A MusicBrainz alias of the act ("John Cougar" for John Mellencamp) needs the provider alias
    graph, which Full Auto adds (``AutomationService._full_auto_credits_another_act``).
    """

    del tag_title
    tag = " ".join((tag_artist or "").split())
    proposed = " ".join((proposed_artist or "").split())
    if not proposed or tag_artist_names_no_act(tag):
        return False
    if names_tribute_of(tag, proposed) or names_tribute_of(proposed, tag):
        return True  # 0.8.37 (ID-15): a tribute or namesake act is another act
    return not (
        credits_name_same_act(tag, proposed)
        or artist_identity_similarity(tag, proposed) >= FILENAME_IDENTITY_THRESHOLD
        or _act_words_nest(tag, proposed)
        or _joint_credits_share_lead_act(tag, proposed)
    )


def _act_words_nest(first: str, second: str) -> bool:
    """One credit's words are all among the other's ("Santana" / "Carlos Santana").

    A word of one credit that spells the initials of consecutive words of the other counts as
    those words ("JD" for "Jermaine Dupri").

    0.8.37 (limitation ID-15): a tribute or namesake act is another act, so the longer credit's
    extra words may not include a tribute word ("Garth Brooks Tribute", "The Doors Jr",
    "Hank Williams Jr." / "Hank Williams": :data:`TRIBUTE_ACT_WORDS`).
    """

    first_words, second_words = _act_words(first), _act_words(second)
    if not first_words or not second_words:
        return False
    first_set = _with_initials_spelt_out(first_words, second_words)
    second_set = _with_initials_spelt_out(second_words, first_words)
    if first_set <= set(second_words):
        return not (set(second_words) - first_set) & TRIBUTE_ACT_WORDS
    if second_set <= set(first_words):
        return not (set(first_words) - second_set) & TRIBUTE_ACT_WORDS
    return False


# 0.8.37 (limitation ID-15): words that make an act another act than the one it names: a tribute
# act ("Garth Brooks Tribute", "A Salute to Glenn Miller", "Beatles Revival") and a namesake
# ("Hank Williams Jr." is not Hank Williams, "The Doors Jr" not The Doors).
TRIBUTE_ACT_WORDS: Final = frozenset({"tribute", "salute", "revival", "jr", "junior"})


def names_tribute_of(credit: str | None, other: str | None) -> bool:
    """``credit`` is a tribute or namesake act of ``other``: its words hold every word of
    ``other`` and one of :data:`TRIBUTE_ACT_WORDS` that ``other`` lacks ("Garth Brooks Tribute"
    of "Garth Brooks", "The Doors Jr" of "The Doors")."""

    words, others = set(_act_words(credit or "")), set(_act_words(other or ""))
    return bool(others) and others < words and bool((words - others) & TRIBUTE_ACT_WORDS)


def _with_initials_spelt_out(words: list[str], others: list[str]) -> set[str]:
    """``words`` with each word that is the initials of a run of ``others`` replaced by it."""

    expanded: set[str] = set()
    for word in words:
        size = len(word)
        run = next(
            (
                others[start : start + size]
                for start in range(len(others) - size + 1)
                if 2 <= size <= 5
                and word.isalpha()
                and word not in others
                and "".join(other[0] for other in others[start : start + size]) == word
            ),
            None,
        )
        expanded.update(run or (word,))
    return expanded


def _act_words(credit: str) -> list[str]:
    normalized = collapse_initials(_normalized_identity(credit.replace("+", " and ")))
    return [
        _ACT_NUMBER_WORDS.get(word, word)
        for word in normalized.split()
        if word not in _ACT_FILLER_WORDS
    ]


# A joint credit: "John Mayall & The Bluesbreakers", "Simon and Garfunkel" (0.7.28).
_JOINT_CREDIT_SEPARATOR = re.compile(r"\s+(?:&|\+|and|with)\s+", re.IGNORECASE)


def _joint_credits_share_lead_act(first: str, second: str) -> bool:
    """Both credits join two acts, and the first-named act is the same ("John Mayall & Eric
    Clapton" / "John Mayall & The Bluesbreakers")."""

    first_parts = _JOINT_CREDIT_SEPARATOR.split(primary_artist_credit(first), maxsplit=1)
    second_parts = _JOINT_CREDIT_SEPARATOR.split(primary_artist_credit(second), maxsplit=1)
    return (
        len(first_parts) == 2
        and len(second_parts) == 2
        and credits_name_same_act(first_parts[0], second_parts[0])
    )


def filename_names_another_act_than_tags(
    path: Path,
    *,
    tag_artist: str | None,
    tag_title: str | None,
    proposed_artist: str | None,
    proposed_title: str | None,
) -> bool:
    """An "Artist - Title" filename agrees with the proposal; the tags name another act (0.7.28).

    Examples (held by hand; Full Auto would have written them and renamed the file): "Dan Hill
    - Lose Control.mp3" in a 2005 chart-hits folder, tagged Missy Elliott Feat. Ciara &
    Fatman Scoop "Lose Control" (*The Cookbook*, 2005), for which research searched the filename
    and proposed Dan Hill's 1987 "Lose Control", within 1.2 s by coincidence; "Lisa Loeb - I
    Do.mp3" in a 2001 chart folder tagged Toya "I Do"; "Sting - if I Ever Lose My Faith in
    You.mp3" tagged Chris Botti (*In Boston*, 2009), whose 331.6 s is Botti's live take with Sting
    as guest singer, not Sting's 270 s album track. The 0.7.9 rule compares titles only, and the
    song title is the same. The filename and the tags disagree about the act, and only the
    fingerprint can tell which one the audio is.

    The filename names the proposal (``assess_filename_proposal`` "agrees") and the artist tag
    names another act than both the proposal and the filename (``tags_name_another_act``). The
    tags' title may name the same song or not; when it names another song, the 0.7.9 rule
    (``filename_tags_name_different_songs``) is reported first.
    """

    identity = explicit_filename_identity(path)
    if identity is None or not proposed_artist or not proposed_title:
        return False
    if (
        assess_filename_proposal(path, title=proposed_title, artist=proposed_artist).state
        != "agrees"
    ):
        return False
    return tags_name_another_act(
        tag_artist, proposed_artist, tag_title=tag_title
    ) and tags_name_another_act(tag_artist, identity[0], tag_title=tag_title)


def _contains_words(outer: list[str], inner: list[str]) -> bool:
    """``inner``'s words appear in ``outer`` in order, next to each other."""

    size = len(inner)
    return any(outer[start : start + size] == inner for start in range(len(outer) - size + 1))


def _title_restyle_is_worse(current: str, proposed: str) -> bool:
    """A punctuation/case-only retitle that loses something (0.7.9).

    Kept: a removed comma, ampersand, apostrophe or "!" ("Oh, Pretty Woman" -> "Oh Pretty
    Woman", "Girls & Boys" -> "Girls and Boys"), a typographic U+2010 hyphen the file did not
    use, a MusicBrainz ",The" typo, and a case-only change ("Macho Man" -> "Macho man").
    Written: added punctuation that restores a spelling ("Lets" -> "Let's", "Mr Vain" -> "Mr.
    Vain").
    """

    if _TITLE_TYPOGRAPHIC_DASH.search(proposed) and not _TITLE_TYPOGRAPHIC_DASH.search(current):
        return True
    if re.search(r",\w", proposed) and not re.search(r",\w", current):
        return True
    # Typographic forms are one mark (a curly apostrophe for a straight one, "..." for an
    # ellipsis, "/" for the library's fraction slash). A removed mark is a loss even with a case
    # change: the prime quotes around "In" in "The In Crowd" (0.7.19).
    current = current.translate(_TITLE_MARK_FORMS)
    proposed = proposed.translate(_TITLE_MARK_FORMS)
    if _TITLE_PUNCTUATION.sub("", current).casefold() == _TITLE_PUNCTUATION.sub(
        "", proposed
    ).casefold() and any(
        proposed.count(mark) < current.count(mark)
        for mark in set(_TITLE_PUNCTUATION.findall(current))
    ):
        return True
    if _TITLE_PUNCTUATION.sub("", current) == _TITLE_PUNCTUATION.sub("", proposed):
        # Same words and spacing, only added punctuation: a restoration.
        return False
    if current.casefold() == proposed.casefold():
        # MusicBrainz title case lower-cases short function words ("Take on Me", 0.7.6);
        # any other case change ("Macho man") keeps the file's title.
        return any(
            left != right and left.casefold() not in _TITLE_FUNCTION_WORDS
            for left, right in zip(current.split(), proposed.split(), strict=False)
        )
    return ("&" in current and "&" not in proposed) or ("&" in proposed and "&" not in current)


_TITLE_FUNCTION_WORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "and",
        "but",
        "or",
        "nor",
        "of",
        "on",
        "in",
        "to",
        "at",
        "by",
        "for",
        "with",
        "from",
        "as",
        "vs",
        "vs.",
    }
)
_CREDIT_CHARACTERS = str.maketrans(
    {
        "\u2010": "-",
        "\u2011": "-",
        "\u2012": "-",
        "\u2013": "-",
        "\u2019": "'",
        "\u2018": "'",
    }
)


def credit_style_key(value: str | None) -> str:
    """An artist credit without the styling libraries disagree on (0.7.6, widened 0.7.9).

    A leading "The", "&" / "+" / "and" (and their case), hyphens and typographic hyphens
    ("blink 182" / "blink-182" with a U+2010 hyphen), periods and apostrophes in initials
    ("Booker T. & the MG's" / "M.G.s", "DJ" / "D.J.", "Stereo MCs" / "MC's") and a "!" standing
    for "i" ("P!nk" / "Pink"). Other case differences are corrections ("SweatHog" / "Sweathog");
    the library-spelling rule keeps a spelling that most library files use.
    """

    text = (value or "").translate(_CREDIT_CHARACTERS)
    text = re.sub(r"(?<=\w)!(?=\w)", "i", text)
    text = re.sub(r"[.']", "", text).replace("-", " ")
    tokens = text.split()
    styled = [
        "and"
        if token.casefold() in {"&", "+", "and"}
        else "the"
        if token.casefold() == "the"
        else token
        for token in tokens
    ]
    if styled and styled[0] == "the":
        styled = styled[1:]
    return " ".join(styled)


def credit_differs_only_in_style(current: str | None, proposed: str | None) -> bool:
    """Same credit, different styling: keep the library's spelling instead of rewriting it."""

    return bool(
        current
        and proposed
        and current.strip() != proposed.strip()
        and credit_style_key(current) == credit_style_key(proposed)
    )


_ACCOMPANIMENT = re.compile(r"(?:and|with|his|her|their|orchestra|chorus|the)\b")


def credit_only_changes_accompaniment(current: str | None, proposed: str | None) -> bool:
    """One credit is the other plus its band or orchestra (0.7.9): keep the library's.

    "Louis Armstrong" / "Louis Armstrong with Gordon Jenkins & His Orchestra", "Bill Monroe" /
    "Bill Monroe and the Bluegrass Boys", "Arthur Fiedler & The Boston Pops" / "Arthur Fiedler".
    A featured credit ("Busta Rhymes feat. P. Diddy") is not accompaniment: the featured-artist
    setting decides it.
    """

    left, right = credit_style_key(current), credit_style_key(proposed)
    if not left or not right or left == right:
        return False
    longer, shorter = (left, right) if len(left) > len(right) else (right, left)
    if not longer.startswith(shorter + " "):
        return False
    return bool(_ACCOMPANIMENT.match(longer[len(shorter) :].strip()))


_TITLE_COLLOQUIAL = (
    (re.compile(r"\bwanna\b"), "want to"),
    (re.compile(r"\bgonna\b"), "going to"),
    (re.compile(r"\bgotta\b"), "got to"),
    (re.compile(r"\bn\b"), "and"),
)


def _lenient_title_forms(value: str) -> tuple[str, ...]:
    forms: list[str] = []
    raw = value.strip()
    alternate = _TITLE_ALTERNATE.search(raw)
    bases = [raw]
    if alternate is not None and not _TITLE_VERSION_WORDS.search(alternate.group(1)):
        stripped = raw[: alternate.start()].strip()
        if len(stripped) >= 2:
            bases.append(stripped)
    for base in bases:
        normalized = _normalized_identity(base)
        for pattern, replacement in _TITLE_COLLOQUIAL:
            normalized = pattern.sub(replacement, normalized)
        for form in (normalized, normalized[4:] if normalized.startswith("the ") else normalized):
            if form and form not in forms:
                forms.append(form)
    return tuple(forms) or (_normalized_identity(value),)


@lru_cache(maxsize=16_384)
def _normalized_artist_identity(value: str | None) -> str:
    text = collapse_initials(_normalized_identity((value or "").replace("+", " and ")))
    return text.removeprefix("the ")


def artist_identity_similarity(left: str | None, right: str | None) -> float:
    normalized_left = _normalized_artist_identity(left)
    normalized_right = _normalized_artist_identity(right)
    if not normalized_left or not normalized_right:
        return 0.0
    if normalized_left == normalized_right:
        return 1.0
    sequence_score = SequenceMatcher(None, normalized_left, normalized_right).ratio()
    connectors = {"and", "feat", "featuring", "ft", "with", "presents", "introducing"}
    raw_left_tokens = set(normalized_left.split())
    raw_right_tokens = set(normalized_right.split())
    left_tokens = raw_left_tokens - connectors
    right_tokens = raw_right_tokens - connectors
    if (
        left_tokens
        and right_tokens
        and bool((raw_left_tokens | raw_right_tokens) & connectors)
        and (left_tokens.issubset(right_tokens) or right_tokens.issubset(left_tokens))
    ):
        return max(sequence_score, 0.92)
    return sequence_score


def plain_artist_similarity(left: str | None, right: str | None) -> float:
    """Artist similarity without the featured/connector subset boost.

    ``artist_identity_similarity`` deliberately scores "A & B" against "A" as 0.92 so duets
    are not treated as conflicts. Deciding whether an automatic change re-credits an act
    ("Dr. Hook & The Medicine Show" -> "Dr. Hook") needs the plain string comparison.
    """

    normalized = []
    for value in (left, right):
        text = collapse_initials(_normalized_identity(value))
        normalized.append(text[4:] if text.startswith("the ") else text)
    if not normalized[0] or not normalized[1]:
        return 0.0
    return SequenceMatcher(None, normalized[0], normalized[1]).ratio()


def credits_name_same_act(left: str | None, right: str | None) -> bool:
    """Two artist credits name one act (0.7.24; the 0.7.23 re-credit rule, shared).

    A spelling or style variant, a featured guest added or dropped ("Gabrielle feat. X"), an
    accompaniment ("Louis Armstrong and His Orchestra") or a duet credit that keeps the act. A
    MusicBrainz alias of the act needs the provider alias graph, which callers add; 0.9.8: one
    artist's name in your alphabet ("Tikhiy Lis" for "Тихий Лис", ``domain/artist_alphabet``)
    counts here.

    0.8.37 (limitation ID-15): never a tribute or namesake act of the other ("Hank Williams Jr."
    / "Hank Williams", "Garth Brooks Tribute" / "Garth Brooks"; ``names_tribute_of``).
    """

    first = (left or "").strip()
    second = (right or "").strip()
    if not first or not second:
        return False
    if names_tribute_of(first, second) or names_tribute_of(second, first):
        return False
    return bool(
        plain_artist_similarity(first, second) >= 0.85
        or plain_artist_similarity(primary_artist_credit(first), second) >= 0.85
        or plain_artist_similarity(first, primary_artist_credit(second)) >= 0.85
        or credit_differs_only_in_style(first, second)
        or credit_only_changes_accompaniment(first, second)
        or artist_identity_similarity(first, second) >= 0.90
        # 0.9.8: one artist written in two alphabets ("Tikhiy Lis" for "Тихий Лис"), from
        # MusicBrainz's aliases while artist names in your own alphabet are on.
        or same_artist_in_another_alphabet(first, second)
        or same_artist_in_another_alphabet(
            primary_artist_credit(first), primary_artist_credit(second)
        )
    )


@lru_cache(maxsize=32_768)
def _normalized_identity(value: str | None) -> str:
    folded = fold_latin_diacritics(value or "").casefold().replace("&", " and ")
    return " ".join(re.sub(r"[^\w\s]", " ", folded).split())


def collapse_initials(normalized: str) -> str:
    """Join runs of single-character tokens so "s o s band" and "sos band" compare equal.

    Input is already punctuation-stripped; a lone single character (e.g. "take a chance")
    is left untouched, only runs of two or more initials ("r e m", "j b") are joined.
    """

    tokens = normalized.split()
    collapsed: list[str] = []
    run: list[str] = []
    for token in (*tokens, ""):
        if len(token) == 1:
            run.append(token)
            continue
        if len(run) >= 2:
            collapsed.append("".join(run))
        else:
            collapsed.extend(run)
        run = []
        if token:
            collapsed.append(token)
    return " ".join(collapsed)
