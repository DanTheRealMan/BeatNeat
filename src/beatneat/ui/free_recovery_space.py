"""Settings > Backups and recovery: Free recovery space… (0.8.x unreleased, part H).

Full file backup keeps the originals in the recovery folder for Undo.
This dialog removes the backups of older changes, one page at a time (oldest first, at
most ``MAX_PLAN_OPERATIONS`` changes; ``application/backup_retention.py``):

* **Scope**, chosen on every run (never saved, never automatic): "Only backups Undo no longer
  needs" (the default: changes that failed, were rolled back or were already undone; every
  change you can still undo keeps its backup) or "Also the Undo backups of older changes" (an
  opt-in: those changes can no longer be undone, and the dialog says so).
* **Age**: changes older than a number of days (the Backup retention setting's value to start).
* **Preview**, read off the user interface: the cutoff, how many changes' backups, files and
  bytes go, the space that comes back, what happens to Undo, where they go, and how many older
  backups are left for the next run.
* **Confirmation**: one confirmation of kind "remove"; then the exact previewed files are
  revalidated and removed. A local folder's backups go to the Windows Recycle Bin. On a network
  share the Windows Recycle Bin cannot take them, so they are removed from the recovery folder
  (what the code always did there); the NAS may keep them in its own recycle bin (``@Recycle`` on
  a QNAP) until it is emptied, so the space may not come back until then, and the dialog says
  which when it can tell.

Nothing here touches a library file, and the dialog never removes anything without its preview
and confirmation.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from PySide6.QtCore import QDate, Qt, Slot
from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.backup_retention import (
    BackupRetentionPlan,
    BackupRetentionResult,
    BackupRetentionService,
    ClearDestination,
    RetentionScope,
    network_recycle_folder,
    resolve_destination,
)
from beatneat.application.duplicate_recycle import is_network_path
from beatneat.db.engine import SessionFactory
from beatneat.messages import text_locale
from beatneat.ui import messages_recovery_space as msg
from beatneat.ui import review_messages as common
from beatneat.ui.job_controls import track_progress
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.storage_sizes import removal_size
from beatneat.ui.window_jobs import JobControls, WindowJob
from beatneat.ui.window_text import format_bytes, safe_status_error
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec, confirm_write

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow

TITLE: Final = common.RECOVERY_FREE_TITLE.text
SAFE_LABEL: Final = common.RECOVERY_FREE_SAFE.text
SAFE_NOTE: Final = common.RECOVERY_FREE_SAFE_NOTE.text
UNDO_LABEL: Final = common.RECOVERY_FREE_UNDO.text
UNDO_NOTE: Final = common.RECOVERY_FREE_UNDO_NOTE.text
INTRO: Final = msg.RECOVERY_SPACE_INTRO.text
NETWORK_NOTE: Final = msg.RECOVERY_SPACE_NETWORK.text


@dataclass(frozen=True, slots=True)
class CleanupPreview:
    """One page of a cleanup plan and where its backups would go (read off the GUI thread)."""

    plan: BackupRetentionPlan
    destination: ClearDestination
    network: bool
    recycle_folder: str | None = None


def read_cleanup_preview(
    session_factory: SessionFactory, root: Path, days: int, scope: RetentionScope
) -> CleanupPreview:
    """The plan (the journal, then a walk of each planned directory) and its destination."""

    plan = BackupRetentionService(session_factory).preview(
        backup_root=root, retention_days=days, scope=scope
    )
    network = is_network_path(root)
    return CleanupPreview(
        plan=plan,
        destination=resolve_destination(root, "automatic"),
        network=network,
        recycle_folder=network_recycle_folder(root) if network else None,
    )


def _changes(count: int) -> str:
    return msg.RECOVERY_SPACE_CHANGES(n=count, count=count)


def _files(count: int) -> str:
    return msg.RECOVERY_SPACE_FILES(n=count, count=count)


def _days(count: int) -> str:
    return msg.RECOVERY_SPACE_DAYS(n=count, count=count)


def _these(count: int, *, capital: bool = False) -> str:
    """ "this change" or "these 12 changes"."""

    text = msg.RECOVERY_SPACE_THIS() if count == 1 else msg.RECOVERY_SPACE_THESE(count=count)
    return text[0].upper() + text[1:] if capital else text


def _cutoff_text(cutoff: datetime) -> str:
    day = cutoff.astimezone().date()
    return text_locale().toString(QDate(day.year, day.month, day.day), "d MMM yyyy")


def destination_text(preview: CleanupPreview) -> str:
    """Where the backups go, in plain words (the coordinator's wording for a network share)."""

    if preview.destination == "recycle_bin":
        return msg.RECOVERY_SPACE_BIN()
    if preview.network and preview.recycle_folder:
        return msg.RECOVERY_SPACE_SHARE(folder=preview.recycle_folder)
    if preview.network:
        return msg.RECOVERY_SPACE_NETWORK()
    return msg.RECOVERY_SPACE_REMOVED()


def preview_lines(preview: CleanupPreview) -> tuple[str, ...]:
    """The preview's sentences: what goes, the space, Undo, where, and what is left."""

    plan = preview.plan
    cutoff = _cutoff_text(plan.cutoff)
    lines: list[str] = []
    if not plan.entries:
        lines.append(msg.RECOVERY_SPACE_EMPTY(days=_days(plan.retention_days), cutoff=cutoff))
    else:
        lines.append(
            msg.RECOVERY_SPACE_REMOVES(
                changes=_changes(plan.operation_count),
                days=_days(plan.retention_days),
                cutoff=cutoff,
                files=_files(plan.file_count),
                size=removal_size(plan.total_bytes),
            )
        )
        if preview.destination == "recycle_bin":
            space = msg.RECOVERY_SPACE_SPACE(size=removal_size(plan.total_bytes))
        elif preview.network:
            space = msg.RECOVERY_SPACE_NETWORK_SPACE(size=removal_size(plan.total_bytes))
        else:
            space = msg.RECOVERY_SPACE_FREED(size=removal_size(plan.total_bytes))
        lines.append(space)
        if plan.scope == "undo_copies":
            lines.append(msg.RECOVERY_SPACE_LOST(changes=_these(plan.operation_count)))
        else:
            lines.append(msg.RECOVERY_SPACE_KEPT())
        lines.append(destination_text(preview))
    if plan.remaining:
        lines.append(
            msg.RECOVERY_SPACE_REMAINING(
                n=plan.remaining, changes=_changes(plan.remaining), limit=plan.limit
            )
        )
    if count := plan.kept_for_interrupted:
        lines.append(msg.RECOVERY_SPACE_INTERRUPTED(n=count, count=count))
    if plan.scope == "no_longer_needed" and plan.kept_for_undo:
        lines.append(
            msg.RECOVERY_SPACE_NEEDED(n=plan.kept_for_undo, changes=_changes(plan.kept_for_undo))
        )
    return tuple(lines)


def confirmation_spec(preview: CleanupPreview, root: Path) -> WriteConfirmationSpec:
    """The one confirmation (kind "remove") for a previewed page."""

    plan = preview.plan
    size = removal_size(plan.total_bytes)
    undo = (
        msg.RECOVERY_SPACE_CANNOT(changes=_these(plan.operation_count, capital=True))
        if plan.scope == "undo_copies"
        else msg.RECOVERY_SPACE_KEEP()
    )
    where = (
        msg.RECOVERY_SPACE_RECYCLE()
        if preview.destination == "recycle_bin"
        else msg.RECOVERY_SPACE_REMOVAL()
    )
    problems = (
        (msg.RECOVERY_SPACE_LOST(changes=_these(plan.operation_count)),)
        if plan.scope == "undo_copies"
        else ()
    )
    return WriteConfirmationSpec(
        title=msg.RECOVERY_SPACE_QUESTION(size=size),
        eyebrow=(
            msg.RECOVERY_SPACE_MOVES()
            if preview.destination == "recycle_bin"
            else msg.RECOVERY_SPACE_DELETES()
        ),
        kind="remove",
        summary=(
            msg.RECOVERY_SPACE_SUMMARY(
                changes=_changes(plan.operation_count),
                days=_days(plan.retention_days),
                files=_files(plan.file_count),
                size=size,
                where=where,
                undo=undo,
            )
        ),
        scope=str(root),
        rows=tuple(
            row
            for row in (
                ChangeRow(
                    "",
                    msg.RECOVERY_SPACE_OLDER(),
                    " · ".join((_changes(plan.operation_count), _files(plan.file_count), size)),
                    msg.RECOVERY_SPACE_IN_BIN()
                    if preview.destination == "recycle_bin"
                    else msg.RECOVERY_SPACE_GONE(),
                ),
                ChangeRow(
                    "",
                    msg.RECOVERY_SPACE_UNDO(),
                    msg.RECOVERY_SPACE_AVAILABLE(),
                    msg.RECOVERY_SPACE_IMPOSSIBLE(),
                )
                if plan.scope == "undo_copies"
                else None,
            )
            if row is not None
        ),
        problems=problems,
        unchanged=(
            msg.RECOVERY_SPACE_LIBRARY(),
            msg.RECOVERY_SPACE_ACTIVITY(),
            msg.RECOVERY_SPACE_SETTINGS(),
        ),
        steps=(
            msg.RECOVERY_SPACE_VERIFY(),
            (
                msg.RECOVERY_SPACE_MOVE()
                if preview.destination == "recycle_bin"
                else msg.RECOVERY_SPACE_REMOVE()
            ),
            msg.RECOVERY_SPACE_MEASURE(),
        ),
        reversibility=(
            msg.RECOVERY_SPACE_RESTORE()
            if preview.destination == "recycle_bin"
            else msg.RECOVERY_SPACE_NAS()
        ),
        confirm_label=common.RECOVERY_FREE_CONFIRM(size=size),
    )


class FreeRecoverySpaceDialog(QDialog):
    """The dialog (see the module). The plan is read and carried out off the GUI thread."""

    def __init__(self, window: MainWindow, root: Path, days: int) -> None:
        super().__init__(window)
        self._window = window
        self._root = root
        self.preview: CleanupPreview | None = None
        self.removed: BackupRetentionResult | None = None
        self.setObjectName("freeRecoverySpaceDialog")
        self.setWindowTitle(common.RECOVERY_FREE_TITLE())
        self.setModal(True)
        available = window.height() if window.height() > 0 else 760
        self.resize(660, max(420, min(720, available - 40)))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        # Everything above the buttons scrolls, so the dialog fits a small window at Large text.
        scroll = QScrollArea()
        scroll.setObjectName("freeRecoverySpaceScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        content.setObjectName("freeRecoverySpaceContent")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(20, 16, 20, 12)
        layout.setSpacing(12)
        scroll.setWidget(content)
        outer.addWidget(scroll, 1)
        heading = QLabel(self.windowTitle())
        heading.setObjectName("freeRecoverySpaceHeading")
        layout.addWidget(heading)
        intro = QLabel(msg.RECOVERY_SPACE_INTRO())
        intro.setObjectName("freeRecoverySpaceIntro")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        folder = QLabel(msg.RECOVERY_SPACE_FOLDER(root=str(root)))
        folder.setObjectName("freeRecoverySpaceFolder")
        folder.setWordWrap(True)
        folder.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(folder)

        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        # 0.8.36 (part RD, V-04): the field keeps its own width (it ran past the dialog's edge).
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint)
        self.days = QSpinBox()
        self.days.setObjectName("freeRecoverySpaceDaysSpinBox")
        self.days.setRange(1, 3650)
        self.days.setValue(max(1, min(3650, days)))
        self.days.setSuffix(common.RECOVERY_FREE_DAYS())
        self.days.setAccessibleName(common.RECOVERY_FREE_AGE())
        self.days.valueChanged.connect(self._forget_preview)
        form.addRow(common.RECOVERY_FREE_OLDER(), self.days)
        layout.addLayout(form)

        self.safe = QRadioButton(common.RECOVERY_FREE_SAFE())
        self.safe.setObjectName("freeRecoverySpaceSafeRadio")
        self.safe.setChecked(True)
        self.safe.setAccessibleDescription(common.RECOVERY_FREE_SAFE_NOTE())
        self.undo = QRadioButton(common.RECOVERY_FREE_UNDO())
        self.undo.setObjectName("freeRecoverySpaceUndoRadio")
        self.undo.setAccessibleDescription(common.RECOVERY_FREE_UNDO_NOTE())
        scope_caption = QLabel(common.RECOVERY_FREE_SCOPE())
        scope_caption.setObjectName("freeRecoverySpaceCaption")
        layout.addWidget(scope_caption)
        for button in (self.safe, self.undo):
            button.setProperty("freeSpaceScope", True)
            button.toggled.connect(self._forget_preview)
            layout.addWidget(button)
            explanation = QLabel(button.accessibleDescription())
            explanation.setObjectName("freeRecoverySpaceScopeNote")
            explanation.setWordWrap(True)
            explanation.setIndent(28)
            layout.addWidget(explanation)

        self.status = QLabel(msg.RECOVERY_SPACE_FIRST())
        self.status.setObjectName("freeRecoverySpaceStatus")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        # The preview: one line per fact, the loss of Undo in a red-outlined line of its own.
        self.preview_box = QFrame()
        self.preview_box.setObjectName("freeRecoverySpacePreview")
        self.preview_box.setAccessibleName(msg.RECOVERY_SPACE_PREVIEW())
        self.preview_lines_layout = QVBoxLayout(self.preview_box)
        self.preview_lines_layout.setContentsMargins(16, 12, 16, 12)
        self.preview_lines_layout.setSpacing(8)
        self.preview_box.hide()
        layout.addWidget(self.preview_box)
        layout.addStretch(1)

        buttons = QFrame()
        buttons.setObjectName("freeRecoverySpaceButtons")
        row = QHBoxLayout(buttons)
        row.setContentsMargins(20, 12, 20, 16)
        row.setSpacing(8)
        self.preview_button = QPushButton(common.TOOL_RUN_PREVIEW())
        self.preview_button.setObjectName("freeRecoverySpacePreviewButton")
        self.preview_button.clicked.connect(self.start_preview)
        row.addWidget(self.preview_button)
        row.addStretch(1)
        self.close_button = QPushButton(common.CLOSE())
        self.close_button.setObjectName("freeRecoverySpaceCloseButton")
        self.close_button.clicked.connect(self.reject)
        row.addWidget(self.close_button)
        self.confirm_button = QPushButton(common.RECOVERY_FREE_EMPTY())
        self.confirm_button.setObjectName("freeRecoverySpaceConfirmButton")
        # Moving backups out of the recovery folder: the red-outline remove button.
        self.confirm_button.setProperty("kind", "remove")
        self.confirm_button.setEnabled(False)
        self.confirm_button.clicked.connect(self.confirm)
        row.addWidget(self.confirm_button)
        outer.addWidget(buttons)

        self._runner = TaskRunner(self)
        self._runner.succeeded.connect(self._on_done)
        self._runner.failed.connect(self._on_failed)
        self._runner.busy_changed.connect(self._on_busy)
        self._runner.progress.connect(self._on_progress)
        self._activity_job: WindowJob[Any] = WindowJob(
            "free_recovery_space",
            label=msg.RECOVERY_SPACE_FREEING(),
            busy=lambda: self._runner.busy,
            controls=JobControls(stop_note=msg.RECOVERY_SPACE_STEP()),
        )
        self._window.register_tool_job(self._activity_job)

    # -- state ----------------------------------------------------------------------------

    @property
    def scope(self) -> RetentionScope:
        return "undo_copies" if self.undo.isChecked() else "no_longer_needed"

    @property
    def busy(self) -> bool:
        return self._runner.busy

    @property
    def preview_text(self) -> str:
        """The preview's lines as shown (empty when there is no preview)."""

        if self.preview_box.isHidden():
            return ""
        return "\n".join(
            label.text() for label in self.preview_box.findChildren(QLabel) if label.text()
        )

    def _set_preview_lines(self, lines: tuple[str, ...]) -> None:
        while self.preview_lines_layout.count():
            item = self.preview_lines_layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        for index, line in enumerate(lines):
            label = QLabel(line)
            label.setObjectName("freeRecoverySpacePreviewLine")
            label.setWordWrap(True)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            label.setProperty("lead", index == 0)
            loses_undo = (
                self.preview is not None
                and self.preview.plan.scope == "undo_copies"
                and bool(self.preview.plan.entries)
                and index == 2
            )
            label.setProperty("tone", "danger" if loses_undo else "")
            self.preview_lines_layout.addWidget(label)
        self.preview_box.setVisible(bool(lines))

    @Slot()
    def _forget_preview(self) -> None:
        if self._runner.busy and self._runner.phase == "preview":
            self._runner.discard()
        self.preview = None
        self._set_preview_lines(())
        self.confirm_button.setEnabled(False)
        self.confirm_button.setText(common.RECOVERY_FREE_EMPTY())
        self.status.setText(msg.RECOVERY_SPACE_FIRST())

    @Slot(bool)
    def _on_busy(self, busy: bool) -> None:
        self.preview_button.setEnabled(not busy)
        self.days.setEnabled(not busy)
        self.safe.setEnabled(not busy)
        self.undo.setEnabled(not busy)
        if busy:
            self.confirm_button.setEnabled(False)

    @Slot(str, int, int, str)
    def _on_progress(self, _phase: str, done: int, total: int, _path: str) -> None:
        track_progress(self._activity_job, done, total)

    # -- preview --------------------------------------------------------------------------

    @Slot()
    def start_preview(self) -> None:
        if self._runner.busy:
            self.status.setText(msg.RECOVERY_SPACE_WAIT())
            return
        session_factory = self._window._session_factory
        root, days, scope = self._root, self.days.value(), self.scope
        self.preview = None
        self._set_preview_lines(())
        self.status.setText(msg.RECOVERY_SPACE_CHECKING())
        self._activity_job.label = msg.RECOVERY_SPACE_CHECK()
        self._activity_job.begin(None)
        activity = self._window.maintenance_controller.activity("Review recovery space", str(root))
        self._runner.start(
            "preview",
            lambda _progress: activity.run(
                lambda: read_cleanup_preview(session_factory, root, days, scope),
                lambda preview: ("COMPLETED", f"Found {preview.plan.file_count:,} eligible files"),
            ),
        )

    def show_preview(self, preview: CleanupPreview) -> None:
        self.preview = preview
        plan = preview.plan
        self._set_preview_lines(preview_lines(preview))
        if plan.entries:
            self.status.setText(msg.RECOVERY_SPACE_REVIEW())
            self.confirm_button.setText(
                common.RECOVERY_FREE_SIZE(size=removal_size(plan.total_bytes))
            )
            self.confirm_button.setEnabled(not self._window._safe_mode)
        else:
            self.status.setText(msg.RECOVERY_SPACE_NOTHING())
            self.confirm_button.setText(common.RECOVERY_FREE_EMPTY())
            self.confirm_button.setEnabled(False)

    # -- confirm and remove ---------------------------------------------------------------

    @Slot()
    def confirm(self) -> None:
        preview = self.preview
        if self._runner.busy:
            self.status.setText(msg.RECOVERY_SPACE_WAIT())
            return
        if preview is None or not preview.plan.entries:
            return
        if self._window._safe_mode:
            self.status.setText(msg.RECOVERY_SPACE_SAFE())
            return
        if not confirm_write(self, confirmation_spec(preview, self._root)):
            self.status.setText(msg.RECOVERY_SPACE_NONE())
            return
        if self._window.maintenance_controller._blocked(self.status.setText):
            return
        # Removing backups records nothing in the database, but it waits like every change
        # when another program holds the writer lease.
        refused = getattr(self._window, "writer_lease_controller", None)
        if refused is not None and refused.change_refused(
            self.status.setText, action=msg.RECOVERY_SPACE_ACTION(), ask=True
        ):
            return
        plan, destination = preview.plan, preview.destination
        self.status.setText(msg.RECOVERY_SPACE_REMOVING())
        self._activity_job.label = msg.RECOVERY_SPACE_FREEING()
        self._activity_job.begin(plan.file_count)
        activity = self._window.maintenance_controller.activity(
            "Free recovery space", str(self._root)
        )
        self._runner.start(
            "remove",
            lambda progress: activity.run(
                lambda: BackupRetentionService.execute(
                    plan, destination=destination, progress_callback=progress
                ),
                lambda result: (
                    "COMPLETED",
                    f"Cleared {result.file_count:,} files · {format_bytes(result.total_bytes)}",
                ),
            ),
        )

    @Slot(str, object)
    def _on_done(self, phase: str, result: object) -> None:
        if phase == "preview" and isinstance(result, CleanupPreview):
            self.show_preview(result)
            return
        if phase == "remove" and isinstance(result, BackupRetentionResult):
            self.show_result(result)
            self._window.shell.announce(
                msg.RECOVERY_SPACE_COMPLETE(),
                self.status.text(),
                elapsed_seconds=self._activity_job.progress.elapsed_seconds(),
            )

    def show_result(self, result: BackupRetentionResult) -> None:
        self.removed = result
        preview = self.preview
        remaining = preview.plan.remaining if preview is not None else 0
        where = (
            msg.RECOVERY_SPACE_TO_BIN()
            if result.destination == "recycle_bin"
            else msg.RECOVERY_SPACE_FROM()
        )
        text = msg.RECOVERY_SPACE_RESULT(
            changes=_changes(result.operation_count),
            files=_files(result.file_count),
            size=format_bytes(result.total_bytes),
            where=where,
        )
        if result.destination != "recycle_bin" and preview is not None and preview.network:
            text += msg.RECOVERY_SPACE_NAS_KEPT()
        if remaining:
            text += msg.RECOVERY_SPACE_MORE(n=remaining, changes=_changes(remaining))
        self.status.setText(text)
        self.preview = None
        self._set_preview_lines(())
        self.confirm_button.setEnabled(False)
        self.confirm_button.setText(common.RECOVERY_FREE_EMPTY())
        controls = getattr(self._window, "backup_controls", None)
        if controls is not None:
            controls.refresh_backup_usage()

    @Slot(str, str)
    def _on_failed(self, phase: str, message: str) -> None:
        detail = safe_status_error(message)
        if phase == "remove":
            self.status.setText(msg.RECOVERY_SPACE_FAILED(detail=detail))
        else:
            self.status.setText(msg.RECOVERY_SPACE_PREVIEW_FAILED(detail=detail))
        self.status.setToolTip(detail)
        self.preview = None
        self.confirm_button.setEnabled(False)
        self._window.activity_controller.mark_stale()
        if phase == "remove":
            self._window._show_operation_failure(msg.RECOVERY_SPACE_ERROR(), detail)

    def done(self, result: int) -> None:
        # A preview still running is not wanted any more (a removal finishes; it is short).
        if self._runner.busy and self._runner.phase == "preview":
            self._runner.discard()
        super().done(result)


__all__ = [
    "CleanupPreview",
    "FreeRecoverySpaceDialog",
    "confirmation_spec",
    "destination_text",
    "preview_lines",
    "read_cleanup_preview",
]
