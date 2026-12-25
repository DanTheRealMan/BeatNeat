"""The state of Review and Research survives translations and title collisions."""

from pathlib import Path

import pytest
from pytestqt.qtbot import QtBot
from tests.ui.test_v0775_background_reloads import _QueueReads, _settle, _window

from beatneat.application.research_outcomes import (
    ResearchReport,
    ResearchState,
    ResearchTrack,
)
from beatneat.messages import load_catalog, using_catalog
from beatneat.ui import review_messages as words
from beatneat.ui.research_page import ResearchPage
from beatneat.ui.table_widgets import EmptyStateOverlay


def test_review_only_reports_an_empty_queue_after_a_successful_read(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reads = _QueueReads([]).install(monkeypatch)
    reads.fail_next = True
    reads.release.clear()
    with using_catalog(load_catalog("fr")):
        try:
            window = _window(qtbot, tmp_path)
            page = window.review_page
            count = page.review_filter_count
            overlay = page.review_table.findChild(EmptyStateOverlay, "emptyStateOverlay")
            assert overlay is not None
            initial = count.text()
            count.setText("Lecture en cours")
            assert page._review_empty_message() == ""
            assert not overlay.showing()
            assert initial == "Chargement des propositions…"
            qtbot.waitUntil(lambda: bool(reads.threads), timeout=30_000)
        finally:
            reads.release.set()
        _settle(qtbot, window)
        assert "Rouvrez Vérification" in count.text()
        assert count.toolTip()
        assert not count.accessibleDescription()
        count.setText("Réessayez")
        # A filter redraw is not a successful read.
        window.review_queue_controller.set_review_state_filter("approved")
        assert count.text() == "Réessayez"
        assert page._review_empty_message() == ""
        assert not overlay.showing()
        window.review_queue_controller.set_review_state_filter("all")

        window.review_queue_controller.reload_review_queue_in_background()
        assert count.text() == initial
        assert not count.toolTip()
        assert "arrière-plan" in count.accessibleDescription()
        assert not overlay.showing()
        _settle(qtbot, window, rows=0)
        assert not count.accessibleDescription()
        assert overlay.showing()
        for caption in ("Loading", "Proposals could not be loaded", initial):
            count.setText(caption)
            overlay.refresh()
            assert overlay.showing()

        window.review_queue_controller.reload_review_queue_in_background()
        assert not overlay.showing()
        _settle(qtbot, window, rows=0)
        assert overlay.showing()


def test_only_saved_results_open_even_if_a_song_is_named_like_a_state(
    qtbot: QtBot, tmp_path: Path
) -> None:
    """What a row opens follows its state, never its words."""

    with using_catalog(load_catalog("fr")):
        page = ResearchPage(lambda: [])
        qtbot.addWidget(page)
        opened: list[str] = []
        page.proposal_requested.connect(opened.append)
        path = tmp_path / "synthetic.mp3"
        page.set_pending_tracks((path,))
        assert page.chips.value() == "waiting"
        page.results_table.activated.emit(page.results_model.index(0, 0))
        assert opened == []
        for name in (words.RESEARCH_WAITING(), "Research pending"):
            page.set_report(ResearchReport((ResearchTrack(path, ResearchState.READY, name),)))
            assert name in page.results_model.text_for_paint(0, 2)
            page.results_table.activated.emit(page.results_model.index(0, 0))
            assert opened == [str(path)]
            opened.clear()


def test_research_results_keep_provider_words(qtbot: QtBot, tmp_path: Path) -> None:
    with using_catalog(load_catalog("fr")):
        page = ResearchPage(lambda: [])
        qtbot.addWidget(page)
        path = tmp_path / "Artist.mp3"
        change = ("title", "Pending", "Cover art")
        track = ResearchTrack(path, ResearchState.READY, "Artist — Pending", (change,))
        page.set_report(ResearchReport((track,)))
        assert page.results_model.text_for_paint(0, 0) == "Artist.mp3"
        assert "Artist — Pending" in page.results_model.text_for_paint(0, 2)
        assert "Pending" in page.card.table_text()[1][2]
        assert "Cover art" in page.card.table_text()[1][2]
