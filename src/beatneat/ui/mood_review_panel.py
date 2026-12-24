"""Mood filters for the Review queue and the selected track's proposal."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtGui import QColor, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QProgressBar,
    QPushButton,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableWidget,
    QTableWidgetItem,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.audio.mood_signal import mood_addon_available
from beatneat.db.engine import SessionFactory
from beatneat.domain.mood_review import MOOD_REVIEW_LIST_LIMIT
from beatneat.messages import Message
from beatneat.ui import review_messages as words
from beatneat.ui.job_controls import tool_job
from beatneat.ui.page_controls import PageControls
from beatneat.ui.review_records import CurrentCoverRead
from beatneat.ui.review_selection_reads import read_current_cover
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.table_widgets import PersistentTableBehavior
from beatneat.ui.window_jobs import JobControls

if TYPE_CHECKING:
    from PySide6.QtCore import QModelIndex, QPersistentModelIndex

    from beatneat.automation.service import AutomationService

type Document = dict[str, Any]

_BAND_ROLE = Qt.ItemDataRole.UserRole
_CONFIDENCE_ROLE = int(Qt.ItemDataRole.UserRole) + 1
# The band values the service takes and returns (never shown as such: ``band_text``).
UNKNOWN = "Unknown"
# 0.9.8: every word of the panel comes from the message catalog (it was English only).
_BANDS: dict[str, Message] = {
    "Low": words.MOOD_BAND_LOW,
    "High": words.MOOD_BAND_HIGH,
    "Negative": words.MOOD_BAND_NEGATIVE,
    "Positive": words.MOOD_BAND_POSITIVE,
    UNKNOWN: words.MOOD_BAND_UNKNOWN,
}


def band_text(value: str) -> str:
    """The words for a band value (a value the panel does not know is shown as it is)."""

    message = _BANDS.get(value)
    return message() if message is not None else value


def _button(label: str) -> QPushButton:
    button = QPushButton(label)
    button.setAccessibleName(label)
    button.setMinimumHeight(24)
    return button


def _label(text: str = "", *, wrap: bool = True) -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(wrap)
    return label


def _percent(reading: Document) -> int | None:
    confidence = reading.get("confidence")
    return None if confidence is None else int(confidence * 100)


def _confidence_word(percent: int) -> str:
    if percent >= 95:
        return words.MOOD_STRONG()
    return words.MOOD_GOOD() if percent >= 80 else words.MOOD_CHECK()


def _confidence_text(percent: int | None) -> str:
    if percent is None:
        return words.MOOD_NO_ESTIMATE()
    return words.MOOD_CONFIDENCE(word=_confidence_word(percent), percent=percent)


def _show_chip(label: QLabel, value: str) -> None:
    label.setText(band_text(value))
    label.setProperty("moodBand", "unknown" if value in {UNKNOWN, "Any"} else "known")
    label.style().unpolish(label)
    label.style().polish(label)


class _BandItem(QTableWidgetItem):
    def __lt__(self, other: QTableWidgetItem) -> bool:
        return (self.data(_BAND_ROLE), self.data(_CONFIDENCE_ROLE)) < (
            other.data(_BAND_ROLE),
            other.data(_CONFIDENCE_ROLE),
        )


class _BandDelegate(QStyledItemDelegate):
    """Draw a compact band alongside the numeric confidence in the sortable table."""

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        band = index.data(_BAND_ROLE)
        if not isinstance(band, str):
            super().paint(painter, option, index)
            return
        cell = QStyleOptionViewItem(option)
        self.initStyleOption(cell, index)
        cell.text = ""
        widget = cell.widget
        widget.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, cell, painter, widget)
        painter.save()
        painter.setClipRect(option.rect)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = option.rect.adjusted(7, 5, 0, -5)
        box.setWidth(option.fontMetrics.horizontalAdvance(band) + 14)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        text_role = QPalette.ColorRole.HighlightedText if selected else QPalette.ColorRole.Text
        color = QColor(option.palette.color(text_role))
        fill = QColor(color)
        fill.setAlpha(24 if band == band_text(UNKNOWN) else 44)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(fill)
        painter.drawRoundedRect(box, 6, 6)
        painter.setPen(color)
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, band)
        percent = index.data(_CONFIDENCE_ROLE)
        if isinstance(percent, int) and percent >= 0:
            text = option.rect.adjusted(box.width() + 13, 0, -2, 0)
            painter.drawText(
                text, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"{percent}%"
            )
        painter.restore()


class _AxisControls:
    def __init__(
        self, layout: QVBoxLayout, key: str, label: Message, bands: tuple[str, str]
    ) -> None:
        # ``key``: the axis the service names (energy, valence); ``label``: its words.
        self.key = key
        self.name = label()
        name = self.name
        heading = _label(name)
        heading.setProperty("typeStyle", "bodyStrong")
        layout.addWidget(heading)
        detail = QHBoxLayout()
        detail.setSpacing(6)
        detail.addWidget(_label(words.MOOD_MEASURED(), wrap=False))
        self.measured = _label(wrap=False)
        self.measured.setAccessibleName(words.MOOD_MEASURED_AXIS(axis=name))
        detail.addWidget(self.measured)
        detail.addStretch(1)
        detail.addWidget(_label(words.MOOD_CONFIRMED(), wrap=False))
        self.confirmed = _label(wrap=False)
        self.confirmed.setAccessibleName(words.MOOD_CONFIRMED_AXIS(axis=name))
        detail.addWidget(self.confirmed)
        layout.addLayout(detail)

        confidence = QHBoxLayout()
        self.confidence = QProgressBar()
        self.confidence.setRange(0, 100)
        self.confidence.setTextVisible(False)
        self.confidence.setFixedHeight(8)
        self.confidence.setAccessibleName(words.MOOD_CALIBRATED(axis=name))
        confidence.addWidget(self.confidence, 1)
        self.confidence_word = _label(wrap=False)
        confidence.addWidget(self.confidence_word)
        layout.addLayout(confidence)

        segments = QHBoxLayout()
        segments.setSpacing(2)
        self.group = QButtonGroup(heading)
        self.buttons = {}
        for band in (*bands, UNKNOWN):
            button = _button(band_text(band))
            button.setCheckable(True)
            button.setAccessibleName(words.MOOD_CONFIRM_AS(axis=name, band=band_text(band)))
            button.setProperty("moodSegment", True)
            if band == UNKNOWN:
                button.setToolTip(words.MOOD_CLEAR_TIP(axis=name))
            self.buttons[band] = button
            self.group.addButton(button)
            segments.addWidget(button, 1)
        layout.addLayout(segments)

    def show_reading(self, axis: Document, confirmed: str | None) -> None:
        _show_chip(self.measured, axis.get("band") or UNKNOWN)
        _show_chip(self.confirmed, confirmed or UNKNOWN)
        percent = _percent(axis)
        self.confidence.setVisible(percent is not None)
        self.confidence.setValue(percent or 0)
        self.confidence_word.setText(_confidence_text(percent))
        self.buttons[confirmed or UNKNOWN].setChecked(True)


class MoodReviewPanel(QWidget):
    """Present Mood in the Review list and send the selected track to Proposal and Why."""

    evidence_changed = Signal(object)

    def __init__(
        self,
        service: Callable[[], AutomationService],
        play: Callable[[Path], None],
        preview: Callable[[Path, str], None],
        *,
        session_factory: SessionFactory | None = None,
    ) -> None:
        super().__init__()
        self.setObjectName("moodReviewPanel")
        self._service = service
        self._play = play
        self._preview = preview
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._finished)
        self._runner.failed.connect(self._failed)
        self._runner.busy_changed.connect(self._controls)
        self._cover_runner = TaskRunner(self)
        self._cover_runner.succeeded.connect(self._show_cover)
        self._cover_source: tuple[str, str] | None = None
        self._rows: dict[int, Document] = {}
        self._cursors = [0]
        self._page = 0
        self._total: int | None = None
        self._next_after: int | None = None
        self._keep: int | None = None
        self._result_message = ""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        tools = QHBoxLayout()
        self.low_confidence = QCheckBox(words.MOOD_TO_CONFIRM())
        self.low_confidence.setAccessibleName(words.MOOD_TO_CONFIRM())
        self.low_confidence.setToolTip(words.MOOD_TO_CONFIRM_TIP())
        self.low_confidence.setMinimumHeight(24)
        self.low_confidence.hide()
        self.low_confidence.toggled.connect(self.reload)
        tools.addWidget(self.low_confidence)
        tools.addStretch(1)
        self.refresh = _button(words.HOME_REFRESH())
        self.refresh.clicked.connect(self.reload)
        tools.addWidget(self.refresh)
        layout.addLayout(tools)

        self.tracks = QTableWidget(0, 6)
        self.tracks.setObjectName("reviewMoodQueueTable")
        self.tracks.setHorizontalHeaderLabels(
            (
                words.FIELD_TITLE(),
                words.FIELD_ARTIST(),
                words.MOOD_ENERGY(),
                words.MOOD_VALENCE(),
                words.HOME_MOOD(),
                words.LIBRARY_STATE(),
            )
        )
        self.tracks.setAccessibleName(words.MOOD_TABLE())
        self.tracks.setAlternatingRowColors(True)
        self.tracks.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tracks.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tracks.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tracks.setSortingEnabled(True)
        header = self.tracks.horizontalHeader()
        # Every column can be resized by hand (as in every table); the last one fills the width.
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)
        header.setSortIndicator(0, Qt.SortOrder.AscendingOrder)
        self.tracks.verticalHeader().hide()
        self.tracks.verticalHeader().setDefaultSectionSize(36)
        for column, width in enumerate((170, 120, 112, 120, 112, 100)):
            self.tracks.setColumnWidth(column, width)
        delegate = _BandDelegate(self.tracks)
        for column in (2, 3, 4):
            self.tracks.setItemDelegateForColumn(column, delegate)
        self.tracks.itemSelectionChanged.connect(self._render)
        self._layout_state = None
        if session_factory is not None:
            self._layout_state = PersistentTableBehavior(
                self.tracks,
                session_factory,
                table_id="review-mood-measurements",
                default_widths=(170, 120, 112, 120, 112, 100),
                default_sort_column=0,
                stretch_last=True,
                remember_order=True,
                default_page_size=50,
            )
        self._page_size = (self._layout_state.page_size if self._layout_state else None) or 50
        layout.addWidget(self.tracks, 1)
        self.pager = PageControls()
        self.pager.page_requested.connect(self._show_page)
        self.pager.page_size_changed.connect(self._change_page_size)
        layout.addWidget(self.pager)

        self.status = _label()
        self.status.setAccessibleName(words.MOOD_STATUS())
        self.status.hide()
        layout.addWidget(self.status)

        self.card = QFrame(self)
        self.card.setObjectName("moodReviewAxisCard")
        self.card.setAccessibleName(words.MOOD_CARD())
        card = QVBoxLayout(self.card)
        card.setContentsMargins(12, 6, 12, 4)
        card.setSpacing(4)
        heading = _label(words.MOOD_PROPOSAL())
        heading.setObjectName("reviewProposalTitle")
        card.addWidget(heading)
        track = QHBoxLayout()
        self.cover = _label(words.LIBRARY_NO_COVER())
        self.cover.setObjectName("moodReviewCover")
        self.cover.setAccessibleName(words.MOOD_COVER())
        self.cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.cover.setFixedSize(48, 48)
        track.addWidget(self.cover)
        identity = QVBoxLayout()
        identity.setSpacing(2)
        self.title = _label()
        self.title.setProperty("typeStyle", "bodyStrong")
        self.artist = _label()
        identity.addWidget(self.title)
        identity.addWidget(self.artist)
        track.addLayout(identity, 1)
        card.addLayout(track)
        self.energy = _AxisControls(card, "energy", words.MOOD_ENERGY, ("Low", "High"))
        self.valence = _AxisControls(card, "valence", words.MOOD_VALENCE, ("Negative", "Positive"))
        for axis in (self.energy, self.valence):
            for band, button in axis.buttons.items():
                button.clicked.connect(
                    lambda _checked=False, selected=axis, chosen=band: self._confirm(
                        selected, chosen
                    )
                )
        measured_mood = QHBoxLayout()
        measured_mood.setSpacing(8)
        measured_mood.addWidget(_label(words.HOME_MOOD(), wrap=False))
        self.mood = _label(wrap=False)
        self.mood.setAccessibleName(words.MOOD_MEASURED_MOOD())
        measured_mood.addWidget(self.mood)
        self.mood_confidence = _label(wrap=False)
        measured_mood.addWidget(self.mood_confidence)
        measured_mood.addStretch(1)
        card.addLayout(measured_mood)
        actions = QHBoxLayout()
        self.play = _button(words.LIBRARY_PLAY())
        self.play.clicked.connect(self._play_current)
        actions.addWidget(self.play)
        self.preview = _button(words.MOOD_PREVIEW_TAG())
        self.preview.clicked.connect(self._preview_current)
        actions.addWidget(self.preview)
        actions.addStretch(1)
        card.addLayout(actions)
        card.addStretch(1)
        self.job = tool_job(
            self,
            "mood_review",
            words.MOOD_JOB(),
            busy=lambda: self._runner.busy or self._cover_runner.busy,
            # 0.8.61: one short read or one verified tag write at a time: nothing to pause or
            # cancel part-way, and the controls say so.
            controls=JobControls(
                pause_note=words.MOOD_PAUSE_NOTE(),
                stop_note=words.MOOD_STOP_NOTE(),
            ),
        )
        self._render()

    def show_queue(self, low_confidence_enabled: bool) -> None:
        self._show_low_confidence(low_confidence_enabled)
        self.reload()

    def _show_low_confidence(self, enabled: bool) -> None:
        self.low_confidence.setVisible(enabled)
        if not enabled and self.low_confidence.isChecked():
            prior = self.low_confidence.blockSignals(True)
            self.low_confidence.setChecked(False)
            self.low_confidence.blockSignals(prior)

    def _operation(self, phase: str, operation: str, arguments: Document) -> None:
        self._runner.start(phase, lambda _: self._service().invoke(operation, arguments))

    @Slot()
    def reload(self) -> None:
        if self._runner.busy:
            self._set_status(words.MOOD_WAIT())
            return
        self._cursors = [0]
        self._page = 0
        self._total = None
        self._next_after = None
        self._result_message = ""
        self._load_list(self._selected().get("track_id"))

    def _load_list(self, keep: int | None = None) -> None:
        self._keep = keep
        self._set_status(words.MOOD_READING())
        cursor = self._cursors[self._page]
        size = self._page_size
        low_confidence = self.low_confidence.isChecked()

        def work(_progress: object) -> Document:
            service = self._service()
            items: list[Document] = []
            after = cursor
            result: Document = {}
            while len(items) < size:
                result = service.invoke(
                    "review.mood.list",
                    {
                        "after": after,
                        "limit": min(MOOD_REVIEW_LIST_LIMIT, size - len(items)),
                        "low_confidence": low_confidence,
                    },
                )
                items.extend(result["items"])
                following = result.get("next_after")
                if not isinstance(following, int) or following <= after or not result["items"]:
                    break
                after = following
            return result | {"items": items}

        self._runner.start("list", work)

    def _change_page_size(self, size: int) -> None:
        self._page_size = size
        if self._layout_state is not None:
            self._layout_state.set_page_size(size)
        self.reload()

    def _show_page(self, page: int) -> None:
        if not self._runner.busy and 0 <= page < len(self._cursors):
            self._page = page
            self._load_list()

    def _selected(self) -> Document:
        item = self.tracks.item(self.tracks.currentRow(), 0)
        return {} if item is None else self._rows.get(item.data(Qt.ItemDataRole.UserRole), {})

    @Slot()
    def _render(self) -> None:
        row = self._selected()
        self.card.setVisible(bool(row) and self.isVisible())
        if row:
            measured = row["reading"]
            self.title.setText(row.get("title") or Path(row["path"]).stem)
            self.artist.setText(row.get("artist") or words.LIBRARY_UNKNOWN_ARTIST())
            self.energy.show_reading(measured["energy"], row["confirmed_energy"])
            self.valence.show_reading(measured["valence"], row["confirmed_valence"])
            _show_chip(self.mood, measured.get("mood") or UNKNOWN)
            mood_score = _percent({"confidence": measured.get("mood_confidence")})
            self.mood_confidence.setText(_confidence_text(mood_score))
        self._update_cover(row)
        self.evidence_changed.emit(self.evidence())
        self._controls()

    def evidence(self) -> tuple[str, ...]:
        row = self._selected()
        if not row:
            return ()
        reading = row["reading"]
        lines = []
        for key, name, model in (
            ("energy", words.MOOD_ENERGY, "CLAP"),
            ("valence", words.MOOD_VALENCE, "emoMusic"),
        ):
            axis = reading[key]
            band = band_text(axis.get("band") or UNKNOWN)
            percent = _percent(axis)
            detail = (
                words.MOOD_NO_ESTIMATE_DETAIL()
                if percent is None
                else words.MOOD_PERCENT_CONFIDENCE(percent=percent)
            )
            lines.append(f"{name()} · {model} · {band} · {detail}")
        return tuple(lines)

    def _update_cover(self, row: Document) -> None:
        source = (row["path"], row["source_sha256"]) if row else None
        if self._cover_source == source:
            return
        self._cover_source = source
        self.cover.clear()
        self.cover.setText(words.LIBRARY_NO_COVER())
        if source is None:
            self._cover_runner.discard()
        else:
            path = Path(source[0])

            def read() -> None:
                self._cover_runner.start("cover", lambda _: read_current_cover(path))

            self._cover_runner.replace_when_idle(read)

    @Slot(str, object)
    def _show_cover(self, _phase: str, result: object) -> None:
        cover = cast(CurrentCoverRead, result)
        if cover.scaled is not None:
            self.cover.setPixmap(
                QPixmap.fromImage(cover.scaled).scaled(
                    self.cover.size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            )

    @Slot()
    def _controls(self) -> None:
        available = not self._runner.busy
        row = self._selected()
        self.tracks.setEnabled(available)
        self.low_confidence.setEnabled(available)
        self.refresh.setEnabled(available)
        self.pager.set_state(self._page, self._page_size, self._total)
        self.pager.setEnabled(available)
        following = self.pager.findChild(QToolButton, "pageControlsNext")
        if following is not None:
            following.setEnabled(self._page + 1 < len(self._cursors))
        self.play.setEnabled(available and bool(row))
        self.preview.setEnabled(
            available and bool(row.get("reading", {}).get("mood")) and mood_addon_available()
        )
        for axis in (self.energy, self.valence):
            for band, button in axis.buttons.items():
                confirmed = row.get(f"confirmed_{axis.key}") or UNKNOWN
                button.setEnabled(available and bool(row) and confirmed != band)

    def _confirm(self, axis: _AxisControls, chosen: str) -> None:
        row = self._selected()
        if self._runner.busy:
            self._set_status(words.MOOD_WAIT())
            return
        if not row:
            self._set_status(words.MOOD_SELECT())
            return
        self._result_message = (
            words.MOOD_CLEARED(axis=axis.name)
            if chosen == UNKNOWN
            else words.MOOD_CONFIRMED_DONE(axis=axis.name, band=band_text(chosen))
        )
        self._set_status(words.MOOD_CONFIRMING(axis=axis.name))
        self._operation(
            "confirm",
            "review.mood.confirm",
            {"track_id": row["track_id"], "review_id": row["review_id"], axis.key: chosen},
        )

    @Slot()
    def _play_current(self) -> None:
        if row := self._selected():
            self._play(Path(row["path"]))

    @Slot()
    def _preview_current(self) -> None:
        if row := self._selected():
            self._preview(Path(row["path"]), row["source_sha256"])

    def _row_cells(self, row: Document) -> tuple[QTableWidgetItem, ...]:
        path = Path(row["path"])
        title = QTableWidgetItem(row.get("title") or path.stem)
        title.setToolTip(str(path))
        title.setData(Qt.ItemDataRole.UserRole, row["track_id"])
        artist = QTableWidgetItem(row.get("artist") or words.LIBRARY_UNKNOWN_ARTIST())
        measured = row["reading"]
        badges = []
        for reading in (
            measured["energy"],
            measured["valence"],
            {"band": measured.get("mood"), "confidence": measured.get("mood_confidence")},
        ):
            band = band_text(reading.get("band") or UNKNOWN)
            percent = _percent(reading)
            badge = _BandItem(
                band if percent is None else words.MOOD_BAND_PERCENT(band=band, percent=percent)
            )
            badge.setData(_BAND_ROLE, band)
            badge.setData(_CONFIDENCE_ROLE, -1 if percent is None else percent)
            badges.append(badge)
        confirmations = int(bool(row["confirmed_energy"])) + int(bool(row["confirmed_valence"]))
        state = QTableWidgetItem(
            (words.MOOD_STATE_OPEN, words.MOOD_STATE_ONE, words.MOOD_STATE_BOTH)[confirmations]()
        )
        return (title, artist, *badges, state)

    @Slot(str, object)
    def _finished(self, phase: str, value: object) -> None:
        result = cast(Document, value)
        if phase == "confirm":
            self._load_list(result["track_id"])
            return
        self._show_low_confidence(result["low_confidence_enabled"])
        self._next_after = result.get("next_after")
        self._rows = {row["track_id"]: row for row in result["items"]}
        future = self._page + 1
        if self._next_after is None:
            del self._cursors[future:]
            if not self._rows and self._page:
                self._show_page(self._page - 1)
                return
            self._total = self._page * self._page_size + len(self._rows)
        elif future >= len(self._cursors) or self._cursors[future] != self._next_after:
            self._cursors[future:] = [self._next_after]
            self._total = None
        prior = self.tracks.blockSignals(True)
        self.tracks.setSortingEnabled(False)
        self.tracks.clearContents()
        self.tracks.setRowCount(len(self._rows))
        selected = None
        for index, row in enumerate(self._rows.values()):
            cells = self._row_cells(row)
            for column, cell in enumerate(cells):
                self.tracks.setItem(index, column, cell)
            if row["track_id"] == self._keep:
                selected = cells[0]
        self.tracks.setSortingEnabled(True)
        self.tracks.setCurrentCell(selected.row() if selected is not None else 0, 0)
        self.tracks.blockSignals(prior)
        self._render()
        message = self._result_message
        self._result_message = ""
        if not message and not self._rows:
            if self.low_confidence.isChecked():
                message = words.MOOD_NONE_LOW()
            elif mood_addon_available():
                message = words.MOOD_MEASURE_FIRST()
            else:
                message = words.AUDIO_TEMPO_ADDON()
        self._set_status(message)

    def _set_status(self, message: str) -> None:
        self.status.setText(message)
        self.status.setVisible(bool(message))

    @Slot(str, str)
    def _failed(self, phase: str, message: str) -> None:
        self._result_message = ""
        self._render()
        self._set_status(message)
        if phase == "confirm":
            for axis in (self.energy, self.valence):
                for button in axis.buttons.values():
                    button.setEnabled(False)
