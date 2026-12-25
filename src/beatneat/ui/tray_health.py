"""The status icon's on-demand Health window. It only renders verified observations."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal

from PySide6.QtCore import Qt
from PySide6.QtGui import QCloseEvent, QGuiApplication, QKeyEvent, QResizeEvent
from PySide6.QtWidgets import (
    QApplication,
    QBoxLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTabBar,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.service_control import View
from beatneat.application.tray_health import HealthFacts
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.theme import THEME_TOKENS, resolve_theme
from beatneat.ui.tray_icon import badge, icon_state

if TYPE_CHECKING:
    from beatneat.application.local_mirror import Mirror
    from beatneat.ui.tray_logs import LogPage

type Destination = Literal["desktop", "backups"]


@dataclass(frozen=True, slots=True)
class _Row:
    title: str
    detail: str
    help: str = ""
    destination: Destination | None = None
    checked: bool = True


_UNAVAILABLE = {
    "occupied": _Row(
        "Another program has the server address",
        "BeatNeat could not verify the program using this address.",
        "Check which program is running before trying again.",
    ),
    "unreachable": _Row(
        "The server did not answer",
        "BeatNeat could not verify the local server.",
        "Choose Check now to retry. After an update, reopen this icon "
        "and check that both versions match.",
    ),
    "down": _Row(
        "The server stopped unexpectedly",
        "The last server process has exited.",
        "Choose Start in BeatNeat status, then check again.",
    ),
    "stopped": _Row(
        "Background server",
        "Stopped. Choose Start in BeatNeat status to check it again.",
        checked=False,
    ),
    "starting": _Row(
        "Background server",
        "Starting. Check again when the server is ready.",
        checked=False,
    ),
    "stopping": _Row(
        "Background server",
        "Stopping safely. Check again after the next start.",
        checked=False,
    ),
}
_WRITER = {
    "server": "The background server",
    "window": "The BeatNeat window",
    "another": "Another program",
    "unknown": "Waiting for permission to change files",
}


def _stamp(value: int) -> str:
    return datetime.fromtimestamp(value, UTC).astimezone().strftime("%d %b %Y, %H:%M")


def _age(now: int, when: int) -> str:
    seconds = now - when
    if seconds < 0:
        return f"at {_stamp(when)}"
    if seconds < 60:
        return "just now"
    for step, word in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if seconds >= step:
            number = seconds // step
            return f"{number:,} {word}{'s' if number != 1 else ''} ago"
    return "just now"


def _size(value: int) -> str:
    for scale, suffix in ((2**40, "TB"), (2**30, "GB"), (2**20, "MB")):
        if value >= scale:
            return f"{value / scale:,.1f} {suffix}"
    return f"{value:,} bytes"


def _backup(facts: HealthFacts, now: int) -> _Row:
    when, size = facts.backup_time, facts.backup_bytes
    if when is None or size is None:
        return _Row(
            "No database backup on record",
            "BeatNeat has no record of a verified database backup.",
            "Open backups and choose when to make a copy.",
            "backups",
        )
    detail = f"{_stamp(when)} · {_size(size)}"
    if now - when > facts.backup_days * 86400:
        return _Row(
            "The database backup is overdue",
            f"Last recorded backup · {detail}",
            f"Home asks for a backup every {facts.backup_days} days.",
            "backups",
        )
    return _Row("Last backup recorded", detail)


def _space(facts: HealthFacts) -> _Row:
    disks = facts.disks()
    sizes = [f"{name} · {_size(free)} of {_size(total)} free" for name, free, total in disks]
    if facts.database_bytes is not None:
        sizes.append(f"Database · {_size(facts.database_bytes)}")
    detail = " · ".join(sizes)
    low = [name for name, free, total in disks if free * 100 < total * facts.minimum_percent]
    if low:
        return _Row(
            "Disk space is low",
            detail,
            f"{' and '.join(low)} · Less than {facts.minimum_percent} % free. "
            "Make room before changing files.",
        )
    if any(free * 100 < total * facts.warn_percent for _, free, total in disks):
        return _Row("Disk space · Getting low", detail, checked=False)
    if facts.data_free is None:
        return _Row(
            "Disk space is unknown", detail, "Check that the data drive is available and retry."
        )
    return _Row("Disk space", detail)


def _folders(facts: HealthFacts, requested: bool) -> _Row:
    if facts.folders is None or facts.reached is None or facts.checked is None:
        if requested:
            return _Row(
                "Music folders could not be checked",
                "The check could not finish.",
                "Choose Check now to retry.",
            )
        return _Row("Music folders", "Choose Check now to try the saved folders.", checked=False)
    if not facts.folders:
        return _Row("Music folders", "No folders saved", checked=False)
    detail = f"{facts.reached:,} of {facts.folders:,} reached"
    if facts.checked < facts.folders:
        detail += f" · {facts.folders - facts.checked:,} still unchecked"
        if facts.reached == facts.checked:
            return _Row(
                "The folder check ran out of time",
                detail,
                "Choose Check now to try again.",
            )
    if facts.reached < facts.folders:
        return _Row(
            "Some music folders did not answer",
            detail,
            "Check the drive or connection, then choose Check now to retry.",
        )
    return _Row("Music folders", detail)


def _recovery(facts: HealthFacts, attention: bool) -> _Row:
    count = facts.interrupted
    when = f"Checked {_stamp(facts.recovery_time)}" if facts.recovery_time else "At startup"
    if attention or count or facts.step_failures or facts.earlier:
        title = "A startup check could not finish"
        if count:
            title = f"{count:,} interrupted change{'s' if count != 1 else ''} at startup"
        elif not attention and not facts.step_failures:
            title = "Check earlier failures"
        if facts.step_failures:
            when += f" · {facts.step_failures:,} unsuccessful checks"
        if facts.earlier:
            when += f" · {facts.earlier:,} earlier failure{'s' if facts.earlier != 1 else ''}"
        return _Row(title, when, "Open Activity to see which changes still need you.", "desktop")
    if count is None:
        return _Row("Startup checks", "No result available", checked=False)
    return _Row("Startup checks", when)


def _rows(view: View, now: int, requested: bool, mirror: Mirror | None) -> list[_Row]:
    rows = []
    observed, facts = view.observation, view.health
    if view.state in _UNAVAILABLE or observed is None:
        rows.append(_UNAVAILABLE.get(view.state, _UNAVAILABLE["unreachable"]))
    else:
        status = observed.status
        running = "Running" if not observed.since else f"Running since {_stamp(observed.since)}"
        rows.append(_Row("Background server", running))
        rows.append(
            _Row("Who may change files", _WRITER[status.writer], checked=status.writer != "unknown")
        )
        if status.update:
            rows.append(
                _Row(
                    "An update is waiting",
                    "The server needs a restart.",
                    "Open BeatNeat and follow the update instructions.",
                )
            )
        if facts is None:
            rows.append(
                _Row(
                    "Health details are unavailable",
                    "The server answered without these checks.",
                    "Choose Check now to retry. If this continues, check that both versions match.",
                )
            )
        else:
            rows.extend(
                (
                    _recovery(facts, status.attention),
                    _space(facts),
                    _folders(facts, requested),
                    _backup(facts, now),
                )
            )
            if facts.invalid_acoustid_application:
                rows.append(
                    _Row(
                        "AcoustID application key",
                        "The built-in application key is invalid. BeatNeat ignores it.",
                        "Use your own application key in Settings > Identification and research "
                        "> Online sources.",
                    )
                )
            if facts.backup_shortfall and facts.backup_required is not None:
                rows.append(
                    _Row(
                        "Data drive",
                        "Not enough room for the next backup of the database "
                        f"({_size(facts.backup_required)}).",
                        "Make room or choose a different drive for the next backup.",
                        "backups",
                    )
                )
            if facts.plex_answered is not None:
                rows.append(_Row("Plex", f"Last answered {_age(now, facts.plex_answered)}"))
            elif facts.plex_failed is not None:
                rows.append(
                    _Row(
                        "Plex",
                        f"Did not answer · {_age(now, facts.plex_failed)}",
                        "Check Plex in BeatNeat. This icon only watches it.",
                    )
                )
    if mirror is not None and mirror.saved.target is not None:
        summary = mirror.summary().removeprefix("MusicBrainz · ")
        if not mirror.allowed:
            summary = "Only watching · " + summary
        if (
            mirror.issue
            or not mirror.health
            or not mirror.health.lookup
            or not mirror.health.search
        ):
            rows.append(
                _Row(
                    "MusicBrainz copy",
                    summary,
                    "Allow time for search to start, then choose Check now.",
                )
            )
        else:
            rows.append(_Row("MusicBrainz copy", summary))
    return rows


def _label(text: str, style: str) -> QLabel:
    label = QLabel(text)
    label.setObjectName(style)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    label.setWordWrap(True)
    return label


def _button(text: str) -> QPushButton:
    button = QPushButton(text)
    button.setMinimumSize(28, 28)
    button.setAccessibleName(text)
    button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    return button


class HealthWindow(QWidget):
    """A local window. Health never polls folders or opens the library."""

    def __init__(self, check: Callable[[], None], launch: Callable[[Destination], None]) -> None:
        super().__init__()
        register_bundled_fonts()
        self.setWindowTitle("BeatNeat health and logs")
        self.setAccessibleName(self.windowTitle())
        self.setObjectName("healthWindow")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.resize(690, 545)
        self._launch = launch
        self._layouts: list[QBoxLayout] = []
        self._labels: list[QLabel] = []
        layout = self._body_layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 12)
        layout.setSpacing(12)
        self._report_view: View | None = None
        header = self._header = QHBoxLayout()
        header.setSpacing(14)
        self.logs: LogPage | None = None
        self.tabs = QTabBar()
        self.tabs.setAccessibleName("Health and logs")
        self.tabs.addTab("Health")
        self.tabs.addTab("Logs")
        self.tabs.setExpanding(False)
        self.tabs.setDrawBase(False)
        self.tabs.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        header.addWidget(self.tabs)
        self.summary = _label("", "note")
        header.addWidget(self.summary, 1)
        self.check = _button("Check now")
        self.check.setToolTip(
            "Refresh the details and check whether the saved music folders can be reached."
        )
        self.check.clicked.connect(check)
        header.addWidget(self.check)
        layout.addLayout(header)
        self.checks_area = QScrollArea()
        self.checks_area.setAccessibleName("Health checks")
        self.checks_area.setWidgetResizable(True)
        self.checks_area.setFrameShape(QFrame.Shape.NoFrame)
        self.checks_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        layout.addWidget(self.checks_area, 1)
        self.tabs.currentChanged.connect(self._tab)
        self._theme()
        QGuiApplication.styleHints().colorSchemeChanged.connect(self._theme)

    def _tab(self, index: int) -> None:
        self.summary.setVisible(index == 0)
        self.check.setVisible(index == 0)
        self.checks_area.setVisible(index == 0)
        if index and self.logs is None:
            from beatneat.ui.tray_logs import LogPage

            self.logs = LogPage(lambda: self._report_view)
            self._header.addWidget(self.logs.report, 1, Qt.AlignmentFlag.AlignRight)
            self._body_layout.addWidget(self.logs, 1)
        if self.logs is not None:
            self.logs.report.setVisible(index == 1)
            self.logs.setVisible(index == 1)

    def closeEvent(self, event: QCloseEvent) -> None:
        self.tabs.setCurrentIndex(0)
        super().closeEvent(event)

    def _theme(self) -> None:
        self._dark = QGuiApplication.styleHints().colorScheme() != Qt.ColorScheme.Light
        c = THEME_TOKENS[resolve_theme("system", windows_dark=self._dark)]
        points = max(10.0, QApplication.font().pointSizeF())
        self.setStyleSheet(f"""
            QWidget {{ font: {points:g}pt "IBM Plex Sans";
                color: {c["text"]}; background: transparent; }}
            QWidget#healthWindow, QDialog#helpReport {{ background: {c["surface"]}; }}
            QTabBar::tab {{ font-weight: 600; border-radius: 7px; padding: 6px 13px;
                min-height: 18px; background: {c["raised"]}; border: 2px solid transparent; }}
            QTabBar::tab:selected {{
                background: {c["accent"]}; color: {c["accent_ink"]}; }}
            QTabBar::tab:focus {{ border-color: {c["focus"]}; }}
            QTableWidget, QPlainTextEdit, QLineEdit, QComboBox, QComboBox QAbstractItemView {{
                background: {c["sunk"]}; border: 1px solid {c["line_strong"]};
                padding: 3px 6px; border-radius: 5px;
                selection-background-color: {c["accent"]}; selection-color: {c["accent_ink"]}; }}
            QTableWidget:focus, QPlainTextEdit:focus, QLineEdit:focus, QComboBox:focus {{
                border: 2px solid {c["focus"]}; }}
            QTableWidget {{ padding: 0; gridline-color: {c["line"]}; }}
            QHeaderView::section {{ background: {c["raised"]}; color: {c["text2"]};
                padding: 4px 5px; border: 0; font-weight: 600; }}
            QLabel#name {{ font-weight: 600; }}
            QLabel#note {{ color: {c["text2"]}; }}
            QLabel#foot {{ color: {c["text2"]}; font-size: {points * 0.92:g}pt; }}
            QFrame#issues {{ border-radius: 8px; border: 1px solid {c["accent"]};
                background: {c["accent_bg"]}; }}
            QFrame#nextRow {{ border-top: 1px solid {c["line"]}; }}
            QLabel#mark {{ font-weight: 600; border-radius: 11px; color: {c["ok"]};
                background: {c["ok_bg"]}; }}
            QLabel#attention {{ font-weight: 600; border-radius: 11px; color: {c["accent2"]};
                border: 1px solid {c["accent"]}; }}
            QLabel#idle {{ color: {c["text2"]}; }}
            QPushButton {{ border-radius: 6px; border: 1px solid {c["line_strong"]};
                padding: 3px 10px; background: {c["raised"]}; font-weight: 600; }}
            QPushButton#primary, QPushButton:checked {{
                color: {c["accent_ink"]}; background: {c["accent"]}; }}
            QPushButton:hover {{ background: {c["raised2"]}; }}
            QPushButton#primary:hover, QPushButton:checked:hover {{ background: {c["accent2"]}; }}
            QPushButton:disabled {{ color: {c["muted"]}; border-color: {c["line"]}; }}
            QPushButton:focus {{ border: 2px solid {c["focus"]}; }}
            QPushButton#primary:focus {{ border: 2px solid {c["text"]}; }}
            QScrollBar:vertical {{ background: {c["sunk"]}; width: 14px; margin: 0; }}
            QScrollBar::handle:vertical {{ background: {c["muted"]}; min-height: 28px;
                margin: 3px; border-radius: 4px; }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: none; }}
        """)
        if self.logs is not None:
            self.logs.lines.update_colors()

    def _row(self, parent: QVBoxLayout, item: _Row, *, first: bool) -> None:
        row = QFrame()
        row.setObjectName("firstRow" if first else "nextRow")
        parent.addWidget(row)
        line = QHBoxLayout(row)
        pad = 12 if item.help else 9
        line.setContentsMargins(14, pad, 14, pad)
        line.setSpacing(12)
        mark = QLabel("!" if item.help else "✓" if item.checked else "·")
        mark.setObjectName("attention" if item.help else "mark" if item.checked else "idle")
        mark.setAccessibleName(
            "Needs attention" if item.help else "Checked" if item.checked else "Not checked"
        )
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        size = max(22, mark.fontMetrics().height() + 2)
        mark.setFixedSize(size, size)
        line.addWidget(
            mark, 0, Qt.AlignmentFlag.AlignTop if item.help else Qt.AlignmentFlag.AlignVCenter
        )
        body = QHBoxLayout()
        self._layouts.append(body)
        line.addLayout(body, 1)
        title = _label(item.title, "name")
        if item.help:
            text = QVBoxLayout()
            text.setSpacing(3)
            text.addWidget(title)
            if item.detail:
                text.addWidget(_label(item.detail, "note"))
            text.addWidget(_label(item.help, "help"))
            body.addLayout(text, 1)
            if destination := item.destination:
                button = _button("Open BeatNeat" if destination == "desktop" else "Open backups")
                if destination == "desktop":
                    button.setObjectName("primary")
                button.clicked.connect(lambda: self._launch(destination))
                body.addWidget(button, 0, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        else:
            self._labels.append(title)
            title.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
            body.addWidget(title)
            body.addWidget(_label(item.detail, "note"), 1)

    def _fit(self) -> None:
        narrow = self.width() < 610 or QApplication.font().pointSizeF() > 12
        for line in self._layouts:
            line.setDirection(
                QBoxLayout.Direction.TopToBottom if narrow else QBoxLayout.Direction.LeftToRight
            )
            line.setSpacing(4 if narrow else 12)
        column = max(
            (label.fontMetrics().horizontalAdvance(label.text()) + 4 for label in self._labels),
            default=0,
        )
        for label in self._labels:
            label.setMinimumWidth(0 if narrow else max(174, column))

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._fit()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)

    def checking(self) -> None:
        self._report_view = None
        self._labels.clear()
        self._layouts.clear()
        self.checks_area.setWidget(QWidget())
        self.check.setEnabled(False)
        self.summary.setText("Checking…")

    def display(
        self, view: View, *, folders: bool, mirror: Mirror | None, now: int | None = None
    ) -> None:
        if now is None:
            now = int(datetime.now(UTC).timestamp())
        self._report_view = view
        rows = _rows(view, now, folders, mirror)
        issues = [r for r in rows if r.help]
        others = [r for r in rows if not r.help]
        total = len(rows)
        summary = (
            f"{len(issues)} of {total} checks need you." if issues else "No problems reported."
        )
        if not issues and not any(row.checked for row in rows):
            summary = "Waiting for the server."
        elif len(issues) == 1:
            summary = "1 check needs you."
        clock = datetime.fromtimestamp(now, UTC).astimezone()
        self.summary.setText(f"{summary} Last look · {clock:%H:%M}")
        state, step = icon_state(view)
        self.setWindowIcon(badge("attention" if issues else state, dark=self._dark, step=step))
        self._labels.clear()
        self._layouts.clear()
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(1, 1, 1, 1)
        layout.setSpacing(8)
        if issues:
            group = QFrame()
            group.setObjectName("issues")
            problem = QVBoxLayout(group)
            problem.setContentsMargins(1, 1, 1, 1)
            problem.setSpacing(0)
            for i, item in enumerate(issues):
                self._row(problem, item, first=i == 0)
            layout.addWidget(group)
        if others:
            lines = QVBoxLayout()
            lines.setSpacing(0)
            for i, item in enumerate(others):
                self._row(lines, item, first=i == 0)
            layout.addLayout(lines)
        note = _label(
            "Opening this window checks the server once. "
            "Choose Check now to check the music folders and the recovery drive. "
            "This can wake a sleeping drive.",
            "foot",
        )
        note.setContentsMargins(14, 4, 14, 4)
        layout.addWidget(note)
        layout.addStretch()
        self._fit()
        self.checks_area.setWidget(content)
        self.check.setEnabled(True)
        if self.check.isVisible():
            self.check.setFocus(Qt.FocusReason.OtherFocusReason)
