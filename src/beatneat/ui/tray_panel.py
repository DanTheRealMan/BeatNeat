"""The small status window. All actions use the existing local server controller."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime

from PySide6.QtCore import QDate, QDateTime, QEvent, QObject, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QCursor, QGuiApplication, QHideEvent, QKeyEvent
from PySide6.QtWidgets import (
    QApplication,
    QBoxLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.service_control import Command, Instance, JobCommand, View, Work
from beatneat.messages import display_number, text_locale, viewing_draft
from beatneat.ui import job_choices
from beatneat.ui import messages_tray_panel as msg
from beatneat.ui import review_messages as words
from beatneat.ui.activity_jobs import job_name
from beatneat.ui.fonts import register_bundled_fonts
from beatneat.ui.layout_items import layout_widgets
from beatneat.ui.theme import THEME_TOKENS, resolve_theme
from beatneat.ui.tray import UPDATE_HELP, Menu, lines, progress_text
from beatneat.ui.tray_icon import badge, icon_state


def panel_rect(icon: QRect, area: QRect, size: QSize, screen: QRect | None = None) -> QRect:
    """Use logical screen coordinates, including screens with a negative origin."""
    # An overflow icon can be well inside the screen. Use the space the shell
    # reserved for the taskbar even when the flyout is near a different edge.
    if screen is not None and screen != area:
        margins = {
            "top": area.top() - screen.top(),
            "bottom": screen.bottom() - area.bottom(),
            "left": area.left() - screen.left(),
            "right": screen.right() - area.right(),
        }
        inset = area.adjusted(12, 12, -12, -12)
        width, height = min(size.width(), inset.width()), min(size.height(), inset.height())
        rect = QRect(0, 0, width, height)
        rect.moveRight(max(inset.left() + width - 1, min(inset.right(), icon.right())))
        rect.moveTop(
            max(inset.top(), min(inset.bottom() - height + 1, icon.center().y() - height // 2))
        )
        edge = max(margins, key=lambda side: margins[side])
        if edge == "top":
            rect.moveTop(inset.top())
        elif edge == "bottom":
            rect.moveBottom(inset.bottom())
        elif edge == "left":
            rect.moveLeft(inset.left())
        else:
            rect.moveRight(inset.right())
        return rect
    width, height = min(size.width(), area.width()), min(size.height(), area.height())
    space = {
        "above": icon.top() - area.top(),
        "below": area.bottom() - icon.bottom(),
        "left": icon.left() - area.left(),
        "right": area.right() - icon.right(),
    }
    # Open inwards from the nearest taskbar edge, including auto-hidden taskbars.
    edge = min(space, key=lambda side: space[side])
    x, y = icon.right() - width + 1, icon.top() - height - 8
    if edge == "above":
        y = icon.bottom() + 9
    elif edge in {"left", "right"}:
        x = icon.right() + 9 if edge == "left" else icon.left() - width - 8
        y = icon.center().y() - height // 2
    return QRect(
        max(area.left(), min(x, area.right() - width + 1)),
        max(area.top(), min(y, area.bottom() - height + 1)),
        width,
        height,
    )


def _label(text: str = "", role: str = "detail") -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    label.setObjectName(role)
    label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    return label


def _button(text: str, name: str, click: Callable[[], None]) -> QPushButton:
    button = QPushButton(text)
    button.setAccessibleName(name)
    button.setMinimumSize(28, 28)
    button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
    button.clicked.connect(click)
    return button


def _section(parent: QVBoxLayout, name: str) -> tuple[QFrame, QVBoxLayout]:
    section = QFrame()
    section.setObjectName(name)
    layout = QVBoxLayout(section)
    layout.setContentsMargins(16, 11, 16, 11)
    layout.setSpacing(7)
    parent.addWidget(section)
    return section, layout


def _row(parent: QVBoxLayout) -> QHBoxLayout:
    layout = QHBoxLayout()
    layout.setSpacing(8)
    parent.addLayout(layout)
    return layout


def _name_and_badge(parent: QVBoxLayout, text: str) -> tuple[QHBoxLayout, QLabel, QLabel]:
    row = _row(parent)
    name = _label(text, "name")
    name.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
    row.addWidget(name)
    tag = QLabel()
    tag.setContentsMargins(6, 1, 6, 1)
    tag.setIndent(0)
    tag.setTextFormat(Qt.TextFormat.PlainText)
    tag.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    row.addWidget(tag, 0, Qt.AlignmentFlag.AlignLeft)
    row.addStretch()
    return row, name, tag


def _set_badge(tag: QLabel, text: str, active: bool) -> None:
    tag.setVisible(bool(text))
    tag.setText(text)
    role = "running" if active else "inactive"
    if tag.objectName() != role:
        tag.setObjectName(role)
        tag.style().unpolish(tag)
        tag.style().polish(tag)
        tag.updateGeometry()


def _job_unit(unit: str, count: int) -> str:
    if viewing_draft():
        return job_choices._unit(unit, count)
    return unit.removesuffix("s") if count == 1 else unit


def _details(view: View) -> tuple[str, str, str]:
    """Keep unknown ownership and unknown progress distinct from idleness."""
    observed = view.observation
    if observed is None:
        if view.newer_library:
            return msg.TRAY_PANEL_STOPPED(), words.DIALOG_NEWER_LIBRARY(), ""
        return {
            "occupied": (
                msg.TRAY_PANEL_BUSY(),
                msg.TRAY_PANEL_ADDRESS(),
                msg.TRAY_PANEL_STATUS_ONLY(),
            ),
            "unreachable": (msg.TRAY_PANEL_UNKNOWN(), UPDATE_HELP[0](), UPDATE_HELP[1]()),
            "down": (msg.TRAY_PANEL_STOPPED(), msg.TRAY_PANEL_CHECK(), msg.TRAY_PANEL_DOWN()),
            "starting": (
                msg.TRAY_PANEL_STARTING(),
                msg.TRAY_PANEL_WAITING(),
                msg.TRAY_PANEL_INSTALLATION(),
            ),
        }.get(view.state, (msg.TRAY_PANEL_STOPPED(), msg.TRAY_PANEL_STILL(), msg.TRAY_PANEL_HERE()))
    status = observed.status
    job = status.work
    parts = []
    if job.running:
        parts.append(msg.TRAY_PANEL_JOBS(n=job.running, count=job.running))
    if job.waiting:
        waiting = msg.TRAY_PANEL_WAITS if parts else msg.TRAY_PANEL_WAITING_JOBS
        parts.append(waiting(n=job.waiting, count=job.waiting))
    if job.paused:
        parts.append(msg.TRAY_PANEL_PAUSED(count=job.paused))
    summary = ", ".join(parts)
    label = msg.TRAY_PANEL_RUNNING()
    if status.starting:
        label, summary = msg.TRAY_PANEL_STARTING(), status.starting
    elif status.stopping or observed.exiting:
        label = msg.TRAY_PANEL_STOPPING()
        summary = summary or msg.TRAY_PANEL_FINISHING()
    elif status.writing:
        summary = " · ".join([msg.TRAY_PANEL_WRITING(), *parts])
    elif status.attention:
        summary = summary or msg.TRAY_PANEL_RECOVERY()
    elif status.update:
        summary = summary or msg.TRAY_PANEL_UPDATE()
    detail = {
        "server": msg.TRAY_PANEL_CHANGE(),
        "window": msg.TRAY_PANEL_WINDOW(),
        "another": msg.TRAY_PANEL_ANOTHER(),
        "unknown": msg.TRAY_PANEL_LOCAL(),
    }[status.writer]
    if observed.since is not None and not status.starting:
        when = datetime.fromtimestamp(observed.since, UTC).astimezone()
        day = (
            msg.TRAY_PANEL_TODAY()
            if when.date() == datetime.now().date()
            else msg.TRAY_PANEL_ON(
                day=text_locale().toString(QDate(when.year, when.month, when.day), "dd MMM")
            )
        )
        detail = msg.TRAY_PANEL_SINCE(time=when.strftime("%H:%M"), day=day, detail=detail)
    if observed.instance.origin == "scheduler":
        detail += msg.TRAY_PANEL_SCHEDULER()
    elif observed.instance.origin == "terminal":
        detail += msg.TRAY_PANEL_TERMINAL()
    return label, summary or msg.TRAY_PANEL_IDLE(), detail


class TrayPanel(QWidget):
    """Created on demand. The middle scrolls while the heading and launchers stay put."""

    dismissed = Signal()

    def __init__(self, menu: Menu) -> None:
        super().__init__()
        self.menu = menu
        self._choice: View | None = None
        self._asking = False
        self._facts_for: Instance | None = None
        self._anchor = QRect()
        self._floating = QGuiApplication.platformName() in {"windows", "xcb", "offscreen"}
        if self._floating:
            self.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle(msg.TRAY_PANEL_TITLE())
        self.setAccessibleName(self.windowTitle())
        register_bundled_fonts()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        card = QFrame()
        card.setObjectName("panel")
        outer.addWidget(card)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(1, 1, 1, 1)
        layout.setSpacing(0)

        self.header, head = _section(layout, "header")
        title = _row(head)
        self.mark = QLabel()
        title.addWidget(self.mark)
        labels = QVBoxLayout()
        labels.setSpacing(1)
        self.heading = _label(role="heading")
        self.summary = _label()
        labels.addWidget(self.heading)
        labels.addWidget(self.summary)
        title.addLayout(labels, 1)
        self.more = _button("•••", msg.TRAY_PANEL_OPTIONS(), self._more)
        self.more.setObjectName("more")
        self.more.setFixedSize(28, 28)
        title.addWidget(self.more, 0, Qt.AlignmentFlag.AlignTop)

        self.middle = QScrollArea()
        self.middle.setWidgetResizable(True)
        self.middle.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.middle.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.middle.setFrameShape(QFrame.Shape.NoFrame)
        self.body = QWidget()
        body = QVBoxLayout(self.body)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        self.middle.setWidget(self.body)
        layout.addWidget(self.middle, 1)

        self.question, ask = _section(body, "question")
        ask.addWidget(_label(msg.TRAY_PANEL_ASK(), "name"))
        ask.addWidget(_label(msg.TRAY_PANEL_EFFECT()))
        self.pause = _button(
            msg.TRAY_PANEL_PAUSE_STOP(),
            msg.TRAY_PANEL_PAUSE_SERVER(),
            lambda: self._answer("pause_stop"),
        )
        self.pause.setObjectName("primary")
        self.after = _button(
            msg.TRAY_PANEL_AFTER(), msg.TRAY_PANEL_AFTER_JOB(), lambda: self._answer("stop")
        )
        self.cancel = _button(msg.TRAY_PANEL_KEEP(), msg.TRAY_PANEL_KEEP_SERVER(), self._dismiss)
        self.options = _row(ask)
        self.options.addWidget(self.pause)
        self.options.addWidget(self.after)
        ask.addWidget(self.cancel)
        self.question.hide()

        self.update_note = _label(
            msg.TRAY_PANEL_UPDATE_NOTE(),
            "notice",
        )
        self.update_note.setContentsMargins(16, 10, 16, 10)
        body.addWidget(self.update_note)

        self.work, work = _section(body, "work")
        job = self.job_heading = _row(work)
        self.job = _label(role="name")
        self.count = _label(role="number")
        self.count.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        job.addWidget(self.job, 3)
        job.addWidget(self.count, 2)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setAccessibleName(msg.TRAY_PANEL_PROGRESS())
        self.progress.setFixedHeight(6)
        work.addWidget(self.progress)
        self.estimate = _label()
        self.job_row = _row(work)
        self.job_row.addWidget(self.estimate, 1)
        self.job_actions = QHBoxLayout()
        self.job_actions.setSpacing(8)
        self.job_row.addLayout(self.job_actions)
        self.job_action = _button(
            msg.TRAY_PANEL_PAUSE(), msg.TRAY_PANEL_PAUSE_JOB(), self._change_job
        )
        self.job_cancel = _button(
            msg.TRAY_PANEL_CANCEL(), msg.TRAY_PANEL_CANCEL_JOB(), self._cancel_job
        )
        self.job_actions.addWidget(self.job_action)
        self.job_actions.addWidget(self.job_cancel)
        self.next_jobs = _label()
        self.next_jobs.setWordWrap(False)
        self.next_jobs.installEventFilter(self)
        work.addWidget(self.next_jobs)

        _, service = _section(body, "server")
        server = self.server_row = _row(service)
        left = QVBoxLayout()
        left.setSpacing(2)
        server.addLayout(left, 1)
        self.server_heading, self.server_name, self.badge = _name_and_badge(
            left, msg.TRAY_PANEL_SERVER()
        )
        self.server_line = _label()
        left.addWidget(self.server_line)
        self.start = _button(
            msg.TRAY_PANEL_START(), msg.TRAY_PANEL_START_SERVER(), menu.start.trigger
        )
        self.start.setObjectName("primary")
        self.stop = _button(msg.TRAY_PANEL_STOP(), msg.TRAY_PANEL_STOP_SERVER(), self._stop)
        self.keep = _button(msg.TRAY_PANEL_KEEP(), msg.TRAY_PANEL_BACKGROUND(), menu.keep.trigger)
        self.server_more = _button("•••", msg.TRAY_PANEL_MORE(), self._server_menu)
        self.server_more.setObjectName("more")
        self.server_more.setFixedSize(28, 28)
        controls = QHBoxLayout()
        controls.setSpacing(8)
        for button in (self.start, self.stop, self.keep, self.server_more):
            controls.addWidget(button)
        server.addLayout(controls)

        self.mirror, copy = _section(body, "mirror")
        self.mirror_row = _row(copy)
        mirror_text = QVBoxLayout()
        mirror_text.setSpacing(2)
        self.copy_heading, self.copy_name, self.copy_badge = _name_and_badge(
            mirror_text, msg.TRAY_PANEL_COPY()
        )
        self.mirror_line = _label()
        mirror_text.addWidget(self.mirror_line)
        self.mirror_row.addLayout(mirror_text, 1)
        self.copy_action = _button(
            msg.TRAY_PANEL_START(), msg.TRAY_PANEL_START_COPY(), self._change_copy
        )
        self.mirror_more = _button("•••", msg.TRAY_PANEL_MORE_COPY(), self._mirror_menu)
        self.mirror_more.setObjectName("more")
        self.mirror_more.setFixedSize(28, 28)
        copy_controls = QHBoxLayout()
        copy_controls.setSpacing(8)
        copy_controls.addWidget(self.copy_action)
        copy_controls.addWidget(self.mirror_more)
        self.mirror_row.addLayout(copy_controls)

        self.storage, storage = _section(body, "storage")
        self.storage_row = _row(storage)
        sizes = QVBoxLayout()
        sizes.setSpacing(2)
        self.storage_row.addLayout(sizes, 1)
        self.backup = _label(role="name")
        self.space = _label()
        sizes.addWidget(self.backup)
        sizes.addWidget(self.space)
        self.backups = _button(
            msg.TRAY_PANEL_BACKUPS(),
            msg.TRAY_PANEL_OPEN_BACKUPS(),
            lambda: self.menu.dispatch("backups", self.menu.view),
        )
        self.storage_row.addWidget(self.backups)

        self.footer, foot = _section(layout, "footer")
        self.launchers = _row(foot)
        self.desktop = _button(msg.TRAY_PANEL_OPEN(), msg.TRAY_PANEL_OPEN(), menu.desktop.trigger)
        self.review = _button(msg.TRAY_PANEL_REVIEW(), menu.review.text(), menu.review.trigger)
        for button in (self.desktop, self.review):
            self.launchers.addWidget(button, 1)
        self.health = _button(
            msg.TRAY_PANEL_HEALTH(),
            msg.TRAY_PANEL_HEALTH(),
            lambda: self.menu.dispatch("health", self.menu.view),
        )
        foot.addWidget(self.health)
        self._popup = QMenu(self)
        for button in self.body.findChildren(QPushButton):
            button.installEventFilter(self)
        self._theme()
        QGuiApplication.styleHints().colorSchemeChanged.connect(self._theme)

    def _theme(self) -> None:
        self._dark = QGuiApplication.styleHints().colorScheme() != Qt.ColorScheme.Light
        points = max(10.0, QApplication.font().pointSizeF())
        large = points > 12
        for row in (
            self.server_row,
            self.server_heading,
            self.job_heading,
            self.job_row,
            self.mirror_row,
            self.copy_heading,
            self.storage_row,
        ):
            row.setDirection(
                QBoxLayout.Direction.TopToBottom if large else QBoxLayout.Direction.LeftToRight
            )
        self.count.setAlignment(
            (Qt.AlignmentFlag.AlignLeft if large else Qt.AlignmentFlag.AlignRight)
            | Qt.AlignmentFlag.AlignVCenter
        )
        for button in (self.more, self.server_more, self.mirror_more):
            side = max(28, round(2.8 * points))
            button.setFixedSize(side, side)
        c = THEME_TOKENS[resolve_theme("system", windows_dark=self._dark)]
        self.setStyleSheet(f"""
            QWidget {{ font: {points:g}pt "IBM Plex Sans"; color: {c["text"]};
                background: transparent; }}
            QFrame#panel {{ background: {c["surface"]}; border: 1px solid {c["line_strong"]};
                border-radius: 12px; }}
            QFrame#question, QFrame#work, QFrame#server, QFrame#footer, QFrame#mirror,
            QFrame#storage {{
                border-top: 1px solid {c["line"]}; }}
            QLabel#notice {{ background: {c["accent_bg"]}; }}
            QFrame#question, QFrame#footer {{ background: {c["raised"]}; }}
            QFrame#footer {{ border-bottom-left-radius: 11px; border-bottom-right-radius: 11px; }}
            QLabel#heading {{ font: 600 {points * 1.3:g}pt "Barlow"; }}
            QLabel#name {{ font-weight: 600; }}
            QLabel#detail, QLabel#number {{ color: {c["text2"]}; }}
            QLabel#running, QLabel#inactive {{ font: 600 {points * 0.9:g}pt "IBM Plex Sans";
                border-radius: 6px; background: {c["raised2"]}; }}
            QLabel#running {{ color: {c["ok"]}; background: {c["ok_bg"]}; }}
            QProgressBar {{ border: none; border-radius: 3px; background: {c["sunk"]}; }}
            QProgressBar::chunk {{ border-radius: 3px; background: {c["accent"]}; }}
            QScrollBar:vertical {{ background: {c["sunk"]}; width: 14px; margin: 0; }}
            QScrollBar::handle:vertical {{ background: {c["muted"]}; min-height: 28px;
                margin: 3px; border-radius: 4px; }}
            QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
            QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: none; }}
            QPushButton {{ border-radius: 6px; border: 1px solid {c["line_strong"]};
                padding: 3px 10px; background: {c["raised"]}; }}
            QPushButton#more {{ padding: 0; border-color: transparent; background: transparent; }}
            QPushButton#primary {{ font-weight: 600; color: {c["accent_ink"]};
                background: {c["accent"]}; }}
            QPushButton:hover, QPushButton#more:hover {{ background: {c["raised2"]}; }}
            QPushButton#primary:hover {{ background: {c["accent2"]}; }}
            QPushButton:disabled {{ color: {c["muted"]}; border-color: {c["line"]}; }}
            QPushButton:focus, QPushButton#more:focus {{ border: 2px solid {c["focus"]}; }}
            QPushButton#primary:focus {{ border: 2px solid {c["text"]}; }}
            QMenu {{ background: {c["surface"]}; border: 1px solid {c["line_strong"]}; }}
            QMenu::item {{ padding: 5px 15px; min-height: 24px; }}
            QMenu::item:selected {{ background: {c["accent_bg"]}; }}
        """)
        if self.isVisible():
            self.update_view(self.menu.view)

    def _more(self) -> None:
        self._popup.clear()
        self._popup.addActions([self.menu.refresh, self.menu.quiet, self.menu.close_icon])
        self._popup.popup(self.more.mapToGlobal(self.more.rect().bottomLeft()))

    def _server_menu(self) -> None:
        self._popup.clear()
        self._popup.addAction(self.menu.restart)
        self._popup.popup(self.server_more.mapToGlobal(self.server_more.rect().bottomLeft()))

    def _mirror_menu(self) -> None:
        button = self.mirror_more
        self.menu.mirror_menu.popup(button.mapToGlobal(button.rect().bottomLeft()))

    def _change_copy(self) -> None:
        action = (
            self.menu.mirror_start if self.menu.mirror_state == "Off" else self.menu.mirror_stop
        )
        if action.isVisible() and action.isEnabled() and self.menu.mirror_menu.isEnabled():
            action.trigger()

    def clear_facts(self) -> None:
        self._facts_for = None
        self.backup.clear()
        self.space.clear()
        self.storage.hide()

    def _summaries(self, view: View) -> None:
        shown = self.menu.mirror_menu.menuAction().isVisible()
        self.mirror.setVisible(shown)
        if shown:
            state = self.menu.mirror_state
            caption = {
                "Off": msg.TRAY_PANEL_OFF(),
                "Ready": msg.TRAY_PANEL_READY(),
                "Starting": msg.TRAY_PANEL_STARTING(),
            }.get(state, state)
            _set_badge(self.copy_badge, caption, state == "Ready")
            start = state == "Off"
            action = self.menu.mirror_start if start else self.menu.mirror_stop
            self.copy_action.setText(msg.TRAY_PANEL_START() if start else msg.TRAY_PANEL_STOP())
            self.copy_action.setAccessibleName(action.text())
            self.copy_action.setVisible(bool(state) and action.isVisible() and action.isEnabled())
            text = self.menu.mirror_line.text().removeprefix("MusicBrainz · ")
            if not self.menu.mirror_start.isVisible():
                text = msg.TRAY_PANEL_WATCH() + text
            self.mirror_line.setText(text)

        observed = view.observation
        self.update_note.setVisible(bool(observed and observed.status.update))
        if observed is None or self._facts_for != observed.instance:
            self.clear_facts()
        if observed is None or view.facts is None:
            return
        self._facts_for = observed.instance
        facts = view.facts
        stamp = msg.TRAY_PANEL_NONE()
        spoken = stamp
        if facts.backup_time is not None:
            when = QDateTime.fromSecsSinceEpoch(facts.backup_time)
            date_text = text_locale().toString(when, "dd MMM yyyy, HH:mm")
            stamp = msg.TRAY_PANEL_LAST(when=date_text)
            spoken = msg.TRAY_PANEL_LAST_DATABASE(when=date_text)
        self.backup.setText(stamp)
        self.backup.setAccessibleName(spoken)
        parts = []
        if facts.database_bytes is not None:
            parts.append(
                msg.TRAY_PANEL_DATABASE(
                    size=display_number(facts.database_bytes / 1024**2, decimals=1)
                )
            )
        spoken_parts = parts.copy()
        if facts.free_bytes is not None:
            size = display_number(facts.free_bytes / 1024**3, decimals=1)
            parts.append(msg.TRAY_PANEL_FREE(size=size))
            spoken_parts.append(msg.TRAY_PANEL_FREE_DISK(size=size))
        if facts.space_level:
            parts.append(msg.TRAY_PANEL_LOW() if facts.space_level == 1 else msg.TRAY_PANEL_DISK())
            spoken_parts.append(parts[-1])
        self.space.setText(" · ".join(parts))
        self.space.setAccessibleName(" · ".join(spoken_parts))
        self.space.setVisible(bool(parts))
        self.storage.show()

    def _stop(self) -> None:
        view = self.menu.view
        if not view.can_stop or not self.menu.stop.isEnabled():
            return
        if view.observation is None or not view.observation.status.busy:
            self.menu.stop.trigger()
            return
        self._choice = view
        self.question.show()
        self._fit()
        self.cancel.setFocus()
        self.middle.ensureWidgetVisible(self.question)

    def _dismiss(self) -> None:
        self._choice = None
        self.question.hide()
        self._fit()
        self.stop.setFocus()

    def _answer(self, command: Command) -> None:
        choice = self._choice
        if choice is not None and self.menu.stop.isEnabled():
            self._dismiss()
            self.menu.dispatch(command, choice)

    def _change_job(self) -> None:
        view = self.menu.view
        action: JobCommand = "continue_job" if view.permits("continue_job") else "pause_job"
        if view.permits(action):
            self.menu.dispatch(action, view)

    def _cancel_job(self) -> None:
        view = self.menu.view
        seen = view.observation
        if seen is None or not view.permits("cancel_job"):
            return
        work = seen.status.work
        job = work.control
        if job is None:
            return
        question = job_choices.cancel_question(
            work.job,
            done=work.done or 0,
            total=work.total,
            unit=job.unit,
            writes_files=job.writes,
            paused=job.paused,
        )
        if work.done:
            unit = _job_unit(job.unit, work.done)
            kept = f"{display_number(work.done)} {unit}"
            detail = (
                msg.TRAY_PANEL_KEPT(kept=kept) if job.writes else msg.TRAY_PANEL_DONE(kept=kept)
            )
        else:
            detail = (
                msg.TRAY_PANEL_NO_DONE(unit=_job_unit(job.unit, 0), job=job_name(work.job))
                + question.detail
            )
        self._asking = True
        try:
            confirmed = job_choices.ask_cancel(self, replace(question, detail=detail))
        finally:
            self._asking = False
        now = self.menu.view.observation
        if (
            confirmed
            and self.isVisible()
            and now is not None
            and now.instance == seen.instance
            and now.status.work.control == job
            and self.menu.view.permits("cancel_job")
        ):
            self.menu.dispatch("cancel_job", view)

    def _job(self, work: Work) -> None:
        self.work.setVisible(bool(work.job))
        current = job_name(work.job)
        self.job.setText(current)
        waiting = []
        for item in work.upcoming:
            name = job_name(item.name)
            if item.total is not None:
                unit = _job_unit(item.unit, item.total)
                name += f" ({display_number(item.total)} {unit})"
            waiting.append(name)
        self.next_jobs.setVisible(bool(waiting))
        self.next_jobs.setAccessibleName(
            msg.TRAY_PANEL_THEN(jobs=", ".join(waiting)) if waiting else ""
        )
        self._fit_queue()
        view = self.menu.view
        resume = view.permits("continue_job")
        label = msg.TRAY_PANEL_RESUME() if resume else msg.TRAY_PANEL_PAUSE()
        self.job_action.setText(label)
        self.job_action.setAccessibleName(f"{label} {current}")
        self.job_action.setVisible(resume or view.permits("pause_job"))
        self.job_cancel.setAccessibleName(msg.TRAY_PANEL_CANCEL_NAMED(job=current))
        self.job_cancel.setVisible(view.permits("cancel_job"))
        done, total = work.done, work.total
        known = done is not None and bool(total)
        self.progress.setVisible(known)
        self.count.setVisible(known)
        self.estimate.setVisible(known)
        if done is not None and total:
            count, percent, left = progress_text(done, total, work.eta_seconds)
            self.count.setText(count)
            self.progress.setValue(percent)
            paused = work.control is not None and work.control.paused
            estimate = (
                msg.TRAY_PANEL_ESTIMATING() if left is None else msg.TRAY_PANEL_LEFT(left=left)
            )
            self.estimate.setText(
                msg.TRAY_PANEL_PAUSED_LABEL() if paused else estimate[:1].upper() + estimate[1:]
            )
        else:
            self.count.clear()
            self.estimate.clear()
            self.progress.reset()

    def _fit_queue(self) -> None:
        label = self.next_jobs
        label.setText(
            label.fontMetrics().elidedText(
                label.accessibleName(), Qt.TextElideMode.ElideRight, label.contentsRect().width()
            )
        )

    def set_pending(self, pending: bool) -> None:
        action = (
            self.menu.mirror_start if self.menu.mirror_state == "Off" else self.menu.mirror_stop
        )
        self.copy_action.setEnabled(not pending and action.isEnabled())
        for button in (
            self.start,
            self.stop,
            self.keep,
            self.review,
            self.desktop,
            self.backups,
            self.job_action,
            self.job_cancel,
            self.pause,
            self.after,
            self.server_more,
            self.mirror_more,
        ):
            button.setEnabled(not pending)
        if not pending:
            self.review.setEnabled(self.menu.review.isEnabled())

    def update_view(self, view: View) -> None:
        observed = view.observation
        if self._choice is not None:
            prior = self._choice.observation
            if (
                observed is None
                or prior is None
                or not view.can_stop
                or observed.instance != prior.instance
                or observed.stop_id != prior.stop_id
                or not observed.status.busy
                or observed.status.work.job != prior.status.work.job
            ):
                self._dismiss()
        self.set_pending(False)
        state, step = icon_state(view)
        icon = badge(state, dark=self._dark, step=step, monochrome=False)
        self.setWindowIcon(icon)
        self.mark.setPixmap(icon.pixmap(QSize(28, 28), self.devicePixelRatioF()))
        self.heading.setText(lines(view)[0])
        label, summary, detail = _details(view)
        self.summary.setText(summary)
        self.server_line.setText(detail)
        running = bool(
            observed
            and not (observed.status.starting or observed.status.stopping or observed.exiting)
        )
        _set_badge(self.badge, msg.TRAY_PANEL_RUNNING_BADGE() if running else label, running)
        self._job(observed.status.work if observed else Work())
        self.start.setVisible(view.can_start)
        self.stop.setVisible(view.can_stop)
        self.stop.setText(
            msg.TRAY_PANEL_STOP_MENU()
            if observed and observed.status.busy
            else msg.TRAY_PANEL_STOP()
        )
        self.keep.setVisible(view.can_cancel)
        self.server_more.setVisible(view.can_restart)
        self.review.setVisible(self.menu.review.isVisible())
        self._summaries(view)
        self._fit()

    def _fit(self) -> None:
        screen = QGuiApplication.screenAt(self._anchor.center()) or self.screen()
        area = screen.availableGeometry()
        width = min(392, area.width() - 24)
        for layout in (self.options, self.launchers, self.job_actions):
            buttons = [button for button in layout_widgets(layout) if not button.isHidden()]
            needed = sum(button.sizeHint().width() + 8 for button in buttons)
            layout.setDirection(
                QBoxLayout.Direction.TopToBottom
                if needed > width - 40
                else QBoxLayout.Direction.LeftToRight
            )
        height = 4
        for section in (self.header, self.body, self.footer):
            if box := section.layout():
                box.activate()
            measured = section.heightForWidth(width - 4)
            if section is self.body:
                # The scroll area keeps its minimum even with only the Start row.
                # Allow that space so it cannot squeeze a wrapped header.
                measured = max(measured, self.middle.minimumSizeHint().height())
            height += measured if measured > 0 else section.sizeHint().height()
        rect = panel_rect(self._anchor, area, QSize(width, height), screen.geometry())
        if self._floating:
            self.setGeometry(rect)
        else:
            self.resize(rect.size())

    def open_at(self, icon: QRect, *, keyboard: bool = True) -> None:
        self._anchor = icon if icon.isValid() else QRect(QCursor.pos(), QSize(1, 1))
        self.clear_facts()
        current = self.menu.view
        self.update_view(replace(current, facts=None, health=None))
        self.showNormal()
        self._fit()
        self.raise_()
        self.activateWindow()
        if keyboard:
            self.more.setFocus(Qt.FocusReason.TabFocusReason)
        else:
            self.setFocus(Qt.FocusReason.MouseFocusReason)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self.next_jobs and event.type() == QEvent.Type.Resize:
            self._fit_queue()
        if event.type() == QEvent.Type.FocusIn and isinstance(watched, QPushButton):
            self.middle.ensureWidgetVisible(watched, 4, 6)
        return super().eventFilter(watched, event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            if self._choice is not None:
                self._dismiss()
            else:
                self.close()
            return
        super().keyPressEvent(event)

    def hideEvent(self, event: QHideEvent) -> None:
        self._choice = None
        self.question.hide()
        super().hideEvent(event)
        self.dismissed.emit()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.ApplicationFontChange and hasattr(self, "launchers"):
            self._theme()
        if event.type() == QEvent.Type.WindowDeactivate and self._floating:
            QTimer.singleShot(0, self._leave)

    def _leave(self) -> None:
        if (
            not self._asking
            and not self.isActiveWindow()
            and QApplication.activePopupWidget() is None
        ):
            self.hide()
