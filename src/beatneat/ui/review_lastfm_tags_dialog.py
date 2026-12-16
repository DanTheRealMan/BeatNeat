"""Inspect explicitly requested Last.fm genre evidence for the selected Review track."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Protocol

from PySide6.QtCore import Qt, QUrl, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.providers import lastfm_credit
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.window_text import safe_status_error

_OPERATION = "library.genres.lastfm.review"


class _Service(Protocol):
    def invoke(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]: ...


class ReviewLastFmTagsDialog(QDialog):
    """Display attributed community tags with local genre matches and no write controls."""

    def __init__(
        self,
        service_factory: Callable[[], _Service],
        path: Path,
        *,
        selection_is_current: Callable[[], bool],
        parent: QWidget,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("reviewLastfmTagsDialog")
        self.setWindowTitle("Last.fm genre evidence")
        self.setAccessibleName("Last.fm genre evidence for the selected track")
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.resize(590, 420)
        self._service_factory = service_factory
        self._path = path
        self._selection_is_current = selection_is_current
        self._source_url: str | None = None
        self._closed = False
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._show_result)
        self._runner.failed.connect(self._show_failure)
        self._runner.busy_changed.connect(self._refresh_controls)

        layout = QVBoxLayout(self)
        self._status = QLabel("Choose whether to look up the album or the track artist.")
        self._status.setTextFormat(Qt.TextFormat.PlainText)
        self._status.setWordWrap(True)
        self._status.setAccessibleName("Last.fm lookup status")
        layout.addWidget(self._status)
        self._results = QPlainTextEdit()
        self._results.setObjectName("lastfmGenreEvidence")
        self._results.setAccessibleName("Last.fm tags and matching MusicBrainz genres")
        self._results.setReadOnly(True)
        layout.addWidget(self._results, 1)
        links = QHBoxLayout()
        self._attribution = QPushButton(lastfm_credit.ATTRIBUTION)
        self._attribution.clicked.connect(self._open_attribution)
        links.addWidget(self._attribution)
        self._source = QPushButton(lastfm_credit.CREDIT)
        self._source.clicked.connect(self._open_source)
        links.addWidget(self._source)
        links.addStretch(1)
        layout.addLayout(links)

        controls = QHBoxLayout()
        self._album = QPushButton("Look up album")
        self._album.setObjectName("lookupLastfmAlbumButton")
        self._album.clicked.connect(lambda: self._lookup("album"))
        controls.addWidget(self._album)
        self._artist = QPushButton("Look up artist")
        self._artist.setObjectName("lookupLastfmArtistButton")
        self._artist.clicked.connect(lambda: self._lookup("artist"))
        controls.addWidget(self._artist)
        controls.addStretch(1)
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        controls.addWidget(close)
        layout.addLayout(controls)
        for button in (self._attribution, self._source, self._album, self._artist, close):
            button.setMinimumHeight(24)
            button.setAutoDefault(False)
        self._refresh_controls()
        self._album.setFocus()

    @Slot(bool)
    def _refresh_controls(self, busy: bool = False) -> None:
        if self._closed:
            if not busy:
                self.deleteLater()
            return
        self._album.setEnabled(not busy)
        self._artist.setEnabled(not busy)
        self._attribution.setVisible(self._source_url is not None)
        self._source.setVisible(self._source_url is not None)

    def _current(self) -> bool:
        if self._closed:
            return False
        if self._selection_is_current():
            return True
        self._results.clear()
        self._source_url = None
        self._refresh_controls(self._runner.busy)
        self._status.setText("The Review selection changed. Open Last.fm for the new track.")
        return False

    def _lookup(self, scope: str) -> None:
        if not self._current() or self._runner.busy:
            return
        self._source_url = None
        self._results.clear()
        arguments = {"path": str(self._path), "scope": scope}
        factory = self._service_factory

        def work(_progress: Progress) -> dict[str, Any]:
            return factory().invoke(_OPERATION, arguments)

        if self._runner.start(scope, work):
            self._status.setText(f"Looking up Last.fm {scope} tags…")

    @Slot(str, object)
    def _show_result(self, scope: str, result: object) -> None:
        if not self._current():
            return
        if (
            not isinstance(result, Mapping)
            or result.get("path") != str(self._path)
            or result.get("scope") != scope
        ):
            self._status.setText("Last.fm returned evidence for a different selection.")
            return
        source = result.get("source_url")
        tags = result.get("tags")
        if (
            not isinstance(source, str)
            or not isinstance(tags, list)
            or source != lastfm_credit.catalog_link(source)
        ):
            self._status.setText("Last.fm returned no source link for this evidence.")
            return
        self._source_url = source
        lines = []
        for row in tags:
            if not isinstance(row, Mapping) or not isinstance(name := row.get("name"), str):
                continue
            count = row.get("weighted_count")
            heading = f"{name} ({count}/100 tag weight)" if type(count) is int else name
            genre = row.get("genre")
            explanation = (
                f"MusicBrainz genre: {genre}" if isinstance(genre, str) else row.get("note")
            )
            lines.append(f"{heading}\n{explanation}" if isinstance(explanation, str) else heading)
        self._results.setPlainText("\n\n".join(lines))
        self._status.setText(
            f"Last.fm community tags for the {scope}."
            if lines
            else "No tags found for this lookup."
        )
        self._refresh_controls()

    @Slot(str, str)
    def _show_failure(self, _scope: str, message: str) -> None:
        if self._current():
            self._status.setText(safe_status_error(message))

    @Slot()
    def _open_attribution(self) -> None:
        if self._source_url is not None and self._current():
            QDesktopServices.openUrl(QUrl(lastfm_credit.HOME))

    @Slot()
    def _open_source(self) -> None:
        if self._source_url is not None and self._current():
            QDesktopServices.openUrl(QUrl(self._source_url))

    def done(self, result: int) -> None:
        self._closed = True
        self._runner.discard()
        self._results.clear()
        self._source_url = None
        super().done(result)
        self._refresh_controls(self._runner.busy)
