"""Wikidata evidence is requested explicitly and belongs to the shown proposal."""

from pathlib import Path
from typing import Any

from tests.ui.test_v08xw_review_why_panel import _library

from beatneat.config import UserSettings
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace


def test_review_requests_and_clears_linked_evidence(
    qtbot: Any, monkeypatch: Any, tmp_path: Path
) -> None:
    from beatneat.ui import review_wikidata

    calls: list[str] = []

    def corroborate(_factory, _settings, candidate_id, *, is_cancelled):
        calls.append(candidate_id)
        assert not is_cancelled()
        return {
            "status": "matched",
            "title": "A <B> Record",
            "artist": "An Example Band",
            "statement_url": "https://www.wikidata.org/wiki/Q100#Q100$reference",
            "source_urls": ["https://example.org/catalog"],
        }

    monkeypatch.setattr(review_wikidata, "review_release_corroboration", corroborate)
    window = MainWindow(_library(tmp_path), user_settings=UserSettings(online_lookup_enabled=True))
    qtbot.addWidget(window)
    window.show()
    window.navigation.setCurrentRow(Workspace.REVIEW)
    page = window.review_page
    panel = page.review_why_panel
    panel.heading_row.click()
    page.review_table.selectRow(0)
    assert not calls
    assert panel.wikidata_release_lookup.isVisible()
    panel.wikidata_release_lookup.click()
    qtbot.waitUntil(lambda: "https://example.org/catalog" in panel.wikidata_release_status.text())
    result = panel.wikidata_release_status.text()
    assert "Wikidata lists A &lt;B&gt; Record by An Example Band (CC0)." in result
    assert "This track's place on the release remains unverified." in result
    assert "Wikidata statement" in result
    assert "Cited source" in result
    assert len(calls) == 1
    page.review_table.clearSelection()
    assert not panel.wikidata_release_lookup.isVisible()
    assert not panel.wikidata_release_status.text()


def test_read_only_review_explains_why_the_lookup_is_disabled(
    qtbot: Any, monkeypatch: Any, tmp_path: Path
) -> None:
    monkeypatch.setattr(MainWindow, "database_writer_state", property(lambda _: "read_only"))
    window = MainWindow(_library(tmp_path), user_settings=UserSettings(online_lookup_enabled=True))
    qtbot.addWidget(window)
    window.show()
    window.navigation.setCurrentRow(Workspace.REVIEW)
    page = window.review_page
    panel = page.review_why_panel
    panel.heading_row.click()
    page.review_table.selectRow(0)

    assert panel.wikidata_release_lookup.isVisible()
    assert not panel.wikidata_release_lookup.isEnabled()
    assert "Use the window with write access" in panel.wikidata_release_status.text()
