"""The small status window. All actions use the existing local server controller."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime

from PySide6.QtCore import QEvent, QObject, QRect, QSize, Qt, QTimer, Signal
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
from beatneat.ui import job_choices
from beatneat.ui import review_messages as words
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


def _details(view: View) -> tuple[str, str, str]:
    """Keep unknown ownership and unknown progress distinct from idleness."""
    observed = view.observation
    if observed is None:
        if view.newer_library:
            return "Stopped", words.DIALOG_NEWER_LIBRARY(), ""
        return {
            "occupied": (
                "In use",
                "Another program has this address.",
                "Only status is available.",
            ),
            "unreachable": ("Unknown", *UPDATE_HELP),
            "down": ("Stopped", "Check the server before continuing.", "It stopped unexpectedly."),
            "starting": ("Starting", "Waiting for the server.", "Checking this installation."),
        }.get(view.state, ("Stopped", "You can still open BeatNeat.", "Start it here when needed."))
    status = observed.status
    job = status.work
    parts = []
    if job.running:
        parts.append("1 job runs" if job.running == 1 else f"{job.running:,} jobs run")
    if job.waiting:
        noun = "" if parts else " job" if job.waiting == 1 else " jobs"
        parts.append(f"{job.waiting:,}{noun} {'waits' if job.waiting == 1 else 'wait'}")
    if job.paused:
        parts.append(f"{job.paused:,} paused")
    summary = ", ".join(parts)
    label = "Running"
    if status.starting:
        label, summary = "Starting", status.starting
    elif status.stopping or observed.exiting:
        label = "Stopping"
        summary = summary or "Finishing work safely."
    elif status.writing:
        summary = "Writing files" + (f" · {summary}" if summary else "")
    elif status.attention:
        summary = summary or "Open BeatNeat to check the recovery details."
    elif status.update:
        summary = summary or "The server is waiting for an update."
    detail = {
        "server": "It may change your library.",
        "window": "The window makes the changes.",
        "another": "Another program makes the changes.",
        "unknown": "On this computer.",
    }[status.writer]
    if observed.since is not None and not status.starting:
        when = datetime.fromtimestamp(observed.since, UTC).astimezone()
        day = "today" if when.date() == datetime.now().date() else f"on {when:%d %b}"
        detail = f"Up since {when:%H:%M} {day}. {detail}"
    if observed.instance.origin == "scheduler":
        detail += " Use Task Scheduler to control it."
    elif observed.instance.origin == "terminal":
        detail += " Start it again from the terminal."
    return label, summary or "No jobs running.", detail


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
        self.setWindowTitle("BeatNeat status")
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
        self.more = _button("•••", "More status options", self._more)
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
        ask.addWidget(_label("Stop the server while it works?", "name"))
        ask.addWidget(
            _label(
                "It finishes the current file. Jobs that can pause continue at the next start. "
                "Other jobs finish first."
            )
        )
        self.pause = _button(
            "Pause work and stop",
            "Pause work and stop the server",
            lambda: self._answer("pause_stop"),
        )
        self.pause.setObjectName("primary")
        self.after = _button(
            "Stop after this job", "Stop the server after this job", lambda: self._answer("stop")
        )
        self.cancel = _button("Keep running", "Keep the server running", self._dismiss)
        self.options = _row(ask)
        self.options.addWidget(self.pause)
        self.options.addWidget(self.after)
        ask.addWidget(self.cancel)
        self.question.hide()

        self.update_note = _label(
            "An update is waiting. Finish the update before starting or stopping the server.",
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
        self.progress.setAccessibleName("Job progress")
        self.progress.setFixedHeight(6)
        work.addWidget(self.progress)
        self.estimate = _label()
        self.job_row = _row(work)
        self.job_row.addWidget(self.estimate, 1)
        self.job_actions = QHBoxLayout()
        self.job_actions.setSpacing(8)
        self.job_row.addLayout(self.job_actions)
        self.job_action = _button("Pause", "Pause the job", self._change_job)
        self.job_cancel = _button("Cancel…", "Cancel the job", self._cancel_job)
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
            left, "Background server"
        )
        self.server_line = _label()
        left.addWidget(self.server_line)
        self.start = _button("Start", "Start the background server", menu.start.trigger)
        self.start.setObjectName("primary")
        self.stop = _button("Stop", "Stop the background server", self._stop)
        self.keep = _button("Keep running", "Keep the background server running", menu.keep.trigger)
        self.server_more = _button("•••", "More for the background server", self._server_menu)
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
            mirror_text, "MusicBrainz copy"
        )
        self.mirror_line = _label()
        mirror_text.addWidget(self.mirror_line)
        self.mirror_row.addLayout(mirror_text, 1)
        self.copy_action = _button("Start", "Start MusicBrainz", self._change_copy)
        self.mirror_more = _button("•••", "More for the MusicBrainz copy", self._mirror_menu)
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
            "Open backups",
            "Open backups in BeatNeat",
            lambda: self.menu.dispatch("backups", self.menu.view),
        )
        self.storage_row.addWidget(self.backups)

        self.footer, foot = _section(layout, "footer")
        self.launchers = _row(foot)
        self.desktop = _button("Open BeatNeat", "Open BeatNeat", menu.desktop.trigger)
        self.review = _button("Review in browser", menu.review.text(), menu.review.trigger)
        for button in (self.desktop, self.review):
            self.launchers.addWidget(button, 1)
        self.health = _button(
            "Health and logs",
            "Health and logs",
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
            _set_badge(self.copy_badge, state, state == "Ready")
            start = state == "Off"
            action = self.menu.mirror_start if start else self.menu.mirror_stop
            self.copy_action.setText("Start" if start else "Stop")
            self.copy_action.setAccessibleName(action.text())
            self.copy_action.setVisible(bool(state) and action.isVisible() and action.isEnabled())
            text = self.menu.mirror_line.text().removeprefix("MusicBrainz · ")
            if not self.menu.mirror_start.isVisible():
                text = "Only watching · " + text
            self.mirror_line.setText(text)

        observed = view.observation
        self.update_note.setVisible(bool(observed and observed.status.update))
        if observed is None or self._facts_for != observed.instance:
            self.clear_facts()
        if observed is None or view.facts is None:
            return
        self._facts_for = observed.instance
        facts = view.facts
        stamp = "No database backup recorded"
        if facts.backup_time is not None:
            when = datetime.fromtimestamp(facts.backup_time, UTC).astimezone()
            stamp = f"Last backup · {when:%d %b %Y, %H:%M}"
        self.backup.setText(stamp)
        self.backup.setAccessibleName(stamp.replace("Last backup", "Last database backup"))
        parts = []
        if facts.database_bytes is not None:
            parts.append(f"Database {facts.database_bytes / 1024**2:,.1f} MB")
        if facts.free_bytes is not None:
            parts.append(f"{facts.free_bytes / 1024**3:,.1f} GB free")
        if facts.space_level:
            parts.append("Getting low" if facts.space_level == 1 else "Check disk space in Health")
        self.space.setText(" · ".join(parts))
        self.space.setAccessibleName(
            self.space.text().replace("GB free", "GB free on the database disk")
        )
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
            unit = job.unit.removesuffix("s") if work.done == 1 else job.unit
            kept = f"{work.done:,} {unit}"
            detail = (
                f"Of the {kept} processed, any files already written stay written."
                if job.writes
                else f"Work already finished on {kept} is kept."
            )
        else:
            detail = f"No completed {job.unit} reported yet for {work.job}. " + question.detail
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
        self.job.setText(work.job)
        waiting = []
        for item in work.upcoming:
            name = item.name
            if item.total is not None:
                unit = item.unit.removesuffix("s") if item.total == 1 else item.unit
                name += f" ({item.total:,} {unit})"
            waiting.append(name)
        self.next_jobs.setVisible(bool(waiting))
        self.next_jobs.setAccessibleName("Then: " + ", ".join(waiting) if waiting else "")
        self._fit_queue()
        view = self.menu.view
        resume = view.permits("continue_job")
        label = "Continue" if resume else "Pause"
        self.job_action.setText(label)
        self.job_action.setAccessibleName(f"{label} {work.job}")
        self.job_action.setVisible(resume or view.permits("pause_job"))
        self.job_cancel.setAccessibleName(f"Cancel {work.job}")
        self.job_cancel.setVisible(view.permits("cancel_job"))
        done, total = work.done, work.total
        known = done is not None and bool(total)
        self.progress.setVisible(known)
        self.count.setVisible(known)
        self.estimate.setVisible(known)
        if done is not None and total:
            count, estimate = progress_text(done, total, work.eta_seconds)
            self.count.setText(count)
            self.progress.setValue(min(100, done * 100 // total))
            paused = work.control is not None and work.control.paused
            self.estimate.setText("Paused" if paused else estimate.partition(" · ")[2].capitalize())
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
        running = label == "Running"
        _set_badge(self.badge, "✓ Running" if running else label, running)
        self._job(observed.status.work if observed else Work())
        self.start.setVisible(view.can_start)
        self.stop.setVisible(view.can_stop)
        self.stop.setText("Stop…" if observed and observed.status.busy else "Stop")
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
