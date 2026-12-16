"""0.8.37 part AC2: the evidence confidence.

Synthetic facts and a hand-made model: the kinds of evidence, the corroboration rule (two
independent kinds, never two stores), the nested fields, the plain-words explanation, the stored
document and the pure-Python fitting.
"""

from __future__ import annotations

import ast
import random
from dataclasses import replace
from pathlib import Path

import pytest

from beatneat.application import evidence_confidence_fit as fit
from beatneat.application.confidence_calibration import displayed_confidence
from beatneat.application.discogs_proof import DISCOGS_PROOF_PROVIDER
from beatneat.application.evidence_confidence import (
    CONFIDENT,
    KNOWN_PROPOSAL_PROVIDERS,
    PROVIDERS,
    EvidenceConfidence,
    EvidenceFact,
    EvidenceModel,
    FileFacts,
    ProposalFacts,
    catalogue_kind,
    classify,
    default_model,
    evidence_confidence,
    features,
    kinds_by_field,
    proposal_evidence_confidence,
    provider_evidence_kinds,
)
from beatneat.application.hard_track_evidence import FIRST_EDITION_PROVIDER
from beatneat.application.release_policy import CATALOG_ONLY_PROVIDER
from beatneat.application.twin_decisions import TWIN_PROVIDER
from beatneat.domain.identification import (
    KEPT_RELEASE_PROVIDER,
    MANUAL_VALUES_PROVIDER,
    WRITTEN_TWIN_PROVIDER,
)

# A model that trusts the number of independent kinds: two or more read 0.97, one 0.6.
_KINDS_MODEL = EvidenceModel(
    name="test-kinds",
    weights={
        name: {"bias": -4.0, f"kinds_{name}": 14.0, "artist_identity_conflict": 0.0}
        for name in ("song", "album", "date")
    },
    calibration={},
)


def _facts(**values: object) -> ProposalFacts:
    fields: dict[str, object] = {
        "provider": "musicbrainz-deep-research",
        "score": 0.9,
        "title": "Plush",
        "artist": "Stone Temple Pilots",
        "album": "Core",
        "date": "1992-09-29",
    }
    fields.update(values)
    return ProposalFacts(**fields)  # type: ignore[arg-type]


def test_catalogues_and_stores_are_kinds_by_their_source() -> None:
    assert catalogue_kind("Apple Music catalog") == "store"
    assert catalogue_kind("Discogs, MusicBrainz exact Single/EP search") == "discogs"
    assert catalogue_kind("Wikidata") == "wikidata"
    assert catalogue_kind("MusicBrainz original Album classification") == "musicbrainz"
    # Deezer is not used for identification.
    assert catalogue_kind("Deezer") is None
    assert classify("original_album_web_search", "Apple Music catalog") == (
        "store",
        frozenset({"album", "date"}),
    )
    assert classify("fingerprint", "AcoustID") == ("fingerprint", frozenset({"song"}))
    assert classify("genre_catalog_context", "Wikidata") == (None, frozenset())


@pytest.mark.parametrize(
    "provider",
    (
        "musicbrainz-deep-research",
        "acoustid+musicbrainz",
        CATALOG_ONLY_PROVIDER,
        "independent-original-album",
        DISCOGS_PROOF_PROVIDER,
        "library-copy",
        WRITTEN_TWIN_PROVIDER,
        TWIN_PROVIDER,
        FIRST_EDITION_PROVIDER,
        "Filename + duration · Deep Research fallback",
        "Filename only · Deep Research fallback",
        MANUAL_VALUES_PROVIDER,
        KEPT_RELEASE_PROVIDER,
        "artist-names",
        "comment-frames",
        "credits",
        "duplicate-copies",
        "genre-repair",
        "release-ids",
    ),
)
def test_emitted_proposal_provider_is_registered(provider: str) -> None:
    assert provider in KNOWN_PROPOSAL_PROVIDERS


def test_the_reserved_plugin_provider_is_never_registered() -> None:
    from beatneat.domain.plugin_provider import is_plugin_provider, plugin_provider

    assert plugin_provider("example-tag-tidy") not in KNOWN_PROPOSAL_PROVIDERS
    assert not any(is_plugin_provider(provider) for provider in KNOWN_PROPOSAL_PROVIDERS)


def _provider_values(value: ast.expr, constants: dict[str, set[str]]) -> set[str]:
    if isinstance(value, ast.Constant) and isinstance(value.value, str):
        return {value.value}
    if isinstance(value, ast.Name) and value.id in constants:
        return constants[value.id]
    if isinstance(value, ast.IfExp):
        return _provider_values(value.body, constants) | _provider_values(value.orelse, constants)
    if (
        isinstance(value, ast.Call)
        and isinstance(value.func, ast.Name)
        and value.func.id == "plugin_provider"
    ):
        # 0.8.62: a plugin's reserved provider (plugin:<id>) is deliberately unregistered, so
        # no automatic path takes its proposals (test_the_reserved_plugin_provider_...).
        return set()
    if isinstance(value, ast.Attribute) and value.attr == "provider":
        # A copied candidate keeps its already-emitted provider.
        assert isinstance(value.value, ast.Name) and value.value.id in {
            "candidate",
            "item",
            "proposal",
            "source",
        }, ast.unparse(value)
        return set()
    raise AssertionError(f"Account for this provider expression: {ast.unparse(value)}")


def _emitted_proposal_providers(tree: ast.Module) -> dict[str, int]:
    constructors = {"CandidateProposal", "IdentificationCandidateModel"}
    constructors.update(
        alias.asname
        for node in tree.body
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
        if alias.name in constructors and alias.asname
    )
    constants = {
        "CATALOG_ONLY_PROVIDER": {CATALOG_ONLY_PROVIDER},
        "DISCOGS_PROOF_PROVIDER": {DISCOGS_PROOF_PROVIDER},
        "FIRST_EDITION_PROVIDER": {FIRST_EDITION_PROVIDER},
        "MANUAL_VALUES_PROVIDER": {MANUAL_VALUES_PROVIDER},
        "TWIN_PROVIDER": {TWIN_PROVIDER},
        "WRITTEN_TWIN_PROVIDER": {WRITTEN_TWIN_PROVIDER},
    }
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == "_filename_fallback_proposal":
            (provider_assignment,) = (
                statement.value
                for statement in node.body
                if isinstance(statement, ast.Assign)
                and any(
                    isinstance(target, ast.Name) and target.id == "provider"
                    for target in statement.targets
                )
            )
            constants["provider"] = _provider_values(provider_assignment, constants)
    emitted: dict[str, int] = {}
    for call in ast.walk(tree):
        if not isinstance(call, ast.Call):
            continue
        if isinstance(call.func, ast.Name):
            name = call.func.id
        elif isinstance(call.func, ast.Attribute):
            name = call.func.attr
        else:
            continue
        if name not in constructors and name != "replace":
            continue
        provider = next(
            (argument.value for argument in call.keywords if argument.arg == "provider"), None
        )
        if provider is not None:
            emitted.update({value: call.lineno for value in _provider_values(provider, constants)})
        else:
            assert name not in constructors, f"{name} must name its provider at line {call.lineno}"
    return emitted


def test_source_emitters_cannot_introduce_an_unregistered_proposal_provider() -> None:
    source = Path(__file__).resolve().parents[3] / "src" / "beatneat"
    emitted: set[str] = set()
    for path in source.rglob("*.py"):
        text = path.read_bytes()
        if not any(
            marker in text
            for marker in (b"CandidateProposal", b"IdentificationCandidateModel", b"replace(")
        ):
            continue
        for provider, line in _emitted_proposal_providers(
            ast.parse(text, filename=str(path))
        ).items():
            assert provider in KNOWN_PROPOSAL_PROVIDERS, f"{path}:{line}: {provider!r}"
            emitted.add(provider)
    assert set(PROVIDERS) <= emitted


def test_a_new_candidate_literal_is_detected_by_the_emitter_inventory() -> None:
    synthetic = ast.parse('proposal = CandidateProposal(provider="example-unregistered-provider")')
    assert _emitted_proposal_providers(synthetic).keys() - KNOWN_PROPOSAL_PROVIDERS == {
        "example-unregistered-provider"
    }


def test_an_unknown_provider_gives_no_kinds_or_confidence() -> None:
    provider = "fake-musicbrainz-x"
    facts = _facts(
        provider=provider,
        score=1.0,
        evidence=(
            EvidenceFact("fingerprint", True, "Chromaprint"),
            EvidenceFact("recording", True, "MusicBrainz"),
        ),
    )

    assert provider_evidence_kinds(provider) == ()
    result = evidence_confidence(facts, _KINDS_MODEL)
    assert all(not kinds for kinds in result.supports.values())
    assert not result.is_confident("song")
    assert proposal_evidence_confidence(facts, (facts,), None, model=_KINDS_MODEL) is None


def test_two_stores_agreeing_are_one_kind() -> None:
    facts = _facts(
        provider="catalog-original-album",
        evidence=(
            EvidenceFact("original_album_web_search", True, "Apple Music catalog"),
            EvidenceFact("original_album_web_search", True, "Apple Music catalog, Deezer"),
        ),
    )
    supports, _contradicts = kinds_by_field(facts)
    assert supports["album"] == {"store"}
    result = evidence_confidence(facts, _KINDS_MODEL)
    assert not result.is_confident("album")
    assert "one kind of evidence is not enough" in result.explanation()[1]


def test_a_fingerprint_plus_a_catalogue_is_confident() -> None:
    facts = _facts(
        provider="acoustid+musicbrainz",
        evidence=(
            EvidenceFact("duration_integrity", True, "MusicBrainz"),
            EvidenceFact("original_album_web_search", True, "Wikidata"),
        ),
        file=FileFacts("Plush", "Stone Temple Pilots", "Core", "1992"),
    )
    result = evidence_confidence(facts, _KINDS_MODEL)
    assert result.supports["song"] == ("fingerprint", "length", "musicbrainz")
    assert result.supports["album"] == ("musicbrainz", "wikidata")
    # The file's tags when proposed are not read yet (too few decisions carry them).
    assert kinds_by_field(replace(facts, file=None)) == kinds_by_field(facts)
    assert result.values["song"] >= CONFIDENT
    assert all(result.is_confident(name) for name in ("song", "album", "date"))
    assert result.overall == result.values["date"]


def test_fields_nest_and_a_weak_song_holds_every_field() -> None:
    model = EvidenceModel(
        name="test-nest",
        weights={
            "song": {"bias": -1.0},
            "album": {"bias": 6.0},
            "date": {"bias": 6.0},
        },
        calibration={},
    )
    result = evidence_confidence(
        _facts(evidence=(EvidenceFact("original_album_web_search", True, "Wikidata"),)), model
    )
    assert result.values["album"] <= result.values["song"]
    assert result.values["date"] <= result.values["album"]
    assert not any(result.confident.values())


def test_contradictions_are_named() -> None:
    facts = _facts(
        evidence=(EvidenceFact("artist_identity_conflict", False, "Local filename and tags"),),
        file=FileFacts("Plush", "Pearl Jam", None, None),
    )
    _supports, contradicts = kinds_by_field(facts)
    assert "file" in contradicts["song"]
    lines = evidence_confidence(facts, _KINDS_MODEL).explanation()
    assert "Against it: the file's own tags and name." in lines[0]
    assert features(facts)["file-song"] == 1.0
    assert "item:artist_identity_conflict:file:-" in features(facts)


def test_the_document_round_trips() -> None:
    result = evidence_confidence(_facts(provider="acoustid+musicbrainz"), _KINDS_MODEL)
    again = EvidenceConfidence.from_json(result.json())
    assert again is not None
    assert again.document() == result.document()
    assert again.explanation() == result.explanation()
    assert EvidenceConfidence.from_json("{}") is None
    assert EvidenceConfidence.from_json("not json") is None


def test_the_shipped_model_reads_and_routes_without_errors() -> None:
    model = default_model()
    assert model.name
    result = evidence_confidence(_facts())
    assert 0.0 <= result.overall <= 1.0
    # A maintenance route has no evidence confidence.
    carry = _facts(provider="genre-repair")
    assert proposal_evidence_confidence(carry, (carry,), None) is None


def test_review_shows_the_evidence_confidence_only_under_calibrated_routing() -> None:
    assert displayed_confidence(0.97, 0.61, "score") == 0.97
    assert displayed_confidence(0.97, 0.61, "calibrated") == 0.61
    # Stored before 0.8.37: the score calibrated on decisions (0.97 reads about 0.88).
    assert displayed_confidence(0.97, None, "calibrated") == pytest.approx(0.877)


def test_logistic_fit_recovers_the_signal_and_isotonic_is_monotone() -> None:
    rng = random.Random(7)
    rows = []
    labels = []
    for _ in range(600):
        strong = rng.random() < 0.5
        rows.append({"strong": 1.0 if strong else 0.0, "noise": rng.random()})
        labels.append(int(rng.random() < (0.9 if strong else 0.2)))
    weights = fit.fit_logistic(rows, labels, features=["strong", "noise"], l2=1.0)
    assert weights["strong"] > 2.0
    assert abs(weights["noise"]) < 1.0
    pairs = [(fit.predict(weights, row), label) for row, label in zip(rows, labels, strict=True)]
    blocks = fit.isotonic_fit(pairs)
    values = [value for _low, _high, value in blocks]
    assert values == sorted(values)
    assert fit.auc(pairs) is not None and fit.auc(pairs) > 0.75
    assert (
        fit.expected_calibration_error([(fit.isotonic_value(v, blocks), y) for v, y in pairs])
        < 0.05
    )
    assert fit.precision_at(pairs, 2.0) == (0, None)
    assert sorted(set(fit.folds_of(10, 5))) == [0, 1, 2, 3, 4]


def test_calibrated_routing_sends_proposals_by_their_evidence_confidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import UTC, datetime

    from beatneat.application import evidence_confidence as module
    from beatneat.application.hard_track_evidence import CatalogSong, HardTrackEvidence
    from beatneat.domain.identification import CandidateProposal, EvidenceItem

    monkeypatch.setattr(module, "default_model", lambda: _KINDS_MODEL)
    now = datetime(2026, 11, 22, tzinfo=UTC)

    class Catalog:
        def songs(self, **_: object) -> list[CatalogSong]:
            return []

    def proposal(evidence: tuple[EvidenceItem, ...]) -> CandidateProposal:
        return CandidateProposal(
            provider="musicbrainz-deep-research",
            provider_recording_id="r",
            provider_release_id="rel",
            title="Plush",
            artist="Stone Temple Pilots",
            album="Core",
            release_group_id="rg",
            release_date="1992",
            original_release_date=None,
            edition=None,
            source_url=None,
            confidence_score=0.99,
            rank=1,
            query_summary="Deep Research",
            retrieved_at=now,
            evidence=evidence,
        )

    service = HardTrackEvidence(catalogs=(Catalog(),), routing="calibrated", now=lambda: now)
    # Scored 0.99 but backed by MusicBrainz alone: one kind, under the threshold.
    assert service.applies([proposal(())])
    corroborated = (
        EvidenceItem("MusicBrainz", "duration_integrity", True, 0.6, "Same length.", None, now),
        EvidenceItem("Wikidata", "original_album_web_search", True, 0.6, "Listed.", None, now),
    )
    assert not service.applies([proposal(corroborated)])
    assert HardTrackEvidence(catalogs=(Catalog(),), now=lambda: now).applies(
        [replace(proposal(()), confidence_score=0.8)]
    )


def test_a_field_that_is_not_confident_never_reads_95_or_more() -> None:
    result = EvidenceConfidence(
        values={"song": 0.99, "album": 0.97, "date": 0.97},
        supports={"song": ("length", "musicbrainz"), "album": ("musicbrainz",), "date": ()},
        contradicts={"song": (), "album": (), "date": ()},
        model="test",
        confident={"song": True, "album": False, "date": False},
    )
    assert result.shown("song") == 0.99
    assert result.shown("album") == result.overall == 0.94
    assert result.values["album"] == 0.97  # the document keeps the value
    lines = result.explanation()
    assert lines[1].startswith("Album 94 %: MusicBrainz supports it; not confident: one kind")
    assert "(it reads 97 % before that rule)" in lines[1]
    nested = replace(
        result,
        supports={"song": ("musicbrainz",), "album": ("musicbrainz", "store"), "date": ()},
        confident={"song": False, "album": False, "date": False},
    )
    assert "not confident: the song is not" in nested.explanation()[1]
