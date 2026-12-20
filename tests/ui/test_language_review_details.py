"""Review details localize the labels around the recorded evidence."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QLabel, QWidget
from tests.ui.test_v08xw_review_why_panel import _library, _window

from beatneat.domain.why import (
    WhyDocument,
    WhyMeter,
    WhyRuleRef,
    WhySegment,
    WhySource,
    WhyStep,
)
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui.review_why_panel import ReviewWhyPanel, WhyShown
from beatneat.ui.table_widgets import PersistentTableBehavior


def _proposal() -> WhyShown:
    return WhyShown(
        WhyDocument(
            kind="manual_values",
            provider="provider",
            verdict=(WhySegment("Recorded {name} <Title>", bold=True),),
            song_match=WhyMeter("Song match", "70 %", 70, "Needs review"),
            album_choice=WhyMeter("Album choice", "90 %", 90, "Confident"),
            steps=(WhyStep("song", "{name} <Title>", WhyRuleRef("id", "Recorded rule")),),
            sources=(WhySource("id", "Discogs", "Original note", "disagrees"),),
        ),
        technical="Recorded technical text",
    )


@pytest.mark.parametrize(("count", "expected"), [(1, "1 step"), (2, "2 steps")])
def test_spoken_step_count(qtbot: Any, count: int, expected: str) -> None:
    panel = ReviewWhyPanel()
    qtbot.addWidget(panel)
    panel.set_expanded(True)
    shown = _proposal()
    panel.show_why(
        replace(shown, document=replace(shown.document, steps=shown.document.steps * count))
    )
    assert (
        panel.findChild(QWidget, "reviewWhySteps").accessibleName()
        == f"How it was decided: {expected}"
    )


@pytest.mark.parametrize(
    ("language", "steps", "summary"),
    [
        ("de", "So kam die Entscheidung zustande", "1 Quelle · 1 widerspricht"),
        ("fr", "Comment la décision a été prise", "1 source · 1 en désaccord"),
        ("es", "Cómo se tomó la decisión", "1 fuente · 1 en desacuerdo"),
    ],
)
def test_why_renders_labels_without_rewriting_the_record(
    qtbot: Any, language: str, steps: str, summary: str
) -> None:
    shown = _proposal()
    original = shown.document.to_json()
    english = ReviewWhyPanel()
    qtbot.addWidget(english)
    english.show_why(shown)
    with using_catalog(load_catalog(language)):
        panel = ReviewWhyPanel()
        qtbot.addWidget(panel)
        panel.set_expanded(True)
        panel.show_why(shown)
        assert panel.steps_section.title == steps
        assert panel.evidence_section.summary.text() == summary
        assert panel.open_evidence_button.text() != "Open the full evidence"
        assert panel.copy_button.text() != "Copy as text"
        assert panel.state_label.text() != "Needs your review"
        assert panel.state_label.property("whyState") == "review"
        assert panel.step_rows[0].value.text() == "{name} <Title>"
        assert panel.step_rows[0].decided_by.text() == "Recorded rule"
        assert panel.verdict.accessibleName() == "Recorded {name} <Title>"
        assert "&lt;Title&gt;" in panel.verdict.text()
        row = panel.evidence_row_widgets[0]
        assert row.property("verdict") == "disagrees"
        assert "disagrees" not in row.accessibleName()
        assert "Original note" in row.accessibleName()
        assert panel.text_for_copy() == english.text_for_copy()
        assert shown.document.to_json() == original
        panel.show_why(replace(shown, state="approved"))
        assert "You approved" not in panel.settled_text.text()


@pytest.mark.parametrize(
    ("language", "evidence"), [("de", "Belege"), ("fr", "Indices"), ("es", "Pruebas")]
)
def test_evidence_drawer_uses_the_original_table_keys(
    qtbot: Any, tmp_path: Path, language: str, evidence: str
) -> None:
    with using_catalog(load_catalog(language)):
        window = _window(qtbot, _library(tmp_path))
        workspace = window.review_workspace
        page = window.review_page
        workspace.set_evidence_visible(True)
        assert workspace.findChild(QLabel, "reviewEvidenceTitle").text() == evidence
        assert workspace.always_show_evidence_checkbox.text() != "Always show evidence"
        assert page.evidence_model.horizontalHeaderItem(4).text() == evidence
        behavior = page.evidence_table.findChild(PersistentTableBehavior)
        assert behavior._column_ids == ("+/-", "Source", "Kind", "Wt", "Evidence", "Retrieved")
        assert page.open_provider_source_button.text() != "Open the provider source"
        assert page.lookup_cover_art_button.text() != "Find cover art"
        assert page.write_cover_only_button.text() != "Write a cover…"
        workspace.close_evidence_button.click()
        assert not workspace.evidence_visible


def test_cover_measures_and_lookup_status_use_draft_text() -> None:
    from beatneat.ui.artwork_lookup_controller import cover_size_text, proposed_cover_measure_text
    from beatneat.ui.review_items import proposed_cover_status_text

    with using_catalog(load_catalog("de")):
        assert cover_size_text(1234 * 1024) == "1.234 kB"
        assert proposed_cover_measure_text(None, None) == "Originalgröße nach dem Download"
        assert "1.234" in proposed_cover_status_text("searched", 1234)
        assert "Cover" in proposed_cover_status_text("searched", 1)
        assert "Suchen" in proposed_cover_status_text("stopped", 0)
        assert "Vorschlag" in proposed_cover_status_text("none", 0)
    assert cover_size_text(1234 * 1024) == "1,234 kB"


def test_draft_release_picker_uses_stable_fields_to_choose_differences(
    qtbot: Any, tmp_path: Path
) -> None:
    from beatneat.ui.review_items import candidate_choice_presentations

    window = _window(qtbot, _library(tmp_path))
    window.review_page.review_table.selectRow(0)
    base = window.review_selection.candidates[0]
    other = replace(
        base,
        provider_recording_id="recording-1234567890",
        album="Original {album}",
        original_release_date="2001-01-01",
        title="Datum",
        rank=2,
    )
    with using_catalog(load_catalog("de")):
        label, tip = candidate_choice_presentations((base, other))[1]
        assert "Original {album}" in label
        assert "Datum: 2001-01-01" in label
        assert "Aufnahme: recording-12" in label
        assert "recording-1234567890" not in label
        assert "recording-1234567890" in tip
        assert "Titel: Datum" in tip
        assert "Album: Original {album}" in tip
        assert "Album: Original {album}" not in label


@pytest.mark.parametrize("language", ["de", "fr", "es"])
def test_standing_decision_labels_leave_action_ids_notes_and_status_untouched(
    qtbot: Any, language: str
) -> None:
    from beatneat.ui.reviewer_decisions import ReviewerDecisionPanel

    paths = [Path("example.mp3")]
    item = {
        "path": str(paths[0]),
        "kind": "candidate",
        "release_id": "recording-123",
        "note": "Hold {n} & play",
        "status": "stale",
        "stale_reason": "audio_changed",
    }
    original = dict(item)
    with using_catalog(load_catalog(language)):
        panel = ReviewerDecisionPanel(
            lambda: None, paths_provider=lambda: paths, selection_provider=lambda: None
        )
        qtbot.addWidget(panel)
        panel.show_read(paths, {"items": [item]}, None)
        assert panel.actions_by_kind["hold"].objectName() == "recordHoldDecisionAction"
        assert panel.actions_by_kind["hold"].text() != "Hold…"
        assert panel.record_button.text() != "Record Decision"
        assert "Chosen release" not in panel.status.text()
        assert "recording-123" in panel.status.text()
        assert "Hold {n} & play" in panel.status.text()
        assert "the audio changed" not in panel.status.text()
        assert panel.status.property("tone") == "accent"
        assert item == original
        paths.append(Path("second.mp3"))
        panel.show_read(paths, {"items": [item]}, None)
        assert "tracks selected" not in panel.status.text()
        assert "stale" not in panel.status.text()
        assert not panel.actions_by_kind["values"].isEnabled()


@pytest.mark.parametrize("language", ["de", "fr", "es"])
def test_draft_evidence_fits_the_narrow_drawer(qtbot: Any, tmp_path: Path, language: str) -> None:
    from PySide6.QtWidgets import QScrollArea

    from beatneat.ui.appearance import appearance_stylesheet
    from beatneat.ui.fonts import register_bundled_fonts
    from beatneat.ui.window_text import without_break_marks

    register_bundled_fonts()

    with using_catalog(load_catalog(language)):
        window = _window(qtbot, _library(tmp_path))
        window.setStyleSheet(appearance_stylesheet("light", window._user_settings.font_size))
        window.resize(1080, 900)
        window.show()
        page = window.review_page
        page.review_table.selectRow(0)
        workspace = window.review_workspace
        workspace.set_evidence_visible(True)
        qtbot.waitUntil(lambda: bool(workspace.evidence_subject.text()), timeout=30000)
        folder = "M:\\" + "Album\\" * 20 + "Example"
        address = "https://example.org/recording/12345678-1234-4234-9234-123456789abc"
        page.review_path_value.setText(folder)
        page.source_value.setText(address)
        scroll = workspace.findChild(QScrollArea, "reviewEvidenceScroll")
        qtbot.wait(250)
        assert scroll.horizontalScrollBar().maximum() == 0
        assert workspace.evidence_subject.wordWrap()
        for label, original in ((page.review_path_value, folder), (page.source_value, address)):
            assert label.height() >= 2 * label.fontMetrics().height()
            assert label.value == original == without_break_marks(label.text())
            assert label.hasHeightForWidth()
            assert label.height() >= label.heightForWidth(label.width())
        for button in (
            page.open_provider_source_button,
            page.lookup_cover_art_button,
            page.write_cover_only_button,
            page.review_research_button,
            page.reviewer_decision_panel.record_button,
        ):
            assert button.isVisible()
            assert button.width() >= button.minimumSizeHint().width()
            assert button.height() >= 24


@pytest.mark.parametrize("language", ["de", "fr", "es"])
def test_wikidata_read_only_state_and_links_do_not_depend_on_a_caption(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, language: str
) -> None:
    from beatneat.application.release_corroboration import READ_ONLY_REASON
    from beatneat.config import UserSettings
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.navigation_map import Workspace

    writer = "read_only"
    monkeypatch.setattr(MainWindow, "database_writer_state", property(lambda _: writer))
    with using_catalog(load_catalog(language)):
        window = MainWindow(
            _library(tmp_path), user_settings=UserSettings(online_lookup_enabled=True)
        )
        qtbot.addWidget(window)
        window.show()
        window.navigation.setCurrentRow(Workspace.REVIEW)
        window.review_page.review_table.selectRow(0)
        controller = window.review_selection_controller._wikidata
        panel = window.review_page.review_why_panel
        status = panel.wikidata_release_status
        assert status.text() and status.text() != READ_ONLY_REASON
        assert not panel.wikidata_release_lookup.isEnabled()
        status.setText("Different caption")
        writer = "ready"
        controller._refresh()
        assert status.text() == "" and panel.wikidata_release_lookup.isEnabled()
        controller._finished(
            "",
            {
                "status": "matched",
                "title": "<Title> {n}",
                "artist": "Band & Friends",
                "statement_url": "https://example.org/wiki?a=1&b=2",
                "source_urls": ["https://example.org/one", "https://example.org/two"],
            },
        )
        result = status.text()
        assert "Wikidata lists" not in result and "Cited source" not in result
        assert "&lt;Title&gt; {n}" in result and "Band &amp; Friends" in result
        assert 'href="https://example.org/wiki?a=1&amp;b=2"' in result
        assert 'href="https://example.org/two"' in result and "CC0" in result
        assert " 1</a>" in result and " 2</a>" in result
        status.setText(READ_ONLY_REASON)
        controller._refresh()
        assert status.text() == READ_ONLY_REASON
        controller._finished("", {"status": "no_match"})
        assert status.text() and "returned no exact" not in status.text()
        controller._failed("", "Do not show a raw transport error")
        assert (
            status.text() and "Try again" not in status.text() and "transport" not in status.text()
        )
        controller._finished("", {"status": "stale"})
        assert status.text() and "no longer" not in status.text()


@pytest.mark.parametrize(
    ("language", "title", "detail"),
    [
        ("en", "Tags in the file", "Title and artist"),
        ("de", "Tags in der Datei", "Titel und Interpret"),
        ("fr", "Tags du fichier", "Titre et artiste"),
        ("es", "Etiquetas del archivo", "Título y artista"),
    ],
)
def test_recorded_source_defaults_follow_the_reader_only(
    qtbot: Any, language: str, title: str, detail: str
) -> None:
    built_in = WhySource("tags", "Tags in the file", "Title and artist", "used")
    shown = _proposal()
    for recorded in (True, False):
        document = replace(
            shown.document,
            origin="recorded" if recorded else "mapped",
            sources=(
                built_in,
                replace(built_in, id="other"),
                replace(built_in, detail="Title and artist from {a source}"),
                replace(built_in, name="External name"),
            ),
        )
        before = document.to_json()
        with using_catalog(load_catalog(language)):
            panel = ReviewWhyPanel()
            qtbot.addWidget(panel)
            panel.set_expanded(True)
            panel.show_why(replace(shown, document=document))
            expected = (
                (title, detail) if recorded else (built_in.name, built_in.detail),
                (built_in.name, built_in.detail),
                (title if recorded else built_in.name, document.sources[2].detail),
                ("External name", built_in.detail),
            )
            for row, (name, text) in zip(panel.evidence_row_widgets, expected, strict=True):
                assert row.findChild(QLabel, "reviewWhyEvidenceName").text() == name
                assert row.findChild(QLabel, "reviewWhyEvidenceDetail").text() == text
                assert name in row.accessibleName() and text in row.accessibleName()
        assert document.to_json() == before


def test_why_source_catalog_matches_the_built_in_registry() -> None:
    from beatneat.application.why_builder import _SOURCE_NAMES
    from beatneat.ui.why_evidence import _SOURCE_MESSAGES

    assert {
        key: (name.text, detail.text) for key, (name, detail) in _SOURCE_MESSAGES.items()
    } == _SOURCE_NAMES
