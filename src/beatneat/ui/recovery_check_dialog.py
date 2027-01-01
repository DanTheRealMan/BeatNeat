"""Activity's Check and resolve: one recovery entry's files as they are now, and a resolution.

0.8.61. "Interrupted changes need attention" listed two files without a way to fix
them. The window banner, Home's Configuration and health, Activity's interrupted-changes banner
and the journal's recovery list open this dialog. Through the same automation operations as the
HTTP API, MCP and the terminal (``history.recovery_attention.check``, ``.resolve`` and
``.resolve.undo``, ``application/recovery_check``) it shows, for each entry:

* what the change was and where it stopped, in plain words;
* every affected path: whether it exists, its size and when it last changed, the library's
  integrity check of it, whether it matches the library's current record, and the later changes
  BeatNeat recorded on it;
* **Settle automatically** when Reconcile inventory can prove what happened (it records that);
* **Mark as resolved** otherwise: the user's decision, recorded in the journal only. No file
  changes, so the button has the normal style (amber is for writes). It is refused when the
  facts changed since the check; **Undo** puts the entry back in the recovery list.
* **Open in Review** to decide the files again instead.

Every call runs off the GUI thread. Previous and Next step through the entries it was opened
with.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from PySide6.QtCore import Qt, Slot
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from beatneat.ui import review_messages as msg
from beatneat.ui.action_availability import report_blocker, set_action_blocker, waits_for
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.toast import announce
from beatneat.ui.window_text import safe_status_error
from beatneat.ui.wrapping_row import WrappingRowLayout

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow

TITLE: Final = msg.ACTIVITY_BANNER_RESOLVE.text
MIN_TARGET: Final = 24


class RecoveryCheckDialog(QDialog):
    """The dialog (see the module)."""

    def __init__(
        self,
        window: MainWindow,
        operation_ids: Sequence[str],
        *,
        start: int = 0,
        on_changed: Callable[[], None] | None = None,
        open_in_review: Callable[[Sequence[str]], None] | None = None,
    ) -> None:
        super().__init__(window)
        self._window = window
        self._ids = list(dict.fromkeys(operation_ids))
        self._index = max(0, min(start, len(self._ids) - 1)) if self._ids else 0
        self._on_changed = on_changed
        self._open_in_review = open_in_review
        self.check: dict[str, Any] | None = None
        self.outcome: dict[str, Any] | None = None
        self._keep_status = False
        self.setObjectName("recoveryCheckDialog")
        self.setWindowTitle(msg.ACTIVITY_BANNER_RESOLVE())
        self.setAccessibleName(self.windowTitle())
        self.setModal(True)
        self.resize(720, 560)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(12)
        top = QHBoxLayout()
        self.heading = QLabel(self.windowTitle())
        self.heading.setObjectName("recoveryCheckTitle")
        self.heading.setProperty("typeStyle", "heading")
        self.heading.setWordWrap(True)
        top.addWidget(self.heading, 1)
        self.position = QLabel("")
        self.position.setObjectName("recoveryCheckPosition")
        self.position.setProperty("typeStyle", "caption")
        layout.addLayout(top)
        self.summary = QLabel("Checking the files in the background…")
        self.summary.setObjectName("recoveryCheckSummary")
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.paths_area = QScrollArea()
        self.paths_area.setObjectName("recoveryCheckPathsArea")
        self.paths_area.setWidgetResizable(True)
        self.paths_area.setFrameShape(QFrame.Shape.NoFrame)
        self.paths_panel = QWidget()
        self.paths_panel.setObjectName("recoveryCheckPaths")
        self.paths_panel.setAccessibleName("The affected files as they are now")
        self.paths_layout = QVBoxLayout(self.paths_panel)
        self.paths_layout.setContentsMargins(0, 0, 0, 0)
        self.paths_layout.setSpacing(10)
        self.paths_layout.addStretch(1)
        self.paths_area.setWidget(self.paths_panel)
        layout.addWidget(self.paths_area, 1)
        self.status = QLabel("")
        self.status.setObjectName("recoveryCheckStatus")
        self.status.setWordWrap(True)
        self.status.setAccessibleName("Check and resolve status")
        layout.addWidget(self.status)
        navigation = QHBoxLayout()
        layout.addLayout(navigation)
        row = WrappingRowLayout()
        row.setSpacing(8)
        self.previous_button = self._button(
            msg.FOLDER_ART_PREVIOUS(), "recoveryCheckPreviousButton", quiet=True
        )
        self.previous_button.setToolTip("The entry before this one.")
        self.previous_button.clicked.connect(lambda: self._step(-1))
        navigation.addWidget(self.previous_button)
        navigation.addWidget(self.position)
        self.next_button = self._button(
            msg.FOLDER_ART_NEXT(), "recoveryCheckNextButton", quiet=True
        )
        self.next_button.setToolTip("The next entry.")
        self.next_button.clicked.connect(lambda: self._step(1))
        navigation.addWidget(self.next_button)
        navigation.addStretch(1)
        self.check_again_button = self._button(msg.HOME_CHECK_AGAIN(), "recoveryCheckAgainButton")
        self.check_again_button.setToolTip("Read the files and the library's records again.")
        self.check_again_button.clicked.connect(lambda: self.start_check())
        row.addWidget(self.check_again_button)
        row.addStretch(1)
        self.review_button = self._button(msg.ACTIVITY_BANNER_REVIEW(), "recoveryCheckReviewButton")
        self.review_button.setToolTip(
            "Decide the files again in Review instead; a fresh decision is needed before any write."
        )
        self.review_button.clicked.connect(self._review)
        row.addWidget(self.review_button)
        self.settle_button = self._button(msg.RECOVERY_SETTLE(), "recoveryCheckSettleButton")
        self.settle_button.setToolTip(
            "BeatNeat can prove what happened to this entry: record it. No file is changed."
        )
        self.settle_button.clicked.connect(self.settle)
        row.addWidget(self.settle_button)
        # Normal style, never amber: it records a decision in the journal and changes no file.
        self.mark_button = self._button(msg.RECOVERY_MARK(), "recoveryCheckMarkButton")
        self.mark_button.setToolTip(
            "Record that you checked these files and they are as you expect. Only the journal "
            "changes; Undo puts the entry back."
        )
        self.mark_button.clicked.connect(self.mark_resolved)
        row.addWidget(self.mark_button)
        self.undo_button = self._button(msg.RECOVERY_UNDO(), "recoveryCheckUndoButton")
        self.undo_button.setToolTip("Put this entry back in the recovery list. No file changes.")
        self.undo_button.clicked.connect(self.undo)
        row.addWidget(self.undo_button)
        self.close_button = self._button(msg.CLOSE(), "recoveryCheckCloseButton", quiet=True)
        self.close_button.clicked.connect(self.reject)
        row.addWidget(self.close_button)
        layout.addLayout(row)
        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._on_done)
        self._runner.failed.connect(self._on_failed)
        self._runner.busy_changed.connect(lambda _busy: self._update_buttons())
        self._update_buttons()

    @staticmethod
    def _button(label: str, name: str, *, quiet: bool = False) -> QPushButton:
        button = QPushButton(label)
        button.setObjectName(name)
        button.setAccessibleName(label)
        button.setProperty("actionIcon", "none")
        button.setMinimumSize(MIN_TARGET, MIN_TARGET)
        if quiet:
            button.setProperty("kind", "quiet")
        return button

    # State -----------------------------------------------------------------------------------

    @property
    def busy(self) -> bool:
        return self._runner.busy

    @property
    def operation_id(self) -> str | None:
        return self._ids[self._index] if self._ids else None

    def _entry_blocker(self, available: bool, reason: str, *, records: bool = False) -> str:
        if self._runner.busy:
            job = {
                "check": "checking the recovery entry",
                "mark": "recording the recovery decision",
                "undo": "putting the entry back in the recovery list",
                "settle": "settling the recovery entry",
            }.get(self._runner.phase, "the recovery job")
            return waits_for(job)
        if records and getattr(self._window, "_safe_mode", False):
            return "Available after restarting outside Safe Mode."
        return "" if available else reason

    def _update_buttons(self) -> None:
        check = self.check or {}
        many = len(self._ids) > 1
        self.position.setText(f"Entry {self._index + 1} of {len(self._ids)}" if many else "")
        self.position.setVisible(many)
        self.previous_button.setVisible(many)
        self.next_button.setVisible(many)
        set_action_blocker(
            self.previous_button, self._entry_blocker(self._index > 0, "This is the first entry.")
        )
        set_action_blocker(
            self.next_button,
            self._entry_blocker(self._index < len(self._ids) - 1, "This is the last entry."),
        )
        set_action_blocker(
            self.check_again_button,
            self._entry_blocker(self.operation_id is not None, "Choose a recovery entry to check."),
        )
        self.settle_button.setVisible(bool(check.get("can_settle_automatically")))
        self.mark_button.setVisible(not bool(check.get("marked_resolved")))
        self.undo_button.setVisible(bool(check.get("can_undo")))
        for button, key, reason in (
            (
                self.settle_button,
                "can_settle_automatically",
                "This entry cannot be settled from its records.",
            ),
            (self.mark_button, "can_mark_resolved", "Check this entry before marking it resolved."),
            (self.undo_button, "can_undo", "This entry has no recovery decision to undo."),
        ):
            set_action_blocker(
                button, self._entry_blocker(bool(check.get(key)), reason, records=True)
            )
        set_action_blocker(self.review_button, self._review_blocker(self._review_paths()))

    # Calls -----------------------------------------------------------------------------------

    def _service(self) -> Any:
        return self._window._automation_service_for_window()

    def start_check(self, *, keep_status: bool = False) -> None:
        operation_id = self.operation_id
        if (
            report_blocker(
                self._entry_blocker(operation_id is not None, "Choose a recovery entry to check."),
                self.status.setText,
            )
            or operation_id is None
        ):
            return
        self._keep_status = keep_status
        if not keep_status:
            self.status.setText("Checking the files in the background…")
        make = self._service
        self._runner.start("check", lambda _progress: make().check_recovery_attention(operation_id))

    @Slot()
    def mark_resolved(self) -> None:
        check = self.check or {}
        if report_blocker(
            self._entry_blocker(
                bool(check.get("can_mark_resolved")),
                "Check this entry before marking it resolved.",
                records=True,
            ),
            self.status.setText,
        ):
            return
        operation_id, token = str(check["operation_id"]), str(check["facts_token"])
        make = self._service
        self.status.setText("Recording your decision…")
        self._runner.start(
            "mark", lambda _progress: make().resolve_recovery_attention(operation_id, token)
        )

    @Slot()
    def undo(self) -> None:
        check = self.check or {}
        if report_blocker(
            self._entry_blocker(
                bool(check.get("can_undo")),
                "This entry has no recovery decision to undo.",
                records=True,
            ),
            self.status.setText,
        ):
            return
        operation_id = str(check["operation_id"])
        make = self._service
        self.status.setText("Putting the entry back in the recovery list…")
        self._runner.start(
            "undo", lambda _progress: make().undo_recovery_attention_resolution(operation_id)
        )

    @Slot()
    def settle(self) -> None:
        check = self.check or {}
        if report_blocker(
            self._entry_blocker(
                bool(check.get("can_settle_automatically")),
                "This entry cannot be settled from its records.",
                records=True,
            ),
            self.status.setText,
        ):
            return
        operation_id = str(check["operation_id"])
        make = self._service
        self.status.setText("Settling the entry from its records…")
        self._runner.start(
            "settle", lambda _progress: make().reconcile_recovery_attention([operation_id])
        )

    def _step(self, delta: int) -> None:
        index = self._index + delta
        end = "This is the first entry." if delta < 0 else "This is the last entry."
        if report_blocker(
            self._entry_blocker(0 <= index < len(self._ids), end), self.status.setText
        ):
            return
        self._index = index
        self.check = None
        self.start_check()
        self._update_buttons()

    def _review_paths(self) -> list[str]:
        check = self.check or {}
        if self._open_in_review is None or check.get("marked_resolved"):
            return []
        return [str(item["path"]) for item in check.get("paths") or () if item.get("path")]

    def _review_blocker(self, paths: list[str]) -> str:
        reason = (
            "This recovery entry is already resolved."
            if (self.check or {}).get("marked_resolved")
            else "There are no files to open in Review."
        )
        return self._entry_blocker(bool(paths), reason)

    def _review(self) -> None:
        paths = self._review_paths()
        if report_blocker(self._review_blocker(paths), self.status.setText):
            return
        if self._open_in_review is not None:
            self._open_in_review(paths)
            self.accept()

    # Results ---------------------------------------------------------------------------------

    @Slot(str, object)
    def _on_done(self, phase: str, result: object) -> None:
        if not isinstance(result, dict):
            return
        if phase == "check":
            self.show_check(result)
            return
        self.outcome = result
        if phase == "settle":
            items = result.get("items") or [{}]
            detail = str(items[0].get("detail") or "")
            self._say(("Settled. " if result.get("reconciled") else "Not settled. ") + detail)
        else:
            self._say(str(result.get("detail") or ""))
        if self._on_changed is not None:
            self._on_changed()
        if phase == "settle" and result.get("reconciled"):
            self._after_settle()
        else:
            # Show the entry as it is now (marked, reopened, or still needing a decision).
            self.start_check(keep_status=True)

    def _after_settle(self) -> None:
        self.check = None
        self._clear_paths()
        self.summary.setText("This entry no longer needs attention.")
        self._update_buttons()

    def show_check(self, check: dict[str, Any]) -> None:
        self.check = check
        self.heading.setText(str(check.get("title") or self.windowTitle()))
        self.summary.setText(str(check.get("summary") or ""))
        self._clear_paths()
        for path in check.get("paths") or ():
            self.paths_layout.insertWidget(self.paths_layout.count() - 1, _path_card(path))
        more = int(check.get("more_paths") or 0)
        if more:
            extra = QLabel(f"And {more:,} more file{'' if more == 1 else 's'} of this entry.")
            extra.setObjectName("recoveryCheckMorePaths")
            self.paths_layout.insertWidget(self.paths_layout.count() - 1, extra)
        refusal = check.get("refusal")
        if self._keep_status:
            self._keep_status = False
        elif check.get("marked_resolved"):
            self.status.setText("Marked as resolved. Undo puts it back in the recovery list.")
        elif refusal and not check.get("can_mark_resolved"):
            self.status.setText(str(refusal))
        else:
            self.status.setText(
                "If these files are as you expect, mark the entry as resolved. No file changes."
            )
        self._update_buttons()

    def _clear_paths(self) -> None:
        while self.paths_layout.count() > 1:
            item = self.paths_layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.deleteLater()

    @Slot(str, str)
    def _on_failed(self, phase: str, message: str) -> None:
        detail = safe_status_error(message)
        if phase == "check":
            self.check = None
            self._clear_paths()
            self.summary.setText(detail)
            self.status.setText("")
        else:
            self._say(detail)
            # The refusal may mean the facts changed: show them as they are now.
            self.start_check(keep_status=True)
        self._update_buttons()

    def _say(self, text: str) -> None:
        self.status.setText(text)
        if text:
            announce(self.status, text)

    def done(self, result: int) -> None:
        if self._runner.busy and self._runner.phase == "check":
            self._runner.discard()
        super().done(result)


def _path_card(path: dict[str, Any]) -> QFrame:
    """One affected path: its role, its full path (selectable) and its facts, line by line."""

    card = QFrame()
    card.setObjectName("recoveryCheckPathCard")
    role = str(path.get("role") or "The file")
    full = str(path.get("path") or "")
    card.setAccessibleName(f"{role}: {Path(full).name or full}")
    layout = QVBoxLayout(card)
    layout.setContentsMargins(12, 10, 12, 10)
    layout.setSpacing(2)
    heading = QLabel(role)
    heading.setObjectName("recoveryCheckPathRole")
    heading.setProperty("typeStyle", "bodyStrong")
    layout.addWidget(heading)
    location = QLabel(full)
    location.setObjectName("recoveryCheckPathText")
    location.setWordWrap(True)
    location.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    location.setProperty("typeStyle", "caption")
    layout.addWidget(location)
    for line in path.get("lines") or ():
        fact = QLabel(str(line))
        fact.setObjectName("recoveryCheckPathFact")
        fact.setWordWrap(True)
        layout.addWidget(fact)
    return card


__all__ = ["TITLE", "RecoveryCheckDialog"]
