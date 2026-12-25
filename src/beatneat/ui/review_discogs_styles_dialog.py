"""Inspect exact-release Discogs styles and preview one genre edit from Review."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from html import escape
from pathlib import Path
from typing import Any, Protocol

from PySide6.QtCore import Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from beatneat.ui import review_messages as words
from beatneat.ui.service_task import Progress, TaskRunner
from beatneat.ui.window_text import safe_status_error
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec, confirm_write

_LOOKUP = "library.genres.styles.review"
_PREVIEW = "library.genres.repair.preview"
_EXECUTE = "library.genres.repair.execute"
_RELEASE_LINK = re.compile(r"https://www[.]discogs[.]com/release/[1-9][0-9]{0,17}")
_MAX_EVIDENCE_MS = 6 * 60 * 60 * 1000


class _Service(Protocol):
    def invoke(self, operation: str, arguments: dict[str, Any]) -> dict[str, Any]: ...


def _label(text: str, accessible_name: str) -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setAccessibleName(accessible_name)
    return label


def _message(document: Mapping[str, Any], fallback: str) -> str:
    message = document.get("message")
    return safe_status_error(message) if isinstance(message, str) and message.strip() else fallback


class ReviewDiscogsStylesDialog(QDialog):
    """A visible, single-track lookup with separate confirmation for an eligible genre."""

    wrote = Signal()

    def __init__(
        self,
        service_factory: Callable[[], _Service],
        path: Path,
        *,
        offers_enabled: bool = True,
        selection_is_current: Callable[[], bool] = lambda: True,
        write_blocker: Callable[[], str | None] = lambda: None,
        open_activity: Callable[[str], None] = lambda _receipt: None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("reviewDiscogsStylesDialog")
        self.setAccessibleName("Discogs styles for the selected Review track")
        self.setWindowTitle("Discogs styles")
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.resize(600, 440)
        self._service_factory = service_factory
        self._path = path
        self._offers_enabled = offers_enabled
        self._selection_is_current = selection_is_current
        self._write_blocker = write_blocker
        self._open_activity = open_activity
        self._closed = self._stale = self._confirming = self._written = False
        self._genre: str | None = None
        self._release_url: str | None = None
        self._receipt: str | None = None
        self._add_buttons: list[QPushButton] = []
        self._expiry = QTimer(self)
        self._expiry.setSingleShot(True)
        self._expiry.setTimerType(Qt.TimerType.PreciseTimer)
        self._expiry.timeout.connect(self._expire_styles)

        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._on_result)
        self._runner.failed.connect(self._on_failed)
        self._runner.busy_changed.connect(self._refresh_controls)

        layout = QVBoxLayout(self)
        layout.addWidget(_label(str(path), "Track path"))

        contents = QWidget()
        self._rows = QVBoxLayout(contents)
        self._rows.setContentsMargins(0, 0, 0, 0)
        self._rows.setAlignment(Qt.AlignmentFlag.AlignTop)
        styles = QScrollArea()
        styles.setWidgetResizable(True)
        styles.setWidget(contents)
        styles.setAccessibleName("Discogs styles for this release")
        layout.addWidget(styles, 1)

        self.status = _label(
            "Look up styles for this track's linked Discogs release."
            if offers_enabled
            else (
                "Discogs genre offers are off. Turn on Offer genres from Discogs styles "
                "in Settings > Tags and names > Genres."
            ),
            "Discogs styles status",
        )
        self.status.setObjectName("discogsStylesStatus")
        layout.addWidget(self.status)
        controls = QHBoxLayout()
        layout.addLayout(controls)
        self.lookup = QPushButton("Look up styles")
        self.lookup.setObjectName("lookupDiscogsStylesButton")
        self.lookup.clicked.connect(self._lookup)
        controls.addWidget(self.lookup)
        controls.addStretch(1)
        self.activity = QPushButton(words.ACTIVITY_AND_UNDO().replace("&", "&&"))
        self.activity.setAccessibleName("Open this genre write in Activity and Undo")
        self.activity.clicked.connect(self._show_activity)
        self.activity.hide()
        controls.addWidget(self.activity)
        self._close_button = QPushButton("Close")
        self._close_button.clicked.connect(self.reject)
        controls.addWidget(self._close_button)
        for button in (self.lookup, self.activity, self._close_button):
            button.setAutoDefault(False)
            button.setMinimumHeight(24)
        self._refresh_controls()
        (self.lookup if offers_enabled else self._close_button).setFocus()

    @Slot(bool)
    def _refresh_controls(self, _busy: bool = False) -> None:
        if self._closed:
            if not self._runner.busy:
                self.deleteLater()
            return
        ready = self._offers_enabled and not (
            self._runner.busy or self._confirming or self._stale or self._written
        )
        self.lookup.setEnabled(ready)
        for button in self._add_buttons:
            button.setEnabled(ready)
        self.activity.setEnabled(not self._runner.busy and self._receipt is not None)
        self._close_button.setEnabled(self._runner.phase != _EXECUTE)

    def _current(self) -> bool:
        if self._closed or not self.isVisible():
            return False
        if self._stale or not self._selection_is_current():
            self._stale = True
            self.status.setText(
                "The Review selection changed. Open Discogs styles for the new track."
            )
            self._refresh_controls()
            return False
        return True

    def _start(self, operation: str, arguments: dict[str, Any], message: str) -> bool:
        service_factory = self._service_factory

        def work(_progress: Progress) -> dict[str, Any]:
            return service_factory().invoke(operation, arguments)

        if not self._runner.start(operation, work):
            return False
        self.status.setText(message)
        return True

    @Slot()
    def _lookup(self) -> None:
        if (
            self._offers_enabled
            and self._current()
            and self._start(_LOOKUP, {"path": str(self._path)}, "Looking up Discogs styles…")
        ):
            self._clear_styles()

    def _clear_styles(self) -> None:
        self._expiry.stop()
        self._release_url = None
        self._add_buttons.clear()
        while self._rows.count():
            item = self._rows.takeAt(0)
            if item is None:
                break
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()

    @Slot()
    def _expire_styles(self) -> None:
        self._clear_styles()
        if self._runner.phase == _PREVIEW:
            self._runner.discard()
        if self._runner.phase != _EXECUTE and not self._written:
            self.status.setText("The Discogs styles expired. Look up styles again.")

    @Slot(str)
    def _open_release(self, link: str) -> None:
        if link == self._release_url and self._current():
            QDesktopServices.openUrl(QUrl(link))

    def _show_styles(self, document: Mapping[str, Any]) -> None:
        if document.get("path") != str(self._path):
            self.status.setText("This result belongs to another track. Look up styles again.")
            return
        release = document.get("release_url")
        if not isinstance(release, str) or _RELEASE_LINK.fullmatch(release) is None:
            self.status.setText(_message(document, "The linked Discogs release is unavailable."))
            return
        if (expires := document.get("expires_at")) is not None:
            try:
                remaining = (datetime.fromisoformat(expires) - datetime.now(UTC)).total_seconds()
            except (ValueError, TypeError):
                remaining = 0
            if remaining <= 0:
                self._expire_styles()
                return
            self._expiry.start(max(1, min(int(remaining * 1000), _MAX_EVIDENCE_MS)))
        self._release_url = release
        attribution = str(document.get("attribution") or "Data provided by Discogs")
        release_link = f'<a href="{escape(release)}">{escape(attribution)}</a>'
        for item in document.get("styles") or ():
            if not isinstance(item, Mapping) or not isinstance(style := item.get("style"), str):
                continue
            row = QWidget()
            layout = QHBoxLayout(row)
            layout.setContentsMargins(0, 0, 0, 0)
            text = QVBoxLayout()
            text.addWidget(_label(style, f"Discogs style {style}"))
            if note := item.get("note"):
                text.addWidget(_label(str(note), "Style note"))
            link = QLabel(release_link)
            link.setObjectName("discogsStylesReleaseLink")
            link.setAccessibleName(f"Discogs data and exact release link for {style}")
            link.setTextFormat(Qt.TextFormat.RichText)
            link.setOpenExternalLinks(False)
            link.setTextInteractionFlags(
                Qt.TextInteractionFlag.LinksAccessibleByMouse
                | Qt.TextInteractionFlag.LinksAccessibleByKeyboard
            )
            link.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            link.setMinimumHeight(24)
            link.setToolTip(release)
            link.linkActivated.connect(self._open_release)
            text.addWidget(link)
            layout.addLayout(text, 1)
            genre = item.get("genre")
            if isinstance(genre, str) and genre:
                button = QPushButton(f"Add {genre}")
                button.setObjectName("addDiscogsGenreButton")
                button.setAccessibleName(f"Add {genre}")
                button.setAutoDefault(False)
                button.setMinimumHeight(24)
                button.setProperty("writeAction", True)
                button.clicked.connect(lambda _checked=False, value=genre: self._preview(value))
                self._add_buttons.append(button)
                layout.addWidget(button)
            self._rows.addWidget(row)
        fallback = (
            "Choose a genre to preview its tag change."
            if self._add_buttons
            else "The release has no styles that can be added to this track."
        )
        self.status.setText(_message(document, fallback))
        self._refresh_controls()

    def _preview(self, genre: str) -> None:
        if (
            not self._current()
            or not self._release_url
            or self._runner.busy
            or self._confirming
            or self._written
        ):
            return
        if reason := self._write_blocker():
            self.status.setText(reason)
            return
        self._genre = genre
        self._start(
            _PREVIEW,
            {"paths": [str(self._path)], "discogs_style": genre},
            "Preparing the exact genre change…",
        )

    def _confirm_preview(self, document: Mapping[str, Any]) -> None:
        genre = self._genre
        confirmation_id = document.get("confirmation_id")
        samples = document.get("samples")
        rows = [
            row
            for group in (samples.values() if isinstance(samples, Mapping) else ())
            for row in (group if isinstance(group, list) else ())
            if isinstance(row, Mapping)
        ]
        if (
            genre is None
            or not isinstance(confirmation_id, str)
            or not confirmation_id
            or document.get("file_count") != 1
            or len(rows) != 1
            or rows[0].get("path") != str(self._path)
        ):
            self.status.setText(
                _message(document, "The preview has no genre change for this track.")
            )
            return
        (row,) = rows
        before = " · ".join(row.get("current_genres") or ()) or row.get("current")
        after = " · ".join(row.get("values") or ()) or row.get("proposed")
        if not after:
            self.status.setText("The preview did not include the proposed genre values.")
            return
        from beatneat.ui.genres_page import recovery_text

        if reason := self._write_blocker():
            self.status.setText(reason)
            return
        recovery = recovery_text(document.get("recovery"))
        spec = WriteConfirmationSpec(
            title=f"Add {genre}",
            summary=f"Save the reviewed genre on this track. {recovery}",
            rows=(ChangeRow(self._path.name, "Genre", before, after, tooltip=str(self._path)),),
            steps=("Keep and verify a backup, write and verify the tags, then record the change.",),
            scope=str(self._path),
            confirm_label=f"Add {genre}",
            reversibility="Open the write in Activity to Undo it from the verified backup.",
        )
        self._confirming = True
        self._refresh_controls()
        try:
            confirmed = confirm_write(self, spec)
        finally:
            self._confirming = False
            self._refresh_controls()
        if not self._current() or not self._release_url:
            return
        if not confirmed:
            self.status.setText("Choose a genre to preview its tag change.")
            return
        if reason := self._write_blocker():
            self.status.setText(reason)
            return
        self._start(
            _EXECUTE,
            {"confirmation_id": confirmation_id, "synchronize_plex": False},
            "Backing up the track and writing its reviewed genre…",
        )

    @Slot(str, object)
    def _on_result(self, phase: str, result: object) -> None:
        if self._closed:
            return
        if not isinstance(result, Mapping):
            self._on_failed(phase, "The operation returned an unexpected result.")
        elif phase == _EXECUTE:
            self._show_write(result)
        elif self._current():
            if phase == _LOOKUP:
                self._show_styles(result)
            else:
                self._confirm_preview(result)

    def _show_write(self, document: Mapping[str, Any]) -> None:
        self._written = document.get("written") == 1
        if not self._written:
            problems = document.get("refused") or document.get("failed_files") or ()
            first = problems[0] if problems else {}
            fallback = _message(first, "The genre could not be written.")
            self.status.setText(_message(document, fallback))
            return
        undo = document.get("undo") or {}
        receipts = undo.get("operation_ids") or ()
        if undo.get("available") and receipts:
            self._receipt = str(receipts[0])
            self.activity.show()
        self.status.setText("Genre added and verified.")
        self._refresh_controls()
        self.wrote.emit()

    @Slot(str, str)
    def _on_failed(self, phase: str, message: str) -> None:
        if not self._closed and (phase == _EXECUTE or self._current()):
            self.status.setText(safe_status_error(message))

    @Slot()
    def _show_activity(self) -> None:
        if self._receipt is not None:
            receipt = self._receipt
            self.reject()
            self._open_activity(receipt)

    def done(self, result: int) -> None:
        if self._runner.phase == _EXECUTE:
            return
        self._closed = True
        self._clear_styles()
        self._runner.discard()
        super().done(result)
        self._refresh_controls()
