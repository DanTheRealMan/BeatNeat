"""The selected proposal's opt-in, one-time Gemini research in Review."""

from __future__ import annotations

from pathlib import Path
from threading import Event
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, QUrl, Slot
from PySide6.QtGui import QDesktopServices

from beatneat.application.ai_evidence import AiEvidenceUnavailable
from beatneat.application.gemini_grounded_research import request_grounded_result
from beatneat.application.gemini_result_page import OneTimeGeminiPage
from beatneat.domain.assistant import AssistantError
from beatneat.domain.gemini_grounding import GroundedResult
from beatneat.ui import messages_pages as words
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.service_task import Progress, TaskRunner

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.review_why_panel import ReviewWhyPanel


class ReviewGeminiController(QObject):
    def __init__(self, window: MainWindow, panel: ReviewWhyPanel) -> None:
        super().__init__(panel)
        self._window = window
        self._panel = panel
        self._selection: tuple[str, str] | None = None
        self._result: GroundedResult | None = None
        self._page: OneTimeGeminiPage | None = None
        self._cancel: Event | None = None
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._finished)
        self._runner.failed.connect(self._failed)
        self._runner.busy_changed.connect(self._refresh)
        panel.gemini_ask.clicked.connect(self._ask)
        panel.gemini_view.clicked.connect(self._view)
        window.workspace_stack.currentChanged.connect(self._workspace_changed)

    def set_selection(self, path: str | None, candidate_id: str | None = None) -> None:
        selection = (path, candidate_id) if path and candidate_id else None
        if self._selection != selection:
            self._selection = selection
            self._discard_result()
        self._refresh()

    def _discard_result(self) -> None:
        if self._cancel is not None:
            self._cancel.set()
            self._cancel = None
        self._runner.discard()
        self._result = None
        if self._page is not None:
            self._page.close()
            self._page = None
        self._panel.gemini_status.clear()

    def shutdown(self) -> None:
        self.set_selection(None)

    @Slot(int)
    def _workspace_changed(self, index: int) -> None:
        if index != Workspace.REVIEW:
            self._discard_result()
        self._refresh()

    def _available(self) -> bool:
        window = self._window
        return (
            self._selection is not None
            and window.workspace_stack.currentIndex() == Workspace.REVIEW
            and window._user_settings.ai_research_report_provider == "gemini"
            and not window._safe_mode
            and window.database_writer_state == "ready"
        )

    @Slot()
    def _refresh(self) -> None:
        available = self._available()
        panel = self._panel
        panel.gemini_actions.setVisible(available)
        panel.gemini_ask.setEnabled(available and not self._runner.busy)
        panel.gemini_view.setEnabled(available and self._result is not None)

    @Slot()
    def _ask(self) -> None:
        if not self._available() or self._selection is None or self._runner.busy:
            return
        self._discard_result()
        self._refresh()
        factory = self._window._session_factory
        settings = self._window._user_settings
        path = Path(self._selection[0])
        cancelled = Event()
        self._cancel = cancelled
        self._panel.gemini_status.setText("Asking Gemini with Google Search…")

        def work(_progress: Progress) -> GroundedResult | str | None:
            try:
                return request_grounded_result(
                    factory, settings, path, is_cancelled=cancelled.is_set
                )
            except AiEvidenceUnavailable as exc:
                return str(exc)
            except AssistantError as exc:
                if exc.kind == "no_key":
                    return "Store the Gemini key in Settings > AI providers > Assistant."
                return "Gemini could not complete the request."

        self._runner.start("Gemini research", work)

    @Slot(str, object)
    def _finished(self, _phase: str, response: object) -> None:
        self._cancel = None
        if not self._available():
            return
        if isinstance(response, GroundedResult):
            self._result = response
            message = "Ready to view once in your browser."
        elif isinstance(response, str):
            message = response.replace(words.PAID_REFUSAL.text, words.PAID_REFUSAL())
        else:
            message = "Gemini did not return an answer with sources and Google Search Suggestions."
        self._panel.gemini_status.setText(message)
        self._refresh()

    @Slot(str, str)
    def _failed(self, _phase: str, _message: str) -> None:
        self._finished(_phase, "Gemini could not complete the request.")

    @Slot()
    def _view(self) -> None:
        result, self._result = self._result, None
        self._refresh()
        if result is None or not self._available():
            return
        try:
            self._page = OneTimeGeminiPage(result)
        except (OSError, RuntimeError, ValueError):
            self._panel.gemini_status.setText("The one-time Gemini page could not be opened.")
            return
        if QDesktopServices.openUrl(QUrl(self._page.url)):
            self._panel.gemini_status.setText("Opened the one-time Gemini page in your browser.")
        else:
            self._page.close()
            self._page = None
            self._panel.gemini_status.setText(
                "The browser could not open the one-time Gemini page."
            )
