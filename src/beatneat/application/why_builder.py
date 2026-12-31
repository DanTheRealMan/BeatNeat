"""Build a proposal's structured "why" (0.8.x, part W).

``build_why`` turns one candidate (its provider, values, scores, evidence and the engine's sentence
``query_summary``) into a ``domain.why.WhyDocument``. The engine records the result beside the
sentence when it proposes the candidate (``identification_candidates.why_json``); for the older
candidates that hold only the sentence, the same function maps the sentence (``origin`` "mapped").

The sentence is read with one registry (``application/why_rules.py``): every rule marker,
capability stamp and Review sentence the code can produce. The providers' own opening sentences
("Deep Research used …", "Chromaprint matched an AcoustID recording", "Byte-identical to …",
"Reviewer-supplied values approved manually (…)") are recognised here, with the facts they carry
(the research cue, a twin's path, a written twin's date, the reviewer's fields and note).
Whatever is left is kept, in plain words, as "Other notes": nothing is lost and no code, version
or internal identifier is shown.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date as Date
from pathlib import PureWindowsPath
from typing import Final, cast

from beatneat.application.exact_edition import DISCOGS_SOURCE_NAME, EXACT_SOURCE_EDITION
from beatneat.application.marker_names import plain_summary
from beatneat.application.why_rules import (
    REVIEW_MANDATORY_SENTENCE,
    REVIEW_REMAINS_SENTENCE,
    RULES_BY_ID,
    RULES_BY_TEXT,
    RuleSpec,
)
from beatneat.domain.identification import carries_exact_values
from beatneat.domain.plugin_provider import (
    PLUGIN_BADGE_PREFIX,
    PLUGIN_FIELD_WORDS,
    PLUGIN_SUMMARY_SEPARATOR,
    is_plugin_evidence,
    plugin_id_of,
)
from beatneat.domain.review_dates import (
    FINER_FILE_DATE_NOTE,
    manual_review_date,
    release_date_evidence_values,
)
from beatneat.domain.why import (
    SOURCE_VERDICTS,
    STEP_FIELDS,
    SourceVerdict,
    WhyDocument,
    WhyMeter,
    WhyOrigin,
    WhyPrecedence,
    WhyReview,
    WhyReviewReason,
    WhyRuleGroup,
    WhyRuleRef,
    WhySegment,
    WhySource,
    WhyStep,
    WhyVersion,
    WhyWording,
    plain_words,
)

# -- what the builder reads ----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class WhyEvidence:
    """One stored evidence row of the candidate (``candidate_evidence``)."""

    source: str
    kind: str
    supports: bool
    summary: str = ""


@dataclass(frozen=True, slots=True)
class WhyCandidate:
    """The candidate's values and scores, as stored."""

    provider: str
    query_summary: str
    title: str
    artist: str
    album: str | None = None
    album_artist: str | None = None
    date: str | None = None
    genre: str | None = None
    edition: str | None = None
    track_number: int | None = None
    track_total: int | None = None
    disc_number: int | None = None
    disc_total: int | None = None
    confidence: float = 0.0
    recording_confidence: float | None = None
    release_confidence: float | None = None
    retrieved_on: Date | None = None
    evidence: tuple[WhyEvidence, ...] = ()
    edition_date: str | None = None


@dataclass(frozen=True, slots=True)
class WhyContext:
    """The file the proposal is for, as it was when proposed (what "changes" means)."""

    path: str | None = None
    title: str | None = None
    artist: str | None = None
    album: str | None = None
    album_artist: str | None = None
    date: str | None = None
    genre: str | None = None

    @property
    def file_name(self) -> str | None:
        if not self.path:
            return None
        return PureWindowsPath(self.path).name or None


# -- the sentence --------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RuleHit:
    """One registry fragment found in the sentence, with the text after its colon."""

    spec: RuleSpec
    position: int
    detail: str | None = None


@dataclass(slots=True)
class ParsedSummary:
    """What the sentence says, fragment by fragment."""

    hits: list[RuleHit] = field(default_factory=list)
    base: dict[str, str] = field(default_factory=dict)
    review_required: bool = False
    review_mandatory: bool = False
    notes: list[str] = field(default_factory=list)
    versions: list[WhyVersion] = field(default_factory=list)
    reviewer_note: str | None = None
    reviewer_fields: tuple[str, ...] = ()
    reviewer_cleared: tuple[str, ...] = ()

    @property
    def rule_ids(self) -> list[str]:
        return [hit.spec.id for hit in self.hits]


_VERIFICATION: Final = re.compile(r"original-album verification v(?P<version>\d+)")
_RULE_VERSION: Final = re.compile(r"\bv(?P<version>\d+)\b")
# The providers' opening sentences and the facts they carry. Each match is removed from the text
# before the fragments are split; ``kind`` names the opening for the builder.
_OPENINGS: Final[tuple[tuple[str, re.Pattern[str]], ...]] = (
    (
        "research_used",
        re.compile(
            r"Deep Research used (?P<cue>.+?), MusicBrainz indexed search, canonical recording "
            r"data, local-versus-reference duration, and original-release chronology"
        ),
    ),
    ("research_chronology", re.compile(r"Deep Research used MusicBrainz release chronology")),
    (
        "research_fallback",
        re.compile(
            r"and bounded recording searches did not establish an identity agreeing with the "
            r"explicit filename\.?|and exhausted bounded recording searches and enrichment\.?"
        ),
    ),
    (
        "filename_assumption",
        re.compile(
            r"The proposed artist and title are a last-resort filename "
            r"assumption(?P<duration> corroborated by reference duration)?"
        ),
    ),
    ("web_album", re.compile(r"original-album fields come from structured web research")),
    ("research_completed", re.compile(r"Deep Research completed")),
    (
        "no_artist_album_debut",
        re.compile(
            r"its earliest official release is the (?P<release_kind>[\w -]+?) "
            r"\"(?P<album>[^\"]*)\" \((?P<first>[^)]*)\), taken as the original album with album "
            r"artist \"(?P<album_artist>[^\"]*)\"(?P<credit>.*?)"
            r"(?= \(original-album verification v\d+\)|;|$)"
        ),
    ),
    (
        "no_artist_album_b_side",
        re.compile(
            r"the act first released it on its (?P<release_kind>[\w -]+?) \"(?P<album>[^\"]*)\" "
            r"\((?P<first>[^)]*)\), titled for another song, before the [\w -]+? \"[^\"]*\" "
            r"\([^)]*\), so that [\w -]+? is taken as the album"
        ),
    ),
    (
        "no_artist_album_hits",
        re.compile(
            r"it is a brand-new song of the act's own hits collection \"(?P<album>[^\"]*)\" "
            r"\((?P<first>[^)]*)\), released before it at most on the act's own single, so the "
            r"collection is taken as the album"
        ),
    ),
    (
        "no_artist_album_collection",
        re.compile(
            r"the recording the fingerprint names was first released on the act's own collection "
            r"\"(?P<album>[^\"]*)\" \((?P<first>[^)]*)\), a new recording of the song, so the "
            r"collection is taken as its album"
        ),
    ),
    ("no_artist_album", re.compile(r"Deep Research found no artist album carrying this recording")),
    ("fingerprint_match", re.compile(r"Chromaprint matched an AcoustID recording")),
    ("musicbrainz_context", re.compile(r"MusicBrainz supplied recording and release context")),
    (
        "twin_decision",
        re.compile(
            r"The decision of approved copies with the file's fingerprint "
            r"\(\"(?P<path>[^\"]*)\"\), under the contradictions audit's authority"
        ),
    ),
    (
        "library_copy",
        re.compile(
            r"The file's fingerprint matches the approved library copy \"(?P<path>[^\"]*)\""
            r"(?:; its written values are proposed as they stand)?"
        ),
    ),
    (
        "written_twin",
        re.compile(
            r"Byte-identical to \"(?P<path>[^\"]*)\", whose reviewed metadata was written on "
            r"(?P<written>[0-9-]+) \(approved (?P<approved>in Review|by Full Auto)\)"
            r"(?:; this proposal is the values written to it)?"
        ),
    ),
    (
        "composer_as_performer_reason",
        re.compile(
            r"the file's fingerprint names (?:the song's performer|other performers)|the "
            r"classical-artist convention writes the performer"
        ),
    ),
)
_MANUAL: Final = re.compile(
    r"^Reviewer-supplied values approved manually \((?P<fields>[^)]*)\)\. Evidence: "
    r"(?P<note>.*?)"
    r"(?: Release context kept from (?P<provider>\S+) candidate (?P<candidate>\S+)\.)?$",
    re.DOTALL,
)
# The machine-written notes of the album-frames rewrite (library.stale_frames.rewrite and the
# tranche job's frames-only rows): "Album frames: ..." and "... only the album frames change"
# since 0.8.36, with a rule code before.
_FRAMES_NOTE: Final = re.compile(
    r"(?:\(cl\) frames|Album frames): rewrite the file's own values so only the album frames "
    r"change \([^:]*: original-date frames to the album date, the compilation flag and a "
    r"Various Artists album-artist sort cleared; library\.stale_frames\.rewrite\)\.?"
    r"|Tranche .{0,80}?: rewrite the file's own values so only the (?:\(cl\)|album) frames "
    r"change \(original-date frames, compilation flag, Various Artists album-artist sort\)\.?"
)
FRAMES_NOTE_TEXT: Final = (
    "Only the album frames change: the original-date frames follow the album date, and the "
    "compilation flag and a Various Artists album-artist sort are cleared."
)


# Words a full stop may follow inside a name ("Dr. Seuss", "B. Bumble", "Vol. 2").
_ABBREVIATIONS: Final = frozenset(
    {"dr", "mr", "mrs", "ms", "st", "jr", "sr", "vol", "no", "op", "co", "corp", "inc", "ltd"}
)


def _sentence_end(text: str, index: int) -> bool:
    """A ". " at ``index`` ends a sentence (not an initial or an abbreviation)."""

    if not text.startswith(". ", index):
        return False
    word = re.search(r"([A-Za-z]+)$", text[max(0, index - 6) : index])
    if word is None:
        return True
    token = word.group(1)
    return not (len(token) == 1 and token.isupper()) and token.casefold() not in _ABBREVIATIONS


def _detail_end(text: str, start: int, limit: int) -> int:
    """Where a marker's ": detail" ends: the next fragment, or a sentence end outside quotes."""

    index = start
    quoted = False
    while index < limit:
        char = text[index]
        if char == '"':
            quoted = not quoted
        elif not quoted and _sentence_end(text, index):
            break
        index += 1
    return index


def _overlaps(start: int, end: int, spans: Iterable[tuple[int, int]]) -> bool:
    return any(start < done_end and end > done_start for done_start, done_end in spans)


def parse_summary(summary: str) -> ParsedSummary:
    """Read the engine's sentence into registry fragments, opening facts and leftover notes."""

    parsed = ParsedSummary()
    text = " ".join((summary or "").split())
    manual = _MANUAL.match(text)
    if manual is not None:
        supplied, _sep, cleared = manual.group("fields").partition("; cleared: ")
        parsed.reviewer_fields = tuple(
            name.strip() for name in supplied.split(",") if name.strip() and name != "none set"
        )
        parsed.reviewer_cleared = tuple(name.strip() for name in cleared.split(",") if name.strip())
        note = manual.group("note").strip()
        if _FRAMES_NOTE.search(note):
            note = _FRAMES_NOTE.sub(FRAMES_NOTE_TEXT, note)
            parsed.base["frames_only"] = "1"
        parsed.reviewer_note = note
        parsed.base["manual"] = "1"
        if manual.group("provider"):
            parsed.base["release_context_provider"] = manual.group("provider")
        return parsed
    for sentence, flag in (
        (REVIEW_REMAINS_SENTENCE, "remains"),
        (REVIEW_MANDATORY_SENTENCE, "mandatory"),
        (REVIEW_MANDATORY_SENTENCE.rstrip("."), "mandatory"),
        ("Human Review is mandatory", "mandatory"),
        ("Human review remains required", "remains"),
    ):
        if sentence in text:
            text = text.replace(sentence, " ¦ ")
            if flag == "mandatory":
                parsed.review_mandatory = True
            parsed.review_required = True
    spans: list[tuple[int, int]] = []
    found: list[RuleHit] = []
    rule_versions: set[str] = set()
    # The engine's own version stamp, at any version an older proposal carries.
    for match in _VERIFICATION.finditer(text):
        version = WhyVersion("Original-album verification", match.group("version"))
        if version not in parsed.versions:
            parsed.versions.append(version)
        spans.append((match.start(), match.end()))
    # Rule fragments: the longest first, so one inside another is not matched alone.
    for fragment, spec in RULES_BY_TEXT:
        start = text.find(fragment)
        while start >= 0:
            end = start + len(fragment)
            if not _overlaps(start, end, spans):
                spans.append((start, end))
                found.append(RuleHit(spec, start))
                stamp = _RULE_VERSION.search(fragment)
                if stamp is not None and spec.role != "engine":
                    rule_versions.add(stamp.group("version"))
                elif stamp is not None:
                    # Another check's own stamp ("written-twin v1"): a version of its own.
                    engine_version = WhyVersion(spec.name, stamp.group("version"))
                    if engine_version not in parsed.versions:
                        parsed.versions.append(engine_version)
            start = text.find(fragment, start + 1)
    for kind, pattern in _OPENINGS:
        for match in pattern.finditer(text):
            if _overlaps(match.start(), match.end(), spans):
                continue
            spans.append((match.start(), match.end()))
            parsed.base.setdefault(kind, "1")
            for key, value in match.groupdict().items():
                if value is not None:
                    parsed.base.setdefault(f"{kind}.{key}", value.strip())
    # A marker's ": detail" runs to the next fragment or the end of its sentence.
    starts = sorted(start for start, _end in spans)
    details: list[tuple[int, int]] = []
    with_details: list[RuleHit] = []
    for hit in found:
        end = hit.position + max(len(text) for text in hit.spec.texts if text)
        fragment_end = next(
            (done_end for done_start, done_end in spans if done_start == hit.position), end
        )
        detail = None
        if text.startswith(": ", fragment_end):
            limit = next((start for start in starts if start > fragment_end), len(text))
            stop = _detail_end(text, fragment_end + 2, limit)
            detail = text[fragment_end + 2 : stop].strip().rstrip(".;, ") or None
            details.append((fragment_end, stop))
        with_details.append(RuleHit(hit.spec, hit.position, detail))
    spans.extend(details)
    with_details.sort(key=lambda hit: hit.position)
    seen: set[str] = set()
    for hit in with_details:
        if hit.spec.id in seen:
            continue
        seen.add(hit.spec.id)
        parsed.hits.append(hit)
    if rule_versions:
        parsed.versions.append(WhyVersion("Rule set", ", ".join(sorted(rule_versions, key=int))))
    # Whatever is left: the engine's own words, in plain language.
    leftover = list(text)
    for start, end in spans:
        for index in range(start, min(end, len(leftover))):
            leftover[index] = "¦"
    rest = "".join(leftover)
    for piece in rest.split("¦"):
        for part in _split_sentences(piece):
            note = _note_text(part)
            if note and note not in parsed.notes:
                parsed.notes.append(note)
    return parsed


def _split_sentences(text: str) -> list[str]:
    parts: list[str] = []
    current = 0
    index = 0
    while index < len(text):
        if text.startswith("; ", index) or _sentence_end(text, index):
            parts.append(text[current:index])
            current = index + 2
            index += 2
            continue
        index += 1
    parts.append(text[current:])
    return parts


_NOISE: Final = re.compile(r"^[\s.;:,()\[\]'\"·-]*$")


def _note_text(part: str) -> str | None:
    value = (plain_summary(part) or part).strip(" .;:,")
    if len(value) < 4 or _NOISE.match(value):
        return None
    # A lone parenthesis left behind by an opening or a marker.
    value = value.strip("() ").strip()
    if len(value) < 4:
        return None
    if value.startswith("plus ") and "catalog" in value:
        value = value[5:]
    words = plain_words(value)
    return words if len(words) >= 4 else None


# -- source rows ---------------------------------------------------------------------------------

# Every source the panel names, in display order: (id, name, default detail).
_SOURCES: Final[tuple[tuple[str, str, str], ...]] = (
    ("reviewer", "Your values", "Values you supplied in Review"),
    ("reviewer_note", "Your note", "The evidence you recorded"),
    ("written_twin", "Byte-identical copy", "A copy whose reviewed values were written"),
    ("fingerprint", "Acoustic fingerprint", "Chromaprint, compared with MusicBrainz recordings"),
    ("tags", "Tags in the file", "Title and artist"),
    ("file_name", "File name", "The file's own name"),
    ("folder", "Folder name", "The folder the file is in"),
    (
        "tagger_names",
        "Tagger names vs folder",
        "The embedded names differ from the file and folder",
    ),
    ("musicbrainz", "MusicBrainz", "Search, recording data and release history"),
    (EXACT_SOURCE_EDITION, "MusicBrainz source edition", "Edition key and audio match"),
    ("discogs_source_edition", "Discogs source edition", "Edition link and audio match"),
    ("discogs", "Discogs", "Release and master data"),
    ("apple", "Apple Music", "Its catalog album"),
    ("wikidata", "Wikidata", "Its originating-album statement"),
    ("catalog", "Another catalog", "An independent structured catalog"),
    ("approved_copy", "Your approved copies", "Same fingerprint, already decided"),
    ("length", "Length", "The file's length against the reference recording"),
    ("audio", "Audio check", "BeatNeat's check of the audio"),
    ("rules", "Rule precedence", "Two rules disagreed; their precedence decided"),
    ("genre", "Genre", "The genre from the catalogs"),
    ("web", "Web research", "Structured original-album research"),
    ("plex", "Plex", "The artist's spelling in Plex"),
)
_SOURCE_ORDER: Final = {source_id: index for index, (source_id, _n, _d) in enumerate(_SOURCES)}
_SOURCE_NAMES: Final = {source_id: (name, detail) for source_id, name, detail in _SOURCES}
_VERDICT_RANK: Final = {
    "disagrees": 5,
    "leads": 4,
    "agrees": 3,
    "used": 2,
    "compared": 1,
    "none": 0,
}

# Stored evidence kinds: (source id, detail when it supports, detail when it does not). The
# verdict follows ``supports`` (agrees / disagrees) unless the kind only informs (used, compared).
_EVIDENCE_KINDS: Final[Mapping[str, tuple[str, str, str, str | None]]] = {
    # kind: (source id, detail, detail when not supporting, fixed verdict or None)
    EXACT_SOURCE_EDITION: (EXACT_SOURCE_EDITION, "Edition key and audio match", "", "compared"),
    "deep_research_cue": ("tags", "The title and artist research started from", "", "used"),
    "recording_search": ("musicbrainz", "Search, recording data and release history", "", "used"),
    "recording": ("musicbrainz", "Recording data", "", "used"),
    "release_chronology": ("musicbrainz", "Search, recording data and release history", "", "used"),
    "release_context": ("musicbrainz", "The release's context", "", "used"),
    "performer_credit": ("musicbrainz", "The recording's performer credit", "", "used"),
    "duration_integrity": (
        "length",
        "Matches the reference recording's length",
        "Differs from the reference recording's length",
        None,
    ),
    "duration_reference_unavailable": ("length", "", "No reference length to compare", "none"),
    "original_album_version_duration": (
        "length",
        "The album version's length matches",
        "The album version has another length",
        None,
    ),
    "genre_catalog_context": ("genre", "The genre from the catalogs", "", "used"),
    "original_album_web_search": ("catalog", "Names the same original album", "", None),
    "independent_studio_album": ("catalog", "Names the song's studio album", "", None),
    "exact_fingerprint_original_release": (
        "fingerprint",
        "Matches a recording on the original release",
        "",
        None,
    ),
    "fingerprint_cohort_original_release": (
        "fingerprint",
        "Matches the recordings of the original release",
        "",
        None,
    ),
    "fingerprint": ("fingerprint", "Matched an AcoustID recording", "", None),
    "identity_conflict_fingerprint": (
        "fingerprint",
        "",
        "Best match: another act's recording",
        "disagrees",
    ),
    "identity_risk_fingerprint": (
        "fingerprint",
        "",
        "Far from every copy of the song in your library",
        "disagrees",
    ),
    "metadata_similarity": ("tags", "Title and artist agree", "Title and artist differ", None),
    "filename_identity": ("file_name", "Names the same song", "Names another song", None),
    "filename_only_identity": ("file_name", "The only source of the title and artist", "", "used"),
    "artist_identity_conflict": (
        "file_name",
        "",
        "The file name and the tags name different acts",
        "disagrees",
    ),
    "embedded_identity_conflict": (
        "tagger_names",
        "",
        "The embedded names differ from the file and folder names",
        "disagrees",
    ),
    "earliest_qualifying_release": ("musicbrainz", "The earliest qualifying release", "", "used"),
    "discogs_release_corroboration": ("discogs", "Release data agree", "", None),
    "discogs_master_tracklist": ("discogs", "The master's tracklist lists the song", "", None),
    "discogs_release_proof": ("discogs", "Release data of the original release", "", None),
    # 0.8.58 (application/discogs_style_genres.DISCOGS_STYLE_GENRE): a genre from a style.
    "discogs_style_genre": (
        "discogs",
        "A style on the verified release matches a MusicBrainz genre",
        "",
        "used",
    ),
    "library_fingerprint_match": (
        "approved_copy",
        "Same fingerprint as a copy you approved",
        "",
        "leads",
    ),
    "approved_twin_decision": ("approved_copy", "Same fingerprint, already decided", "", "leads"),
    # 0.8.24: AcoustID names the edit, and the catalogs agree on its parent album.
    "fingerprint_edit_parent_album": (
        "fingerprint",
        "Names the edit; the catalogs agree on its parent album",
        "",
        None,
    ),
    "va_library_copy_reopen": (
        "approved_copy",
        "",
        "On a Various Artists compilation; proves no original",
        "disagrees",
    ),
    "compilation_only_fallback": ("musicbrainz", "", "Only compilations carry the song", "none"),
    "earlier_album_recording_chronology": ("apple", "", "An earlier album may carry it", None),
    "earlier_album_classification_pending": ("apple", "", "An earlier album is unclassified", None),
    "stereo_rerecording": ("audio", "", "A stereo copy of a pre-stereo song", "disagrees"),
    "rule_conflict": ("rules", "Two rules disagreed; their precedence decided", "", "used"),
    "manual_values_note": ("reviewer_note", "The evidence you recorded", "", "used"),
    "byte_identical_twin_write": ("written_twin", "Its reviewed values were written", "", "leads"),
    "byte_identical_twin_cover": ("written_twin", "Its reviewed values were written", "", "leads"),
    # 0.8.61 (application/musicbrainz_recheck.RECHECK_EVIDENCE_KIND): one field MusicBrainz
    # changed after the track was matched; the row's sentence names the old and new values.
    "musicbrainz_recheck": ("musicbrainz", "Changed after the track was matched", "", None),
}
# Stored evidence source names that name a catalog of their own.
_CATALOG_SOURCES: Final[tuple[tuple[str, str], ...]] = (
    ("apple", "apple"),
    ("wikidata", "wikidata"),
    ("discogs", "discogs"),
    ("musicbrainz", "musicbrainz"),
)


class _Sources:
    """Source rows merged by id: the strongest verdict wins, the most specific detail stays."""

    def __init__(self) -> None:
        self._rows: dict[str, WhySource] = {}

    def add(
        self,
        source_id: str,
        verdict: str,
        detail: str | None = None,
        *,
        kind: str | None = "",
        value: str = "",
    ) -> None:
        name, default = _SOURCE_NAMES.get(source_id, (plain_words(source_id), ""))
        current = self._rows.get(source_id)
        if current is not None:
            rank = _VERDICT_RANK.get(verdict, 0)
            earlier = _VERDICT_RANK.get(current.verdict, 0)
            if rank < earlier or (rank == earlier and not detail):
                return
            if not detail:
                # A stronger verdict can leave the earlier explanation in place.
                detail, kind, value = current.detail, current.detail_kind, current.detail_value
        self._rows[source_id] = WhySource(
            source_id,
            name,
            detail or default,
            _source_verdict(verdict),
            detail_kind=kind if detail else "",
            detail_value=value,
        )

    def add_named(self, source_id: str, name: str, verdict: str, detail: str) -> None:
        """A source whose name is not one of research's (a plugin's): the strongest verdict
        and its detail win, the name stays."""

        current = self._rows.get(source_id)
        if current is None or _VERDICT_RANK.get(verdict, 0) > _VERDICT_RANK.get(current.verdict, 0):
            self._rows[source_id] = WhySource(
                source_id,
                current.name if current else name,
                detail,
                _source_verdict(verdict),
                detail_kind=None,
            )

    def rows(self) -> tuple[WhySource, ...]:
        rows = dict(self._rows)
        # A named catalog that agrees says more than "another catalog".
        if (
            "catalog" in rows
            and rows["catalog"].verdict == "agrees"
            and any(
                name in rows and rows[name].verdict == "agrees"
                for name in ("apple", "wikidata", "discogs")
            )
        ):
            del rows["catalog"]
        return tuple(sorted(rows.values(), key=lambda row: _SOURCE_ORDER.get(row.id, 99)))


def _source_verdict(value: str) -> SourceVerdict:
    for verdict in SOURCE_VERDICTS:
        if verdict == value:
            return cast(SourceVerdict, verdict)
    return "used"


def _evidence_source(evidence: WhyEvidence) -> str | None:
    if evidence.kind == EXACT_SOURCE_EDITION and evidence.source == DISCOGS_SOURCE_NAME:
        return "discogs_source_edition"
    mapped = _EVIDENCE_KINDS.get(evidence.kind)
    source_id = mapped[0] if mapped else None
    if source_id == "catalog":
        folded = evidence.source.casefold()
        names = [key for key, needle in _CATALOG_SOURCES if needle in folded]
        if len(names) == 1:
            return names[0]
    return source_id


# 0.8.62 (plugins that propose): the host's own words for a plugin's evidence.
_PLUGIN_PROPOSED: Final = "Proposed by the plugin "
_TRAILING_VERSION: Final = re.compile(r"\s+\d+\.\d+\.\d+$")
_FIELD_BY_WORDS: Final = {words.casefold(): words for words in PLUGIN_FIELD_WORDS.values()}


def _plugin_name(item: WhyEvidence) -> str:
    """The plugin's name from the host-written label, without its version (versions are never
    shown in the panel); the plugin's id in words when the label is not the host's."""

    summary = item.summary or ""
    name = ""
    if summary.startswith(PLUGIN_BADGE_PREFIX):
        name = summary[len(PLUGIN_BADGE_PREFIX) :].split(PLUGIN_SUMMARY_SEPARATOR, 1)[0]
    elif summary.startswith(_PLUGIN_PROPOSED):
        name = summary[len(_PLUGIN_PROPOSED) :].split(": ", 1)[0]
    name = _TRAILING_VERSION.sub("", name.strip())
    if not name:
        name = (plugin_id_of(item.source) or "plugin").replace("-", " ").capitalize()
    return _short(name, 64)


def _plugin_row(sources: _Sources, item: WhyEvidence) -> None:
    """A plugin's evidence as a source: "Plugin: Library Catalogue Source", in the host's words
    only (the plugin's own text stays in the evidence list); never a kind of evidence."""

    name = f"Plugin: {_plugin_name(item)}"
    source_id = (item.source or "plugin").strip().casefold()
    summary = item.summary or ""
    if summary.startswith(_PLUGIN_PROPOSED):
        sources.add_named(source_id, name, "used", "Proposed this change; it needs your review")
        return
    field = ""
    if PLUGIN_SUMMARY_SEPARATOR in summary:
        label = summary.split(PLUGIN_SUMMARY_SEPARATOR, 1)[1].split(":", 1)[0].strip()
        field = _FIELD_BY_WORDS.get(label.casefold(), "")
    what = f"the {field.lower()}" if field else "the proposal"
    if item.supports:
        sources.add_named(source_id, name, "agrees", f"Supports {what} (plugin evidence)")
    else:
        sources.add_named(source_id, name, "disagrees", f"Conflicts with {what} (plugin evidence)")


def _evidence_rows(sources: _Sources, evidence: Iterable[WhyEvidence]) -> None:
    for item in evidence:
        if is_plugin_evidence(item.kind, item.source):
            _plugin_row(sources, item)
            continue
        mapped = _EVIDENCE_KINDS.get(item.kind)
        if mapped is None:
            continue
        source_id = _evidence_source(item) or mapped[0]
        detail = mapped[1] if item.supports else (mapped[2] or mapped[1])
        verdict = mapped[3] or ("agrees" if item.supports else "disagrees")
        kind: str | None = item.kind
        value = ""
        if item.kind == EXACT_SOURCE_EDITION and item.summary:
            detail = _short(item.summary, 512)
            kind = None
        if item.kind in {"manual_values_note", "musicbrainz_recheck"} and item.summary:
            detail = _short(plain_words(plain_summary(item.summary) or item.summary), 220)
            kind = None
        if mapped[0] == "catalog" and source_id == "catalog" and item.source:
            value = plain_words(item.source)
            detail = f"{value}: {detail[0].lower()}{detail[1:]}"
        sources.add(source_id, verdict, detail or None, kind=kind, value=value)


# -- the document --------------------------------------------------------------------------------


def _short(text: str, limit: int) -> str:
    value = " ".join(text.split())
    return value if len(value) <= limit else value[: limit - 1].rstrip() + "…"


def _quoted(value: str) -> str:
    return f"“{value}”"


_MONTHS: Final = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)


def display_date(value: str | None) -> str | None:
    """ "1991-09" → "September 1991"; "2003-02-14" → "14 February 2003"; a year stays."""

    if not value:
        return None
    text = value.strip()
    match = re.fullmatch(r"(\d{4})(?:-(\d{2}))?(?:-(\d{2}))?", text)
    if match is None:
        return text
    year, month, day = match.groups()
    if month is None or not 1 <= int(month) <= 12:
        return year
    if day is None:
        return f"{_MONTHS[int(month) - 1]} {year}"
    return f"{int(day)} {_MONTHS[int(month) - 1]} {year}"


def _precision_word(value: str | None) -> str:
    if not value:
        return "precision"
    parts = value.strip().split("-")
    return {1: "year", 2: "month"}.get(len(parts), "day")


def _same(left: str | None, right: str | None) -> bool:
    return " ".join((left or "").split()).casefold() == " ".join((right or "").split()).casefold()


def _kind(provider: str, parsed: ParsedSummary) -> str:
    folded = provider.casefold()
    if parsed.base.get("manual") or folded == "manual-values":
        return "manual_values"
    table = {
        "musicbrainz-deep-research": "deep_research",
        "catalog-original-album": "catalog_original_album",
        "independent-original-album": "independent_original_album",
        "acoustid+musicbrainz": "fingerprint_match",
        "library-twin": "library_twin",
        "library-copy": "library_copy",
        "written-twin": "written_twin",
        "discogs-release-proof": "discogs_release_proof",
    }
    if folded in table:
        return table[folded]
    if folded.startswith("filename + duration"):
        return "filename_duration_fallback"
    if folded.startswith("filename only"):
        return "filename_fallback"
    if parsed.base.get("research_used") or "deep research" in folded:
        return "deep_research"
    return "other"


# The rules a step falls back to when no fragment decided its value, per kind of proposal.
def _base_rule(rule_id: str, name: str, group: str) -> WhyRuleRef:
    return WhyRuleRef(id=rule_id, name=name, group=group)


_CUE_SONG: Final[tuple[tuple[str, str, str, tuple[tuple[str, bool], ...]], ...]] = (
    (
        "acoustid fingerprint",
        "base.song.fingerprint_lead",
        "The fingerprint led the search to this recording",
        (("Fingerprint", True),),
    ),
    (
        "filename",
        "base.song.search_from_file_name",
        "MusicBrainz's search matched the title and artist in the file name",
        (("File name", True),),
    ),
    (
        "current tags",
        "base.song.search_from_tags",
        "MusicBrainz's search matched the title and artist in the tags",
        (("Tags", True),),
    ),
    (
        "earliest-release resolver",
        "base.song.resolver",
        "The earliest-release check chose this recording",
        (),
    ),
    (
        "recording lead",
        "base.song.recording_lead",
        "A related recording led the search to this one",
        (),
    ),
)


def _song_rule(kind: str, parsed: ParsedSummary) -> tuple[WhyRuleRef, tuple[WhyPrecedence, ...]]:
    group = "identity"
    if kind == "fingerprint_match":
        return (
            _base_rule(
                "base.song.fingerprint", "The fingerprint matched this recording in AcoustID", group
            ),
            (WhyPrecedence("Fingerprint", True),),
        )
    if kind in {"filename_fallback", "filename_duration_fallback"}:
        if kind == "filename_duration_fallback" or parsed.base.get("filename_assumption.duration"):
            return (
                _base_rule(
                    "base.song.file_name_with_length",
                    "Taken from the file name as a last resort; the reference length agrees",
                    group,
                ),
                (WhyPrecedence("File name", True), WhyPrecedence("Length", True)),
            )
        return (
            _base_rule(
                "base.song.file_name_assumption",
                "Taken from the file name as a last resort; no recording search confirmed it",
                group,
            ),
            (WhyPrecedence("File name", True),),
        )
    if kind in {"library_twin", "library_copy"}:
        return (
            _base_rule("base.song.approved_copy", "Same fingerprint as a copy you approved", group),
            (WhyPrecedence("Your approved copy", True),),
        )
    if kind == "written_twin":
        return (
            _base_rule(
                "base.song.written_twin",
                "Byte-identical to a file whose reviewed values were written",
                group,
            ),
            (),
        )
    if kind == "catalog_original_album":
        return (
            _base_rule(
                "base.song.tags_without_recording",
                "The tags name the song; no MusicBrainz recording matched",
                group,
            ),
            (WhyPrecedence("Tags", True),),
        )
    if kind == "discogs_release_proof":
        return (
            _base_rule("base.song.discogs", "Discogs lists the song on the act's release", group),
            (),
        )
    if kind == "independent_original_album":
        return (
            _base_rule(
                "base.song.file_name_and_length",
                "The file name's artist and title and the file's length match exactly",
                group,
            ),
            (WhyPrecedence("File name", True), WhyPrecedence("Length", True)),
        )
    cue = parsed.base.get("research_used.cue", "").casefold()
    for needle, rule_id, name, chips in _CUE_SONG:
        if needle in cue:
            return (
                _base_rule(rule_id, name, group),
                tuple(WhyPrecedence(label, kept) for label, kept in chips),
            )
    return (
        _base_rule("base.song.research", "Research matched the recording in MusicBrainz", group),
        (),
    )


def _album_rule(kind: str, parsed: ParsedSummary) -> WhyRuleRef:
    group = "album"
    if kind == "fingerprint_match":
        return _base_rule(
            "base.album.musicbrainz_release",
            "MusicBrainz's release of the matched recording",
            group,
        )
    if kind in {"filename_fallback", "filename_duration_fallback"}:
        return _base_rule(
            "base.album.web_research", "The album comes from structured web research", group
        )
    if kind in {"library_twin", "library_copy"}:
        return _base_rule("base.album.approved_copy", "Follows the copy you approved", group)
    if kind == "written_twin":
        return _base_rule(
            "base.album.written_twin", "The values written to the identical copy", group
        )
    if kind == "independent_original_album":
        return _base_rule(
            "base.album.independent_studio_album",
            "Independent catalogs name the song's studio album",
            group,
        )
    if parsed.base.get("no_artist_album"):
        return _base_rule(
            "base.album.earliest_official_release",
            "With no artist album, the song's earliest official release is its album",
            group,
        )
    return _base_rule(
        "base.album.original_album",
        "The song's original album: the act's earliest album with this recording",
        group,
    )


def _date_rule(kind: str) -> WhyRuleRef:
    if kind in {"library_twin", "library_copy", "written_twin"}:
        return _base_rule("base.date.copy", "The date written to that copy", "date")
    if kind == "fingerprint_match":
        return _base_rule("base.date.release", "The release's date", "date")
    return _base_rule("base.date.album", "The album's first release date", "date")


_MANUAL_FIELD_LABELS: Final[Mapping[str, str]] = {
    "title": "song",
    "artist": "song",
    "album": "album",
    "album_artist": "names",
    "date": "date",
    "genre": "genre",
    "track_number": "track",
    "track_total": "track",
    "disc_number": "track",
    "disc_total": "track",
    "composer": "names",
    "producer": "names",
    "publisher": "names",
}


def _track_text(candidate: WhyCandidate) -> str | None:
    parts: list[str] = []
    if candidate.disc_number and candidate.disc_total and candidate.disc_total > 1:
        parts.append(f"Disc {candidate.disc_number} of {candidate.disc_total}")
    elif candidate.disc_number and candidate.disc_number > 1:
        parts.append(f"Disc {candidate.disc_number}")
    if candidate.track_number:
        track = f"track {candidate.track_number}"
        if candidate.track_total:
            track += f" of {candidate.track_total}"
        parts.append(track if parts else track[0].upper() + track[1:])
    return " · ".join(parts) or None


def _percent(score: float | None) -> int:
    if score is None:
        return 0
    return max(0, min(100, round(score * 100)))


def _song_meter(candidate: WhyCandidate, kind: str) -> WhyMeter:
    if kind == "manual_values":
        when = candidate.retrieved_on
        word = (
            f"Supplied {when.day} {_MONTHS[when.month - 1][:3]} {when.year}"
            if when is not None
            else "Supplied in Review"
        )
        return WhyMeter("Values from", "You", 100, word)
    score = (
        candidate.recording_confidence
        if candidate.recording_confidence is not None
        else candidate.confidence
    )
    percent = _percent(score)
    if score >= 0.95:
        word = "Certain"
    elif score >= 0.80:
        word = "Likely"
    elif score >= 0.55:
        word = "Needs review"
    else:
        word = "Weak"
    return WhyMeter("Song match", f"{percent} %", percent, word)


def _album_meter(candidate: WhyCandidate, kind: str, parsed: ParsedSummary) -> WhyMeter:
    if kind == "manual_values":
        count = len(parsed.reviewer_fields)
        cleared = len(parsed.reviewer_cleared)
        word = "Written as recorded" if not cleared else f"{cleared} cleared"
        return WhyMeter("Fields", f"{count:,}", 100, word)
    if kind in {"library_twin", "library_copy"}:
        return WhyMeter("Album choice", "Your copy", 100, "Follows your decision")
    if kind == "written_twin":
        return WhyMeter("Album choice", "Your copy", 100, "Same values as the written copy")
    if kind == "catalog_original_album":
        return WhyMeter("Album choice", "Catalogs", 60, "No MusicBrainz recording")
    if kind == "discogs_release_proof":
        return WhyMeter("Album choice", "Discogs", 60, "Discogs release data")
    if kind in {"filename_fallback", "filename_duration_fallback"}:
        return WhyMeter("Album choice", "Web research", 40, "From structured web research")
    score = candidate.release_confidence
    ids = set(parsed.rule_ids)
    agreeing = bool(
        ids
        & {
            "album.exact_catalog_track",
            "album.exact_catalog_version",
            "album.web_catalog",
            "album.web_catalog_proof",
            "album.approved_twins_lead",
            "album.catalog_proof",
        }
    )
    if score is None:
        return WhyMeter("Album choice", "Unsettled", 30, "No release confidence")
    if score >= 0.48:
        return WhyMeter(
            "Album choice", "Certain", 100, "Sources agree" if agreeing else "From MusicBrainz"
        )
    if score >= 0.44:
        return WhyMeter(
            "Album choice", "Likely", 80, "Sources agree" if agreeing else "From MusicBrainz"
        )
    if score >= 0.33:
        return WhyMeter("Album choice", "Needs review", 60, "Check the album")
    return WhyMeter("Album choice", "Unsettled", 30, "Weak release evidence")


def _format_review(text: str, candidate: WhyCandidate, file_name: str | None) -> str:
    values = {
        "file_name": _quoted(file_name) if file_name else "something else",
        "title": _quoted(candidate.title),
        "artist": candidate.artist,
        "album": candidate.album or "",
    }
    try:
        return text.format(**values)
    except (KeyError, IndexError, ValueError):
        return text


def _verdict(
    kind: str,
    candidate: WhyCandidate,
    parsed: ParsedSummary,
    ids: set[str],
) -> tuple[tuple[WhySegment, ...], tuple[str, ...]]:
    """Keep sentence keys beside the exact English segments, including their original breaks."""

    def t(value: str) -> WhySegment:
        return WhySegment(value)

    def b(value: str) -> WhySegment:
        return WhySegment(value, True)

    title = _quoted(candidate.title)
    album = candidate.album or ""
    when = display_date(candidate.date)
    album_suffix = "_album" if album else ""
    date_suffix = "_dated" if album and when else ""
    tail: list[WhySegment] = []
    if album:
        tail.append(b(album))
        if when:
            tail += [t(", dated "), b(when)]
    if kind == "manual_values":
        segments = [t("You supplied these values for "), b(title)]
        if album:
            segments += [t(", on "), b(album)]
        return (*segments, t(".")), ("manual" + album_suffix,)
    if kind == "written_twin":
        segments = [
            t(
                "This file is byte-identical to a copy whose reviewed values were written. It gets "
                "the same values: "
            ),
            b(title),
        ]
        if album:
            segments += [t(" on "), b(album)]
        return (*segments, t(".")), ("written" + album_suffix,)
    if kind in {"library_twin", "library_copy"}:
        segments = [
            t(
                "You already approved a copy of this song with the same fingerprint. This file "
                "follows that decision: "
            ),
            b(title),
        ]
        if album:
            segments += [t(" on "), b(album)]
        return (*segments, t(".")), ("approved" + album_suffix,)
    if kind == "catalog_original_album":
        catalogs = parsed.base.get("catalogs") or "the catalogs"
        segments = [
            t(
                "No MusicBrainz recording matched, so the album comes from the catalogs: "
                f"{catalogs} name "
            ),
        ]
        if album:
            segments.append(b(album))
        else:
            segments.append(t("the album"))
        if parsed.base.get("catalogs_length"):
            segments.append(t(" and its track length agrees with the file"))
        key = "catalogs" if parsed.base.get("catalogs") else "catalogs_default"
        length_suffix = "_length" if parsed.base.get("catalogs_length") else ""
        return (*segments, t(".")), (key + album_suffix + length_suffix,)
    if kind == "discogs_release_proof":
        segments = [t("Discogs proves the song's original release: ")]
        segments += tail or [b(title)]
        segments.append(t(". MusicBrainz has no release of the song as early."))
        return tuple(segments), ("discogs" + album_suffix + date_suffix,)
    if kind in {"filename_fallback", "filename_duration_fallback"}:
        segments = [
            t("No recording search confirmed the file name, so "),
            b(title),
            t(f" by {candidate.artist} is taken from the file name as a last resort"),
        ]
        if kind == "filename_duration_fallback":
            segments.append(t(", and the reference length agrees"))
        segments.append(t("."))
        if album:
            segments += [t(" The album comes from web research: "), *tail, t(".")]
        first = "filename_length" if kind == "filename_duration_fallback" else "filename"
        return tuple(segments), ((first, "web" + date_suffix) if album else (first,))
    if kind == "fingerprint_match":
        segments = [t("The fingerprint matched "), b(title), t(f" by {candidate.artist}")]
        if album:
            segments += [t(". MusicBrainz places it on "), *tail]
        keys = ("fingerprint", "musicbrainz" + date_suffix) if album else ("fingerprint",)
        return (*segments, t(".")), keys
    # Research: how the song was identified, then where it belongs.
    if "identity.fingerprint_over_file_name" in ids:
        first = "fingerprint_tags"
        opening = [t("The fingerprint and the tags agree this is "), b(title)]
    elif "identity.length_and_fingerprint" in ids:
        first = "length_fingerprint"
        opening = [t("The file's length and fingerprint say this is "), b(title)]
    elif "identity.machine_renamed_file_name" in ids:
        first = "tags_folder"
        opening = [t("The tags and the folder say this is "), b(title)]
    elif kind == "independent_original_album":
        first = "independent"
        opening = [t("The file name, its length and two catalogs agree this is "), b(title)]
    else:
        first = "song"
        opening = [t("This is "), b(title), t(f" by {candidate.artist}")]
    if not album:
        return (*opening, t(".")), (first,)
    if "album.original_single" in ids or "album.discogs_single_proof" in ids:
        second = "single"
        middle = t(". It goes on the song's original single, ")
    elif ids & {"album.va_original", "album.va_original_kept"} or parsed.base.get(
        "no_artist_album"
    ):
        second = "release"
        middle = t(". It goes on the release that first carried it, ")
    else:
        second = "album"
        middle = t(". It goes on the song's original album, ")
    return (*opening, middle, *tail, t(".")), (first, second + date_suffix)


def _manual_steps(
    candidate: WhyCandidate, parsed: ParsedSummary, context: WhyContext | None
) -> list[WhyStep]:
    steps: list[WhyStep] = []
    when = candidate.retrieved_on
    source_value = "Your values" + (
        f" · {when.day} {_MONTHS[when.month - 1][:3]} {when.year}" if when else ""
    )
    steps.append(
        WhyStep(
            field="source",
            value=source_value,
            decided_by=_base_rule(
                "base.manual.values",
                "Values you approve are written exactly as you recorded them",
                "sources",
            ),
        )
    )
    fields: list[str] = []
    for name in parsed.reviewer_fields:
        mapped = _MANUAL_FIELD_LABELS.get(name)
        if mapped and mapped not in fields:
            fields.append(mapped)
    if parsed.base.get("frames_only"):
        frames_rule = _base_rule("base.manual.frames_only", FRAMES_NOTE_TEXT.rstrip("."), "album")
    else:
        frames_rule = None
    supplied = _base_rule("base.manual.field", "You supplied this value", "sources")
    for field_name in STEP_FIELDS:
        if field_name not in fields:
            continue
        value, detail, changed = _field_value(field_name, candidate, context)
        if not value:
            continue
        steps.append(
            WhyStep(
                field=field_name,
                value=value,
                detail=detail,
                changed=changed,
                decided_by=frames_rule if frames_rule and field_name == "album" else supplied,
            )
        )
    return steps


def _field_value(
    field_name: str, candidate: WhyCandidate, context: WhyContext | None
) -> tuple[str | None, str | None, bool]:
    if field_name == "song":
        value = f"{candidate.title} · {candidate.artist}"
        changed = context is not None and not (
            _same(context.title, candidate.title) and _same(context.artist, candidate.artist)
        )
        return value, None, changed
    if field_name == "album":
        if not candidate.album:
            return None, None, False
        details = [part for part in (_track_text(candidate), candidate.edition) if part]
        changed = context is not None and not _same(context.album, candidate.album)
        return candidate.album, " · ".join(details) or None, changed
    if field_name == "date":
        proposed = candidate.date
        if context is not None and not carries_exact_values(candidate.provider):
            evidence = release_date_evidence_values(
                (item.kind, item.summary) for item in candidate.evidence
            )
            proposed = manual_review_date(
                context.date, candidate.date, (candidate.edition_date, *evidence)
            ).proposed
            if (
                candidate.date is not None
                and proposed == context.date
                and proposed != candidate.date
            ):
                return display_date(proposed), FINER_FILE_DATE_NOTE, False
        shown = display_date(proposed)
        if not shown:
            return None, None, False
        changed = context is not None and not _same(context.date, proposed)
        detail = (
            f"Your file says {context.date}"
            if changed and context is not None and context.date
            else None
        )
        return shown, detail, changed
    if field_name == "names":
        value = candidate.album_artist or candidate.artist
        changed = context is not None and not _same(context.album_artist, value)
        return value, "Album artist", changed
    if field_name == "track":
        return _track_text(candidate), None, False
    if field_name == "genre":
        if not candidate.genre:
            return None, None, False
        changed = context is not None and not _same(context.genre, candidate.genre)
        return candidate.genre, None, changed
    return None, None, False


def _rename_check(hit: RuleHit, candidate: WhyCandidate) -> WhyRuleRef:
    spec = hit.spec
    if spec.id == "date.precision_reduced":
        word = _precision_word(candidate.date)
        name = f"Kept to the {word} every source supports" if word != "precision" else spec.name
        return WhyRuleRef(spec.id, name, spec.group)
    return spec.ref


def build_why(
    candidate: WhyCandidate,
    context: WhyContext | None = None,
    *,
    origin: WhyOrigin = "mapped",
) -> WhyDocument:
    """The structured why of one candidate (see the module docstring)."""

    return render_why(parse_summary(candidate.query_summary), candidate, context, origin=origin)


# -- the record the engine stores (identification_candidates.why_json) ---------------------------

RECORD_SCHEMA: Final = 2
_CONTEXT_FIELDS: Final = ("path", "title", "artist", "album", "album_artist", "date", "genre")


def why_record(candidate: WhyCandidate, context: WhyContext | None) -> str:
    """What the engine records beside the sentence when it proposes a candidate: its reasons as
    registry ids (with a marker's detail), the opening sentence's facts, the Review flags, the
    notes and versions, and the file's path and tags as they were. Names, sentences, meters and
    steps are rendered from the registry when it is read (``why_from_record``), so the record
    stays small (about 1 KB for a full research proposal) and holds no display text."""

    parsed = parse_summary(candidate.query_summary)
    data: dict[str, object] = {
        "v": RECORD_SCHEMA,
        "rules": [[hit.spec.id, hit.detail] if hit.detail else hit.spec.id for hit in parsed.hits],
    }
    if parsed.base:
        data["base"] = parsed.base
    flags = int(parsed.review_required) + 2 * int(parsed.review_mandatory)
    if flags:
        data["review"] = flags
    if parsed.notes:
        data["notes"] = parsed.notes
    if parsed.versions:
        data["versions"] = [[version.name, version.version] for version in parsed.versions]
    if parsed.reviewer_note is not None:
        data["reviewer"] = [
            parsed.reviewer_note,
            list(parsed.reviewer_fields),
            list(parsed.reviewer_cleared),
        ]
    if context is not None:
        snapshot = {
            name: getattr(context, name)
            for name in _CONTEXT_FIELDS
            if getattr(context, name) is not None
        }
        data["file"] = snapshot
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def parsed_record(record: str) -> tuple[ParsedSummary, WhyContext | None] | None:
    """The document of a stored record (origin "recorded"), rendered with today's registry; None
    when the record does not read or names a rule the registry no longer has (the caller maps
    the sentence instead)."""

    try:
        data = json.loads(record)
        if not isinstance(data, dict) or data.get("v") != RECORD_SCHEMA:
            return None
        parsed = ParsedSummary()
        for position, entry in enumerate(data.get("rules", ())):
            rule_id, detail = (entry, None) if isinstance(entry, str) else (entry[0], entry[1])
            spec = RULES_BY_ID.get(str(rule_id))
            if spec is None:
                return None
            parsed.hits.append(RuleHit(spec, position, None if detail is None else str(detail)))
        parsed.base = {str(key): str(value) for key, value in dict(data.get("base", {})).items()}
        flags = int(data.get("review", 0))
        parsed.review_required = bool(flags & 1)
        parsed.review_mandatory = bool(flags & 2)
        parsed.notes = [str(note) for note in data.get("notes", ())]
        parsed.versions = [
            WhyVersion(str(name), str(version)) for name, version in data.get("versions", ())
        ]
        reviewer = data.get("reviewer")
        if reviewer is not None:
            parsed.reviewer_note = str(reviewer[0])
            parsed.reviewer_fields = tuple(str(name) for name in reviewer[1])
            parsed.reviewer_cleared = tuple(str(name) for name in reviewer[2])
        snapshot = data.get("file")
        context = (
            None
            if snapshot is None
            else WhyContext(
                **{
                    name: None if snapshot.get(name) is None else str(snapshot[name])
                    for name in _CONTEXT_FIELDS
                }
            )
        )
    except (TypeError, ValueError, KeyError, IndexError, AttributeError):
        return None
    return parsed, context


def why_from_record(record: str, candidate: WhyCandidate) -> WhyDocument | None:
    saved = parsed_record(record)
    if saved is None:
        return None
    parsed, context = saved
    return render_why(parsed, candidate, context, origin="recorded")


def review_reasons(
    parsed: ParsedSummary, candidate: WhyCandidate, context: WhyContext | None
) -> tuple[WhyReviewReason, ...]:
    """Reasons for a personal check, shared by Why and approval routing."""
    reasons: list[WhyReviewReason] = []
    for hit in parsed.hits:
        if hit.spec.review is None:
            continue
        file_name = context.file_name if context and "{file_name}" in hit.spec.review else None
        text = _format_review(hit.spec.review, candidate, file_name)
        if text not in {reason.text for reason in reasons}:
            reasons.append(
                WhyReviewReason(
                    text=text, rule=hit.spec.ref, listen=hit.spec.listen, file_name=file_name
                )
            )
    return tuple(reasons)


def render_why(
    parsed: ParsedSummary,
    candidate: WhyCandidate,
    context: WhyContext | None,
    *,
    origin: WhyOrigin,
) -> WhyDocument:
    """The document of an already-read sentence (``parse_summary`` or a stored record)."""

    parsed.base = dict(parsed.base)
    kind = _kind(candidate.provider, parsed)
    ids = set(parsed.rule_ids)
    sources = _Sources()
    # The opening sentence's sources.
    cue = parsed.base.get("research_used.cue", "").casefold()
    if parsed.base.get("research_used"):
        if "acoustid" in cue or "fingerprint" in cue:
            sources.add("fingerprint", "agrees", "Led the search to the recording")
        elif "filename" in cue:
            sources.add("file_name", "used", "Research started from the file name")
        elif "tags" in cue:
            sources.add("tags", "used", "Research started from the title and artist")
        sources.add("musicbrainz", "used")
        sources.add("length", "compared")
    if parsed.base.get("research_chronology"):
        sources.add("musicbrainz", "used", "Release history")
    if kind == "fingerprint_match":
        sources.add("fingerprint", "agrees", "Matched an AcoustID recording")
        sources.add("musicbrainz", "used", "Recording and release data")
    if kind in {"filename_fallback", "filename_duration_fallback"}:
        sources.add("file_name", "used", "The only source of the title and artist")
        sources.add("web", "used")
        if kind == "filename_duration_fallback":
            sources.add("length", "agrees", "Matches the reference length")
    if parsed.base.get("twin_decision") or parsed.base.get("library_copy"):
        path = parsed.base.get("twin_decision.path") or parsed.base.get("library_copy.path")
        folder = PureWindowsPath(path).parent.name if path else ""
        detail = f"Same fingerprint, in {folder}" if folder else None
        sources.add("approved_copy", "leads", detail, value=folder)
    if kind == "written_twin":
        written = parsed.base.get("written_twin.written")
        detail = f"Its reviewed values were written on {display_date(written)}" if written else None
        sources.add("written_twin", "leads", detail, value=written or "")
    if kind == "manual_values":
        sources.add("reviewer", "used")
        if parsed.reviewer_note:
            sources.add(
                "reviewer_note", "used", _short(plain_words(parsed.reviewer_note), 220), kind=None
            )
    # Catalog-only proposals name their catalogs in the marker's detail.
    for hit in parsed.hits:
        if hit.spec.id == "album.catalogs_only" and hit.detail:
            match = re.search(
                r"and (?P<catalogs>.+?) name the album(?P<length> with an agreeing "
                r"track length)?",
                hit.detail,
            )
            if match is not None:
                parsed.base["catalogs"] = match.group("catalogs")
                if match.group("length"):
                    parsed.base["catalogs_length"] = "1"
                for catalog in match.group("catalogs").split(","):
                    folded = catalog.casefold()
                    source_id = next(
                        (key for key, needle in _CATALOG_SOURCES if needle in folded), "catalog"
                    )
                    sources.add(source_id, "agrees", "Names the album")
    for hit in parsed.hits:
        for source_id, verdict in hit.spec.sources:
            detail = None
            if source_id == "file_name" and context is not None and context.file_name:
                detail = context.file_name
            sources.add(source_id, verdict, detail, kind=None)
    _evidence_rows(sources, candidate.evidence)

    # Steps.
    steps: list[WhyStep] = []
    if kind == "manual_values":
        steps = _manual_steps(candidate, parsed, context)
    else:
        if kind == "written_twin":
            written = parsed.base.get("written_twin.written")
            approved = parsed.base.get("written_twin.approved")
            steps.append(
                WhyStep(
                    field="source",
                    value="Byte-identical copy"
                    + (f" · written {display_date(written)}" if written else ""),
                    detail=parsed.base.get("written_twin.path"),
                    detail_is_path=bool(parsed.base.get("written_twin.path")),
                    decided_by=_base_rule(
                        "base.written_twin.values",
                        "A byte-identical file gets the values written to its copy"
                        + (" after Review" if approved == "in Review" else ""),
                        "sources",
                    ),
                )
            )
        by_field: dict[str, list[RuleHit]] = {}
        for hit in parsed.hits:
            if hit.spec.role in {"decides", "check"} and hit.spec.field:
                by_field.setdefault(hit.spec.field, []).append(hit)
        for field_name in STEP_FIELDS:
            if field_name == "source":
                continue
            hits = by_field.get(field_name, [])
            value, detail, changed = _field_value(field_name, candidate, context)
            if field_name == "names" and not hits:
                continue
            if field_name == "track" and not hits:
                continue
            if field_name == "genre":
                continue
            if not value:
                continue
            deciders = sorted(
                (hit for hit in hits if hit.spec.role == "decides"),
                key=lambda hit: hit.spec.rank,
            )
            precedence: tuple[WhyPrecedence, ...] = ()
            if deciders:
                decided = deciders[0].spec
                decided_by = decided.ref
                precedence = tuple(WhyPrecedence(label, kept) for label, kept in decided.precedence)
                rest = [hit for hit in hits if hit is not deciders[0]]
            else:
                rest = list(hits)
                if field_name == "song":
                    decided_by, precedence = _song_rule(kind, parsed)
                elif field_name == "album":
                    decided_by = _album_rule(kind, parsed)
                elif field_name == "date":
                    decided_by = _date_rule(kind)
                else:
                    decided_by = (
                        rest.pop(0).spec.ref
                        if rest
                        else _base_rule(f"base.{field_name}", "From the release", field_name)
                    )
            if field_name == "song" and kind in {"library_twin", "library_copy"}:
                path = parsed.base.get("twin_decision.path") or parsed.base.get("library_copy.path")
                if path:
                    detail = path
            checks: list[WhyRuleRef] = []
            for hit in rest:
                ref = _rename_check(hit, candidate)
                if ref.name not in {check.name for check in checks} and ref.name != decided_by.name:
                    checks.append(ref)
            steps.append(
                WhyStep(
                    field=field_name,
                    value=value,
                    detail=detail,
                    detail_is_path=field_name == "song"
                    and detail is not None
                    and ("\\" in detail or "/" in detail),
                    changed=changed,
                    decided_by=decided_by,
                    precedence=precedence,
                    checks=tuple(checks),
                )
            )

    # Review.
    reasons = review_reasons(parsed, candidate, context)
    if kind in {"manual_values", "written_twin"}:
        required = bool(reasons)
    else:
        required = parsed.review_required or bool(reasons) or kind != "other"
    review = WhyReview(required=required, reasons=tuple(reasons))

    # Rules that ran but changed nothing.
    grouped: dict[str, list[WhyRuleRef]] = {}
    for hit in parsed.hits:
        if hit.spec.role == "policy":
            grouped.setdefault(hit.spec.group, []).append(hit.spec.ref)
    order = ("identity", "album", "date", "names", "track", "sources", "engine")
    rules_checked = tuple(
        WhyRuleGroup(group, tuple(grouped[group])) for group in order if group in grouped
    )

    facts: dict[str, str] = {"title": candidate.title, "artist": candidate.artist}
    for key, value in (
        ("album", candidate.album),
        ("album_artist", candidate.album_artist),
        ("date", candidate.date),
        ("genre", candidate.genre),
    ):
        if value:
            facts[key] = value
    if parsed.base.get("research_used.cue"):
        facts["research_cue"] = plain_words(parsed.base["research_used.cue"])
    versions = list(parsed.versions)
    notes = list(parsed.notes)
    segments, sentences = _verdict(kind, candidate, parsed, ids)
    wording = None
    if origin == "recorded":
        wording = WhyWording(
            sentences=sentences,
            catalogs=parsed.base.get("catalogs"),
            edition=candidate.edition,
            disc=candidate.disc_number,
            discs=candidate.disc_total,
            track=candidate.track_number,
            tracks=candidate.track_total,
            file_date=context.date if context else None,
            written=parsed.base.get("written_twin.written"),
            supplied=candidate.retrieved_on,
            fields=len(parsed.reviewer_fields),
            cleared=len(parsed.reviewer_cleared),
        )
    return WhyDocument(
        kind=kind,
        provider=candidate.provider,
        origin=origin,
        facts=facts,
        verdict=segments,
        wording=wording,
        song_match=_song_meter(candidate, kind),
        album_choice=_album_meter(candidate, kind, parsed),
        steps=tuple(steps),
        sources=sources.rows(),
        rules_checked=rules_checked,
        review=review,
        notes=tuple(notes),
        versions=tuple(versions),
    )


def why_text(document: WhyDocument, technical: str, *, confidence: WhyMeter | None = None) -> str:
    """ "Copy as text": the panel's account in plain lines, then the engine's full technical
    sentence with its versions (for support)."""

    lines = [f"Why this proposal: {document.verdict_text}"]
    meters = (
        (confidence,) if confidence is not None else (document.song_match, document.album_choice)
    )
    lines.append("; ".join(f"{meter.label}: {meter.value} ({meter.word})" for meter in meters))
    if document.review.reasons:
        lines.append("Check before approving:")
        lines.extend(f"- {reason.text}" for reason in document.review.reasons)
    if document.confidence:
        lines.append("Evidence confidence:")
        lines.extend(f"- {line}" for line in document.confidence)
    for index, step in enumerate(document.steps, start=1):
        lines.append(f"{index}. {step.label}: {step.value}")
        if step.detail:
            lines.append(f"   {step.detail}")
        lines.append(f"   Decided by: {step.decided_by.name}")
        if step.precedence:
            chips = " > ".join(
                f"{chip.label} ({'kept' if chip.kept else 'overruled'})" for chip in step.precedence
            )
            lines.append(f"   Precedence: {chips}")
        lines.extend(f"   Check: {check.name}" for check in step.checks)
    if document.sources:
        lines.append("Evidence used:")
        lines.extend(
            f"- {source.name}: {source.detail} ({source.verdict})" for source in document.sources
        )
    if document.rules_checked:
        lines.append("Rules checked (none changed this proposal):")
        for group in document.rules_checked:
            lines.append(f"- {group.label}: {', '.join(rule.name for rule in group.rules)}")
    if document.notes:
        lines.append("Other notes:")
        lines.extend(f"- {note}" for note in document.notes)
    if document.versions:
        lines.append("Versions: " + " · ".join(f"{v.name} {v.version}" for v in document.versions))
    lines.append("")
    lines.append(f"Technical text: {' '.join(technical.split())}")
    return "\n".join(lines)


def versions_text(document: WhyDocument) -> str:
    """The versions in words ("Original-album verification: version 18 · Rule set: version 1")."""

    return " · ".join(f"{version.name}: version {version.version}" for version in document.versions)


__all__ = [
    "FRAMES_NOTE_TEXT",
    "ParsedSummary",
    "RuleHit",
    "WhyCandidate",
    "WhyContext",
    "WhyEvidence",
    "build_why",
    "display_date",
    "parse_summary",
    "render_why",
    "versions_text",
    "why_from_record",
    "why_record",
    "why_text",
]
