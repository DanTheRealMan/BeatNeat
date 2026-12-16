"""Building a proposal's structured why (0.8.25, part W).

Per provider kind, the legacy mapping of sentences shaped like production's, every registry
fragment inside a sentence, and the guard: nothing a person reads carries a rule code, a bare
version or a snake_case identifier.
"""

from __future__ import annotations

from datetime import date

import pytest
from tests.why_fixtures import SAMPLES, SAMPLES_BY_KEY, Sample

from beatneat.application.why_builder import (
    FRAMES_NOTE_TEXT,
    WhyCandidate,
    WhyContext,
    WhyEvidence,
    build_why,
    display_date,
    parse_summary,
    versions_text,
    why_from_record,
    why_record,
    why_text,
)
from beatneat.application.why_rules import RULES
from beatneat.domain.why import WhyDocument, display_texts, forbidden_display_tokens

CONTEXT = WhyContext(
    path="D:\\Music\\Incoming\\Other Act - Another Song (remix radio edit).mp3",
    title="Afterglow",
    artist="Neon Atlas",
    album="Copper Sky",
    date="1991-10-25",
)


def _candidate(sample: Sample, **changes: object) -> WhyCandidate:
    values: dict[str, object] = {
        "provider": sample.provider,
        "query_summary": sample.summary,
        "title": sample.title,
        "artist": sample.artist,
        "album": sample.album,
        "date": sample.date,
        "confidence": sample.confidence,
        "release_confidence": 0.49,
        "retrieved_on": date(2026, 11, 2),
    }
    values.update(changes)
    return WhyCandidate(**values)  # type: ignore[arg-type]


def _shown(document: WhyDocument) -> list[str]:
    return [text for text in display_texts(document) if text]


@pytest.mark.parametrize("sample", SAMPLES, ids=lambda sample: sample.key)
def test_every_production_shape_maps_fully_and_reads_plainly(sample: Sample) -> None:
    document = build_why(_candidate(sample), CONTEXT)
    assert document.kind == sample.kind
    assert document.notes == (), document.notes
    assert document.origin == "mapped"
    for text in _shown(document):
        assert forbidden_display_tokens(text) == [], (sample.key, text)
    # The document survives storage.
    assert WhyDocument.from_json(document.to_json(compact=True)) == document
    assert document.verdict_text
    assert any(segment.bold for segment in document.verdict)


@pytest.mark.parametrize("sample", SAMPLES, ids=lambda sample: sample.key)
def test_the_stored_record_renders_the_same_document_and_stays_small(sample: Sample) -> None:
    candidate = _candidate(
        sample, evidence=(WhyEvidence("Apple Music catalog", "original_album_web_search", True),)
    )
    record = why_record(candidate, CONTEXT)
    assert why_from_record(record, candidate) == build_why(candidate, CONTEXT, origin="recorded")
    # Ids, facts and the file as it was; no plain names or sentences.
    assert len(record.encode("utf-8")) < 1500
    assert "Decided by" not in record and "Song match" not in record


@pytest.mark.parametrize(
    "record",
    ["", "[]", '{"v": 1}', '{"v": 2, "rules": ["album.no_such_rule"]}', '{"v": 2, "rules": 5}'],
)
def test_a_record_that_does_not_read_is_none(record: str) -> None:
    assert why_from_record(record, _candidate(SAMPLES_BY_KEY["fingerprint-match"])) is None


def test_research_with_a_file_name_conflict_reads_like_the_design() -> None:
    document = build_why(_candidate(SAMPLES_BY_KEY["research-longest"]), CONTEXT)
    assert document.verdict_text == (
        "The fingerprint and the tags agree this is “Afterglow”. It goes on the song's original "
        "album, Copper Sky, dated September 1991."
    )
    assert [segment.text for segment in document.verdict if segment.bold] == [
        "“Afterglow”",
        "Copper Sky",
        "September 1991",
    ]
    assert document.song_match.value == "70 %" and document.song_match.word == "Needs review"
    assert document.album_choice.value == "Certain"
    assert document.album_choice.word == "Sources agree"
    song, album, when = document.steps
    assert (song.field, album.field, when.field) == ("song", "album", "date")
    assert song.decided_by.id == "identity.fingerprint_over_file_name"
    assert [(chip.label, chip.kept) for chip in song.precedence] == [
        ("Fingerprint", True),
        ("Tags", True),
        ("File name", False),
    ]
    assert song.overruled == ("File name",)
    assert "Matched the edit's own recording" in [check.name for check in song.checks]
    assert album.decided_by.id == "album.approved_twins_lead"
    assert {check.id for check in album.checks} >= {
        "album.earliest_qualifying_release",
        "album.exact_catalog_track",
        "album.exact_catalog_version",
    }
    assert when.decided_by.id == "date.implausible_musicbrainz"
    assert when.changed
    assert when.value == "September 1991"
    assert when.detail == "Your file says 1991-10-25"
    assert "Kept to the month every source supports" in [check.name for check in when.checks]
    reasons = [reason.text for reason in document.review.reasons]
    assert reasons[0] == (
        "The file name says “Other Act - Another Song (remix radio edit).mp3”, which disagrees "
        "with the fingerprint and the tags."
    )
    assert document.review.required and not document.review.listen
    verdicts = {source.id: source.verdict for source in document.sources}
    assert verdicts["file_name"] == "disagrees"
    assert verdicts["tagger_names"] == "disagrees"
    assert verdicts["approved_copy"] == "leads"
    assert document.disagreeing_sources == 2
    assert [group.label for group in document.rules_checked] == [
        "Choosing the album",
        "Dates",
        "Sources",
        "Engine",
    ]
    assert document.rules_checked_count == 14
    assert (
        versions_text(document) == "Original-album verification: version 18 · Rule set: version 1"
    )


def test_a_fingerprint_confirmed_edit_takes_its_parent_album() -> None:
    document = build_why(
        _candidate(
            SAMPLES_BY_KEY["research-fingerprint-edit"],
            evidence=(WhyEvidence("AcoustID", "fingerprint_edit_parent_album", True),),
        )
    )
    song, album = document.steps[0], document.steps[1]
    assert song.decided_by.id == "base.song.fingerprint_lead"
    assert "Matched the edit's own recording" in [check.name for check in song.checks]
    assert album.decided_by.id == "album.fingerprint_edit_parent"
    assert [(chip.label, chip.kept) for chip in album.precedence] == [
        ("Parent album", True),
        ("The edit's own length", False),
    ]
    fingerprint = next(source for source in document.sources if source.id == "fingerprint")
    assert fingerprint.verdict == "agrees"
    assert fingerprint.detail == "Names the edit; the catalogs agree on its parent album"
    assert document.notes == ()


def test_a_catalog_proposal_held_for_a_listen() -> None:
    document = build_why(_candidate(SAMPLES_BY_KEY["catalog-listen"], release_confidence=None))
    assert document.verdict_text.startswith(
        "No MusicBrainz recording matched, so the album comes from the catalogs: Discogs name "
        "Radio Sessions and its track length agrees with the file."
    )
    assert document.album_choice.value == "Catalogs"
    assert document.review.listen
    assert document.review.reasons[0].text.startswith("The fingerprint's best match is another")
    verdicts = {source.id: source.verdict for source in document.sources}
    assert verdicts == {"fingerprint": "disagrees", "musicbrainz": "none", "discogs": "agrees"}
    assert document.steps[1].decided_by.id == "album.catalogs_only"


def test_a_proposal_that_follows_an_approved_copy() -> None:
    document = build_why(_candidate(SAMPLES_BY_KEY["library-twin"]))
    assert document.album_choice.value == "Your copy"
    song = document.steps[0]
    assert song.detail_is_path and song.detail and song.detail.endswith("Never Let Go.mp3")
    assert song.decided_by.name == "Same fingerprint as a copy you approved"
    assert document.steps[1].decided_by.id == "album.approved_twins_lead"
    assert document.review.required and document.review.reasons == ()
    assert document.sources[0].detail == "Same fingerprint, in Moonfall [Original Soundtrack]"


def test_reviewer_values_need_no_review_and_keep_the_note() -> None:
    sample = SAMPLES_BY_KEY["manual-bootleg"]
    document = build_why(
        _candidate(
            sample,
            genre="Live Performance",
            album_artist="The Trio",
            track_number=1,
            track_total=6,
            disc_number=1,
            disc_total=2,
        ),
        CONTEXT,
    )
    assert document.kind == "manual_values"
    assert not document.review.required
    assert document.song_match.label == "Values from" and document.song_match.value == "You"
    assert document.song_match.word == "Supplied 2 Nov 2026"
    assert document.album_choice.label == "Fields" and document.album_choice.value == "10"
    assert [step.field for step in document.steps] == [
        "source",
        "song",
        "album",
        "date",
        "names",
        "track",
        "genre",
    ]
    assert document.steps[0].decided_by.name == (
        "Values you approve are written exactly as you recorded them"
    )
    assert document.steps[2].detail == "Disc 1 of 2 · track 1 of 6"
    note = next(source for source in document.sources if source.id == "reviewer_note")
    assert note.detail.startswith("Untagged bootleg tagged from its show folder")


def test_the_album_frames_note_is_recognised() -> None:
    parsed = parse_summary(SAMPLES_BY_KEY["manual-frames"].summary)
    assert parsed.reviewer_note == FRAMES_NOTE_TEXT
    assert parsed.reviewer_fields == ("title", "artist", "album", "album_artist", "date")
    document = build_why(_candidate(SAMPLES_BY_KEY["manual-frames"]))
    album = next(step for step in document.steps if step.field == "album")
    assert album.decided_by.id == "base.manual.frames_only"


@pytest.mark.parametrize(
    ("key", "song_rule", "album_rule"),
    [
        ("fingerprint-match", "base.song.fingerprint", "base.album.musicbrainz_release"),
        ("filename-only", "base.song.file_name_assumption", "base.album.web_research"),
        ("filename-duration", "base.song.file_name_with_length", "album.approved_twins_lead"),
        ("research-filename", "base.song.search_from_file_name", "base.album.original_album"),
        ("research-fingerprint", "base.song.fingerprint_lead", "base.album.original_album"),
        ("written-twin", "base.song.written_twin", "base.album.written_twin"),
        ("discogs-proof", "base.song.discogs", "album.discogs_single_proof"),
        (
            "independent-album",
            "base.song.file_name_and_length",
            "base.album.independent_studio_album",
        ),
        ("research-soundtrack", "base.song.research", "album.va_original"),
    ],
)
def test_each_provider_kind_names_who_decided(key: str, song_rule: str, album_rule: str) -> None:
    document = build_why(_candidate(SAMPLES_BY_KEY[key]))
    steps = {step.field: step for step in document.steps}
    assert steps["song"].decided_by.id == song_rule
    assert steps["album"].decided_by.id == album_rule
    for step in document.steps:
        assert forbidden_display_tokens(step.decided_by.name) == []


def test_written_twins_name_their_source_and_date() -> None:
    document = build_why(_candidate(SAMPLES_BY_KEY["written-twin"]))
    source = document.steps[0]
    assert (
        source.field == "source" and source.value == "Byte-identical copy · written 5 October 2026"
    )
    assert source.detail_is_path
    assert not document.review.required
    assert [version.name for version in document.versions] == ["Written-twin check"]


@pytest.mark.parametrize("spec", RULES, ids=lambda spec: spec.id)
def test_every_registry_fragment_is_recognised_inside_a_sentence(spec: object) -> None:
    from beatneat.application.why_rules import RuleSpec

    assert isinstance(spec, RuleSpec)
    for text in spec.texts:
        if spec.role == "engine":
            # A version stamp: recorded among the versions, never shown in the panel.
            parsed = parse_summary(f"Chromaprint matched an AcoustID recording; {text}.")
            assert parsed.versions and parsed.notes == [], (spec.id, parsed)
            continue
        fragment = text.lstrip(", ").strip()
        if fragment.startswith(":"):
            continue
        summary = (
            "Chromaprint matched an AcoustID recording; MusicBrainz supplied recording and "
            f"release context; {fragment}. Human review remains required."
        )
        parsed = parse_summary(summary)
        assert spec.id in parsed.rule_ids, (spec.id, text)
        assert parsed.notes == [], (spec.id, parsed.notes)
        document = build_why(
            WhyCandidate(
                provider="acoustid+musicbrainz",
                query_summary=summary,
                title="Afterglow",
                artist="Neon Atlas",
                album="Copper Sky",
                date="1979",
                confidence=0.9,
            ),
            CONTEXT,
        )
        for shown in _shown(document):
            assert forbidden_display_tokens(shown) == [], (spec.id, shown)


def test_an_unknown_fragment_goes_to_other_notes_in_plain_words() -> None:
    summary = (
        "Chromaprint matched an AcoustID recording; brand_new_check: a future engine note "
        "(ruling dq) v3. Human review remains required."
    )
    document = build_why(
        WhyCandidate(
            provider="acoustid+musicbrainz",
            query_summary=summary,
            title="Afterglow",
            artist="Neon Atlas",
            confidence=0.9,
        )
    )
    assert document.notes == ("A future engine note",)
    assert not document.mapped_fully
    for text in _shown(document):
        assert forbidden_display_tokens(text) == []


def test_evidence_rows_become_sources_with_verdicts() -> None:
    sample = SAMPLES_BY_KEY["research-filename"]
    document = build_why(
        _candidate(
            sample,
            evidence=(
                WhyEvidence(
                    "Chromaprint + MusicBrainz", "exact_fingerprint_original_release", True
                ),
                WhyEvidence("Apple Music catalog", "original_album_web_search", True),
                WhyEvidence("Local filename and tags", "artist_identity_conflict", False),
                WhyEvidence("MusicBrainz", "duration_integrity", False),
                WhyEvidence("Somewhere", "an_unknown_kind", True),
            ),
        ),
        CONTEXT,
    )
    verdicts = {source.id: (source.verdict, source.detail) for source in document.sources}
    assert verdicts["fingerprint"][0] == "agrees"
    assert verdicts["apple"] == ("agrees", "Names the same original album")
    # A named catalog that agrees replaces the generic "another catalog".
    assert "catalog" not in verdicts
    assert verdicts["file_name"][0] == "disagrees"
    assert verdicts["length"] == ("disagrees", "Differs from the reference recording's length")
    for source in document.sources:
        assert forbidden_display_tokens(source.name + " " + source.detail) == []


def test_copy_as_text_keeps_the_technical_sentence_with_its_versions() -> None:
    sample = SAMPLES_BY_KEY["research-longest"]
    document = build_why(_candidate(sample), CONTEXT)
    text = why_text(document, sample.summary)
    assert text.startswith("Why this proposal: The fingerprint and the tags agree")
    assert "1. Song: Afterglow · Neon Atlas" in text
    assert "   Decided by: The fingerprint and the tags win over a file name that disagrees" in text
    assert "Versions: Original-album verification 18 · Rule set 1" in text
    assert text.rstrip().endswith("accuracy-engine policy v1.")
    assert "(ruling df) v1" in text


@pytest.mark.parametrize(
    ("value", "shown"),
    [
        ("1991-09", "September 1991"),
        ("2003-02-14", "14 February 2003"),
        ("1979", "1979"),
        ("1979-13", "1979"),
        (None, None),
        ("sometime", "sometime"),
    ],
)
def test_dates_read_as_words(value: str | None, shown: str | None) -> None:
    assert display_date(value) == shown


def test_meters_follow_the_scores() -> None:
    sample = SAMPLES_BY_KEY["fingerprint-match"]
    for score, word in ((0.99, "Certain"), (0.85, "Likely"), (0.6, "Needs review"), (0.3, "Weak")):
        document = build_why(_candidate(sample, confidence=score, recording_confidence=score))
        assert document.song_match.word == word
        assert document.song_match.percent == round(score * 100)
    for release, value in (
        (0.49, "Certain"),
        (0.45, "Likely"),
        (0.4, "Needs review"),
        (0.1, "Unsettled"),
        (None, "Unsettled"),
    ):
        document = build_why(_candidate(sample, release_confidence=release))
        assert document.album_choice.value == value
