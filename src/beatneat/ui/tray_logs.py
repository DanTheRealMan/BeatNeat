"""The status window's local, on-demand diagnostic summaries."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Event, Thread

from PySide6.QtCore import QSignalBlocker, Qt, QTimer, QUrl
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QGuiApplication,
    QHideEvent,
    QResizeEvent,
    QShowEvent,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.service_control import View
from beatneat.application.tray_logs import LogLine, LogTail, check_folder, read_logs
from beatneat.messages import display_date, viewing_draft
from beatneat.platform_paths import AppPaths
from beatneat.ui import review_messages as words
from beatneat.ui.search_clear import enable_search_clear
from beatneat.ui.table_fit import explain_cut_titles
from beatneat.ui.theme import THEME_TOKENS, resolve_theme

type _Reply = LogTail | Path | None

_KINDS = {
    "Information": words.TRAY_LOG_KIND_INFORMATION,
    "Warning": words.TRAY_LOG_KIND_WARNING,
    "Error": words.TRAY_LOG_KIND_ERROR,
}
_TOPICS = {
    "Desktop": words.TRAY_LOG_TOPIC_DESKTOP,
    "Library": words.TRAY_LOG_TOPIC_LIBRARY,
    "Recovery": words.TRAY_LOG_TOPIC_RECOVERY,
    "Server": words.TRAY_LOG_TOPIC_SERVER,
    "Settings": words.TRAY_LOG_TOPIC_SETTINGS,
}


def _request(cancelled: Event, replies: SimpleQueue[_Reply], open_folder: bool) -> None:
    # The worker owns no Qt objects. Even exception text can contain a private path.
    try:
        folder = AppPaths.from_platform().log_dir
        if cancelled.is_set():
            replies.put(None)
        elif open_folder:
            replies.put(check_folder(folder))
        else:
            replies.put(read_logs(folder, cancelled))
    except Exception:
        replies.put(None)


def _open(path: Path) -> bool:
    return QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


def _copy(text: str) -> None:
    QApplication.clipboard().setText(text)


def _filter(name: str, all_label: str) -> QComboBox:
    selector = QComboBox()
    selector.addItem(all_label)
    selector.setAccessibleName(name)
    selector.setToolTip(name)
    selector.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    selector.setMinimumContentsLength(4)
    selector.setMinimumHeight(30)
    selector.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    return selector


def _choices(selector: QComboBox, options: list[tuple[str, str]]) -> None:
    """Keep the first, unrestricted choice and restore a remaining LogLine value."""
    previous = selector.currentData()
    with QSignalBlocker(selector):
        for index in range(selector.count() - 1, 0, -1):
            selector.removeItem(index)
        for value, label in options:
            selector.addItem(label, value)
        selector.setCurrentIndex(max(0, selector.findData(previous)))


class LogTable(QTableWidget):
    """The two short columns stay aligned while long summaries wrap."""

    def __init__(self) -> None:
        super().__init__(0, 3)
        self._entries: tuple[LogLine, ...] = ()
        self._compact: bool | None = None
        self.setAccessibleName("Log summaries, newest first")
        self.setHorizontalHeaderLabels(["Local time", "Kind", "Summary"])
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setTabKeyNavigation(False)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setWordWrap(True)
        self.verticalHeader().hide()
        header = self.horizontalHeader()
        header.setSectionsClickable(False)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        explain_cut_titles(header)
        self._fit = QTimer(self)
        self._fit.setSingleShot(True)
        self._fit.timeout.connect(self._fit_rows)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._fit.start(0)

    def _fit_rows(self) -> None:
        metrics = self.fontMetrics()
        compact = self.viewport().width() < metrics.horizontalAdvance("0" * 64)
        clock = "2000-00-00" if compact else "2000-00-00 00:00:00"
        longest = "Warning" if compact else "Information"
        self.setColumnWidth(0, metrics.horizontalAdvance(clock) + 18)
        self.setColumnWidth(1, metrics.horizontalAdvance(longest) + 14)
        if self._compact != compact:
            self._compact = compact
            vertical = Qt.AlignmentFlag.AlignTop if compact else Qt.AlignmentFlag.AlignVCenter
            for row, entry in enumerate(self._entries):
                for col in range(3):
                    if (cell := self.item(row, col)) is not None:
                        cell.setTextAlignment(Qt.AlignmentFlag.AlignLeft | vertical)
                        if col == 1 and entry.kind == "Information":
                            cell.setText("Info" if compact else entry.kind)
                            cell.setData(Qt.ItemDataRole.AccessibleTextRole, entry.kind)
        self.verticalHeader().setMinimumSectionSize(max(28, metrics.height() + 8))
        self.resizeRowsToContents()

    def update_colors(self) -> None:
        dark = QGuiApplication.styleHints().colorScheme() != Qt.ColorScheme.Light
        theme = THEME_TOKENS[resolve_theme("system", windows_dark=dark)]
        for row, entry in enumerate(self._entries):
            if entry.kind == "Error" and (kind := self.item(row, 1)) is not None:
                kind.setForeground(QColor(theme["danger"]))
                kind.setBackground(QColor(theme["danger_bg"]))

    def show_entries(self, entries: tuple[LogLine, ...]) -> None:
        if entries == self._entries:
            return
        self._entries = entries
        self._compact = None
        self.setRowCount(len(entries))
        for row, entry in enumerate(entries):
            stamp = f"{entry.day} {entry.time:%H:%M:%S}"
            kind = "! Error" if entry.kind == "Error" else entry.kind
            for col, value in enumerate((stamp, kind, f"{entry.topic} · {entry.summary}")):
                self.setItem(row, col, QTableWidgetItem(value))
        self.update_colors()
        self._fit.start(0)
        self.scrollToTop()

    def toPlainText(self) -> str:
        return "\n".join(line.text for line in self._entries)


class LogPage(QWidget):
    """One file read at a time. Hide cancels the reply as well as the next read."""

    def __init__(self, health: Callable[[], View | None]) -> None:
        super().__init__()
        self._health = health
        self.report = QPushButton("Make a report…")
        self.report.setToolTip("Read the report for help before saving a local text file")
        self.report.clicked.connect(self._preview)
        self._tail = LogTail(())
        self._pending: Event | None = None
        self._replies: SimpleQueue[_Reply] = SimpleQueue()
        self._poll = QTimer(self)
        self._poll.timeout.connect(self._receive)
        self._next = QTimer(self)
        self._next.setSingleShot(True)
        self._next.timeout.connect(self._load)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        actions = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setAccessibleName("Search log summaries")
        self.search.setPlaceholderText("Search logs")
        enable_search_clear(self.search)
        self.search.setMaxLength(100)
        self.search.setMinimumHeight(30)
        self.search.textChanged.connect(self._render)
        actions.addWidget(self.search, 1)
        self.refresh = QPushButton("Refresh")
        self.folder = QPushButton("Open folder")
        self.folder.setToolTip(
            "Open the local diagnostics folder. Original files can contain private details."
        )
        self.refresh.clicked.connect(self._load)
        self.folder.clicked.connect(lambda: self._request(open_folder=True))
        actions.addWidget(self.refresh)
        actions.addWidget(self.folder)
        layout.addLayout(actions)
        filters = QHBoxLayout()
        self.day = _filter(words.TRAY_LOG_DAY(), words.TRAY_LOG_DAY_ALL())
        self.kind = _filter(words.TRAY_LOG_KIND(), words.TRAY_LOG_KIND_ALL())
        self.topic = _filter(words.TRAY_LOG_TOPIC(), words.TRAY_LOG_TOPIC_ALL())
        for kind, label in _KINDS.items():
            self.kind.addItem(label(), kind)
        for selector in (self.day, self.kind, self.topic):
            selector.currentIndexChanged.connect(self._render)
            filters.addWidget(selector)
        layout.addLayout(filters)
        self.lines = LogTable()
        layout.addWidget(self.lines, 1)
        foot = QHBoxLayout()
        self.note = QLabel()
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        self.note.setObjectName("foot")
        self.note.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.note.setWordWrap(True)
        foot.addWidget(self.note, 1)
        self.follow = QPushButton("Follow new lines · Off")
        self.follow.setCheckable(True)
        self.follow.toggled.connect(self._follow)
        foot.addWidget(self.follow)
        self.copy = QPushButton("Copy")
        self.copy.setToolTip("Copy the summaries shown here")
        self.copy.clicked.connect(self._copy_visible)
        for button in (self.refresh, self.folder, self.copy, self.report, self.follow):
            button.setMinimumSize(28, 28)
            button.setAccessibleName(button.text())
        self.copy.setEnabled(False)
        foot.addWidget(self.copy)
        layout.addLayout(foot)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._load()

    def hideEvent(self, event: QHideEvent) -> None:
        self.follow.setChecked(False)
        self._next.stop()
        self._poll.stop()
        if self._pending is not None:
            self._pending.set()
        self._tail = LogTail(())
        self.lines.show_entries(())
        self.copy.setEnabled(False)
        self.search.clear()
        super().hideEvent(event)

    def _schedule(self) -> None:
        self._next.stop()
        if self.follow.isChecked() and self.isVisible() and self._pending is None:
            self._next.start(5000)

    def _follow(self, on: bool) -> None:
        self.follow.setText("Follow new lines · On" if on else "Follow new lines · Off")
        self.follow.setAccessibleName(self.follow.text())
        self._schedule()

    def _preview(self) -> None:
        from beatneat.application.tray_report import make_report
        from beatneat.ui.tray_report import ReportDialog

        dialog = ReportDialog(self, make_report(self._health(), self._tail))
        dialog.accepted.connect(lambda: self.note.setText("Report saved. Nothing was sent."))
        dialog.open()

    def _load(self) -> None:
        self._request(open_folder=False)

    def _request(self, *, open_folder: bool) -> None:
        if not self.isVisible():
            return
        self._next.stop()
        self.refresh.setEnabled(False)
        self.report.setEnabled(False)
        self.folder.setEnabled(False)
        self.note.setText("Checking the folder…" if open_folder else "Reading recent entries…")
        # On a quick reopen, collect and discard the old reply before requesting another.
        if self._pending is None:
            self._pending = Event()
            Thread(
                target=_request,
                args=(self._pending, self._replies, open_folder),
                name="diagnostic-preview",
                daemon=True,
            ).start()
        self._poll.start(40)

    def _receive(self) -> None:
        if self._pending is None or not self.isVisible():
            return
        try:
            reply = self._replies.get_nowait()
        except Empty:
            return
        self._poll.stop()
        cancelled, self._pending = self._pending, None
        if cancelled.is_set():
            self._load()
            return
        self.refresh.setEnabled(True)
        self.report.setEnabled(True)
        self.folder.setEnabled(True)
        if isinstance(reply, Path):
            self.note.setText("Folder opened." if _open(reply) else "Could not open the folder.")
        elif isinstance(reply, LogTail):
            self._tail = reply
            days = sorted({line.time.date() for line in reply.lines}, reverse=True)
            topics = sorted({line.topic for line in reply.lines})
            _choices(
                self.day,
                [
                    (day.isoformat(), display_date(day) if viewing_draft() else day.isoformat())
                    for day in days
                ],
            )
            _choices(
                self.topic,
                [(topic, _TOPICS[topic]() if topic in _TOPICS else topic) for topic in topics],
            )
            self._render()
        else:
            self._tail = LogTail(())
            self.lines.show_entries(())
            self.copy.setEnabled(False)
            self.follow.setChecked(False)
            self.note.setText("The diagnostics folder is unavailable. Choose Refresh to retry.")
        self._schedule()

    def _render(self) -> None:
        query = self.search.text().strip().casefold()
        day, kind, topic = self.day.currentData(), self.kind.currentData(), self.topic.currentData()
        visible = tuple(
            line
            for line in self._tail.lines
            if (day is None or day == line.day)
            and (kind is None or kind == line.kind)
            and (topic is None or topic == line.topic)
            and query in line.text.casefold()
        )
        self.lines.show_entries(visible)
        self.copy.setEnabled(bool(visible))
        total = len(self._tail.lines)
        message = f"{len(visible)} of {total} recent entries shown."
        if not total:
            message = "No recent entries. Check Diagnostics in Settings."
        if self._tail.incomplete:
            message += " Some entries could not be read."
        self.note.setText(message)

    def _copy_visible(self) -> None:
        if self.isVisible() and (text := self.lines.toPlainText()):
            _copy(text)
            self.note.setText("Copied the visible summaries.")
