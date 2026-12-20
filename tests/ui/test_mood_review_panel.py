from __future__ import annotations

from pathlib import Path
from threading import get_ident
from typing import Any, cast

from tests.ui.test_v08xw_review_why_panel import _library

from beatneat.automation.service import AutomationService
from beatneat.config import UserSettings
from beatneat.ui import mood_review_panel
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace


def test_review_shows_independent_confidence_choices_and_uses_local_actions(
    qtbot, tmp_path: Path, monkeypatch
) -> None:
    source = tmp_path / "Synthetic.mp3"
    calls = []
    gui = get_ident()
    item = {
        "track_id": 7,
        "title": "Harbour Rain",
        "artist": "Wide Sky",
        "path": str(source),
        "source_sha256": "a" * 64,
        "review_id": "b" * 32,
        "reading": {
            "energy": {"raw": 0.3, "band": "High", "confidence": 0.941},
            "valence": {"raw": 0.05, "band": None, "confidence": 0.618},
            "mood": "Upbeat",
        },
        "confirmed_energy": None,
        "confirmed_valence": None,
    }

    class Service:
        def invoke(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]:
            assert get_ident() != gui
            calls.append((operation, arguments))
            if operation == "review.mood.confirm":
                item["confirmed_valence"] = arguments["valence"]
                item["review_id"] = "c" * 32
                return item.copy()
            return {
                "items": [item.copy()],
                "next_after": None,
                "low_confidence_enabled": True,
            }

    monkeypatch.setattr(mood_review_panel, "mood_addon_available", lambda: True)
    watched: list[Path] = []
    previews = []
    panel = mood_review_panel.MoodReviewPanel(
        lambda: cast(AutomationService, Service()),
        watched.append,
        lambda path, digest: previews.append((path, digest)),
    )
    qtbot.addWidget(panel)
    panel.show()
    panel.show_queue(low_confidence_enabled=True)
    qtbot.waitUntil(lambda: panel.tracks.rowCount() == 1 and panel.play.isEnabled())
    assert panel.tracks.isSortingEnabled()
    assert [panel.tracks.horizontalHeaderItem(i).text() for i in range(6)] == [
        "Title",
        "Artist",
        "Energy",
        "Valence",
        "Mood",
        "State",
    ]
    assert panel.tracks.item(0, 0).text() == "Harbour Rain"
    assert panel.tracks.item(0, 1).text() == "Wide Sky"
    assert panel.energy.measured.text() == "High"
    assert panel.valence.measured.text() == "Unknown"
    assert panel.energy.confidence.value() == 94
    assert panel.valence.confidence.value() == 61
    assert panel.low_confidence.isVisible()
    assert panel.low_confidence.text() == "Mood to confirm"
    assert not panel.low_confidence.isChecked()
    panel.low_confidence.click()
    qtbot.waitUntil(panel.play.isEnabled)
    assert calls[-1][1]["low_confidence"] is True

    panel.valence.buttons["Negative"].click()
    qtbot.waitUntil(lambda: panel.status.text() == "Confirmed Valence as Negative.")
    assert (
        "review.mood.confirm",
        {
            "track_id": 7,
            "review_id": "b" * 32,
            "valence": "Negative",
        },
    ) in calls
    assert panel.valence.confirmed.text() == "Negative"
    assert panel.energy.confirmed.text() == "Unknown"
    panel.play.click()
    panel.preview.click()
    assert watched == [source]
    assert previews == [(source, "a" * 64)]


def test_mood_filter_uses_the_existing_review_list_proposal_and_why(
    qtbot, tmp_path: Path, monkeypatch
) -> None:
    factory = _library(tmp_path)
    window = MainWindow(
        factory,
        user_settings=UserSettings(
            mood_review_low_confidence=True, review_why_pane_start="expanded"
        ),
        defer_startup_work=True,
    )
    qtbot.addWidget(window)
    page = window.review_page
    workspace = window.review_workspace
    track = {
        "track_id": 3,
        "path": str(tmp_path / "Synthetic.mp3"),
        "title": "Blue Oak",
        "artist": "Wide Sky",
        "source_sha256": "f" * 64,
        "review_id": "a" * 32,
        "reading": {
            "energy": {"raw": 0.3, "band": "High", "confidence": 0.971},
            "valence": {"raw": 0.06, "band": None, "confidence": 0.721},
            "mood": "Upbeat",
            "mood_confidence": 0.88,
        },
        "confirmed_energy": "High",
        "confirmed_valence": None,
    }

    class Service:
        def invoke(self, _operation, _arguments):
            return {"items": [track], "next_after": None, "low_confidence_enabled": True}

    monkeypatch.setattr(page.mood_review_panel, "_service", lambda: Service())
    window.resize(1366, 768)
    window.show()
    window.navigation.setCurrentRow(Workspace.REVIEW)
    assert all(
        page.review_queue_tabs.tabText(i) != "Mood" for i in range(page.review_queue_tabs.count())
    )
    page.review_mood_filter.click()
    qtbot.waitUntil(lambda: page.mood_review_panel.play.isEnabled())
    assert workspace.metadata_proposal.isHidden()
    assert workspace.apply_panel.isHidden()
    assert not page.review_table.isVisible()
    assert page.mood_review_panel.tracks.isVisible()
    assert page.mood_review_panel.card.parent() is workspace.proposal_content
    assert page.mood_review_panel.card.isVisible()
    assert workspace.why_panel.mood_evidence.isVisible()
    assert workspace.why_panel.metadata_actions.isHidden()
    assert workspace.why_panel.mood_evidence.text().splitlines() == [
        "Energy · CLAP · High · 97% confidence",
        "Valence · emoMusic · Unknown · 72% confidence",
    ]
    assert not window.review_keyboard.trigger("approve")
    window.review_queue_controller.open_source_proposal(
        str(tmp_path / "Music" / "Cal Brennan - Velvet Road.mp3")
    )
    assert not page.review_mood_filter.isChecked()
    assert workspace.metadata_proposal.isVisible()
    assert workspace.apply_panel.isVisible()
    assert page.review_table.isVisible()
    assert workspace.why_panel.mood_evidence.isHidden()
    assert workspace.why_panel.metadata_actions.isVisible()
    window.close()


def test_mood_review_keeps_cursor_pages_and_the_chosen_size(qtbot, tmp_path: Path) -> None:
    from PySide6.QtWidgets import QComboBox, QLabel, QToolButton

    from beatneat.db.engine import create_database, create_session_factory

    factory = create_session_factory(create_database(tmp_path / "inventory.sqlite3"))
    calls = []
    total = 52

    class Service:
        def invoke(self, operation, arguments):
            assert operation == "review.mood.list"
            calls.append(arguments.copy())
            after, limit = arguments["after"], arguments["limit"]
            items = [
                {
                    "track_id": index,
                    "path": str(tmp_path / f"Song {index:03}.flac"),
                    "title": f"Song {index:03}",
                    "source_sha256": "a" * 64,
                    "reading": {"energy": {}, "valence": {}},
                    "confirmed_energy": None,
                    "confirmed_valence": None,
                }
                for index in range(after + 1, min(after + limit, total) + 1)
            ]
            return {
                "items": items,
                "next_after": after + limit if after + limit < total else None,
                "low_confidence_enabled": False,
            }

    def build():
        panel = mood_review_panel.MoodReviewPanel(
            Service, lambda _: None, lambda _, __: None, session_factory=factory
        )
        qtbot.addWidget(panel)
        panel.show()
        panel.reload()
        return panel

    panel = build()
    qtbot.waitUntil(lambda: panel.tracks.rowCount() == 50)
    picker = panel.pager.findChild(QComboBox)
    status = panel.pager.findChild(QLabel, "pageControlsStatus")
    picker.setCurrentIndex(picker.findData(25))
    qtbot.waitUntil(lambda: panel.tracks.rowCount() == 25)
    assert status.text() == "Page 1"
    last = panel.pager.findChild(QToolButton, "pageControlsLast")
    first = panel.pager.findChild(QToolButton, "pageControlsFirst")
    next_page = panel.pager.findChild(QToolButton, "pageControlsNext")
    assert not last.isEnabled()
    next_page.click()
    qtbot.waitUntil(lambda: status.text() == "Page 2" and next_page.isEnabled())
    next_page.click()
    qtbot.waitUntil(lambda: status.text() == "Page 3 of 3")
    assert calls[-1]["after"] == 50
    first.click()
    qtbot.waitUntil(last.isEnabled)
    last.click()
    qtbot.waitUntil(lambda: panel.tracks.rowCount() == 2)
    assert calls[-1]["after"] == 50
    panel.close()
    reopened = build()
    qtbot.waitUntil(lambda: reopened.tracks.rowCount() == 25)
    assert calls[-1]["limit"] == 25
    total = 252
    picker = reopened.pager.findChild(QComboBox)
    picker.setCurrentIndex(picker.findData(250))
    qtbot.waitUntil(lambda: reopened.tracks.rowCount() == 250)
    assert [call["limit"] for call in calls[-3:]] == [100, 100, 50]
