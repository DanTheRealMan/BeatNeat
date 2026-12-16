"""Review opens a Gemini result only from its dedicated View action."""

from pathlib import Path
from typing import Any

from tests.ui.test_v08xw_review_why_panel import _library
from tests.unit.application.test_gemini_result_page import SUGGESTIONS

from beatneat.config import UserSettings
from beatneat.domain.gemini_grounding import GroundedResult
from beatneat.ui import review_gemini
from beatneat.ui.main_window import MainWindow
from beatneat.ui.navigation_map import Workspace


def test_result_requires_view_and_is_cleared_when_review_moves_on(
    qtbot: Any, monkeypatch: Any, tmp_path: Path
) -> None:
    factory = _library(tmp_path)
    settings = UserSettings(ai_research_report_provider="gemini")
    answered = GroundedResult("Answer", (("Example", "https://example.org"),), SUGGESTIONS)
    monkeypatch.setattr(review_gemini, "request_grounded_result", lambda *args, **kwargs: answered)
    opened: list[str] = []
    monkeypatch.setattr(
        review_gemini.QDesktopServices, "openUrl", lambda url: opened.append(url.toString()) or True
    )
    window = MainWindow(factory, user_settings=settings)
    qtbot.addWidget(window)
    window.show()
    window.navigation.setCurrentRow(Workspace.REVIEW)
    page = window.review_page
    panel = page.review_why_panel
    panel.heading_row.click()
    page.review_table.selectRow(0)

    assert panel.gemini_ask.isVisible() and not panel.gemini_view.isEnabled()
    panel.gemini_ask.click()
    qtbot.waitUntil(panel.gemini_view.isEnabled)
    assert not opened
    page.review_table.clearSelection()
    assert not panel.gemini_view.isEnabled() and not opened
    page.review_table.selectRow(0)
    panel.gemini_ask.click()
    qtbot.waitUntil(panel.gemini_view.isEnabled)
    panel.gemini_view.click()
    assert len(opened) == 1 and opened[0].startswith("http://127.0.0.1:")
    assert not panel.gemini_view.isEnabled()
    panel.gemini_ask.click()
    qtbot.waitUntil(panel.gemini_view.isEnabled)
    window.navigation.setCurrentRow(Workspace.HOME)
    window.navigation.setCurrentRow(Workspace.REVIEW)
    assert not panel.gemini_view.isEnabled() and len(opened) == 1
