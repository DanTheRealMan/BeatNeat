"""The status icon's on-demand Health window. It only renders verified observations."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal

from PySide6.QtCore import QDateTime, Qt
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
from beatneat.messages import display_number, text_locale
from beatneat.ui import messages_tray_health as msg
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
    state: Literal["checked", "unchecked", "info", "warning"] = "checked"


def _unavailable() -> dict[str, _Row]:
    return {
        "occupied": _Row(
            msg.TRAY_HEALTH_OCCUPIED(),
            msg.TRAY_HEALTH_VERIFY(),
            msg.TRAY_HEALTH_RETRY(),
        ),
        "unreachable": _Row(
            msg.TRAY_HEALTH_SILENT(),
            msg.TRAY_HEALTH_LOCAL(),
            msg.TRAY_HEALTH_VERSIONS(),
        ),
        "down": _Row(
            msg.TRAY_HEALTH_DOWN(),
            msg.TRAY_HEALTH_EXIT(),
            msg.TRAY_HEALTH_START(),
        ),
        "stopped": _Row(
            msg.TRAY_HEALTH_SERVER(),
            msg.TRAY_HEALTH_STOPPED(),
            state="unchecked",
        ),
        "starting": _Row(
            msg.TRAY_HEALTH_SERVER(),
            msg.TRAY_HEALTH_STARTING(),
            state="unchecked",
        ),
        "stopping": _Row(
            msg.TRAY_HEALTH_SERVER(),
            msg.TRAY_HEALTH_STOPPING(),
            state="unchecked",
        ),
    }


_WRITER = {
    "server": msg.TRAY_HEALTH_WRITER,
    "window": msg.TRAY_HEALTH_WINDOW,
    "another": msg.TRAY_HEALTH_ANOTHER,
    "unknown": msg.TRAY_HEALTH_PERMISSION,
}


def _stamp(value: int) -> str:
    return text_locale().toString(QDateTime.fromSecsSinceEpoch(value), "dd MMM yyyy, HH:mm")


def _age(now: int, when: int) -> str:
    seconds = now - when
    if seconds < 0:
        return msg.TRAY_HEALTH_AT(time=_stamp(when))
    if seconds < 60:
        return msg.TRAY_HEALTH_NOW()
    for step, word in (
        (86400, msg.TRAY_HEALTH_DAYS),
        (3600, msg.TRAY_HEALTH_HOURS),
        (60, msg.TRAY_HEALTH_MINUTES),
    ):
        if seconds >= step:
            number = seconds // step
            return word(n=number, count=number)
    return msg.TRAY_HEALTH_NOW()


def _size(value: int) -> str:
    for scale, suffix in ((2**40, "TB"), (2**30, "GB"), (2**20, "MB")):
        if value >= scale:
            return f"{display_number(value / scale, decimals=1)} {suffix}"
    return msg.TRAY_HEALTH_BYTES(n=value, count=value)


def _backup(facts: HealthFacts, now: int) -> _Row:
    when, size = facts.backup_time, facts.backup_bytes
    if when is None or size is None:
        return _Row(
            msg.TRAY_HEALTH_MISSING(),
            msg.TRAY_HEALTH_RECORD(),
            msg.TRAY_HEALTH_SCHEDULE(),
            "backups",
        )
    detail = f"{_stamp(when)} · {_size(size)}"
    if now - when > facts.backup_days * 86400:
        return _Row(
            msg.TRAY_HEALTH_OVERDUE(),
            msg.TRAY_HEALTH_LAST(detail=detail),
            msg.TRAY_HEALTH_FREQUENCY(n=facts.backup_days, days=facts.backup_days),
            "backups",
        )
    return _Row(msg.TRAY_HEALTH_RECORDED(), detail)


def _space(facts: HealthFacts) -> _Row:
    names = {
        "Music": msg.TRAY_HEALTH_MUSIC(),
        "Data": msg.TRAY_HEALTH_DATA(),
        "Recovery": msg.TRAY_HEALTH_RECOVERY(),
    }
    disks = [
        (", ".join(names.get(part, part) for part in name.split(", ")), free, total)
        for name, free, total in facts.disks()
    ]
    sizes = [
        msg.TRAY_HEALTH_FREE(name=name, free=_size(free), total=_size(total))
        for name, free, total in disks
    ]
    if facts.database_bytes is not None:
        sizes.append(msg.TRAY_HEALTH_DATABASE(size=_size(facts.database_bytes)))
    detail = " · ".join(sizes)
    low = [name for name, free, total in disks if free * 100 < total * facts.minimum_percent]
    if low:
        return _Row(
            msg.TRAY_HEALTH_LOW(),
            detail,
            msg.TRAY_HEALTH_ROOM(
                names=msg.TRAY_HEALTH_AND().join(low), percent=facts.minimum_percent
            ),
        )
    if facts.data_free is None:
        return _Row(msg.TRAY_HEALTH_UNKNOWN(), detail, msg.TRAY_HEALTH_DRIVE())
    if any(free * 100 < total * facts.warn_percent for _, free, total in disks):
        return _Row(msg.TRAY_HEALTH_WARNING(), detail, state="warning")
    return _Row(msg.TRAY_HEALTH_SPACE(), detail)


def _folders(facts: HealthFacts, requested: bool) -> _Row:
    if facts.folders is None or facts.reached is None or facts.checked is None:
        if requested:
            return _Row(
                msg.TRAY_HEALTH_UNAVAILABLE(),
                msg.TRAY_HEALTH_INCOMPLETE(),
                msg.TRAY_HEALTH_TRY(),
            )
        return _Row(msg.TRAY_HEALTH_FOLDERS(), msg.TRAY_HEALTH_SAVED(), state="unchecked")
    if not facts.folders:
        return _Row(msg.TRAY_HEALTH_FOLDERS(), msg.TRAY_HEALTH_NONE(), state="info")
    detail = msg.TRAY_HEALTH_REACHED(reached=facts.reached, total=facts.folders)
    if facts.checked < facts.folders:
        detail += msg.TRAY_HEALTH_UNCHECKED(count=facts.folders - facts.checked)
        if facts.reached == facts.checked:
            return _Row(
                msg.TRAY_HEALTH_TIMEOUT(),
                detail,
                msg.TRAY_HEALTH_AGAIN(),
            )
    if facts.reached < facts.folders:
        return _Row(
            msg.TRAY_HEALTH_SILENT_FOLDERS(),
            detail,
            msg.TRAY_HEALTH_CONNECTION(),
        )
    return _Row(msg.TRAY_HEALTH_FOLDERS(), detail)


def _recovery(facts: HealthFacts, attention: bool) -> _Row:
    count = facts.interrupted
    when = (
        msg.TRAY_HEALTH_CHECKED_AT(time=_stamp(facts.recovery_time))
        if facts.recovery_time
        else msg.TRAY_HEALTH_STARTUP()
    )
    if attention or count or facts.step_failures or facts.earlier:
        title = msg.TRAY_HEALTH_FAILED()
        if count:
            title = msg.TRAY_HEALTH_INTERRUPTED(n=count, count=count)
        elif not attention and not facts.step_failures:
            title = msg.TRAY_HEALTH_EARLIER()
        if facts.step_failures:
            when += msg.TRAY_HEALTH_UNSUCCESSFUL(n=facts.step_failures, count=facts.step_failures)
        if facts.earlier:
            when += msg.TRAY_HEALTH_FAILURES(n=facts.earlier, count=facts.earlier)
        return _Row(title, when, msg.TRAY_HEALTH_ACTIVITY(), "desktop")
    if count is None:
        return _Row(msg.TRAY_HEALTH_CHECKS(), msg.TRAY_HEALTH_NO_RESULT(), state="unchecked")
    return _Row(msg.TRAY_HEALTH_CHECKS(), when)


def _rows(view: View, now: int, requested: bool, mirror: Mirror | None) -> list[_Row]:
    rows = []
    observed, facts = view.observation, view.health
    unavailable = _unavailable()
    if view.state in unavailable or observed is None:
        rows.append(unavailable.get(view.state, unavailable["unreachable"]))
    else:
        status = observed.status
        running = (
            msg.TRAY_HEALTH_RUNNING()
            if not observed.since
            else msg.TRAY_HEALTH_SINCE(time=_stamp(observed.since))
        )
        rows.append(_Row(msg.TRAY_HEALTH_SERVER(), running))
        rows.append(
            _Row(
                msg.TRAY_HEALTH_WHO(),
                _WRITER[status.writer](),
                state="unchecked" if status.writer == "unknown" else "checked",
            )
        )
        if status.update:
            rows.append(
                _Row(
                    msg.TRAY_HEALTH_UPDATE(),
                    msg.TRAY_HEALTH_RESTART(),
                    msg.TRAY_HEALTH_INSTRUCTIONS(),
                )
            )
        if facts is None:
            rows.append(
                _Row(
                    msg.TRAY_HEALTH_DETAILS(),
                    msg.TRAY_HEALTH_ANSWERED(),
                    msg.TRAY_HEALTH_MATCH(),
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
            if requested and facts.recovery_chosen and facts.recovery_free is None:
                rows.append(
                    _Row(
                        msg.TRAY_HEALTH_RECOVERY(),
                        msg.TRAY_HEALTH_RECOVERY_DRIVE(),
                        msg.TRAY_HEALTH_TRY(),
                    )
                )
            if facts.invalid_acoustid_application:
                rows.append(
                    _Row(
                        msg.TRAY_HEALTH_KEY(),
                        msg.TRAY_HEALTH_INVALID(),
                        msg.TRAY_HEALTH_OWN(),
                    )
                )
            if facts.backup_shortfall and facts.backup_required is not None:
                rows.append(
                    _Row(
                        msg.TRAY_HEALTH_DATA_DRIVE(),
                        msg.TRAY_HEALTH_SHORT(size=_size(facts.backup_required)),
                        msg.TRAY_HEALTH_OTHER(),
                        "backups",
                    )
                )
            if facts.plex_answered is not None:
                rows.append(
                    _Row("Plex", msg.TRAY_HEALTH_LAST_ANSWER(age=_age(now, facts.plex_answered)))
                )
            elif facts.plex_failed is not None:
                rows.append(
                    _Row(
                        "Plex",
                        msg.TRAY_HEALTH_MISSING_ANSWER(age=_age(now, facts.plex_failed)),
                        msg.TRAY_HEALTH_PLEX(),
                    )
                )
    if mirror is not None and mirror.saved.target is not None:
        summary = mirror.summary().removeprefix("MusicBrainz · ")
        if not mirror.allowed:
            summary = msg.TRAY_HEALTH_WATCH() + summary
        if (
            mirror.issue
            or not mirror.health
            or not mirror.health.lookup
            or not mirror.health.search
        ):
            rows.append(
                _Row(
                    msg.TRAY_HEALTH_COPY(),
                    summary,
                    msg.TRAY_HEALTH_ALLOW(),
                )
            )
        else:
            rows.append(_Row(msg.TRAY_HEALTH_COPY(), summary))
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
        self.setWindowTitle(msg.TRAY_HEALTH_TITLE())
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
        self.tabs.setAccessibleName(msg.TRAY_HEALTH_TABS())
        self.tabs.addTab(msg.TRAY_HEALTH_HEALTH())
        self.tabs.addTab(msg.TRAY_HEALTH_LOGS())
        self.tabs.setExpanding(False)
        self.tabs.setDrawBase(False)
        self.tabs.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        header.addWidget(self.tabs)
        self.summary = _label("", "note")
        header.addWidget(self.summary, 1)
        self.check = _button(msg.TRAY_HEALTH_CHECK())
        self.check.setToolTip(msg.TRAY_HEALTH_REFRESH())
        self.check.clicked.connect(check)
        header.addWidget(self.check)
        layout.addLayout(header)
        self.checks_area = QScrollArea()
        self.checks_area.setAccessibleName(msg.TRAY_HEALTH_HEALTH_CHECKS())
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
        checked = item.state == "checked"
        mark = QLabel("!" if item.help else "✓" if checked else "·")
        mark.setObjectName("attention" if item.help else "mark" if checked else "idle")
        mark.setAccessibleName(
            msg.TRAY_HEALTH_ATTENTION()
            if item.help
            else msg.TRAY_HEALTH_CHECKED()
            if checked
            else msg.TRAY_HEALTH_NOT_CHECKED()
            if item.state == "unchecked"
            else item.title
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
                button = _button(
                    msg.TRAY_HEALTH_OPEN()
                    if destination == "desktop"
                    else msg.TRAY_HEALTH_BACKUPS()
                )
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
        self.summary.setText(msg.TRAY_HEALTH_CHECKING())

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
        if len(issues) == 1:
            summary = msg.TRAY_HEALTH_ONE()
        elif issues:
            summary = msg.TRAY_HEALTH_ISSUES(count=len(issues), total=total)
        elif not any(row.state == "checked" for row in rows):
            summary = msg.TRAY_HEALTH_WAITING()
        elif any(row.state == "unchecked" for row in rows):
            summary = msg.TRAY_HEALTH_NO_ANSWER() if folders else msg.TRAY_HEALTH_PARTIAL()
        elif any(row.state == "warning" for row in rows):
            summary = msg.TRAY_HEALTH_GETTING_LOW()
        else:
            summary = msg.TRAY_HEALTH_CLEAR()
        clock = datetime.fromtimestamp(now, UTC).astimezone()
        self.summary.setText(msg.TRAY_HEALTH_LOOK(summary=summary, time=clock.strftime("%H:%M")))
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
            msg.TRAY_HEALTH_FOOT(),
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
