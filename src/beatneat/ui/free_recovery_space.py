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

from PySide6.QtCore import Qt, Slot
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
    kept_for_interrupted_words,
    network_recycle_folder,
    resolve_destination,
)
from beatneat.application.duplicate_recycle import is_network_path
from beatneat.db.engine import SessionFactory
from beatneat.ui import review_messages as msg
from beatneat.ui.job_controls import track_progress
from beatneat.ui.service_task import TaskRunner
from beatneat.ui.window_jobs import JobControls, WindowJob
from beatneat.ui.window_text import format_bytes, safe_status_error
from beatneat.ui.write_confirmation import ChangeRow, WriteConfirmationSpec, confirm_write

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow

TITLE: Final = msg.RECOVERY_FREE_TITLE.text
SAFE_LABEL: Final = msg.RECOVERY_FREE_SAFE.text
SAFE_NOTE: Final = msg.RECOVERY_FREE_SAFE_NOTE.text
UNDO_LABEL: Final = msg.RECOVERY_FREE_UNDO.text
UNDO_NOTE: Final = msg.RECOVERY_FREE_UNDO_NOTE.text
INTRO: Final = (
    "Full file backup (the default) keeps the originals for Undo. Remove older backups to "
    "free space in the recovery folder. Library files are never touched, and nothing is "
    "removed until you confirm the preview."
)
NETWORK_NOTE: Final = (
    "On a network share the Windows Recycle Bin cannot take them, so they are removed from the "
    "recovery folder. The NAS may keep them in its own recycle bin until it is emptied, so the "
    "space may not come back until then."
)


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
    return f"{count:,} change{'' if count == 1 else 's'}"


def _these(count: int, *, capital: bool = False) -> str:
    """ "this change" or "these 12 changes"."""

    text = "this change" if count == 1 else f"these {count:,} changes"
    return text[0].upper() + text[1:] if capital else text


def _cutoff_text(cutoff: datetime) -> str:
    return cutoff.astimezone().strftime("%d %b %Y").lstrip("0")


def destination_text(preview: CleanupPreview) -> str:
    """Where the backups go, in plain words (the coordinator's wording for a network share)."""

    if preview.destination == "recycle_bin":
        return "They go to the Windows Recycle Bin, where you can restore them until it is emptied."
    if preview.network and preview.recycle_folder:
        return (
            "On a network share the Windows Recycle Bin cannot take them, so they are removed "
            f"from the recovery folder. This share has a recycle bin folder "
            f"({preview.recycle_folder}): while the NAS recycle bin is on, it keeps them until it "
            "is emptied, so the space may not come back until then."
        )
    if preview.network:
        return NETWORK_NOTE
    return "They are removed from the recovery folder."


def preview_lines(preview: CleanupPreview) -> tuple[str, ...]:
    """The preview's sentences: what goes, the space, Undo, where, and what is left."""

    plan = preview.plan
    cutoff = _cutoff_text(plan.cutoff)
    lines: list[str] = []
    if not plan.entries:
        lines.append(
            f"Nothing to remove: no change older than {plan.retention_days:,} days (before "
            f"{cutoff}) has a backup this choice removes."
        )
    else:
        lines.append(
            f"Removes the backups of {_changes(plan.operation_count)} older than "
            f"{plan.retention_days:,} days (before {cutoff}): {plan.file_count:,} "
            f"file{'' if plan.file_count == 1 else 's'}, {format_bytes(plan.total_bytes)}."
        )
        if preview.destination == "recycle_bin":
            space = (
                f"Space that comes back: {format_bytes(plan.total_bytes)} once the Recycle Bin "
                "is emptied."
            )
        elif preview.network:
            space = (
                f"Space that comes back: up to {format_bytes(plan.total_bytes)}, once the NAS "
                "recycle bin is emptied if the share keeps one."
            )
        else:
            space = f"Space that comes back: {format_bytes(plan.total_bytes)}."
        lines.append(space)
        if plan.scope == "undo_copies":
            lines.append(f"Undo is lost: {_these(plan.operation_count)} can no longer be undone.")
        else:
            lines.append(
                "Undo is kept: these changes failed, were rolled back or were already undone; "
                "every change you can still undo keeps its backup."
            )
        lines.append(destination_text(preview))
    if plan.remaining:
        lines.append(
            f"{_changes(plan.remaining)} older than the cutoff remain for the next run "
            f"(at most {plan.limit:,} at a time); run Free recovery space again to continue."
        )
    if words := kept_for_interrupted_words(plan.kept_for_interrupted):
        lines.append(f"{words}.")
    if plan.scope == "no_longer_needed" and plan.kept_for_undo:
        one = plan.kept_for_undo == 1
        lines.append(
            f"{_changes(plan.kept_for_undo)} older than the cutoff "
            f"{'keeps its backup' if one else 'keep their backups'} because Undo still needs "
            f"{'it' if one else 'them'}. Choose Also the Undo backups of older changes to remove "
            f"{'it' if one else 'them'} too."
        )
    return tuple(lines)


def confirmation_spec(preview: CleanupPreview, root: Path) -> WriteConfirmationSpec:
    """The one confirmation (kind "remove") for a previewed page."""

    plan = preview.plan
    size = format_bytes(plan.total_bytes)
    undo = (
        f"{_these(plan.operation_count, capital=True)} can no longer be undone."
        if plan.scope == "undo_copies"
        else "Every change you can still undo keeps its backup."
    )
    where = (
        "the Windows Recycle Bin"
        if preview.destination == "recycle_bin"
        else "removal from the network recovery folder"
    )
    problems = (
        (f"Undo is lost: {_these(plan.operation_count)} can no longer be undone.",)
        if plan.scope == "undo_copies"
        else ()
    )
    return WriteConfirmationSpec(
        title=f"Free {size} of recovery space?",
        eyebrow=(
            "Moves backups to the Recycle Bin"
            if preview.destination == "recycle_bin"
            else "Removes backups"
        ),
        kind="remove",
        summary=(
            f"The backups of {_changes(plan.operation_count)} older than "
            f"{plan.retention_days:,} days ({plan.file_count:,} files, {size}) go to {where}. "
            f"{undo}"
        ),
        scope=str(root),
        rows=tuple(
            row
            for row in (
                ChangeRow(
                    "",
                    "Backups of older changes",
                    f"{_changes(plan.operation_count)} · {plan.file_count:,} files · {size}",
                    "In the Windows Recycle Bin"
                    if preview.destination == "recycle_bin"
                    else "Removed from the recovery folder",
                ),
                ChangeRow(
                    "",
                    "Undo of these changes",
                    "Available",
                    "No longer possible",
                )
                if plan.scope == "undo_copies"
                else None,
            )
            if row is not None
        ),
        problems=problems,
        unchanged=("every library file", "the Activity history", "settings and decisions"),
        steps=(
            "Check every planned backup file is exactly as it was in the preview; stop and remove "
            "nothing if one changed.",
            (
                "Move the planned backup folders to the Windows Recycle Bin together."
                if preview.destination == "recycle_bin"
                else "Remove the planned backup files and their emptied folders from the network "
                "recovery folder (the NAS may keep them in its own recycle bin)."
            ),
            "Measure the recovery folder again.",
        ),
        reversibility=(
            "Restore them from the Windows Recycle Bin until it is emptied."
            if preview.destination == "recycle_bin"
            else "Only the NAS recycle bin, if the share has one, can give them back."
        ),
        confirm_label=msg.RECOVERY_FREE_CONFIRM(size=size),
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
        self.setWindowTitle(msg.RECOVERY_FREE_TITLE())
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
        intro = QLabel(INTRO)
        intro.setObjectName("freeRecoverySpaceIntro")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        folder = QLabel(f"Recovery folder: {root}")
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
        self.days.setSuffix(msg.RECOVERY_FREE_DAYS())
        self.days.setAccessibleName(msg.RECOVERY_FREE_AGE())
        self.days.valueChanged.connect(self._forget_preview)
        form.addRow(msg.RECOVERY_FREE_OLDER(), self.days)
        layout.addLayout(form)

        self.safe = QRadioButton(msg.RECOVERY_FREE_SAFE())
        self.safe.setObjectName("freeRecoverySpaceSafeRadio")
        self.safe.setChecked(True)
        self.safe.setAccessibleDescription(msg.RECOVERY_FREE_SAFE_NOTE())
        self.undo = QRadioButton(msg.RECOVERY_FREE_UNDO())
        self.undo.setObjectName("freeRecoverySpaceUndoRadio")
        self.undo.setAccessibleDescription(msg.RECOVERY_FREE_UNDO_NOTE())
        scope_caption = QLabel(msg.RECOVERY_FREE_SCOPE())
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

        self.status = QLabel("Preview what would be removed first.")
        self.status.setObjectName("freeRecoverySpaceStatus")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        # The preview: one line per fact, the loss of Undo in a red-outlined line of its own.
        self.preview_box = QFrame()
        self.preview_box.setObjectName("freeRecoverySpacePreview")
        self.preview_box.setAccessibleName("Preview of what would be removed")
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
        self.preview_button = QPushButton(msg.TOOL_RUN_PREVIEW())
        self.preview_button.setObjectName("freeRecoverySpacePreviewButton")
        self.preview_button.clicked.connect(self.start_preview)
        row.addWidget(self.preview_button)
        row.addStretch(1)
        self.close_button = QPushButton(msg.CLOSE())
        self.close_button.setObjectName("freeRecoverySpaceCloseButton")
        self.close_button.clicked.connect(self.reject)
        row.addWidget(self.close_button)
        self.confirm_button = QPushButton(msg.RECOVERY_FREE_EMPTY())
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
            label="Freeing recovery space",
            busy=lambda: self._runner.busy,
            controls=JobControls(stop_note="Each verified cleanup is one step."),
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
            label.setProperty("tone", "danger" if line.startswith("Undo is lost") else "")
            self.preview_lines_layout.addWidget(label)
        self.preview_box.setVisible(bool(lines))

    @Slot()
    def _forget_preview(self) -> None:
        if self._runner.busy and self._runner.phase == "preview":
            self._runner.discard()
        self.preview = None
        self._set_preview_lines(())
        self.confirm_button.setEnabled(False)
        self.confirm_button.setText(msg.RECOVERY_FREE_EMPTY())
        self.status.setText("Preview what would be removed first.")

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
            self.status.setText("Available when the running recovery folder check finishes.")
            return
        session_factory = self._window._session_factory
        root, days, scope = self._root, self.days.value(), self.scope
        self.preview = None
        self._set_preview_lines(())
        self.status.setText("Checking the recovery folder's backups in the background…")
        self._activity_job.label = "Checking recovery space"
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
            self.status.setText("Review what goes, then free the space.")
            self.confirm_button.setText(msg.RECOVERY_FREE_SIZE(size=format_bytes(plan.total_bytes)))
            self.confirm_button.setEnabled(not self._window._safe_mode)
        else:
            self.status.setText("Nothing to free with this choice.")
            self.confirm_button.setText(msg.RECOVERY_FREE_EMPTY())
            self.confirm_button.setEnabled(False)

    # -- confirm and remove ---------------------------------------------------------------

    @Slot()
    def confirm(self) -> None:
        preview = self.preview
        if self._runner.busy:
            self.status.setText("Available when the running recovery folder check finishes.")
            return
        if preview is None or not preview.plan.entries:
            return
        if self._window._safe_mode:
            self.status.setText("Freeing recovery space is off in Safe Mode.")
            return
        if not confirm_write(self, confirmation_spec(preview, self._root)):
            self.status.setText("Nothing was removed.")
            return
        if self._window.maintenance_controller._blocked(self.status.setText):
            return
        # Removing backups records nothing in the database, but it waits like every change
        # when another program holds the writer lease.
        refused = getattr(self._window, "writer_lease_controller", None)
        if refused is not None and refused.change_refused(
            self.status.setText, action="free recovery space", ask=True
        ):
            return
        plan, destination = preview.plan, preview.destination
        self.status.setText("Removing the previewed backups in the background…")
        self._activity_job.label = "Freeing recovery space"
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
                "Recovery space cleanup finished",
                self.status.text(),
                elapsed_seconds=self._activity_job.progress.elapsed_seconds(),
            )

    def show_result(self, result: BackupRetentionResult) -> None:
        self.removed = result
        preview = self.preview
        remaining = preview.plan.remaining if preview is not None else 0
        where = (
            "to the Windows Recycle Bin"
            if result.destination == "recycle_bin"
            else "from the recovery folder"
        )
        text = (
            f"Removed the backups of {_changes(result.operation_count)} "
            f"({result.file_count:,} files, {format_bytes(result.total_bytes)}) {where}."
        )
        if result.destination != "recycle_bin" and preview is not None and preview.network:
            text += " The NAS may keep them in its own recycle bin until it is emptied."
        if remaining:
            text += (
                f" {_changes(remaining)} older than the cutoff remain: preview again to continue."
            )
        self.status.setText(text)
        self.preview = None
        self._set_preview_lines(())
        self.confirm_button.setEnabled(False)
        self.confirm_button.setText(msg.RECOVERY_FREE_EMPTY())
        controls = getattr(self._window, "backup_controls", None)
        if controls is not None:
            controls.refresh_backup_usage()

    @Slot(str, str)
    def _on_failed(self, phase: str, message: str) -> None:
        detail = safe_status_error(message)
        if phase == "remove":
            self.status.setText(f"Nothing was removed: {detail} Preview again.")
        else:
            self.status.setText(f"The preview could not be completed: {detail}")
        self.status.setToolTip(detail)
        self.preview = None
        self.confirm_button.setEnabled(False)
        self._window.activity_controller.mark_stale()
        if phase == "remove":
            self._window._show_operation_failure("Recovery space cleanup could not finish", detail)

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
