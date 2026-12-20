"""The state of Review and Research survives translations and title collisions."""

from pathlib import Path

import pytest
from pytestqt.qtbot import QtBot
from tests.ui.test_v0775_background_reloads import _QueueReads, _settle, _window

from beatneat.messages import load_catalog, using_catalog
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


def test_only_saved_results_open_even_if_a_song_is_named_research_pending(
    qtbot: QtBot, tmp_path: Path
) -> None:
    with using_catalog(load_catalog("fr")):
        page = ResearchPage(lambda: [])
        qtbot.addWidget(page)
        opened: list[str] = []
        page.proposal_requested.connect(opened.append)
        path = tmp_path / "synthetic.mp3"
        page.set_pending_tracks((path,))
        title = page.results_model.item(0, 1)
        pending = title.text()
        title.setText("Un autre titre")
        page.refresh_job()
        page._open_selected_proposal()
        assert opened == []
        assert not page.open_proposal_button.isEnabled()
        assert pending == "Recherche en attente"

        for name in ("Research pending", pending):
            page.set_results(
                ((str(path), name, "Artist", "Album", "2026", "95%", "", "Source", "Detail"),)
            )
            assert page.results_model.item(0, 1).text() == name
            assert page.open_proposal_button.isEnabled()
            page.open_proposal_button.click()
            assert opened == [str(path)]
            opened.clear()
            page.set_pending_tracks((path,))
            assert not page.open_proposal_button.isEnabled()


def test_research_headings_and_details_keep_provider_words(qtbot: QtBot, tmp_path: Path) -> None:
    with using_catalog(load_catalog("fr")):
        page = ResearchPage(lambda: [])
        qtbot.addWidget(page)
        path = tmp_path / "Artist.mp3"
        page.set_pending_tracks((path,))
        assert page.results_model.horizontalHeaderItem(1).text() == "Titre proposé"
        assert page.results_model.item(0, 6).text() == "En attente"
        assert page.results_model.item(0, 0).text() == "Artist.mp3"
        page.set_results(
            (
                (
                    str(path),
                    "Pending",
                    "Artist",
                    "Album",
                    "2026",
                    "95%",
                    "Cover art",
                    "Verified",
                    "Evidence",
                ),
            )
        )
        assert page.detail_artwork.text() == "Cover art"
        assert page.results_model.item(0, 1).text() == "Pending"
        assert "Confiance 95% · Durée Voir les indices" in page.detail_evidence.text()
        assert page.detail_evidence.text().endswith("Evidence")
        page.set_results(())
        assert page.detail_title.text() == "Aucune proposition actuelle"
