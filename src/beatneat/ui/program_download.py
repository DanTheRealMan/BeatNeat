"""One local confirmation for the reviewed Windows program, shared by setup and Settings."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Thread

import shiboken6
from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from beatneat.installer.desktop_program import (
    ProgramDownloadCancelled,
    ProgramDownloadError,
    ProgramName,
    available_program,
    install_program,
    prepare_download,
)
from beatneat.installer.programs import DOWNLOAD_PAGES, ProgramArchive
from beatneat.installer.progress import InstallControl
from beatneat.platform_paths import AppPaths
from beatneat.ui import review_messages as words
from beatneat.ui.action_availability import set_action_blocker
from beatneat.ui.closing import accepted
from beatneat.ui.messages_pages import PROGRAM_DOWNLOAD_SIZE
from beatneat.ui.storage_sizes import storage_size
from beatneat.ui.window_text import breakable_at_separators
from beatneat.ui.wrapping_row import WrappingRowLayout


def _download_title(name: ProgramName) -> str:
    return words.SETUP_GET_CHROMAPRINT() if name == "fpcalc" else "Get FFmpeg"


def can_download(name: ProgramName) -> bool:
    return available_program(name) is not None


def program_blocker(parent: QWidget) -> str:
    """First run can be a dialog nested under the window owning the library."""
    current: QWidget | None = parent
    while current is not None:
        if getattr(current, "_safe_mode", False):
            return "Program downloads are off in Safe Mode."
        if getattr(current, "database_writer_state", "ready") != "ready":
            return "Get a program when this window can save settings."
        if getattr(current, "_components_shut_down", False):
            return "BeatNeat is closing."
        current = current.parentWidget()
    return ""


@dataclass(frozen=True, slots=True)
class _Reply:
    path: Path | None = None
    error: str = ""


def _worker(
    name: ProgramName,
    pin: ProgramArchive,
    data_dir: Path | None,
    control: InstallControl,
    replies: SimpleQueue[_Reply],
) -> None:
    try:
        folder = data_dir if data_dir is not None else AppPaths.from_platform().data_dir
        reply = _Reply(install_program(name, pin, folder, control))
    except ProgramDownloadCancelled:
        reply = _Reply()
    except ProgramDownloadError as exc:
        reply = _Reply(error=str(exc))
    except Exception:
        reply = _Reply(error="Could not get the program. Try again or choose your own copy.")
    replies.put(reply)


def _label(text: str) -> QLabel:
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


class ProgramDownloadDialog(QDialog):
    """Wait for the worker to clean up after a stop, even for Escape and Close."""

    def __init__(
        self, parent: QWidget, name: ProgramName, pin: ProgramArchive, data_dir: Path | None
    ) -> None:
        super().__init__(parent)
        self._name = name
        self._pin = pin
        self._data_dir = data_dir
        self.path: Path | None = None
        self._replies: SimpleQueue[_Reply] = SimpleQueue()
        self._control: InstallControl | None = None
        self._poll = QTimer(self)
        self._poll.timeout.connect(self._receive)
        self.setObjectName("programDownloadDialog")
        title = "Chromaprint" if name == "fpcalc" else "FFmpeg"
        programs = "fpcalc.exe" if name == "fpcalc" else "ffmpeg.exe and ffprobe.exe"
        self.setWindowTitle(_download_title(name))
        self.setAccessibleName(self.windowTitle())
        self.resize(560, 320 if self.font().pointSizeF() <= 12 else 388)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(12)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setAccessibleName("Download details")
        content = QWidget()
        details = QVBoxLayout(content)
        details.setContentsMargins(14, 10, 14, 12)
        details.setSpacing(10)
        heading = _label(f"{title} {pin.version} from {pin.distributor}")
        heading.setObjectName("dialogTitle")
        details.addWidget(heading)
        details.addWidget(
            _label(
                "Chromaprint helps identify songs by their sound."
                if name == "fpcalc"
                else "FFmpeg is optional. It lets BeatNeat convert and check audio."
            )
        )
        details.addWidget(
            _label(PROGRAM_DOWNLOAD_SIZE(size=storage_size(pin.size), licence=pin.license))
        )
        source = _label(breakable_at_separators(pin.url))
        source.setAccessibleName(f"Download from {pin.url}")
        source.setToolTip(pin.url)
        source.setObjectName("programDownloadSource")
        details.addWidget(source)
        details.addWidget(
            _label(
                f"BeatNeat checks the size and SHA-256, unpacks only {programs} and "
                "runs a version check. The copy stays in your BeatNeat data folder. "
                "Save or finish setup to keep this choice."
            )
        )
        details.addStretch()
        scroll.setWidget(content)
        layout.addWidget(scroll, 1)
        self.status = _label("")
        self.status.setObjectName("programDownloadStatus")
        self.status.hide()
        layout.addWidget(self.status)
        self.progress = QProgressBar()
        self.progress.setAccessibleName("Download and verification progress")
        self.progress.hide()
        layout.addWidget(self.progress)
        buttons = QHBoxLayout()
        buttons.addStretch()
        self.cancel = QPushButton("Cancel")
        self.cancel.setObjectName("programDownloadCancelButton")
        self.cancel.setDefault(True)
        self.cancel.clicked.connect(self.reject)
        self.confirm = QPushButton("Download")
        self.confirm.setObjectName("programDownloadConfirmButton")
        self.confirm.setProperty("kind", "primary")
        self.confirm.clicked.connect(self._begin)
        for button in (self.cancel, self.confirm):
            button.setAccessibleName(button.text())
            button.setMinimumSize(28, 28)
            buttons.addWidget(button)
        layout.addLayout(buttons)

    def _begin(self) -> None:
        if self._control is not None:
            return
        self.confirm.setEnabled(False)
        self.status.show()
        if reason := program_blocker(self):
            self.status.setText(reason)
            return
        self._control = prepare_download()
        self.destroyed.connect(self._control.stop)
        self.status.setText("Preparing download…")
        self.progress.setValue(0)
        self.progress.show()
        Thread(
            target=_worker,
            args=(self._name, self._pin, self._data_dir, self._control, self._replies),
            name="program-download",
        ).start()
        self._poll.start(60)

    def reject(self) -> None:
        if self._control is None:
            super().reject()
            return
        self._control.stop()
        self.cancel.setEnabled(False)
        if self._control.stop_requested():
            self.status.setText("Stopping and clearing temporary files…")

    def _receive(self) -> None:
        control = self._control
        if control is None:
            return
        blocked = program_blocker(self)
        if blocked:
            self.reject()
        try:
            result = self._replies.get_nowait()
        except Empty:
            state = control.snapshot()
            if state.state == "finishing":
                self.cancel.setEnabled(False)
                self.status.setText("Finishing the checks…")
            elif state.index >= 0 and not control.stop_requested():
                self.status.setText(f"{state.titles[state.index]}  {state.detail}".strip())
                self.progress.setValue(round(100 * state.fraction))
            return
        self._poll.stop()
        self._control = None
        if blocked or control.stop_requested():
            self.reject()
        elif result.path is not None:
            self.path = result.path
            self.accept()
        elif result.error:
            self.progress.hide()
            self.status.setText(result.error)
            self.confirm.setEnabled(True)
            self.cancel.setEnabled(True)
        else:
            self.reject()


def get_program(parent: QWidget, name: ProgramName, *, data_dir: Path | None = None) -> str | None:
    """Show one confirmation. The caller keeps control of saving the returned choice."""
    pin = available_program(name)
    if pin is None or program_blocker(parent):
        return None
    dialog = ProgramDownloadDialog(parent, name, pin, data_dir)
    try:
        if accepted(dialog) and dialog.path is not None:
            return str(dialog.path)
        return None
    finally:
        if shiboken6.isValid(dialog):
            dialog.deleteLater()


class ProgramRow(QWidget):
    """Bind a program's existing Settings editor to the three local choices."""

    def __init__(
        self,
        owner: QWidget,
        name: ProgramName,
        edit: QLineEdit,
        refresh_status: Callable[[], None],
        data_dir: Path | None,
    ) -> None:
        super().__init__()
        self._owner = owner
        self._name = name
        self._edit = edit
        self._data_dir = data_dir
        self._refresh_status = refresh_status
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(edit)
        buttons = WrappingRowLayout()
        buttons.setSpacing(6)
        title = "Chromaprint" if name == "fpcalc" else "FFmpeg"
        suffix = name.capitalize()

        def action(text: str, key: str, slot: Callable[[], None]) -> QPushButton:
            button = QPushButton(text)
            button.setObjectName(f"settings{key}Button")
            button.setAccessibleName(text)
            button.setMinimumHeight(28)
            button.clicked.connect(slot)
            buttons.addWidget(button)
            return button

        self.get = None
        if can_download(name):
            self.get = action(_download_title(name), f"Get{suffix}", self._get)
            self.get.setToolTip("Review the version, source, size and licence before downloading.")
        self.choose = action(f"Choose {name}…", f"Choose{suffix}", self._choose)
        self.choose.setToolTip(f"Choose a copy of {name} already on this computer.")
        self.website = action("Website", f"{suffix}Website", self._website)
        self.website.setAccessibleName(f"Open the {title} website")
        self.website.setToolTip(f"Open {DOWNLOAD_PAGES[name]} in your browser.")
        buttons.addStretch()
        layout.addLayout(buttons)
        self.refresh()

    def refresh(self) -> None:
        reason = program_blocker(self._owner)
        if self.get is not None:
            destination = "" if self._data_dir is not None else "Open a local library first."
            set_action_blocker(self.get, reason or destination)
        set_action_blocker(self.choose, reason)
        set_action_blocker(self.website, reason)

    def _use(self, previous: str, selected: str | None) -> None:
        if (
            selected
            and shiboken6.isValid(self._edit)
            and previous == self._edit.text()
            and not program_blocker(self._owner)
        ):
            self._edit.setText(selected)
            self._refresh_status()

    def _get(self) -> None:
        if self._data_dir is None or program_blocker(self._owner):
            return
        previous = self._edit.text()
        self._use(previous, get_program(self._owner, self._name, data_dir=self._data_dir))

    def _choose(self) -> None:
        if program_blocker(self._owner):
            return
        previous = self._edit.text()
        name = self._name
        selected, _ = QFileDialog.getOpenFileName(
            self, f"Choose {name}", previous, f"{name} ({name}.exe {name});;All files (*)"
        )
        self._use(previous, selected)

    def _website(self) -> None:
        if not program_blocker(self._owner):
            QDesktopServices.openUrl(QUrl(DOWNLOAD_PAGES[self._name]))
