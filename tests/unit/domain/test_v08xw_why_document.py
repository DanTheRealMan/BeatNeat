"""The structured why document (0.8.25, part W): JSON round trips and the plain-words guard."""

from __future__ import annotations

import json

import pytest

from beatneat.domain.why import (
    WhyDocument,
    WhyMeter,
    WhyPrecedence,
    WhyReview,
    WhyReviewReason,
    WhyRuleGroup,
    WhyRuleRef,
    WhySegment,
    WhySource,
    WhyStep,
    WhyVersion,
    display_texts,
    forbidden_display_tokens,
    plain_words,
)


def _document() -> WhyDocument:
    rule = WhyRuleRef("identity.fingerprint_over_file_name", "The fingerprint wins", "identity")
    return WhyDocument(
        kind="deep_research",
        provider="musicbrainz-deep-research",
        origin="recorded",
        facts={"title": "Afterglow", "artist": "Neon Atlas", "album": "Afterglow"},
        verdict=(WhySegment("This is "), WhySegment("“Afterglow”", True), WhySegment(".")),
        song_match=WhyMeter("Song match", "70 %", 70, "Needs review"),
        album_choice=WhyMeter("Album choice", "Certain", 100, "Sources agree"),
        steps=(
            WhyStep(
                field="song",
                value="Afterglow · Neon Atlas",
                decided_by=rule,
                detail="D:\\Music\\x.mp3",
                detail_is_path=True,
                changed=True,
                precedence=(WhyPrecedence("Fingerprint", True), WhyPrecedence("File name", False)),
                checks=(WhyRuleRef("identity.edit_recording", "Matched the edit", "identity"),),
            ),
        ),
        sources=(WhySource("file_name", "File name", "x.mp3", "disagrees"),),
        rules_checked=(
            WhyRuleGroup("album", (WhyRuleRef("policy.album_choice", "Album choice", "album"),)),
        ),
        review=WhyReview(True, (WhyReviewReason("The file name disagrees.", rule, False),)),
        notes=("Something else",),
        versions=(WhyVersion("Original-album verification", "18"),),
    )


def test_full_and_compact_json_round_trip() -> None:
    document = _document()
    assert WhyDocument.from_json(document.to_json()) == document
    compact = document.to_json(compact=True)
    assert WhyDocument.from_json(compact) == document
    assert len(compact) < len(document.to_json())
    full = json.loads(document.to_json())
    # The full form carries what programs read without rebuilding it.
    assert full["verdict_text"] == "This is “Afterglow”."
    assert full["steps"][0]["overruled"] == ["File name"]
    assert full["steps"][0]["label"] == "Song"
    assert full["rules_checked"][0]["label"] == "Choosing the album"
    assert full["meters"]["song_match"]["percent"] == 70


def test_derived_properties() -> None:
    document = _document()
    assert document.disagreeing_sources == 1
    assert document.rules_checked_count == 1
    assert not document.mapped_fully
    assert document.with_origin("mapped").origin == "mapped"
    assert document.steps[0].overruled == ("File name",)


@pytest.mark.parametrize(
    "text",
    ["", "[]", "{}", '{"schema": 99}', "not json", '{"schema": 1, "kind": "x"}'],
)
def test_malformed_documents_are_refused(text: str) -> None:
    with pytest.raises(ValueError):
        WhyDocument.from_json(text)


def test_unknown_source_verdicts_are_refused() -> None:
    data = json.loads(_document().to_json())
    data["sources"][0]["verdict"] = "maybe"
    with pytest.raises(ValueError):
        WhyDocument.from_dict(data)


@pytest.mark.parametrize(
    ("raw", "plain"),
    [
        (
            "identity_conflict_fingerprint: the AcoustID top match names another act's recording "
            "than the tags; hold for a listen v1",
            "The AcoustID top match names another act's recording than the tags; hold for a listen",
        ),
        (
            "MusicBrainz's date looks wrong; the best reasonable date (ruling df) v1",
            "MusicBrainz's date looks wrong; the best reasonable date",
        ),
        (
            "(cl) frames: rewrite so only the album frames change (album_artist_sort, compilation; "
            "library.stale_frames.rewrite).",
            "Frames: rewrite so only the album frames change (album artist sort, compilation).",
        ),
        (
            "single split between two acts; album artist by ruling bw v1",
            "Single split between two acts; album artist",
        ),
        # The reviewer's own notes cite rulings in several ways.
        (
            "date 1978-11-18 (ruling at: the year 1978 made precise from its approved twins)",
            "Date 1978-11-18 (the year 1978 made precise from its approved twins)",
        ),
        ("album artist kept per ruling dh", "Album artist kept"),
        ("ruling (aq): the comedy album's cover", "The comedy album's cover"),
        ("a ruling on the album stays", "A ruling on the album stays"),
    ],
)
def test_plain_words_remove_codes_versions_and_identifiers(raw: str, plain: str) -> None:
    assert plain_words(raw) == plain
    assert forbidden_display_tokens(plain_words(raw)) == []


def test_the_guard_names_what_a_person_must_never_read() -> None:
    found = forbidden_display_tokens("x (ruling df) and (cl) v18 identity_conflict_fingerprint")
    kinds = sorted({entry.split(":")[0] for entry in found})
    assert kinds == ["bare version", "identifier", "rule code"]
    assert forbidden_display_tokens("Give It Away (Remastered) · 70 %") == []


def test_display_texts_leave_out_versions_and_paths() -> None:
    texts = list(display_texts(_document()))
    assert "D:\\Music\\x.mp3" not in texts
    assert "18" not in texts
    assert "The file name disagrees." in texts
    assert "Something else" in texts
