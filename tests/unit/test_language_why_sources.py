"""Only recorded, recognized details may use the reader's catalog."""

from __future__ import annotations

from dataclasses import replace

import pytest

from beatneat.application.why_builder import (
    _EVIDENCE_KINDS,
    WhyCandidate,
    WhyContext,
    WhyEvidence,
    why_from_record,
    why_record,
    why_text,
)
from beatneat.automation.serialization import jsonable
from beatneat.domain.why import WhyDocument, WhySource
from beatneat.messages import LANGUAGES, load_catalog, using_catalog


def _recorded(
    *rows: WhyEvidence, provider: str = "demo", summary: str = "", path: str | None = None
) -> WhyDocument:
    candidate = WhyCandidate(provider, summary, "Title", "Band", evidence=rows)
    record = why_record(candidate, WhyContext(path=path))
    document = why_from_record(record, candidate)
    assert document is not None
    return document


@pytest.mark.parametrize("language", LANGUAGES)
def test_both_outcomes_of_each_registered_evidence_kind(language: str) -> None:
    from beatneat.ui.why_evidence import display_source, evidence_labels

    for kind, (source_id, _, _, _) in _EVIDENCE_KINDS.items():
        for supports in (True, False):
            row = WhyEvidence("", kind, supports)
            doc = _recorded(row)
            (source,) = doc.sources
            assert source.id == source_id
            before = doc.to_json()
            support_text = why_text(doc, "Evidence")
            fields = doc.to_dict()["sources"][0]
            assert jsonable(source) == fields
            assert source == WhySource(**fields)
            assert display_source(source) == source
            assert evidence_labels("Demo", kind) == ("Demo", kind.replace("_", " "))
            with using_catalog(load_catalog(language)):
                localized = display_source(source)
                assert localized.detail != source.detail, (kind, source.detail)
                assert (localized.id, localized.verdict) == (source.id, source.verdict)
                assert evidence_labels("Demo", kind)[1] != kind.replace("_", " ")
                assert doc.to_json() == before
                assert why_text(doc, "Evidence") == support_text


@pytest.mark.parametrize("language", LANGUAGES)
def test_supplied_text_can_exactly_match_a_built_in_detail(language: str) -> None:
    from beatneat.ui.why_evidence import display_source, evidence_labels

    with using_catalog(load_catalog(language)):
        for kind, text in (
            ("manual_values_note", "The evidence you recorded"),
            ("musicbrainz_recheck", "Recording data"),
            ("exact_source_edition", "Edition key and audio match"),
        ):
            source = _recorded(WhyEvidence("Demo", kind, True, text)).sources[0]
            assert display_source(source).detail == text
        doc = _recorded(
            summary="identity from the fingerprint and tags over a conflicting file name v1",
            path=r"M:\Music\Names another song",
        )
        file = next(source for source in doc.sources if source.id == "file_name")
        assert display_source(file).detail == "Names another song"
        standard = _recorded(WhyEvidence("AcoustID", "fingerprint", True)).sources[0]
        for other in (
            replace(standard, id="future"),
            replace(standard, name="External"),
        ):
            assert display_source(other) == other
        edited = replace(standard, detail=standard.detail + " <label> {n}")
        assert display_source(edited).detail == edited.detail
        assert evidence_labels("Existing tags", "future_kind") == ("Existing tags", "future kind")
        assert evidence_labels("plugin:demo", "fingerprint") == ("plugin:demo", "fingerprint")


@pytest.mark.parametrize("language", LANGUAGES)
def test_specific_detail_stays_with_its_winning_source(language: str) -> None:
    from beatneat.ui.why_evidence import display_source

    accept = WhyEvidence("Demo", "duration_integrity", True)
    conflict = WhyEvidence("Demo", "original_album_version_duration", False)
    with using_catalog(load_catalog(language)):
        disputed = _recorded(conflict).sources[0]
        localized = display_source(disputed)
        assert localized.verdict == "disagrees" and localized.detail != disputed.detail
        for pair in ((accept, conflict), (conflict, accept)):
            assert display_source(_recorded(*pair).sources[0]) == localized
        note = WhyEvidence("Demo", "musicbrainz_recheck", False, "Recording data")
        normal = WhyEvidence("Demo", "recording", True)
        for pair in ((note, normal), (normal, note)):
            assert display_source(_recorded(*pair).sources[0]).detail == note.summary


@pytest.mark.parametrize("language", LANGUAGES)
def test_catalog_and_opening_details_keep_their_data(language: str) -> None:
    from beatneat.ui.why_evidence import display_edition, display_source

    with using_catalog(load_catalog(language)):
        for catalog in ("Apple Music", "Wikidata", "Discogs", "MusicBrainz", "Shop & Co {name}"):
            doc = _recorded(WhyEvidence(catalog, "original_album_web_search", True))
            (source,) = doc.sources
            localized = display_source(source)
            assert localized.detail != source.detail
            if source.id == "catalog":
                assert catalog in localized.detail
        for provider, text, keep in (
            ("acoustid+musicbrainz", "", "AcoustID"),
            ("filename + duration", "", ""),
            (
                "library-copy",
                "The file's fingerprint matches the approved library copy "
                r'"M:\Music\Album {title}\a.mp3"',
                "Album {title}",
            ),
            (
                "written-twin",
                r'Byte-identical to "M:\Music\a.mp3", whose reviewed metadata was written '
                "on 2001-03-25 (approved in Review)",
                "2001",
            ),
        ):
            sources = _recorded(provider=provider, summary=text).sources
            assert sources
            details = [display_source(source).detail for source in sources]
            assert all(
                before.detail != after for before, after in zip(sources, details, strict=True)
            )
            assert keep in " ".join(details)
        for edition in ("Official album", "Artist · Official", "US · Future", "US · Official · EP"):
            assert display_edition(edition) == edition
        assert display_edition("Official") != "Official"
        assert display_edition("GB · Promotion") != "GB · Promotion"
