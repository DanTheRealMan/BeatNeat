"""Saved artist exceptions and journal alongside the rules. This panel only reads."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from PySide6.QtWidgets import QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

from beatneat.ui import messages_tools_tags as words
from beatneat.ui.review_messages import TOOLS_HUB_OPEN_TOOL
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.tool_words import tool_name
from beatneat.ui.window_text import local_time_text
from beatneat.ui.wrapping_row import WrappingRowLayout


def _when(item: dict[str, Any]) -> str:
    return local_time_text(datetime.fromisoformat(str(item["updated_at"])))


class ArtistChoices(QWidget):
    def __init__(self) -> None:
        super().__init__()
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        self.button = QPushButton(words.SPELLING_LIST())
        self.button.setObjectName("artistSpellingHistory")
        self.button.setProperty("kind", "quiet")
        self.button.clicked.connect(self.read)
        self.open_tool = QPushButton(
            TOOLS_HUB_OPEN_TOOL(name=tool_name("artist_names", "Artist names"))
        )
        self.open_tool.setObjectName("artistNamesToolLink")
        self.open_tool.setProperty("kind", "quiet")
        self.open_tool.setProperty("actionIcon", "none")
        self.open_tool.clicked.connect(self._open_tool)
        links = QWidget(self)
        links.setProperty("settingsTransparent", True)
        line = WrappingRowLayout(links)
        line.setContentsMargins(0, 0, 0, 0)
        line.addWidget(self.button)
        line.addWidget(self.open_tool)
        column.addWidget(links)
        self.listing = QPlainTextEdit()
        self.listing.setReadOnly(True)
        self.listing.setAccessibleName(self.button.text())
        self.listing.hide()
        column.addWidget(self.listing)
        self.worker = TaskRunner(self)
        self.worker.succeeded.connect(self._show)
        self.worker.failed.connect(lambda _phase, why: self._show_text(why))
        self.worker.busy_changed.connect(self.button.setDisabled)

    def read(self) -> None:
        factory = getattr(self.window(), "_create_ui_automation_service", None)
        if factory is None:
            return

        def work(_progress: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
            service = factory()
            return (
                service.artist_name_overrides()["items"],
                service.artist_name_journal(limit=50)["items"],
            )

        if self.worker.start("spelling", work):
            self.listing.clear()

    def _show(self, _phase: str, found: tuple[list[dict[str, Any]], list[dict[str, Any]]]) -> None:
        choices, recent = found
        lines = [words.SPELLING_WINS(), "", words.SPELLING_COUNT(n=len(choices))]
        for item in choices:
            parts = (str(item["canonical"]), _when(item), str(item.get("note") or ""))
            lines.append(" · ".join(part for part in parts if part))
        if recent:
            lines += ["", words.SPELLING_RECENT()]
            for item in recent:
                subject, message = str(item["subject"]), str(item["message"])
                # Most entries name the artist themselves.
                said = message if subject in message else f"{subject} · {message}"
                lines.append(f"{_when(item)} · {said}")
        self._show_text("\n".join(lines))

    def _open_tool(self) -> None:
        wiring = getattr(self.window(), "tools_wiring", None)
        if wiring is not None:
            wiring.open_tool("artist_names")

    def _show_text(self, text: str) -> None:
        self.listing.setPlainText(text)
        self.listing.show()
        self.listing.setFocus()
