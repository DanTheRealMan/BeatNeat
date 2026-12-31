"""BeatNeat status. One presenter for the native menu, panel and fallback window."""

from __future__ import annotations

import sys
from collections.abc import Callable
from dataclasses import replace
from textwrap import wrap
from typing import TYPE_CHECKING, Literal, cast

from PySide6.QtCore import (
    QAbstractNativeEventFilter,
    QByteArray,
    QObject,
    QSize,
    Qt,
    QThread,
    QTimer,
    Signal,
    Slot,
)
from PySide6.QtGui import QAction, QGuiApplication, QResizeEvent
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QProgressBar,
    QSizePolicy,
    QSystemTrayIcon,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.service_control import (
    Command,
    PanelFacts,
    ServiceControl,
    StartWaitsError,
    State,
    View,
)
from beatneat.ui import review_messages as words
from beatneat.ui.notices import dismiss_notice, show_notice
from beatneat.ui.thread_lifetime import release_worker, start_worker
from beatneat.ui.tray_icon import badge as badge
from beatneat.ui.tray_icon import icon_state, taskbar_dark

if TYPE_CHECKING:
    from beatneat.application.local_mirror import Mirror
    from beatneat.ui.tray_health import HealthWindow
    from beatneat.ui.tray_panel import TrayPanel

type Action = (
    Command
    | Literal[
        "desktop",
        "health",
        "backups",
        "review",
        "refresh",
        "close",
        "mirror-config",
        "mirror-start",
        "mirror-stop",
        "mirror-check",
    ]
)
type Dispatch = Callable[[Action, View], None]

_HEADINGS = {
    "occupied": "Another program has this address",
    "unreachable": "Can't reach the server",
    "down": "The server stopped unexpectedly",
    "starting": "Starting the server…",
    "stopped": "Server stopped",
    "attention": "Check interrupted work in BeatNeat",
    "update": "An update is waiting",
    "stopping": "Stopping safely…",
    "working": "Server working",
    "ready": "Server running",
}
_ALERTS = frozenset({"occupied", "unreachable", "down", "attention", "update"})


def progress_text(done: int, total: int, eta: int | None) -> tuple[str, str]:
    count = f"{done:,} of {total:,}"
    percent = min(100, 100 * done // total)
    if eta is None:
        return count, f"{percent}% · estimating time left"
    minutes = (eta + 59) // 60
    left = f"{minutes:,} min" if minutes > 1 else "about a minute"
    return count, f"{percent}% · {left} left"


UPDATE_HELP = (
    "After an update, close this icon and open it again.",
    "If the server still runs the earlier version, restart it.",
)


def lines(view: View, *, split_progress: bool = False) -> list[str]:
    """Only the names and counts approved for the local display, including its tooltip."""
    text = [_HEADINGS[view.state]]
    if view.newer_library:
        notice = words.DIALOG_NEWER_LIBRARY()
        text.extend(wrap(notice, width=40) if split_progress else [notice])
    if view.state == "occupied":
        text.append("Another user or app may be running it. You can only watch.")
    elif view.state == "unreachable":
        text.extend(UPDATE_HELP)
    observed = view.observation
    if observed is None:
        return text
    status = observed.status
    if status.starting:
        text.append(status.starting)
    if status.writing:
        text.append("Writing files")
    elif status.writer == "window":
        text.append("The window makes the changes")
    elif status.writer == "another":
        text.append("Another program makes the changes")
    job = status.work
    if job.job:
        if job.total and job.done is not None:
            progress, estimate = progress_text(job.done, job.total, job.eta_seconds)
            if split_progress:
                text.extend((job.job, progress))
            else:
                text.append(f"{job.job}: {progress}")
            text.append(estimate)
        else:
            text.append(job.job)
    counts = [
        label
        for count, label in (
            (job.running if job.running > 1 else 0, f"{job.running:,} running"),
            (job.waiting, f"{job.waiting:,} waiting"),
            (job.paused, f"{job.paused:,} paused"),
        )
        if count
    ]
    if counts:
        text.append(" · ".join(counts))
    if observed.instance.origin == "scheduler":
        text.append("Use Task Scheduler to make changes")
    if observed.instance.origin == "terminal":
        text.append("Start it again from the terminal")
    return text


class Menu(QMenu):
    """Keep action objects stable while progress changes under a keyboard selection."""

    def __init__(self, *, dispatch: Dispatch) -> None:
        super().__init__("BeatNeat status")
        self.setAccessibleName(self.title())
        self.setStyleSheet("QMenu::item { min-height: 24px; }")
        self._reposition = QTimer(self)
        self._reposition.setSingleShot(True)
        self._reposition.timeout.connect(self._keep_on_screen)
        self.dispatch = dispatch
        self.view = View("unreachable")
        self.details = [self.addAction("") for _ in range(8)]
        for action in self.details:
            action.setEnabled(False)
        self.addSeparator()
        self.panel = self.addAction("Show status panel")
        self.panel.setVisible(False)
        self.desktop = self._action("Open BeatNeat", "desktop")
        self.health = self._action("Health and logs", "health")
        self.health.setVisible(False)
        self.review = self._action("Open Review in the browser", "review")
        self.addSeparator()
        self.start = self._action("Start server", "start")
        self.stop = self._action("Stop server", "stop")
        self.restart = self._action("Restart server", "restart")
        self.keep = self._action("Keep running", "keep")
        self.refresh = self._action("Check again", "refresh")
        self.mirror_menu = self.addMenu("MusicBrainz on this computer")
        self.mirror_state = ""
        self.mirror_line = self.mirror_menu.addAction("")
        self.mirror_line.setEnabled(False)
        self.mirror_start = self.mirror_menu.addAction("Start MusicBrainz")
        self.mirror_stop = self.mirror_menu.addAction("Stop MusicBrainz")
        self.mirror_check = self.mirror_menu.addAction("Check MusicBrainz again")
        self.mirror_settings = self.mirror_menu.addAction("MusicBrainz settings…")
        self.mirror_start.triggered.connect(lambda: self._choose("mirror-start"))
        self.mirror_stop.triggered.connect(lambda: self._choose("mirror-stop"))
        self.mirror_check.triggered.connect(lambda: self._choose("mirror-check"))
        self.mirror_settings.triggered.connect(lambda: self._choose("mirror-config"))
        self.mirror_menu.menuAction().setVisible(False)
        self.addSeparator()
        self.quiet = self.addAction("Quiet until I close this icon")
        self.quiet.setCheckable(True)
        self.close_icon = self._action(words.SETTINGS_ACTION_CLOSE_ICON(), "close")
        self.update_view(self.view)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        # Qt places the initial popup. Live actions can resize it several times
        # in one refresh. Wait for the final layout before moving the open menu.
        self._reposition.start(0)

    def _keep_on_screen(self) -> None:
        if not self.isVisible():
            return
        frame = self.frameGeometry()
        screen = QGuiApplication.screenAt(frame.topLeft()) or self.screen()
        area = screen.availableGeometry()
        if frame.width() > area.width():
            self._set_details(lines(self.view, split_progress=True))
            frame = self.frameGeometry()
        if area.contains(frame):
            return
        if frame.right() > area.right():
            frame.moveRight(area.right())
        if frame.bottom() > area.bottom():
            frame.moveBottom(area.bottom())
        self.move(max(area.left(), frame.left()), max(area.top(), frame.top()))

    def _action(self, title: str, choice: Action) -> QAction:
        action = self.addAction(title)
        action.triggered.connect(lambda: self._choose(choice))
        return action

    def show_mirror(self, mirror: Mirror) -> None:
        self.mirror_state = ""
        self.mirror_menu.menuAction().setVisible(mirror.saved.target is not None)
        if mirror.saved.target is None:
            return
        self.mirror_line.setText(mirror.summary())
        if mirror.health is not None:
            if not mirror.health.lookup:
                self.mirror_state = "Off"
            else:
                self.mirror_state = "Ready" if mirror.health.search else "Starting"
        self.mirror_start.setVisible(mirror.allowed)
        self.mirror_stop.setVisible(mirror.allowed and self.view.can_start)
        self.mirror_stop.setEnabled(self.view.can_start)
        self.mirror_settings.setText(
            "MusicBrainz settings…" if mirror.allowed else "Allow BeatNeat to start and stop it…"
        )

    def _choose(self, action: Action) -> None:
        view = self.view
        if action in {"stop", "restart"} and view.observation and view.observation.status.busy:
            choice = self.choose_stop(action == "restart")
            if choice is None:
                return
            action = choice
        self.dispatch(action, view)

    def choose_stop(self, restart: bool) -> Command | None:
        verb = "restart" if restart else "stop"
        box = show_notice("box")
        box.setWindowTitle("Restart server" if restart else "Stop server")
        box.setText(f"When should the server {verb}?")
        box.setInformativeText(
            "It will finish the file in progress and take no new changes. "
            "A job that can't pause will finish first. This may take several minutes."
        )
        pause = box.addButton(f"Pause work and {verb}", QMessageBox.ButtonRole.ActionRole)
        after = box.addButton(
            "Restart after this job" if restart else "Stop after this job",
            QMessageBox.ButtonRole.AcceptRole,
        )
        keep = box.addButton("Keep running", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(keep)
        box.setEscapeButton(keep)
        box.exec()
        if box.clickedButton() is pause:
            return "pause_restart" if restart else "pause_stop"
        if box.clickedButton() is after:
            return "restart" if restart else "stop"
        return None

    def _set_details(self, information: list[str]) -> None:
        for index, action in enumerate(self.details):
            action.setVisible(index < len(information))
            if index < len(information):
                action.setText(information[index])

    def update_view(self, view: View, *, pending: bool = False) -> None:
        self.view = view
        self.mirror_menu.setEnabled(not pending)
        self._set_details(lines(view))
        self.start.setVisible(view.can_start)
        self.stop.setVisible(view.can_stop)
        self.restart.setVisible(view.can_restart)
        self.keep.setVisible(view.can_cancel)
        observed = view.observation
        busy = observed and observed.status.busy
        self.stop.setText("Stop server…" if busy else "Stop server")
        self.restart.setText("Restart server…" if busy else "Restart server")
        self.review.setVisible(bool(observed and observed.status.review_port))
        self.review.setEnabled(
            bool(
                observed
                and observed.status.review_port
                and not observed.status.starting
                and not observed.status.stopping
                and not observed.status.update
                and not pending
            )
        )
        for action in (self.start, self.stop, self.restart, self.keep, self.desktop, self.refresh):
            action.setEnabled(action.isVisible() and not pending)


class StatusWindow(QWidget):
    """The same native actions when a desktop has no status area."""

    def __init__(self, menu: Menu) -> None:
        super().__init__()
        self.setWindowTitle("BeatNeat status")
        self.setAccessibleName(self.windowTitle())
        from beatneat.ui.fonts import register_bundled_fonts
        from beatneat.ui.theme import THEME_TOKENS, resolve_theme, stylesheet_for_theme

        register_bundled_fonts()
        scheme = QGuiApplication.styleHints().colorScheme()
        self._dark = scheme != Qt.ColorScheme.Light
        theme = resolve_theme("system", windows_dark=self._dark)
        colors = THEME_TOKENS[theme]
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setStyleSheet(
            stylesheet_for_theme(theme)
            + f"""
            QToolButton[kind="primary"]:enabled {{
                color: {colors["accent_ink"]};
                background: {colors["accent"]};
                border-color: {colors["accent2"]};
                font-weight: 600;
            }}
            QToolButton[kind="primary"]:hover {{ background: {colors["accent2"]}; }}
            QToolButton[kind="primary"]:focus {{ border-color: {colors["text"]}; }}
            QToolButton[kind="quiet"]:enabled {{
                background: transparent;
                color: {colors["accent2"]};
            }}
        """
        )
        self._menu = menu
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 20)
        layout.setSpacing(8)
        title = QHBoxLayout()
        title.setSpacing(12)
        self.mark = QLabel()
        self.heading = QLabel("Checking the server…")
        self.heading.setProperty("typeStyle", "heading")
        self.heading.setTextFormat(Qt.TextFormat.PlainText)
        self.heading.setWordWrap(True)
        title.addWidget(self.mark)
        title.addWidget(self.heading, 1)
        layout.addLayout(title)
        self.summary = QLabel()
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        self.summary.setWordWrap(True)
        self.summary.hide()
        layout.addWidget(self.summary)
        self.progress = QProgressBar()
        self.progress.setAccessibleName("Job progress")
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(10)
        self.progress.hide()
        layout.addWidget(self.progress)
        layout.addSpacing(8)
        self.buttons = []
        for action in menu.actions():
            if action.isSeparator() or action in menu.details or action is menu.panel:
                continue
            button = QToolButton()
            button.setDefaultAction(action)
            button.setVisible(action.isVisible())
            if action.menu() is not None:
                # The default action already owns its submenu. Attaching the same menu
                # twice drops the action, so later refreshes cannot enable the button.
                button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
            button.setProperty("menuButton", True)
            button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            button.setMinimumHeight(28)
            button.setAccessibleName(action.text())
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
            button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            layout.addWidget(button)
            self.buttons.append(button)
        layout.addStretch()
        self.setMinimumWidth(360)
        self._set_mark(View("starting"))
        self._content_height = self.sizeHint().height()
        self.resize(380, self._content_height)

    def _set_mark(self, view: View) -> None:
        state, step = icon_state(view)
        icon = badge(state, dark=self._dark, step=step, monochrome=False)
        self.setWindowIcon(icon)
        self.mark.setPixmap(icon.pixmap(QSize(32, 32), self.devicePixelRatioF()))

    def update_view(self, view: View) -> None:
        heading, *detail = lines(view)
        self._set_mark(view)
        self.heading.setText(heading)
        self.summary.setText("\n".join(detail))
        self.summary.setVisible(bool(detail))
        job = view.observation.status.work if view.observation else None
        if job and job.total and job.done is not None:
            self.progress.setValue(min(100, max(0, 100 * job.done // job.total)))
            self.progress.show()
        else:
            self.progress.hide()
        primary = self._menu.start if view.can_start else self._menu.desktop
        for button in self.buttons:
            action = button.defaultAction()
            if action is not None:
                button.setVisible(action.isVisible())
                button.setAccessibleName(action.text())
                kind = (
                    "primary"
                    if action == primary
                    else "quiet"
                    if action == self._menu.close_icon
                    else "secondary"
                )
                if button.property("kind") != kind:
                    button.setProperty("kind", kind)
                    button.style().unpolish(button)
                    button.style().polish(button)
        height = self.sizeHint().height()
        if self.height() <= self._content_height or self.height() < height:
            self.resize(self.width(), height)
        self._content_height = height


class PowerMessages(QAbstractNativeEventFilter):
    """Windows broadcasts a wake to several windows. Queue one read after delivery."""

    def __init__(
        self, refresh: Callable[[], None], repaint: Callable[[], None] | None = None
    ) -> None:
        super().__init__()
        self._wake = QTimer()
        self._wake.setSingleShot(True)
        self._wake.timeout.connect(refresh)
        self._theme = QTimer()
        self._theme.setSingleShot(True)
        if repaint is not None:
            self._theme.timeout.connect(repaint)

    def nativeEventFilter(
        self, eventType: QByteArray | bytes | bytearray | memoryview, message: int
    ) -> tuple[bool, int]:
        kind = eventType.data() if isinstance(eventType, QByteArray) else bytes(eventType)
        if kind == b"windows_generic_MSG" and message:
            from ctypes.wintypes import MSG

            native = MSG.from_address(int(message))
            # WM_POWERBROADCAST, PBT_APMRESUMESUSPEND or PBT_APMRESUMEAUTOMATIC.
            if native.message == 0x218 and native.wParam in (7, 18):
                self._wake.start(100)
            # WM_SETTINGCHANGE and WM_THEMECHANGED. Repaint from memory only.
            if native.message in (0x1A, 0x31A):
                self._theme.start(100)
        return False, 0


class _Request(QObject):
    done = Signal(object, bool)
    waits = Signal(str)

    def __init__(self, work: Callable[[], View]) -> None:
        super().__init__()
        self._work = work

    @Slot()
    def run(self) -> None:
        try:
            result = self._work()
        except StartWaitsError as exc:
            self.waits.emit(str(exc))
            self.done.emit(View("stopped"), False)
        except Exception:
            # A refusal, error or lost reply never justifies retrying the command.
            self.done.emit(View("unreachable"), True)
        else:
            self.done.emit(result, False)
        finally:
            self.deleteLater()
            QThread.currentThread().quit()


class Presenter(QObject):
    """Only one request at a time. A late reply after Close cannot resurrect the icon."""

    def __init__(
        self,
        control: ServiceControl,
        *,
        tray: QSystemTrayIcon | None,
        open_program: Callable[[str], None],
        quit_app: Callable[[], None],
        mirror: Mirror | None = None,
    ) -> None:
        super().__init__()
        self._control = control
        self._mirror = mirror
        self._open = open_program
        self._quit = quit_app
        self._closed = False
        self._notice_state: State | None = None
        self._queued = False
        self._want_details = False
        self._configuring = False
        self._close_when_stopped = False
        self._failures = 0
        self._pending: tuple[QThread, _Request] | None = None
        self._closing_thread: QThread | None = None
        self._notified = False
        self.tray = tray
        self.view = View("unreachable")
        self.menu = Menu(dispatch=self.dispatch)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.refresh)
        self.menu.aboutToShow.connect(self.refresh)
        self.window: StatusWindow | None = None
        self.panel: TrayPanel | None = None
        self.health: HealthWindow | None = None
        self._want_health: bool | None = None
        self._health_generation = 0
        self._reading_health: tuple[int, bool] | None = None
        self._reading_panel = False
        if tray is not None:
            if sys.platform == "darwin":
                self.menu.panel.setVisible(True)
                self.menu.panel.triggered.connect(self.show_status)
            tray.setContextMenu(self.menu)
            tray.activated.connect(self._clicked)
            tray.messageClicked.connect(self.show_status)
        else:
            self.menu.close_icon.setText("Close status…")
            self.menu.quiet.setVisible(False)
            self.menu.health.setVisible(True)
            self.window = StatusWindow(self.menu)

    @property
    def pending(self) -> bool:
        return self._pending is not None

    def start(self, *, start_server: bool = False) -> None:
        if self.tray is not None:
            self.tray.setToolTip("BeatNeat · Checking the server…")
            self.tray.setIcon(badge("starting", dark=taskbar_dark()))
            self.tray.show()
        elif self.window is not None:
            self.window.show()

        def initial() -> View:
            observed = self._control.refresh()
            if start_server and observed.can_start:
                if self._mirror:
                    self._mirror.start_before_server()
                return self._control.perform("start", observed)
            if self._mirror:
                self._mirror.refresh()
            return observed

        self._submit(initial)

    def _clicked(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger and sys.platform != "darwin":
            self._show_status(keyboard=False)

    @Slot()
    def show_status(self) -> None:
        self._show_status(keyboard=True)

    def _show_status(self, *, keyboard: bool) -> None:
        if not self._closed:
            if self.window is not None:
                self.window.showNormal()
                self.window.raise_()
                self.window.activateWindow()
                self.refresh()
            elif self.tray is not None:
                if self.panel is None:
                    from beatneat.ui.tray_panel import TrayPanel

                    self.panel = TrayPanel(self.menu)
                    self.panel.dismissed.connect(self._panel_closed)
                self.panel.open_at(self.tray.geometry(), keyboard=keyboard)
                self._want_details = True
                self.refresh()

    def _show_health(self) -> None:
        if self._closed:
            return
        if self.health is None:
            from beatneat.ui.tray_health import HealthWindow

            self.health = HealthWindow(
                check=lambda: self._check_health(folders=True),
                launch=lambda action: self.dispatch(action, self.view),
            )
        if self.panel is not None:
            self.panel.close()
        opened = not self.health.isVisible()
        self.health.showNormal()
        self.health.raise_()
        self.health.activateWindow()
        if opened:
            self._check_health(folders=False)

    def _check_health(self, *, folders: bool) -> None:
        if self.health is not None and self.health.isVisible() and not self._closed:
            self.health.checking()
            self._health_generation += 1
            self._want_health = folders
            self.refresh()

    def _read_health(self, view: View, folders: bool) -> View:
        if folders and self._mirror is not None:
            self._mirror.refresh()
        return self._control.read_health(view, folders=folders)

    def _panel_closed(self) -> None:
        self._want_details = False
        if not self._closed and not self.pending:
            self._schedule_refresh(self.view, panel_open=False)

    @Slot()
    def refresh(self) -> None:
        if self._configuring:
            # The nested dialog uses the same Mirror. We always read again on its return.
            return
        if self.pending:
            self._queued = True
        else:
            folders, self._want_health = self._want_health, None
            if folders is not None and self.health is not None and self.health.isVisible():
                self._reading_health = (self._health_generation, folders)
                current = self.view
                self._submit(lambda: self._read_health(current, folders))
                return
            details = self._want_details and self.panel is not None and self.panel.isVisible()
            self._want_details = False
            self._submit(
                self._panel_read if details else self._read, polling=not details, panel_read=details
            )

    def _panel_read(self) -> View:
        if self._mirror:
            self._mirror.refresh()
        return self._control.with_panel_facts(self._read())

    def _read(self) -> View:
        view = self._control.refresh()
        if self._mirror:
            self._mirror.follow(view.state)
        return view

    def dispatch(self, action: Action, view: View) -> None:
        if action == "health":
            self._show_health()
        elif action == "close":
            self._confirm_close()
        elif not self.pending:
            if action == "refresh":
                # Explicit Check again picks up desktop Settings changes. Timer and
                # subscription refreshes keep using the cached mirror status.
                def check_again() -> View:
                    if self._mirror:
                        self._mirror.refresh()
                    return self._read()

                if self.panel is not None and self.panel.isVisible():
                    self.panel.clear_facts()
                    self._submit(self._panel_read, panel_read=True)
                else:
                    self._submit(check_again)
            elif action.startswith("mirror-") and self._mirror:
                mirror = self._mirror
                if action == "mirror-config":
                    from beatneat.ui.local_mirror import configure

                    self.timer.stop()
                    self._configuring = True
                    try:
                        saved = configure(self.window or self.panel, mirror)
                    finally:
                        self._configuring = False
                    if not saved:
                        self.refresh()
                        return

                def change_copy() -> View:
                    if action == "mirror-start":
                        mirror.control("start")
                    elif action == "mirror-stop":
                        if self._control.refresh().can_start:
                            mirror.control("stop")
                    else:
                        mirror.refresh()
                    return self._read()

                self._submit(change_copy)
            elif action in {"desktop", "review", "backups"}:

                def launch() -> View:
                    self._open(action)
                    return self._control.refresh()

                self._submit(launch)
            else:

                def perform() -> View:
                    if action == "start" and self._mirror and self._control.refresh().can_start:
                        self._mirror.start_before_server()
                    result = self._control.perform(cast(Command, action), view)
                    if self._mirror and action in ("stop", "pause_stop"):
                        self._mirror.stopping()
                        self._mirror.follow(result.state)
                    return result

                self._submit(perform)

    def _confirm_close(self) -> None:
        # The modal loop still receives status changes. The answer belongs to the
        # server and work seen when the question opened, even if a new one appears.
        choice = self.view
        if choice.state == "stopped":
            self._quit()
            return
        box = show_notice("box")
        box.setWindowTitle("BeatNeat status")
        box.setText("Close BeatNeat status?")
        box.setInformativeText("Closing status leaves the server and its work running.")
        close = box.addButton("Close status", QMessageBox.ButtonRole.AcceptRole)
        stop = (
            box.addButton("Stop server and close", QMessageBox.ButtonRole.ActionRole)
            if choice.can_stop and not self.pending
            else None
        )
        keep = box.addButton("Keep open", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(keep)
        box.exec()
        if box.clickedButton() is close:
            self._quit()
        elif stop is not None and box.clickedButton() is stop and not self.pending:
            self._close_when_stopped = True
            self.dispatch("stop", choice)

    def _submit(
        self, work: Callable[[], View], *, polling: bool = False, panel_read: bool = False
    ) -> None:
        if self._closed or self.pending:
            return
        self._reading_panel = panel_read
        self.timer.stop()
        thread = QThread()
        request = _Request(work)
        request.moveToThread(thread)
        self._pending = (thread, request)
        self.menu.update_view(self.view, pending=True)
        # Disabling focused buttons on every tick moves keyboard focus. The
        # pending request still guards dispatch and the shared actions.
        if not polling and self.panel is not None and self.panel.isVisible():
            self.panel.set_pending(True)
        request.done.connect(self._result, Qt.ConnectionType.QueuedConnection)
        request.waits.connect(self._start_waits, Qt.ConnectionType.QueuedConnection)
        start_worker(thread, request)

    @Slot(str)
    def _start_waits(self, message: str) -> None:
        """An update still has to ask about a backup. Quiet mode doesn't hide the only reason."""
        if not self._closed and self.tray is not None:
            show_notice("tray", self.tray, "BeatNeat", message)

    @Slot(object, bool)
    def _result(self, view: View, failed: bool) -> None:
        if self._closed or self._pending is None:
            return
        pair, self._pending = self._pending, None
        release_worker(*pair)
        if failed:
            self._close_when_stopped = False
        if self._reading_health and self._reading_health[0] != self._health_generation:
            view = replace(view, health=None)
        self.display(view, failed=failed)
        request, self._reading_health = self._reading_health, None
        if (
            request is not None
            and request[0] == self._health_generation
            and self.health is not None
            and self.health.isVisible()
        ):
            self.health.display(view, folders=request[1], mirror=self._mirror)
        if self._queued:
            self._queued = False
            self.refresh()

    def repaint_icon(self) -> None:
        if self.tray is not None and not self._closed:
            state, step = icon_state(self.view)
            self.tray.setIcon(badge(state, dark=taskbar_dark(), step=step))

    def display(self, view: View, *, failed: bool = False) -> None:
        if self._closed:
            return
        previous = self.view
        reading_panel, self._reading_panel = self._reading_panel, False
        if view.health is not None:
            health = view.health
            view = replace(
                view,
                facts=PanelFacts(
                    health.backup_time, health.database_bytes, health.data_free, health.space_level
                ),
            )
        elif reading_panel and view.facts is None and self.panel is not None:
            self.panel.clear_facts()
        elif (
            not reading_panel
            and self._reading_health is None
            and previous.facts is not None
            and view.facts is None
            and previous.observation is not None
            and view.observation is not None
            and previous.observation.instance == view.observation.instance
            and view.state not in {"starting", "stopping"}
        ):
            view = replace(view, facts=previous.facts)
        self.view = view
        if (
            self.health is not None
            and self.health.isVisible()
            and self._reading_health is None
            and self._want_health is None
            and (
                (previous.observation is None) != (view.observation is None)
                or (
                    previous.observation is not None
                    and view.observation is not None
                    and (
                        previous.observation.instance != view.observation.instance
                        or previous.observation.status.writer != view.observation.status.writer
                        or previous.observation.status.update != view.observation.status.update
                        or previous.observation.status.attention
                        != view.observation.status.attention
                    )
                )
                or (
                    view.state != previous.state
                    and {view.state, previous.state} != {"ready", "working"}
                )
            )
        ):
            self.health.display(view, folders=False, mirror=self._mirror)
        self.menu.update_view(view)
        if self._mirror:
            self.menu.show_mirror(self._mirror)
        if self.window is not None:
            self.window.update_view(view)
        panel_open = self.panel is not None and self.panel.isVisible()
        if self.panel is not None and panel_open:
            self.panel.update_view(view)
        if self.tray is not None:
            self.repaint_icon()
            tip = (
                words.DIALOG_NEWER_LIBRARY()
                if view.newer_library
                else "BeatNeat · " + "\n".join(lines(view))
            )
            self.tray.setToolTip(tip[:126])
            # The status channel can close just before the process exits. After an
            # acknowledged stop, defer only the first missed check's notification.
            # The live view, disabled commands and next check still reflect the loss.
            observed = previous.observation
            defer = (
                not failed
                and view.state == "unreachable"
                and previous.state == "stopping"
                and observed is not None
                and observed.status.stopping
                and bool(observed.stop_id)
            )
            if not defer and not self.menu.quiet.isChecked():
                new_refusal = view.newer_library and not previous.newer_library
                if new_refusal or (view.state in _ALERTS and view.state != self._notice_state):
                    show_notice(
                        "tray", self.tray, "BeatNeat", tip if new_refusal else lines(view)[0]
                    )
                    self._notified = True
                elif self._notified and view.state in {"ready", "working"}:
                    show_notice("tray", self.tray, "BeatNeat", "The server is running again.")
                    self._notified = False
            if not defer:
                self._notice_state = view.state
        if self._close_when_stopped and view.state == "stopped":
            self._quit()
            return
        if view.state != "stopping":
            self._close_when_stopped = False
        self._failures = min(self._failures + 1, 6) if view.state == "unreachable" else 0
        self._schedule_refresh(view, panel_open=panel_open)

    def _schedule_refresh(self, view: View, *, panel_open: bool) -> None:
        active = (
            self.menu.isVisible()
            or (self.window is not None and self.window.isVisible())
            or view.state in {"starting", "stopping", "working"}
        )
        delay = min(60, 2**self._failures) if self._failures else (2 if active else 60)
        self.timer.start(1000 if panel_open and not self._failures else delay * 1000)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self.timer.stop()
        if self._pending is not None:
            if not release_worker(*self._pending, wait_ms=250):
                self._closing_thread = self._pending[0]
            self._pending = None
        if self.tray is not None:
            dismiss_notice(self.tray)
            self.tray.hide()
        if self.window is not None:
            self.window.hide()
        if self.panel is not None:
            self.panel.close()
        if self.health is not None:
            self.health.close()
        self.menu.close()

    def finish(self) -> None:
        """Let the last bounded call finish before Python tears down the Qt runtime."""
        self.close()
        if self._closing_thread is not None:
            self._closing_thread.wait()
