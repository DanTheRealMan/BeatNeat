"""The visible and spoken verdict follows the reader. The record and support text stay put."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from PySide6.QtWidgets import QLabel

from beatneat.application.why_builder import (
    WhyCandidate,
    build_why,
    why_from_record,
    why_record,
    why_text,
)
from beatneat.domain.why import WhyDocument, WhySegment
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.review_why_panel import ReviewWhyPanel, WhyShown


def _candidate(provider: str = "acoustid+musicbrainz") -> WhyCandidate:
    return WhyCandidate(
        provider,
        "",
        "<Song> {artist}",
        "A & B",
        album="{title} <Live>",
        date="2003-02-14",
        track_number=3,
        track_total=8,
        disc_number=2,
        disc_total=4,
        edition="Vinyl <EP>",
        confidence=0.83,
    )


@pytest.mark.parametrize(
    ("language", "opening", "month", "track"),
    [
        ("en", "The fingerprint matched", "February", "track 3 of 8"),
        ("de", "Der akustische Fingerabdruck", "Februar", "Titel 3 von 8"),
        ("fr", "L\u2019empreinte acoustique", "février", "piste 3 sur 8"),
        ("es", "La huella acústica", "febrero", "pista 3 de 8"),
    ],
)
def test_recorded_verdict_in_the_readers_language(
    qtbot: Any, language: str, opening: str, month: str, track: str
) -> None:
    candidate = _candidate()
    record = why_record(candidate, None)
    doc = why_from_record(record, candidate)
    assert doc is not None
    before = doc.to_json()
    support = why_text(doc, "Support")
    with using_catalog(load_catalog(language)):
        panel = ReviewWhyPanel()
        qtbot.addWidget(panel)
        panel.set_expanded(True)
        panel.show_why(WhyShown(doc, technical="Support"))
        spoken = panel.verdict.accessibleName()
        assert spoken.startswith(opening) and month in spoken
        assert "A & B" in spoken and "<Song> {artist}" in spoken and "{title} <Live>" in spoken
        assert "<b>“&lt;Song&gt; {artist}”</b>" in panel.verdict.text()
        assert "<b>{title} &lt;Live&gt;</b>" in panel.verdict.text()
        assert "A &amp; B" in panel.verdict.text()
        detail = panel.step_rows[1].findChild(QLabel, "reviewWhyStepDetail").text()
        assert track in detail
        assert "Vinyl <EP>" in detail
        assert month in panel.step_rows[2].value.text()
        assert panel.text_for_copy() == support
        assert doc.to_json() == before and why_record(candidate, None) == record
        assert why_from_record(record, candidate) == doc
        assert (spoken == doc.verdict_text) is (language == "en")


def test_no_partial_verdict_for_an_old_unrecognized_or_custom_sentence(qtbot: Any) -> None:
    candidate = _candidate()
    assert why_from_record('{"v":2,"rules":["future.rule"]}', candidate) is None
    recorded = build_why(candidate, None, origin="recorded")
    with using_catalog(load_catalog("de")):
        panel = ReviewWhyPanel()
        qtbot.addWidget(panel)
        panel.set_expanded(True)
        for document in (
            build_why(candidate, None, origin="mapped"),
            WhyDocument.from_json(recorded.to_json()),
            replace(recorded, verdict=(*recorded.verdict, WhySegment(" A later sentence."))),
            replace(recorded, facts={**recorded.facts, "title": "A newer edit"}),
        ):
            panel.show_why(WhyShown(document, technical=""))
            assert panel.verdict.accessibleName() == document.verdict_text


@pytest.mark.parametrize("language", ["de", "fr", "es"])
def test_all_verdict_forms_and_meters_keep_values(qtbot: Any, language: str) -> None:
    import json
    from datetime import date

    from beatneat.ui.why_verdict import _SENTENCES

    variants = [
        ("manual-values", {}),
        ("library-twin", {}),
        ("library-copy", {}),
        ("written-twin", {"base": {"written_twin.written": "2003-02-14"}}),
        ("discogs-release-proof", {}),
        ("filename only", {}),
        ("filename + duration", {}),
        ("acoustid+musicbrainz", {}),
        ("independent-original-album", {}),
        ("musicbrainz-deep-research", {}),
        (
            "musicbrainz-deep-research",
            {"rules": ["identity.fingerprint_over_file_name", "album.original_single"]},
        ),
        (
            "musicbrainz-deep-research",
            {"rules": ["identity.length_and_fingerprint", "album.va_original"]},
        ),
        ("musicbrainz-deep-research", {"rules": ["identity.machine_renamed_file_name"]}),
        *(
            ("catalog-original-album", {"base": combination})
            for combination in (
                {},
                {"catalogs": "Example & Co"},
                {"catalogs_length": "1"},
                {"catalogs": "Example & Co", "catalogs_length": "1"},
            )
        ),
    ]
    seen = set()
    with using_catalog(load_catalog(language)):
        panel = ReviewWhyPanel()
        qtbot.addWidget(panel)
        panel.set_expanded(True)
        for provider, record in variants:
            for album, released in ((None, None), ("A <band>", None), ("A <band>", "2003-02")):
                candidate = replace(
                    _candidate(provider), album=album, date=released, retrieved_on=date(2025, 3, 12)
                )
                doc = why_from_record(json.dumps({"v": 2, **record}), candidate)
                assert doc and doc.wording
                seen.update(doc.wording.sentences)
                panel.show_why(WhyShown(doc, technical=""))
                shown = panel.verdict.accessibleName()
                assert shown != doc.verdict_text, (provider, record, shown)
                for value in (album, "Example & Co", "A & B", "<Song> {artist}"):
                    if value and value in doc.verdict_text:
                        assert value in shown
                assert "February" not in shown and "2003-02-01" not in shown
                assert panel.song_meter.word.text() != doc.song_match.word
                assert panel.album_meter.word.text() != doc.album_choice.word
    assert seen == set(_SENTENCES)
