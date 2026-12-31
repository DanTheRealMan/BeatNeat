"""Qt presentation for installation, progress, completion and Manage."""

from __future__ import annotations

import io
from collections.abc import Callable, Sequence
from pathlib import Path
from queue import Empty, Queue
from threading import Thread

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QCloseEvent, QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QVBoxLayout,
)

from beatneat import __version__
from beatneat.application.job_progress import eta_text
from beatneat.installer.ai_app_texts import LATER, TRY_IT
from beatneat.installer.flows import (
    EXIT_CANCELLED,
    EXIT_INCOMPLETE,
    EXIT_OK,
    Session,
    acoustid_setup_advice,
    start_choice,
)
from beatneat.installer.layout import Manifest
from beatneat.installer.logs import OperationLog
from beatneat.installer.programs import DOWNLOAD_PAGES, recorded_program_route, route_text
from beatneat.installer.progress import InstallControl
from beatneat.installer.setup_labels import addon_title, pause_label, tool_title
from beatneat.installer.setup_qt import (
    InstallWizard,
    button,
    label,
    scroll_page,
    surface,
    title_bar,
)
from beatneat.installer.setup_wizard import NEVER_TOUCHED, InstallDraft, InstallSelection
from beatneat.installer.terminal import plain_caps
from beatneat.installer.transaction import TransactionResult
from beatneat.installer.ui import Cancelled, Console, Toggle
from beatneat.messages import current_catalog, using_catalog
from beatneat.optional_addons import ADDONS_BY_KEY
from beatneat.ui import review_messages as words
from beatneat.ui.notices import show_notice

_BUSY = {"running", "pause-requested", "paused", "stop-requested", "undoing", "finishing"}


def _window(title: str) -> QDialog:
    window = QDialog()
    window.setObjectName("setupWindow")
    window.setWindowTitle(title)
    window.setAccessibleName(title)
    window.setMinimumSize(640, 440)
    window.resize(960, 640)
    return window


def _column(dialog: QDialog) -> QVBoxLayout:
    column = QVBoxLayout(dialog)
    column.setContentsMargins(0, 0, 0, 0)
    column.setSpacing(0)
    return column


def _footer(column: QVBoxLayout) -> QHBoxLayout:
    footer = QFrame()
    footer.setObjectName("setupFooter")
    row = QHBoxLayout(footer)
    row.setContentsMargins(24, 12, 24, 12)
    row.addStretch()
    column.addWidget(footer)
    return row


def _open_local(session: Session, path: Path | None) -> None:
    if session.env.sandbox is None and path is not None and path.exists():
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


def _elapsed(seconds: float) -> str:
    value = max(0, int(seconds))
    minutes, rest = divmod(value, 60)
    return f"{minutes} min {rest} s" if minutes else f"{rest} s"


class ProgressWindow(QDialog):
    def __init__(self, control: InstallControl, log: OperationLog, session: Session) -> None:
        super().__init__()
        self.setObjectName("setupWindow")
        self.setWindowTitle(words.INSTALLER_PROGRESS_TITLE())
        self.setAccessibleName(words.INSTALLER_SETUP_PROGRESS())
        self.setMinimumSize(640, 440)
        self.resize(960, 640)
        self.control = control
        self.log = log
        self.session = session
        column = _column(self)
        top, bar = title_bar(__version__)
        details = button("Show details")
        details.setCheckable(True)
        bar.addWidget(details)
        column.addWidget(top)
        scroll, body = scroll_page()
        row = QHBoxLayout()
        row.setSpacing(16)
        info, left = surface(margins=16)
        left.addWidget(label("Installing…", style="title"))
        self._headline = label("Preparing setup")
        left.addWidget(self._headline)
        self._overall = QProgressBar()
        self._overall.setAccessibleName("Overall installation progress")
        left.addWidget(self._overall)
        self._remaining = label("Estimating time left", name="setupMuted")
        left.addWidget(self._remaining)
        self._current = QProgressBar()
        self._current.setAccessibleName("Current setup step progress")
        left.addWidget(self._current)
        left.addWidget(label(NEVER_TOUCHED, name="setupReady"))
        left.addStretch()
        check, right = surface(margins=16)
        right.addWidget(label("Steps", style="heading"))
        self._steps = label("")
        self._steps.setAccessibleName(words.INSTALLER_STEPS())
        right.addWidget(self._steps)
        right.addStretch()
        self._log_button = button("Open the log")
        self._log_button.clicked.connect(lambda: _open_local(session, log.path))
        right.addWidget(self._log_button)
        row.addWidget(info, 3)
        row.addWidget(check, 2)
        body.addLayout(row, 1)
        self._log_tail = QPlainTextEdit()
        self._log_tail.setAccessibleName("Recent setup log")
        self._log_tail.setReadOnly(True)
        self._log_tail.setMaximumHeight(120)
        self._log_tail.hide()
        details.toggled.connect(self._log_tail.setVisible)
        body.addWidget(self._log_tail)
        column.addWidget(scroll, 1)
        footer = _footer(column)
        self._pause = button(words.HOME_PAUSE(), name="setupPause")
        self._pause.clicked.connect(self._toggle_pause)
        self._stop = button(words.INSTALLER_STOP(), name="setupStop")
        self._stop.setProperty("dangerAction", True)
        self._stop.clicked.connect(self._stop_setup)
        footer.addWidget(self._pause)
        footer.addWidget(self._stop)
        self._timer = QTimer(self)
        self._timer.setInterval(200)
        self._timer.timeout.connect(self.refresh)
        self._timer.start()
        self.refresh()

    def _toggle_pause(self) -> None:
        self.control.pause_or_continue()
        self.refresh()

    def _stop_setup(self) -> None:
        self.control.stop()
        self.refresh()

    def refresh(self) -> None:
        snapshot = self.control.snapshot()
        pending = {
            "pause-requested": (
                "Saving the model download" if snapshot.downloading else "Pausing after this step"
            ),
            "paused": "Download paused" if snapshot.downloading else "Paused",
            "stop-requested": (
                "Stopping the model download"
                if snapshot.downloading
                else "Stopping after the current step"
            ),
            "undoing": "Putting setup changes back",
            "finishing": "Finishing the installation",
        }
        title = (
            snapshot.titles[snapshot.index] if 0 <= snapshot.index < len(snapshot.titles) else ""
        )
        self._headline.setText(pending.get(snapshot.state, title or "Preparing setup"))
        self._overall.setValue(round(snapshot.fraction * 100))
        remaining = eta_text(snapshot.eta) or "Estimating time left"
        if title:
            remaining += f" · Step {snapshot.index + 1} of {len(snapshot.titles)}"
        if snapshot.detail:
            remaining += f" · {snapshot.detail}"
        self._remaining.setText(remaining)
        measuring = snapshot.step_fraction > 0
        self._current.setVisible(bool(title and snapshot.state in _BUSY))
        self._current.setRange(0, 100 if measuring or snapshot.state != "running" else 0)
        if measuring:
            self._current.setValue(round(snapshot.step_fraction * 100))
        steps = []
        for index, name in enumerate(snapshot.titles):
            duration = snapshot.durations[index]
            mark = "✓" if duration is not None else f"{index + 1}."
            detail = f"   {_elapsed(duration)}" if duration is not None else ""
            steps.append(f"{mark}  {name}{detail}")
        self._steps.setText("\n".join(steps))
        self._pause.setText(pause_label(snapshot))
        enabled = snapshot.state in {"running", "pause-requested", "paused"}
        self._pause.setEnabled(enabled)
        self._stop.setEnabled(enabled)
        self._log_button.setEnabled(self.log.path is not None)
        if not self._log_tail.isHidden():
            self._log_tail.setPlainText("\n".join(list(self.log.iter_lines())[-5:]))

    def reject(self) -> None:
        if self.control.snapshot().state in _BUSY:
            self._stop_setup()
        else:
            self._timer.stop()
            super().reject()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.control.snapshot().state in _BUSY:
            event.ignore()
            self._stop_setup()
        else:
            self._timer.stop()
            super().closeEvent(event)


class DoneWindow(QDialog):
    def __init__(self, session: Session, output: str, status: int, elapsed: float) -> None:
        super().__init__()
        self.setObjectName("setupWindow")
        self.setWindowTitle(words.INSTALLER_TITLE())
        self.setMinimumSize(640, 440)
        self.resize(960, 640)
        self.start = "none"
        column = _column(self)
        top, bar = title_bar(__version__)
        log = button("Open the log")
        log.setEnabled(session.log.path is not None)
        log.clicked.connect(lambda: _open_local(session, session.log.path))
        bar.addWidget(log)
        column.addWidget(top)
        scroll, body = scroll_page()
        result, summary = surface(margins=16)
        installed = status == EXIT_OK and session.log.operation == "install"
        if status == EXIT_OK:
            summary.addWidget(
                label(
                    "Installed and checked" if installed else "Complete",
                    name="setupReady",
                )
            )
            title = "BeatNeat is ready" if installed else "Setup finished"
        else:
            title = "Setup could not finish"
        summary.addWidget(label(title, style="title"))
        if elapsed > 0:
            summary.addWidget(label(f"Completed in {_elapsed(elapsed)}"))
        if installed and session.results.get("open_desktop", False):
            summary.addWidget(label("Open BeatNeat to follow the first-run guide and scan."))
        if installed:
            summary.addWidget(
                label("Open setup again to update, change add-ons, repair or uninstall.")
            )
        summary.addWidget(label(NEVER_TOUCHED, name="setupReady"))
        summary.addStretch()
        if status == EXIT_OK:
            card, details = surface(margins=16)
            details.addWidget(label("What setup did", style="heading"))
            if installed:
                rows = session.results.get("install_review") or []
                for item in rows:
                    details.addWidget(label(item))
                if ai_rows := session.results.get("ai_apps"):
                    details.addWidget(label(words.INSTALLER_AI_APPS(), style="heading"))
                    for item in ai_rows:
                        details.addWidget(label(item, name="setupMuted" if item == TRY_IT else ""))
                details.addWidget(label(acoustid_setup_advice()))
            else:
                details.addWidget(label(output.strip(), name="setupMuted"))
            details.addStretch()
            row = QHBoxLayout()
            row.setSpacing(16)
            row.addWidget(result, 2)
            row.addWidget(card, 3)
            body.addLayout(row, 1)
        else:
            body.addWidget(result)
            error = QPlainTextEdit(output)
            error.setAccessibleName("Setup result")
            error.setReadOnly(True)
            body.addWidget(error, 1)
        column.addWidget(scroll, 1)
        actions = _footer(column)
        close = button(words.CLOSE())
        close.clicked.connect(self.accept)
        actions.addWidget(close)
        fallback = session.results.get("program_fallback") if status != EXIT_OK else None
        if fallback:
            title, download_page = fallback
            download = button(words.INSTALLER_DOWNLOAD_PAGE(tool=title))
            download.setEnabled(session.env.sandbox is None)
            download.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(download_page)))
            actions.addWidget(download)
        for name in session.results.get("program_warnings", {}):
            title = tool_title(name)
            download_page = DOWNLOAD_PAGES[name]
            download = button(words.INSTALLER_DOWNLOAD_PAGE(tool=title))
            download.setEnabled(session.env.sandbox is None)
            download.clicked.connect(
                lambda _checked=False, page=download_page: QDesktopServices.openUrl(QUrl(page))
            )
            actions.addWidget(download)
        if installed and session.results.get("server_port") is not None:
            open_server = button("Start the background server")
            open_server.clicked.connect(lambda: self._start("server"))
            actions.addWidget(open_server)
        if installed and session.results.get("open_desktop", False):
            open_app = button(words.INSTALLER_OPEN())
            open_app.setProperty("setupPrimary", True)
            open_app.clicked.connect(lambda: self._start("desktop"))
            actions.addWidget(open_app)

    def _start(self, target: str) -> None:
        self.start = target
        self.accept()


class ManageWindow(QDialog):
    def __init__(self, session: Session, manifest: Manifest) -> None:
        super().__init__()
        self.setObjectName("setupWindow")
        self.setWindowTitle(words.INSTALLER_MANAGE())
        self.setMinimumSize(640, 440)
        self.resize(960, 640)
        self.action = "quit"
        current = manifest.versions.get(manifest.active or "")
        previous = manifest.versions.get(manifest.previous or "")
        column = _column(self)
        banner, bar = title_bar(current.version if current else "")
        logs = button("Open the log folder")
        logs.clicked.connect(lambda: _open_local(session, session.layout.logs))
        bar.addWidget(logs)
        column.addWidget(banner)
        scroll, body = scroll_page()
        title = f"BeatNeat {current.version} is installed" if current else words.INSTALLER_MANAGE()
        body.addWidget(label(title, style="title"))
        body.addWidget(label(manifest.root, name="setupMuted"))
        if current:
            body.addWidget(label(f"Installed {current.installed_at}", name="setupMuted"))
        extras = (
            ", ".join(
                addon_title(key)
                for key in (current.extras if current else [])
                if key in ADDONS_BY_KEY
            )
            or "None installed"
        )
        route = route_text(recorded_program_route(manifest.options))[0]
        icon = manifest.startup and manifest.options.get("show_icon_at_sign_in")
        server = manifest.startup and manifest.options.get("start_server_at_sign_in", True)
        management = QGridLayout()
        management.setSpacing(10)
        for index, (key, title, detail, action) in enumerate(
            (
                (
                    "update",
                    words.INSTALLER_UPDATE(),
                    "Checks the source and backs up the database before switching.",
                    words.INSTALLER_UPDATE_BUTTON(),
                ),
                (
                    "modify",
                    words.INSTALLER_MODIFY(),
                    f"Installed: {extras}",
                    words.COVERS_WRITE_CHANGE(),
                ),
                (
                    "programs",
                    words.INSTALLER_PROGRAMS(),
                    words.INSTALLER_CURRENT_ROUTE_LINE(route=route),
                    words.INSTALLER_CHANGE_ROUTE(),
                ),
                (
                    "shortcuts",
                    words.INSTALLER_SHORTCUTS(),
                    f"Icon at sign-in: {'on' if icon else 'off'}. "
                    f"Server at sign-in: {'on' if server else 'off'}. "
                    f"AI apps are in BeatNeat's {LATER}.",
                    words.COVERS_WRITE_CHANGE(),
                ),
                (
                    "repair",
                    words.INSTALLER_REPAIR(),
                    "Checks the installation and offers to restore missing files.",
                    words.TOOL_SERVER_REPAIR(),
                ),
                (
                    "rollback",
                    words.INSTALLER_ROLLBACK(),
                    f"Previous version: {previous.version}" if previous else "No previous version",
                    words.INSTALLER_ROLLBACK_BUTTON(),
                ),
            )
        ):
            card, content = surface()
            line = QHBoxLayout()
            line.addWidget(label(title, style="heading"), 1)
            choose = button(action)
            choose.setAccessibleName(title)
            choose.setEnabled(key != "rollback" or previous is not None)
            choose.clicked.connect(lambda _checked=False, selected=key: self._pick(selected))
            line.addWidget(choose)
            content.addLayout(line)
            content.addWidget(label(detail, name="setupMuted"))
            if index == 0:
                body.addWidget(card)
            else:
                management.addWidget(card, (index - 1) // 2, (index - 1) % 2)
        body.addLayout(management)
        body.addWidget(label("Each change shows its review before it writes.", name="setupMuted"))
        body.addStretch()
        column.addWidget(scroll, 1)
        footer = _footer(column)
        for key, title in (
            ("uninstall", words.INSTALLER_UNINSTALL_BUTTON()),
            ("quit", words.CLOSE()),
            ("open-desktop", words.INSTALLER_OPEN()),
        ):
            if key == "open-desktop" and manifest.options.get("desktop") is False:
                continue
            action_button = button(title)
            action_button.setProperty("setupPrimary", key == "open-desktop")
            action_button.setProperty("dangerAction", key == "uninstall")
            action_button.clicked.connect(lambda _checked=False, selected=key: self._pick(selected))
            footer.addWidget(action_button)

    def _pick(self, action: str) -> None:
        self.action = action
        self.accept()


class _GuiCalls(QObject):
    requested = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.requested.connect(self._invoke, Qt.ConnectionType.QueuedConnection)

    @Slot(object)
    def _invoke(self, callback: Callable[[], None]) -> None:
        callback()

    def call[T](self, callback: Callable[[], T]) -> T:
        response: Queue[T | BaseException] = Queue(maxsize=1)

        def run() -> None:
            try:
                response.put(callback())
            except BaseException as exc:
                response.put(exc)

        self.requested.emit(run)
        result = response.get()
        if isinstance(result, BaseException):
            raise result
        return result


class _GuiConsole(Console):
    def __init__(self, calls: _GuiCalls) -> None:
        self.buffer = io.StringIO()
        super().__init__(plain_caps(110, 35), out=self.buffer)
        self._calls = calls
        self._heading = words.INSTALLER_TITLE()

    def screen(self, title: str, step: tuple[int, int] | None = None) -> None:
        self._heading = title
        self.buffer.seek(0)
        self.buffer.truncate(0)
        super().screen(title, step)

    def _input(self, question: str, default: str, *, secret: bool = False) -> str:
        text, accepted = self._calls.call(
            lambda: QInputDialog.getText(
                None,
                self._heading,
                question,
                QLineEdit.EchoMode.Password if secret else QLineEdit.EchoMode.Normal,
                default,
            )
        )
        if not accepted:
            raise Cancelled
        return text.strip()

    def ask(self, question: str, default: str = "") -> str:
        return self._input(question, default)

    def secret(self, question: str) -> str:
        return self._input(question, "", secret=True)

    def confirm(self, question: str, default: bool = True, *, writes: bool = False) -> bool:
        del default  # No write is the graphical default.

        def prompt() -> bool:
            dialog = _window(self._heading)
            column = _column(dialog)
            scroll, body = scroll_page()
            body.addWidget(label(question, style="title"))
            details = self.buffer.getvalue().strip()
            if details:
                text = QPlainTextEdit(details)
                text.setReadOnly(True)
                text.setAccessibleName("Review the setup action")
                body.addWidget(text, 1)
            else:
                body.addStretch()
            column.addWidget(scroll, 1)
            choices = _footer(column)
            no = button("Cancel")
            no.setDefault(True)
            no.clicked.connect(dialog.reject)
            choices.addWidget(no)
            accept = button("Confirm")
            accept.setAutoDefault(False)
            accept.setProperty("setupWrite", writes)
            accept.setProperty("setupPrimary", not writes)
            accept.clicked.connect(dialog.accept)
            choices.addWidget(accept)
            return dialog.exec() == QDialog.DialogCode.Accepted

        return self._calls.call(prompt)

    def choose(self, question: str, options: Sequence[tuple[str, str, str]], default: str) -> str:
        entries = [f"{label} · {detail}" if detail else label for _, label, detail in options]
        index = next((i for i, (key, _, _) in enumerate(options) if key == default), 0)
        entry, accepted = self._calls.call(
            lambda: QInputDialog.getItem(None, self._heading, question, entries, index, False)
        )
        if not accepted:
            raise Cancelled
        return options[entries.index(entry)][0]

    def toggles(
        self, items: list[Toggle], *, redraw: Callable[[], None] | None = None
    ) -> dict[str, bool]:
        def prompt() -> dict[str, bool]:
            dialog = _window(self._heading)
            column = _column(dialog)
            scroll, body = scroll_page()
            choices: dict[str, QCheckBox] = {}
            for item in items:
                widget = QCheckBox(item.label)
                widget.setChecked(item.value)
                widget.setMinimumHeight(28)
                choices[item.key] = widget
                body.addWidget(widget)
                body.addWidget(label(item.detail, name="setupMuted"))
            body.addStretch()
            column.addWidget(scroll, 1)
            footer = _footer(column)
            buttons = QDialogButtonBox(
                QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
            )
            buttons.accepted.connect(dialog.accept)
            buttons.rejected.connect(dialog.reject)
            footer.addWidget(buttons)
            if dialog.exec() != QDialog.DialogCode.Accepted:
                raise Cancelled
            return {key: widget.isChecked() for key, widget in choices.items()}

        return self._calls.call(prompt)

    def pause(self, message: str = "Press Enter to continue") -> None:
        self._calls.call(lambda: show_notice("information", None, self._heading, message))


def run_graphical(app: QApplication, session: Session, operation: Callable[[], int]) -> int:
    """Run the same setup flows, with all window work dispatched to the Qt thread."""
    calls = _GuiCalls()
    console = _GuiConsole(calls)
    control = InstallControl()
    session.console = console
    session.control = control
    session.interactive = True
    session.offer_start = False
    preparing = _window(words.INSTALLER_TITLE())
    preparing.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
    preparing_column = _column(preparing)
    bar, _ = title_bar(__version__)
    preparing_column.addWidget(bar)
    scroll, body = scroll_page()
    body.addWidget(label(words.INSTALLER_CHECKING_BUSY(), style="title"))
    body.addWidget(label("Setup opens when this check is ready."))
    body.addStretch()
    preparing_column.addWidget(scroll, 1)
    progress_window: ProgressWindow | None = None
    result: Queue[int] = Queue(maxsize=1)
    app.setQuitOnLastWindowClosed(False)

    def show_wizard(draft: InstallDraft) -> InstallSelection | None:
        def prompt() -> InstallSelection | None:
            preparing.hide()
            wizard = InstallWizard(draft)
            wizard.exec()
            return wizard.selection

        return calls.call(prompt)

    def manage(manifest: Manifest) -> str:
        def prompt() -> str:
            preparing.hide()
            window = ManageWindow(session, manifest)
            window.exec()
            return window.action

        return calls.call(prompt)

    def show_progress(
        run: Callable[[], TransactionResult], active: InstallControl, log: OperationLog
    ) -> TransactionResult:
        def show() -> None:
            nonlocal progress_window
            preparing.hide()
            progress_window = ProgressWindow(active, log, session)
            progress_window.show()

        calls.call(show)
        return run()

    session.wizard = show_wizard
    session.management_menu = manage
    session.run_transaction = show_progress

    catalog = current_catalog()

    def work() -> None:
        try:
            with using_catalog(catalog):
                result.put(operation())
        except Cancelled:
            result.put(EXIT_CANCELLED)
        except Exception as exc:
            console.status("fail", "Setup could not continue", session.log.redact(str(exc)))
            result.put(EXIT_INCOMPLETE)

    timer = QTimer()

    def finish() -> None:
        try:
            status = result.get_nowait()
        except Empty:
            return
        timer.stop()
        preparing.hide()
        if progress_window is not None:
            progress_window.close()
        if status != EXIT_CANCELLED and (progress_window is not None or status != EXIT_OK):
            window = DoneWindow(
                session, console.buffer.getvalue(), status, control.snapshot().elapsed
            )
            window.exec()
            if window.start != "none" and session.env.sandbox is None:
                start_choice(session, window.start, session.results.get("server_port") or 8765)
        app.exit(status)

    timer.setInterval(100)
    timer.timeout.connect(finish)
    timer.start()
    preparing.show()
    worker = Thread(target=work, name="mp3-cleaner-setup")
    worker.start()
    status = app.exec()
    worker.join()
    return status
