"""Evidence-based confidence per proposal and per field (0.8.37 part AC2).

Research's ``confidence_score`` measures how well a recording matches the cues (title, artist,
length); the album and the year never enter it, and reviewers kept proposals scored 0.95 or more
as proposed only about 89 % of the time. The target is 95 % precision on
everything shown as confident, with every other proposal in Review with its evidence.

**The evidence.** Every stored evidence item of a candidate and the candidate's own provider
are sorted into independent **kinds**
(:data:`KINDS`): the audio fingerprint, MusicBrainz, Discogs, a store (Apple), Wikidata, the
file's length, the file's own tags and name, the sung words, the Live Music Archive, a backup
copy's tags, the folder's track lengths and the owner's earlier decisions. Two items of one kind
are one kind: two stores agreeing (they share label data) is one store. Each kind says something
about one or more **fields**: the song (title and artist), the album, the date.

**The confidence.** A logistic model per field over those kinds, research's scores and the
proposal's shape (a compilation or single-titled album, no date, close alternatives), fitted on
reviewers' decisions (``scripts/accuracy_eval.py fit-evidence``; the fitted numbers are in
``evidence_confidence_model``), then an isotonic map so a value reads as the share of such
proposals reviewers kept. The fields nest: the album's value is at most the song's, the date's
at most the album's; the date's value is the whole proposal's (Review's percentage under
``research_confidence_routing = calibrated``).

**Confident** (:data:`CONFIDENT`): a field's value is 0.95 or more **and** at least two
independent kinds support it (a fingerprint plus a catalogue, the archive plus the folder's show
date; never two stores). A field short of either is not confident, whatever its value: Full Auto
does not write it under calibrated routing, and Review says why in plain words.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from functools import lru_cache
from typing import Any, Final, Literal

from beatneat.application.evidence_confidence_fit import isotonic_value, predict
from beatneat.domain.plugin_provider import is_plugin_evidence, is_plugin_provider
from beatneat.domain.why import WhyConfidence

type Field = Literal["song", "album", "date"]
FIELDS: Final[tuple[Field, ...]] = ("song", "album", "date")
CONFIDENT: Final = 0.95
MINIMUM_KINDS: Final = 2
# The most a field that is not confident reads in Review (``EvidenceConfidence.shown``).
SHOWN_CEILING: Final = 0.94

KINDS: Final[dict[str, str]] = {
    "fingerprint": "the file's audio fingerprint",
    "musicbrainz": "MusicBrainz",
    "discogs": "Discogs",
    "store": "a store (Apple)",
    "wikidata": "Wikidata",
    "length": "the file's length",
    "file": "the file's own tags and name",
    "lyrics": "the words sung in the file",
    "archive": "the Live Music Archive's show",
    "backup": "the backup copy's tags",
    "sequence": "the folder's track lengths",
    "decisions": "your earlier decisions",
}
FIELD_NAMES: Final[dict[Field, str]] = {"song": "Song", "album": "Album", "date": "Date"}
_ALL: Final[frozenset[Field]] = frozenset(FIELDS)
_SONG: Final[frozenset[Field]] = frozenset({"song"})
_RELEASE: Final[frozenset[Field]] = frozenset({"album", "date"})
_ALBUM: Final[frozenset[Field]] = frozenset({"album"})
_DATE: Final[frozenset[Field]] = frozenset({"date"})

# Evidence item kinds and what they speak to. The kind of evidence (fingerprint, a catalogue,
# ...) is read from the item's kind and, for catalogue items, its source (:func:`classify`).
_ITEM_FIELDS: Final[dict[str, frozenset[Field]]] = {
    # The audio.
    "fingerprint": _SONG,
    "fingerprint_match": _SONG,
    "identity_conflict_fingerprint": _SONG,
    "identity_risk_fingerprint": _SONG,
    "exact_fingerprint_original_release": _ALL,
    "fingerprint_cohort_original_release": _ALL,
    "fingerprint_release": _RELEASE,
    "fingerprint_edit_parent_album": _ALBUM,
    # Catalogues and stores (their source names which).
    "recording": _SONG,
    "recording_search": _SONG,
    "recording_search_hit": _SONG,
    "catalog_identity": _SONG,
    "original_album_web_search": _RELEASE,
    "independent_studio_album": _ALBUM,
    "discogs_release_proof": _RELEASE,
    "discogs_release_corroboration": _RELEASE,
    "discogs_master_tracklist": _ALBUM,
    "release_chronology": _RELEASE,
    "release_context": _ALBUM,
    "earliest_qualifying_release": _RELEASE,
    "single_release_group_match": _ALBUM,
    "original_album_match": _ALBUM,
    "first_edition_date": _DATE,
    # The file's length against the catalogue's.
    "duration_integrity": _SONG,
    "original_album_version_duration": frozenset({"song", "album"}),
    # The file's own tags and name.
    "metadata_similarity": _SONG,
    "filename_identity": _SONG,
    "artist_identity_conflict": _SONG,
    "embedded_identity_conflict": _SONG,
    "version_word_in_file_name": _SONG,
    # Other sources.
    "lyrics_match": _SONG,
    "live_show": _ALL,
    "backup_tags": _ALL,
    "album_sequence": frozenset({"song", "album"}),
    "library_fingerprint_match": _ALL,
    "library_fingerprint_near_match": _SONG,
    "approved_twin_decision": _ALL,
    "va_library_copy_reopen": _ALBUM,
}
_KIND_OF_ITEM: Final[dict[str, str]] = {
    "fingerprint": "fingerprint",
    "fingerprint_match": "fingerprint",
    "identity_conflict_fingerprint": "fingerprint",
    "identity_risk_fingerprint": "fingerprint",
    "exact_fingerprint_original_release": "fingerprint",
    "fingerprint_cohort_original_release": "fingerprint",
    "fingerprint_release": "fingerprint",
    "fingerprint_edit_parent_album": "fingerprint",
    "duration_integrity": "length",
    "original_album_version_duration": "length",
    "metadata_similarity": "file",
    "filename_identity": "file",
    "artist_identity_conflict": "file",
    "embedded_identity_conflict": "file",
    "version_word_in_file_name": "file",
    "lyrics_match": "lyrics",
    "live_show": "archive",
    "backup_tags": "backup",
    "album_sequence": "sequence",
    "library_fingerprint_match": "decisions",
    "library_fingerprint_near_match": "decisions",
    "approved_twin_decision": "decisions",
    "va_library_copy_reopen": "decisions",
}
# Markers that lower confidence without being a kind of evidence.
_MARKERS: Final[dict[str, str]] = {
    "filename_only_identity": "only_file_name",
    "duration_reference_unavailable": "no_reference_length",
    "compilation_only_fallback": "compilation_only",
    "rule_conflict": "rule_conflict",
}
# Proposal providers and the evidence implicit in their route. An empty tuple registers a
# route whose evidence comes from its individual items.
_PROVIDER_KINDS: Final[dict[str, tuple[str, ...]]] = {
    "musicbrainz-deep-research": ("musicbrainz",),
    "acoustid+musicbrainz": ("musicbrainz", "fingerprint"),
    "catalog-original-album": ("store",),
    "independent-original-album": ("store",),
    "discogs-release-proof": ("discogs",),
    "library-copy": ("decisions",),
    "written-twin": ("decisions",),
    "library-twin": (),
    "first-edition-date": (),
    "Filename + duration · Deep Research fallback": (),
    "Filename only · Deep Research fallback": (),
}
PROVIDERS: Final[tuple[str, ...]] = tuple(_PROVIDER_KINDS)


def provider_evidence_kinds(provider: str) -> tuple[str, ...]:
    """Return the evidence kinds assigned to the exact proposal provider."""
    return _PROVIDER_KINDS.get(provider, ())


# Routes whose candidates are no research proposal (a reviewer's own values, maintenance carries):
# they get no evidence confidence.
UNSCORED_PROVIDERS: Final = frozenset(
    {
        "manual-values",
        "kept-release",
        "artist-names",
        "comment-frames",
        "credits",
        "duplicate-copies",
        "genre-repair",
        "release-ids",
    }
)
KNOWN_PROPOSAL_PROVIDERS: Final = frozenset(PROVIDERS) | UNSCORED_PROVIDERS


def catalogue_kind(source: str) -> str | None:
    """The catalogue kind a catalogue item's source names; Deezer alone names none (owner
    decision A6: Deezer is not used for identification).

    0.8.62: a plugin's source (``plugin:<id>``) names none, whatever its words say: a plugin
    called "MusicBrainz helper" never passes as MusicBrainz evidence."""

    if is_plugin_provider(source):
        return None
    text = source.casefold()
    if "discogs" in text:
        return "discogs"
    if "apple" in text or "itunes" in text:
        return "store"
    if "wikidata" in text or "wikipedia" in text:
        return "wikidata"
    if "musicbrainz" in text:
        return "musicbrainz"
    return None


def classify(kind: str, source: str) -> tuple[str | None, frozenset[Field]]:
    """The kind of evidence an item is and the fields it speaks to (None: no kind).

    0.8.62: a plugin's evidence is never a kind of evidence (``is_plugin_evidence``)."""

    if is_plugin_evidence(kind, source):
        return None, frozenset()
    fields = _ITEM_FIELDS.get(kind)
    if fields is None:
        return None, frozenset()
    evidence_kind = _KIND_OF_ITEM.get(kind) or catalogue_kind(source)
    return evidence_kind, fields if evidence_kind else frozenset()


# -- what the model reads ------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class EvidenceFact:
    kind: str
    supports: bool
    source: str = ""
    cited_report: bool = False

    @classmethod
    def from_candidate_evidence(
        cls, kind: str, supports: bool, source: str, source_url: object
    ) -> EvidenceFact:
        """Keep the eligibility of a stored report citation without retaining its URL."""
        cited_report = False
        if kind == "ai_research_report":
            from beatneat.domain.ai_evidence import citation_exclusion, https_url

            # Research records a report item only when the provider's search supplied its citation.
            # Recheck that the stored citation still meets the current eligibility rules.
            url = https_url(source_url)
            cited_report = url is not None and citation_exclusion(url) is None
        return cls(kind, supports, source, cited_report)


@dataclass(frozen=True, slots=True)
class FileFacts:
    """The file's tags when the proposal was made (never its tags after a write)."""

    title: str | None = None
    artist: str | None = None
    album: str | None = None
    date: str | None = None


@dataclass(frozen=True, slots=True)
class ProposalFacts:
    provider: str
    score: float
    title: str
    artist: str
    album: str | None = None
    album_artist: str | None = None
    date: str | None = None
    recording_score: float | None = None
    release_score: float | None = None
    candidates: int = 1
    alternatives: int = 0
    evidence: tuple[EvidenceFact, ...] = ()
    file: FileFacts | None = None


def _fold(value: object) -> str:
    import unicodedata

    text = unicodedata.normalize("NFKD", str(value or "")).encode("ascii", "ignore").decode()
    return "".join(character for character in text.casefold() if character.isalnum())


def _year(value: object) -> str | None:
    text = str(value or "").strip()
    return text[:4] if len(text) >= 4 and text[:4].isdigit() else None


def kinds_by_field(facts: ProposalFacts) -> tuple[dict[Field, set[str]], dict[Field, set[str]]]:
    """The kinds that support and contradict each field."""

    supports: dict[Field, set[str]] = {name: set() for name in FIELDS}
    contradicts: dict[Field, set[str]] = {name: set() for name in FIELDS}
    if facts.provider not in _PROVIDER_KINDS:
        return supports, contradicts
    for kind in provider_evidence_kinds(facts.provider):
        for name in FIELDS if kind != "fingerprint" else ("song",):
            supports[name].add(kind)
    for item in facts.evidence:
        evidence_kind, fields = classify(item.kind, item.source)
        if evidence_kind is None:
            continue
        for name in fields:
            (supports if item.supports else contradicts)[name].add(evidence_kind)
    # The file's tags when proposed (``facts.file``) are not read yet: of the 22,630 decided
    # proposals the model was fitted on, 14 carried them (why records keep them since 0.8.25),
    # so a model reading them would treat every new proposal unlike the ones it learned from.
    # The file's own evidence items (its tags' similarity, its name) count as the file's kind.
    return supports, contradicts


def features(facts: ProposalFacts) -> dict[str, float]:
    """The model's inputs (absent features read 0)."""

    from beatneat.application.hard_track_evidence import looks_like_compilation, same_title

    score = max(0.0, min(1.0, float(facts.score)))
    values: dict[str, float] = {
        "score": score,
        "score_sq": score * score,
        "score_95": float(score >= 0.95),
        "score_99": float(score >= 0.99),
        "release": 0.0 if facts.release_score is None else float(facts.release_score) * 2,
        "release_missing": float(facts.release_score is None),
        "album_va": float(_fold(facts.album_artist) in {"variousartists", "various", "va"}),
        "album_compilation": float(looks_like_compilation(facts.album)),
        "album_single": float(
            bool(facts.album)
            and (same_title(facts.album, facts.title) or "single" in str(facts.album).casefold())
        ),
        "no_album": float(not facts.album),
        "no_date": float(_year(facts.date) is None),
        "candidates": min(facts.candidates, 10) / 10,
        "alternatives": min(facts.alternatives, 3) / 3,
        f"provider:{facts.provider if provider_evidence_kinds(facts.provider) else 'other'}": 1.0,
    }
    supports, contradicts = kinds_by_field(facts)
    for name in FIELDS:
        for kind in supports[name]:
            values[f"{kind}+{name}"] = 1.0
        for kind in contradicts[name]:
            values[f"{kind}-{name}"] = 1.0
        values[f"kinds_{name}"] = min(len(supports[name]), 4) / 4
    for item in facts.evidence:
        if item.kind == "ai_research_report" and not item.cited_report:
            continue
        # 0.8.62: a plugin's evidence is shown, never scored.
        if is_plugin_evidence(item.kind, item.source):
            continue
        marker = _MARKERS.get(item.kind)
        if marker is not None:
            values[marker] = 1.0
        # Each item by its kind and source's kind too: one source's agreement can mean more or
        # less than another's (a store's length agreeing is weak evidence, MusicBrainz's not).
        source_kind = catalogue_kind(item.source) or _KIND_OF_ITEM.get(item.kind) or "other"
        values[f"item:{item.kind}:{source_kind}:{'+' if item.supports else '-'}"] = 1.0
    return values


# -- the model -----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class EvidenceModel:
    """Per field: logistic weights and the isotonic map of their output."""

    name: str
    weights: Mapping[str, Mapping[str, float]]
    calibration: Mapping[str, Sequence[tuple[float, float, float]]]
    fitted_on: int = 0

    def value(self, name: Field, row: Mapping[str, float]) -> float:
        raw = predict(self.weights.get(name, {}), row)
        return isotonic_value(raw, self.calibration.get(name, ()))

    @classmethod
    def from_document(cls, document: Mapping[str, Any]) -> EvidenceModel:
        return cls(
            name=str(document["name"]),
            weights={
                str(name): {str(key): float(value) for key, value in weights.items()}
                for name, weights in dict(document["weights"]).items()
            },
            calibration={
                str(name): tuple(
                    (float(low), float(high), float(value)) for low, high, value in blocks
                )
                for name, blocks in dict(document["calibration"]).items()
            },
            fitted_on=int(document.get("fitted_on", 0)),
        )

    def document(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "fitted_on": self.fitted_on,
            "weights": {name: dict(weights) for name, weights in self.weights.items()},
            "calibration": {
                name: [list(block) for block in blocks] for name, blocks in self.calibration.items()
            },
        }


@lru_cache(maxsize=1)
def default_model() -> EvidenceModel:
    """The model fitted on reviewers' decisions (``evidence_confidence_model``)."""

    from beatneat.application.evidence_confidence_model import MODEL

    return EvidenceModel.from_document(MODEL)


@dataclass(frozen=True, slots=True)
class EvidenceConfidence:
    """A proposal's confidence per field, the kinds behind each and whether it is confident."""

    values: dict[Field, float]
    supports: dict[Field, tuple[str, ...]]
    contradicts: dict[Field, tuple[str, ...]]
    model: str
    confident: dict[Field, bool] = field(default_factory=dict)
    threshold_percent: int = 95

    def with_threshold(self, percent: int) -> EvidenceConfidence:
        """Apply the current routing setting to stored probabilities and evidence kinds."""

        if self.threshold_percent == percent:
            return self
        confident: dict[Field, bool] = {}
        previous = True
        for name in FIELDS:
            previous = (
                previous
                and self.values[name] >= percent / 100
                and len(set(self.supports[name])) >= MINIMUM_KINDS
            )
            confident[name] = previous
        return replace(self, confident=confident, threshold_percent=percent)

    @property
    def overall(self) -> float:
        """The whole proposal's confidence as shown: the date's (every field right)."""

        return self.shown("date")

    def shown(self, name: Field) -> float:
        """A field's value as Review shows it: a field that is not confident never reads 95 %
        or more (its value stays in the document), so 95 % and above always means
        confident."""

        value = self.values[name]
        ceiling = (self.threshold_percent - 1) / 100
        return value if self.confident.get(name) else min(value, ceiling)

    def is_confident(self, name: Field) -> bool:
        return bool(self.confident.get(name))

    def document(self) -> dict[str, Any]:
        return {
            "v": 1,
            "model": self.model,
            "values": {name: round(self.values[name], 4) for name in FIELDS},
            "supports": {name: list(self.supports[name]) for name in FIELDS},
            "contradicts": {
                name: list(self.contradicts[name]) for name in FIELDS if self.contradicts[name]
            },
            "confident": [name for name in FIELDS if self.confident.get(name)],
        }

    def json(self) -> str:
        return json.dumps(self.document(), ensure_ascii=False, separators=(",", ":"))

    @classmethod
    def from_json(cls, text: str | None) -> EvidenceConfidence | None:
        if not text:
            return None
        try:
            document = json.loads(text)
            if not isinstance(document, dict) or document.get("v") != 1:
                return None
            values = {name: float(document["values"][name]) for name in FIELDS}
            supports = {name: tuple(document["supports"].get(name, ())) for name in FIELDS}
            contradicts = {
                name: tuple(document.get("contradicts", {}).get(name, ())) for name in FIELDS
            }
            confident = {name: name in document.get("confident", ()) for name in FIELDS}
        except (TypeError, ValueError, KeyError, AttributeError):
            return None
        return cls(values, supports, contradicts, str(document.get("model", "")), confident)

    def explanation(self) -> tuple[str, ...]:
        """One plain sentence per field: its value, the kinds behind it, why it is or is not
        confident."""

        return tuple(line.text for line in self.explanation_details())

    def explanation_details(self) -> tuple[WhyConfidence, ...]:
        """Keep the choices made for each sentence so the reader can render it locally."""

        lines: list[WhyConfidence] = []
        previous: Field | None = None
        for name in FIELDS:
            percent = round(self.shown(name) * 100)
            kinds = [KINDS[kind] for kind in self.supports[name] if kind in KINDS]
            backed = (
                "nothing independent supports it"
                if not kinds
                else f"{_listed(kinds)} support{'s' if len(kinds) == 1 else ''} it"
            )
            if self.confident.get(name):
                reason = "confident"
                verdict = "confident"
            elif len(kinds) < MINIMUM_KINDS:
                reason = "one" if kinds else "none"
                verdict = (
                    "not confident: one kind of evidence is not enough"
                    if kinds
                    else "not confident"
                )
            elif self.values[name] >= self.threshold_percent / 100 and previous is not None:
                reason = previous
                verdict = f"not confident: the {FIELD_NAMES[previous].lower()} is not"
            else:
                reason = "below"
                verdict = f"not confident: below {self.threshold_percent} %"
            before = None
            if self.shown(name) < self.values[name] and round(self.values[name] * 100) > percent:
                before = round(self.values[name] * 100)
                verdict += f" (it reads {before} % before that rule)"
            sentence = f"{FIELD_NAMES[name]} {percent} %: {backed}; {verdict}."
            against = [KINDS[kind] for kind in self.contradicts[name] if kind in KINDS]
            if against:
                sentence += f" Against it: {_listed(against)}."
            lines.append(
                WhyConfidence(
                    text=sentence,
                    name=name,
                    percent=percent,
                    supports=self.supports[name],
                    contradicts=self.contradicts[name],
                    reason=reason,
                    threshold=self.threshold_percent,
                    before=before,
                )
            )
            previous = name
        return tuple(lines)


def _listed(items: Sequence[str]) -> str:
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def confidence_threshold_of(settings: Any) -> int:
    """The configurable confidence band applies only when using calibrated routing."""

    if getattr(settings, "research_confidence_routing", "score") == "calibrated":
        return int(getattr(settings, "research_confidence_threshold_percent", 95))
    return 95


def evidence_confidence(
    facts: ProposalFacts, model: EvidenceModel | None = None
) -> EvidenceConfidence:
    """The confidence per field of one proposal (see the module)."""

    chosen = model or default_model()
    row = features(facts)
    supports, contradicts = kinds_by_field(facts)
    values: dict[Field, float] = {}
    ceiling = 1.0
    for name in FIELDS:
        value = min(ceiling, chosen.value(name, row))
        values[name] = value
        ceiling = value
    confident: dict[Field, bool] = {}
    previous = True
    for name in FIELDS:
        ok = previous and values[name] >= CONFIDENT and len(supports[name]) >= MINIMUM_KINDS
        confident[name] = ok
        previous = ok
    return EvidenceConfidence(
        values=values,
        supports={name: tuple(sorted(supports[name])) for name in FIELDS},
        contradicts={name: tuple(sorted(contradicts[name])) for name in FIELDS},
        model=chosen.name,
        confident=confident,
    )


def proposal_facts(
    proposal: Any,
    *,
    candidates: Sequence[Any] = (),
    file: FileFacts | None = None,
    evidence: Iterable[Any] | None = None,
) -> ProposalFacts:
    """:class:`ProposalFacts` of a ``CandidateProposal`` or a stored candidate (``evidence``:
    its evidence items when the candidate does not carry them)."""

    others = [item for item in candidates if item is not proposal]
    items = tuple(getattr(proposal, "evidence", ()) or ()) if evidence is None else evidence
    return ProposalFacts(
        provider=str(getattr(proposal, "provider", "")),
        score=float(getattr(proposal, "confidence_score", 0.0) or 0.0),
        title=str(getattr(proposal, "title", "")),
        artist=str(getattr(proposal, "artist", "")),
        album=getattr(proposal, "album", None),
        album_artist=getattr(proposal, "album_artist", None),
        date=getattr(proposal, "original_release_date", None)
        or getattr(proposal, "release_date", None),
        recording_score=getattr(proposal, "recording_confidence_score", None),
        release_score=getattr(proposal, "release_confidence_score", None),
        candidates=max(1, len(candidates)),
        alternatives=sum(1 for item in others if int(getattr(item, "rank", 99) or 99) <= 3),
        evidence=tuple(
            EvidenceFact.from_candidate_evidence(
                str(item.kind),
                bool(item.supports),
                str(getattr(item, "source", "")),
                getattr(item, "source_url", None),
            )
            for item in items
        ),
        file=file,
    )


def proposal_evidence_confidence(
    proposal: Any,
    proposals: Sequence[Any],
    inventory: Any,
    *,
    model: EvidenceModel | None = None,
) -> EvidenceConfidence | None:
    """The evidence confidence research stores beside a proposal (``replace_candidates``): the
    file's tags now are its tags when proposed. None for a route without research evidence, and
    never an error (a candidate is stored without it rather than not at all). ``model``: the
    active model (0.8.58: a confirmed refit's; the shipped one by default)."""

    if str(getattr(proposal, "provider", "")) not in _PROVIDER_KINDS:
        return None
    try:
        file = FileFacts(
            title=getattr(inventory, "title", None),
            artist=getattr(inventory, "artist", None),
            album=getattr(inventory, "album", None),
            date=getattr(inventory, "date", None),
        )
        return evidence_confidence(proposal_facts(proposal, candidates=proposals, file=file), model)
    except Exception:  # the confidence is advice; storing the candidate is not
        return None
