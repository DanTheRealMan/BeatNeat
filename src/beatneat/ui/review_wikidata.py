"""The selected Review proposal's optional Wikidata release evidence."""

from __future__ import annotations

from html import escape
from threading import Event
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, Slot

from beatneat.application.release_corroboration import (
    READ_ONLY_REASON,
    review_release_corroboration,
)
from beatneat.ui.navigation_map import Workspace
from beatneat.ui.service_task import Progress, TaskRunner

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow
    from beatneat.ui.review_why_panel import ReviewWhyPanel


class ReviewWikidataController(QObject):
    def __init__(self, window: MainWindow, panel: ReviewWhyPanel) -> None:
        super().__init__(panel)
        self._window = window
        self._panel = panel
        self._candidate_id: str | None = None
        self._cancel: Event | None = None
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._finished)
        self._runner.failed.connect(self._failed)
        self._runner.busy_changed.connect(self._refresh)
        panel.wikidata_release_lookup.clicked.connect(self._lookup)
        window.workspace_stack.currentChanged.connect(self._workspace_changed)

    def set_selection(self, candidate_id: str | None) -> None:
        if self._candidate_id != candidate_id:
            self._candidate_id = candidate_id
            self._discard_result()
        self._refresh()

    def _discard_result(self) -> None:
        if self._cancel is not None:
            self._cancel.set()
            self._cancel = None
        self._runner.discard()
        self._show("")

    @Slot(int)
    def _workspace_changed(self, index: int) -> None:
        if index != Workspace.REVIEW:
            self._discard_result()
        self._refresh()

    def _eligible(self) -> bool:
        window = self._window
        settings = window._user_settings
        return (
            self._candidate_id is not None
            and window.workspace_stack.currentIndex() == Workspace.REVIEW
            and settings.online_lookup_enabled
            and settings.wikidata_release_corroboration_enabled
            and not window._safe_mode
        )

    def _available(self) -> bool:
        return self._eligible() and self._window.database_writer_state == "ready"

    @Slot()
    def _refresh(self) -> None:
        eligible = self._eligible()
        available = eligible and self._window.database_writer_state == "ready"
        self._panel.wikidata_release_actions.setVisible(eligible)
        self._panel.wikidata_release_lookup.setEnabled(available and not self._runner.busy)
        if eligible and not available:
            self._show(READ_ONLY_REASON)
        elif self._panel.wikidata_release_status.text() == READ_ONLY_REASON:
            self._show("")

    def _show(self, text: str) -> None:
        label = self._panel.wikidata_release_status
        label.setText(text)
        label.setVisible(bool(text))

    @Slot()
    def _lookup(self) -> None:
        candidate_id = self._candidate_id
        if not self._available() or candidate_id is None or self._runner.busy:
            return
        factory = self._window._session_factory
        settings = self._window._user_settings
        cancelled = Event()
        self._cancel = cancelled
        self._show("Checking Wikidata…")

        def work(_progress: Progress) -> object:
            return review_release_corroboration(
                factory, settings, candidate_id, is_cancelled=cancelled.is_set
            )

        self._runner.start("Wikidata release evidence", work)

    @Slot(str, object)
    def _finished(self, _phase: str, response: object) -> None:
        self._cancel = None
        if not self._available() or not isinstance(response, dict):
            return
        match response["status"]:
            case "matched":
                title, artist = escape(response["title"]), escape(response["artist"])
                statement_url = escape(response["statement_url"], quote=True)
                urls = response["source_urls"]
                sources = [
                    f'<a href="{escape(url, quote=True)}">Cited source'
                    f"{' ' + str(number) if len(urls) > 1 else ''}</a>"
                    for number, url in enumerate(urls, 1)
                ]
                self._show(
                    f"Wikidata lists {title} by {artist} (CC0). "
                    "This track's place on the release remains unverified.<br>"
                    f'<a href="{statement_url}">Wikidata statement</a>'
                    f" · {' · '.join(sources)}"
                )
            case "no_match":
                self._show("Wikidata returned no exact, sourced release match.")
            case "unavailable":
                self._show("Wikidata could not complete the check. Try again later.")
            case _:
                self._show("This proposal no longer needs a Wikidata release check.")

    @Slot(str, str)
    def _failed(self, _phase: str, _message: str) -> None:
        self._finished(_phase, {"status": "unavailable"})
