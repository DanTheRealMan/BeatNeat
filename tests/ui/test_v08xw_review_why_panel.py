"""Review's "Why this proposal" area (0.8.25, part W; the approved design).

By objectName: the area docked under the proposal behind its grip, its sections in the design's
order (heading, state and two meters; the verdict; Check before approving or the quiet ✓ note;
How it was decided, open; Evidence used and Rules checked, folded and remembered; the footer),
the evidence drawer's versions line, Copy as text, and the guard: nothing it shows carries a
rule code, a bare version or an internal identifier, and nothing in it is amber.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from mutagen.id3 import ID3, TIT2, TPE1
from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QAbstractButton, QFrame, QLabel, QScrollArea, QSplitter, QWidget
from tests.why_fixtures import SAMPLES_BY_KEY, Sample

from beatneat.config import UserSettings
from beatneat.db.engine import SessionFactory, create_database, create_session_factory
from beatneat.db.repositories import InventoryRepository, RootRepository
from beatneat.db.review_repository import (
    IdentificationReviewRepository,
    ManualValuesApproval,
    ReviewDecisionValues,
)
from beatneat.db.ui_state_repository import ReviewWhyStateRepository
from beatneat.domain.identification import CandidateProposal, EvidenceItem
from beatneat.domain.scope import ScanRoot
from beatneat.domain.why import forbidden_display_tokens
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.review_theme import review_stylesheet
from beatneat.ui.review_why_panel import (
    EMPTY_TEXT,
    ReviewWhyPanel,
    elide_path,
)
from beatneat.ui.theme import THEME_TOKENS

WHEN = datetime(2026, 11, 2, 15, tzinfo=UTC)


def _song(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tags = ID3()
    tags.add(TIT2(encoding=3, text=["Old"]))
    tags.add(TPE1(encoding=3, text=["Old"]))
    tags.save(path, v2_version=3)
    path.write_bytes(path.read_bytes() + b"\xff\xfb\x90\x64" + b"audio" * 128)
    return path


def _inventory(factory: SessionFactory, path: Path, title: str, artist: str) -> None:
    with factory() as session:
        repository = InventoryRepository(session)
        repository.upsert_discovered_file(
            path=path, size_bytes=100, modified_time_ns=1, status="ok"
        )
        repository.mark_inspected(
            path=path,
            status="ok",
            error_message=None,
            title=title,
            artist=artist,
            album="Old album",
            album_artist=artist,
            track_number=None,
            track_total=None,
            disc_number=None,
            disc_total=None,
            year=None,
            date="1991-10-25",
            genre=None,
            artwork_count=0,
            duration_seconds=240.0,
            bitrate=None,
            sample_rate=None,
            channels=None,
        )
        session.commit()


def _proposal(sample: Sample) -> CandidateProposal:
    return CandidateProposal(
        provider=sample.provider,
        provider_recording_id=f"rec-{sample.key}",
        provider_release_id=None,
        title=sample.title,
        artist=sample.artist,
        album=sample.album,
        release_group_id=None,
        release_date=sample.date,
        original_release_date=sample.date,
        edition=None,
        source_url=None,
        confidence_score=sample.confidence,
        release_confidence_score=0.49,
        rank=1,
        query_summary=sample.summary,
        retrieved_at=WHEN,
        evidence=(
            EvidenceItem(
                "Approved library copy", "approved_twin_decision", True, 0.6, "x", None, WHEN
            ),
        ),
    )


def _library(tmp_path: Path) -> SessionFactory:
    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    library = tmp_path / "Music"
    with factory() as session:
        RootRepository(session).upsert_root(ScanRoot(path=library, recursive=True), available=True)
        session.commit()
    for key, name in (
        ("research-longest", "Other Act - Another Song (remix radio edit).mp3"),
        ("catalog-listen", "Cal Brennan - Velvet Road.mp3"),
        ("library-twin", "Steel Harbor - Never Let Go.mp3"),
    ):
        sample = SAMPLES_BY_KEY[key]
        path = _song(library / name)
        _inventory(factory, path, sample.title, sample.artist)
        with factory() as session:
            IdentificationReviewRepository(session).replace_candidates(path, (_proposal(sample),))
            session.commit()
    show = _song(library / "show d1t01.mp3")
    _inventory(factory, show, "d1t01", "Trio")
    with factory() as session:
        IdentificationReviewRepository(session).approve_manual_values(
            show,
            ManualValuesApproval(
                values=ReviewDecisionValues(
                    title="Pappy Check",
                    artist="The Trio",
                    album="2003-02-14 The Fillmore",
                    date="2003-02-14",
                    genre="Live Performance",
                    composer=None,
                    producer=None,
                    publisher=None,
                ),
                evidence_note="Tagged from the show folder and its info file.",
                supplied_fields=("title", "artist", "album", "date", "genre"),
                source_size_bytes=100,
                source_modified_time_ns=1,
            ),
            create_run_when_missing=True,
        )
        session.commit()
    return factory


def _window(qtbot: Any, factory: SessionFactory) -> MainWindow:
    # 0.8.58: every state, so the approved proposals are listed beside the others.
    window = MainWindow(
        factory,
        user_settings=UserSettings(review_why_pane_start="expanded", review_start_state="all"),
    )
    qtbot.addWidget(window)
    window.resize(1366, 900)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    return window


def _select(window: MainWindow, title: str) -> None:
    controller = window.review_queue_controller
    for row in range(window.review_page.review_model.rowCount()):
        if controller.review_item_at_row(row).proposed_title == title:
            controller._select_review_row(row)
            return
    raise AssertionError(f"no row for {title}")


def _texts(widget: QWidget) -> list[str]:
    texts = [label.text() for label in widget.findChildren(QLabel) if label.text()]
    texts += [button.text() for button in widget.findChildren(QAbstractButton) if button.text()]
    texts += [w.accessibleName() for w in widget.findChildren(QWidget) if w.accessibleName()]
    return texts


@pytest.fixture
def factory(tmp_path: Path) -> SessionFactory:
    return _library(tmp_path)


def test_the_why_area_is_part_of_the_top_card(qtbot: Any, factory: Any) -> None:
    window = _window(qtbot, factory)
    workspace = window.review_workspace
    panel = window.findChild(QFrame, "reviewWhyPanel")
    assert isinstance(panel, ReviewWhyPanel) and panel is window.review_page.review_why_panel
    # 0.8.65: inside the top card, under its header, scrolling with it; the
    # pane of its own, its splitter and its grip are gone.
    assert panel.parentWidget() is workspace.metadata_proposal
    layout = workspace.inspector_layout
    header = window.findChild(QWidget, "reviewProposalHeader")
    picker = window.findChild(QWidget, "candidatePickerRow")
    assert 0 <= layout.indexOf(header) < layout.indexOf(panel) < layout.indexOf(picker)
    assert workspace.metadata_proposal.parentWidget() is workspace.proposal_content
    assert window.findChild(QSplitter, "reviewProposalSplitter") is None
    assert window.findChild(QScrollArea, "reviewWhyScroll") is None
    assert window.findChild(QFrame, "reviewWhyGrip") is None
    # The decisions are a card of their own below the proposal.
    assert workspace.decision_bar.parent() is workspace.inspector_panel
    # The one-line "Why:" label is gone.
    assert window.findChild(QLabel, "reviewProposalWhy") is None
    assert panel.empty_label.text() == EMPTY_TEXT
    window.close()


def test_a_research_proposal_reads_in_the_designs_order(qtbot: Any, factory: Any) -> None:
    window = _window(qtbot, factory)
    _select(window, "Afterglow")
    panel = window.review_page.review_why_panel
    assert panel.findChild(QLabel, "reviewWhyHeading").text() == "Why this proposal"
    assert panel.state_label.text() == "Needs your review"
    assert panel.song_meter.objectName() == "reviewWhySongMeter"
    assert panel.song_meter.accessibleName() == "Confidence: 70%, Needs review"
    assert panel.album_meter.objectName() == "reviewWhyAlbumMeter"
    assert panel.album_meter.isHidden()
    assert "<b>“Afterglow”</b>" in panel.verdict.text()
    assert panel.check_box.objectName() == "reviewWhyCheck"
    assert not panel.check_box.isHidden() and panel.settled_box.isHidden()
    assert panel.check_title.text() == "Check before approving"
    assert "disagrees with the fingerprint and the tags" in panel.check_box.accessibleName()
    # How it was decided: open by default; Evidence used and Rules checked folded.
    assert panel.steps_section.is_open and not panel.steps_section.body.isHidden()
    assert not panel.evidence_section.is_open and panel.evidence_section.body.isHidden()
    assert not panel.rules_section.is_open
    assert panel.findChild(QAbstractButton, "reviewWhyStepsToggle") is panel.steps_section.toggle
    assert panel.findChild(QAbstractButton, "reviewWhyEvidenceToggle")
    assert panel.findChild(QAbstractButton, "reviewWhyRulesToggle")
    assert [row.step.field for row in panel.step_rows] == ["song", "album", "date"]
    song = panel.step_rows[0]
    assert [chip.accessibleName() for chip in song.chips] == [
        "Fingerprint, kept",
        "Tags, kept",
        "File name, overruled",
    ]
    assert "<s>File name</s>" in song.chips[2].text()
    assert song.chips[2].property("kept") is False
    assert (
        song.decided_by.text() == "The fingerprint and the tags win over a file name that disagrees"
    )
    assert panel.evidence_section.summary.text().endswith("2 disagree")
    assert panel.rules_section.summary.text() == "14 more · none changed this proposal"
    assert window.findChild(QAbstractButton, "reviewSeeEvidenceButton").text() == (
        "Open the full evidence"
    )
    assert panel.findChild(QAbstractButton, "reviewWhyCopyButton").isEnabled()
    # Nothing a person reads carries a code, a bare version or an identifier.
    panel.evidence_section.set_open(True)
    panel.rules_section.set_open(True)
    for text in _texts(panel):
        if "\\" in text:
            continue  # a path is the user's own data
        assert forbidden_display_tokens(text) == [], text
    window.close()


def test_folded_sections_and_the_fold_are_remembered(qtbot: Any, factory: Any) -> None:
    window = _window(qtbot, factory)
    _select(window, "Afterglow")
    panel = window.review_page.review_why_panel
    panel.evidence_section.toggle.click()
    panel.steps_section.toggle.click()
    assert panel.evidence_section.is_open and not panel.steps_section.is_open
    expanded = panel.is_expanded
    panel.heading_row.click()
    window.review_workspace.flush_split_save()
    with factory() as session:
        state = ReviewWhyStateRepository(session).load()
    assert state.open_sections == {"steps": False, "evidence": True, "rules": False}
    assert state.expanded is (not expanded)
    window.close()
    again = _window(qtbot, factory)
    restored = again.review_page.review_why_panel
    assert restored.open_sections() == {"steps": False, "evidence": True, "rules": False}
    again.close()


def test_listen_first_approved_values_and_no_selection(qtbot: Any, factory: Any) -> None:
    window = _window(qtbot, factory)
    panel = window.review_page.review_why_panel
    _select(window, "Velvet Road")
    assert panel.check_title.text() == "Listen before approving"
    _select(window, "Never Let Go")
    # No reason beyond "every proposal is reviewed": the design's generic box.
    assert panel.check_title.text() == "Needs your review"
    detail = panel.step_rows[0].findChild(QLabel, "reviewWhyStepDetail")
    assert detail.text() == (
        "D:\\Music\\…\\Moonfall [Original Soundtrack]\\Steel Harbor - Never Let Go.mp3"
    )
    assert detail.toolTip().startswith("D:\\Music\\Backups")
    _select(window, "Pappy Check")
    assert panel.state_label.text() == "Approved"
    assert panel.check_box.isHidden() and not panel.settled_box.isHidden()
    assert panel.settled_text.text() == (
        "You approved these values. They are written exactly as recorded when you apply."
    )
    assert panel.song_meter.label.text() == "Values from"
    window.review_selection_controller.clear_review_selection()
    assert panel.shown is None and not panel.empty_label.isHidden()
    assert not panel.copy_button.isEnabled()
    window.close()


def test_open_the_full_evidence_shows_the_versions_and_copy_keeps_them(
    qtbot: Any, factory: Any
) -> None:
    window = _window(qtbot, factory)
    _select(window, "Afterglow")
    workspace = window.review_workspace
    assert not workspace.evidence_visible
    window.review_page.review_see_evidence_button.click()
    assert workspace.evidence_visible
    versions = window.findChild(QLabel, "reviewEvidenceVersions")
    assert versions.text() == (
        "Versions: Original-album verification: version 18 · Rule set: version 1"
    )
    panel = window.review_page.review_why_panel
    panel.copy_button.click()
    copied = QGuiApplication.clipboard().text()
    assert copied.startswith("Why this proposal: The fingerprint and the tags agree")
    assert "Versions: Original-album verification 18 · Rule set 1" in copied
    assert copied.rstrip().endswith("accuracy-engine policy v1.")
    assert window.review_page.review_action_status.text().startswith("Copied why this proposal")
    window.close()


def test_the_why_area_is_never_amber() -> None:
    sheet = review_stylesheet({**THEME_TOKENS["midnight"], **_FONT_TOKENS})
    block = sheet[sheet.index("Why area") :]
    amber = {THEME_TOKENS["midnight"][key] for key in THEME_TOKENS["midnight"] if "write" in key}
    assert not any(colour in block for colour in amber)


_FONT_TOKENS = {
    "font_title": "22pt",
    "font_heading": "13pt",
    "font_body": "10pt",
    "font_label": "9pt",
    "font_caption": "8.5pt",
    "font_mono": "8.5pt",
    "font_key": "8.5pt",
    "family_display": "sans-serif",
    "family_text": "sans-serif",
    "family_mono": "monospace",
    "combo_arrow_path": "x",
}


def test_long_paths_are_elided_in_the_middle() -> None:
    path = "D:\\Music\\Backups\\Film Songs\\Moonfall [Original Soundtrack]\\Steel Harbor - Song.mp3"
    assert elide_path(path) == (
        "D:\\Music\\…\\Moonfall [Original Soundtrack]\\Steel Harbor - Song.mp3"
    )
    assert elide_path("D:\\Music\\Song.mp3") == "D:\\Music\\Song.mp3"


def test_the_section_toggles_are_keyboard_reachable(qtbot: Any) -> None:
    panel = ReviewWhyPanel()
    qtbot.addWidget(panel)
    for section in panel.sections.values():
        assert section.toggle.focusPolicy() == Qt.FocusPolicy.StrongFocus
        assert "Press Space" in section.toggle.accessibleDescription()
    assert panel.open_evidence_button.accessibleName() == "Open the full evidence (E)"
