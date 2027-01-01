"""Settings > Safety: the recovery limit proposed from the recovery volume.

A fixed recovery limit can refuse most batches of a planned duplicates run while the recovery
volume still has terabytes free. These rows show the limit proposed from the volume
(``application/recovery_limit.py``) beside the saved limits, computed from Settings > Safety >
Current backup usage's background measurement (the folder is walked off the GUI thread; nothing
here touches the disk):

* Recovery limit sizing (``recovery_limit_sizing``): Manual (the saved limits apply) or Follow the
  proposal (each check enforces the proposal of its own measurement);
* Proposal share of free space (``recovery_limit_proposal_share_percent``, 1-90 %);
* Proposed limit: "Proposed: N GiB (based on F free on V:, keeping R% free)" with Use proposed,
  which sets Maximum recovery space (and Maximum recovery files when a count is proposed and the
  mode limits it).

Saving a Maximum recovery space above the proposal asks first (:meth:`confirm_limits`): keep it,
use the proposal, or do not save; beyond what the volume could hold the warning is stronger.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Final, Literal

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QWidget,
)

from beatneat.application.recovery_capacity import RecoveryUsageMeasurement
from beatneat.application.recovery_limit import (
    GIB,
    RecoveryLimitProposal,
    RecoveryLimitWarning,
    format_limit,
    propose_recovery_limit,
    recovery_limit_warnings,
)
from beatneat.config import UserSettings
from beatneat.ui import messages_pages as words
from beatneat.ui.exact_values import ShownValues, show_gib
from beatneat.ui.notices import show_notice
from beatneat.ui.settings_workspace import set_search_terms

SIZING_ROW: Final = "Recovery limit sizing"
SHARE_ROW: Final = "Proposal share of free space"
PROPOSAL_ROW: Final = "Proposed limit"
_LIMIT_FIELDS: Final = (
    "recovery_limit_mode",
    "recovery_max_file_count",
    "recovery_max_bytes",
    "recovery_min_free_percent",
    "recovery_limit_proposal_share_percent",
    "recovery_limit_sizing",
    "backup_directory",
)
Decision = Literal["keep", "use_proposed", "cancel"]


def ask_recovery_limit(
    parent: QWidget | None, title: str, text: str, *, strong: bool, can_use: bool
) -> Decision:
    """Keep the larger limit, use the proposal, or cancel the save (Cancel is the default)."""

    box = show_notice("box", parent)
    box.setObjectName("recoveryLimitConfirmation")
    box.setIcon(QMessageBox.Icon.Critical if strong else QMessageBox.Icon.Warning)
    box.setWindowTitle(title)
    box.setText(text)
    keep = box.addButton("Keep This Limit", QMessageBox.ButtonRole.AcceptRole)
    use = box.addButton("Use Proposed", QMessageBox.ButtonRole.ActionRole) if can_use else None
    cancel = box.addButton(QMessageBox.StandardButton.Cancel)
    box.setDefaultButton(cancel)
    box.setEscapeButton(cancel)
    box.exec()
    clicked = box.clickedButton()
    if clicked is keep:
        return "keep"
    if use is not None and clicked is use:
        return "use_proposed"
    return "cancel"


class RecoveryLimitSettingsGroup(QObject):
    """Build, load and read the recovery-limit rows of the Safety settings form."""

    # Emitted when the sizing or the share changes (the window re-shows the usage).
    changed = Signal()
    proposal_changed = Signal()

    def __init__(
        self,
        settings: UserSettings,
        *,
        mode: QComboBox,
        max_files: QSpinBox,
        max_gib: QSpinBox,
        min_free: QSpinBox,
    ) -> None:
        super().__init__()
        self._mode = mode
        self._max_files = max_files
        self._max_gib = max_gib
        self._min_free = min_free
        self._shown = ShownValues()
        self._measurement: RecoveryUsageMeasurement | None = None
        self.proposal: RecoveryLimitProposal | None = None
        # Tests replace it; the desktop asks with a QMessageBox.
        self.ask: Callable[..., Decision] = ask_recovery_limit
        self.sizing = QComboBox()
        self.sizing.setObjectName("recoveryLimitSizingComboBox")
        self.sizing.setAccessibleName("How the recovery limits are sized")
        self.sizing.addItem("Manual (my values are the limits) · Recommended", "manual")
        self.sizing.addItem("Follow the proposal", "follow_proposal")
        self.sizing.setToolTip(
            "Manual: Maximum recovery space and files are enforced as saved; the proposal is "
            "shown and a larger value is allowed with a warning. Follow the proposal: each "
            "capacity check enforces the limit proposed from its own measurement of the "
            "recovery volume, never more."
        )
        set_search_terms(self.sizing, "recovery limit", "proposal", "follow")
        self.share = QSpinBox()
        self.share.setObjectName("recoveryLimitProposalShareSpinBox")
        self.share.setAccessibleName("Share of the free space beyond the reserve a proposal uses")
        self.share.setRange(1, 90)
        self.share.setSuffix("% of free space")
        self.share.setToolTip(
            "The proposed recovery limit is the recovery folder's usage plus this share of the "
            "volume's free space beyond the Low disk warning reserve, rounded down. At most 90%, "
            "so a proposal never uses all the free space. Default 50%."
        )
        set_search_terms(self.share, "recovery limit", "proposal", "free space")
        self.proposal_label = QLabel(words.SETTINGS_RECOVERY_LIMIT())
        self.proposal_label.setObjectName("recoveryLimitProposalLabel")
        self.proposal_label.setWordWrap(True)
        self.proposal_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.use_proposed_button = QPushButton("Use Proposed")
        self.use_proposed_button.setObjectName("useProposedRecoveryLimitButton")
        self.use_proposed_button.setAccessibleName("Use the proposed recovery limit")
        self.use_proposed_button.setToolTip(
            "Set Maximum recovery space to the proposal (and Maximum recovery files when a "
            "file count is proposed and the mode limits it). Save to keep it."
        )
        self.use_proposed_button.setEnabled(False)
        self.use_proposed_button.clicked.connect(self.use_proposed)
        self.proposal_row = QWidget()
        self.proposal_row.setObjectName("recoveryLimitProposalRow")
        layout = QHBoxLayout(self.proposal_row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(self.proposal_label, 1)
        layout.addWidget(self.use_proposed_button)
        self.set_values(settings)
        self.sizing.currentIndexChanged.connect(self._on_changed)
        self.share.valueChanged.connect(self._on_changed)
        self._min_free.valueChanged.connect(self._reshow)
        self._mode.currentIndexChanged.connect(self._reshow)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow(SIZING_ROW, self.sizing)
        form.addRow(SHARE_ROW, self.share)
        form.addRow(PROPOSAL_ROW, self.proposal_row)

    def set_values(self, settings: UserSettings) -> None:
        show_gib(self._max_gib, settings.recovery_max_bytes)
        self._shown.show(lambda _field: settings.recovery_max_bytes, self._read_max_bytes())
        self.sizing.setCurrentIndex(self.sizing.findData(settings.recovery_limit_sizing))
        self.share.setValue(settings.recovery_limit_proposal_share_percent)

    def values(self) -> dict[str, Any]:
        """The UserSettings fields these controls own."""

        return {
            "recovery_limit_sizing": self.sizing_value(),
            "recovery_limit_proposal_share_percent": self.share_percent(),
        }

    def _read_max_bytes(self) -> dict[str, int]:
        return {"recovery_max_bytes": self._max_gib.value() * GIB}

    def max_bytes(self) -> int:
        """Maximum recovery space in bytes. The field shows whole GiB; a stored size between two
        of them (0.9.10: also one of an import not saved yet) stays exact until it changes."""

        return int(self._shown.exact(self._read_max_bytes())["recovery_max_bytes"])

    def following(self) -> bool:
        return self.sizing_value() == "follow_proposal"

    def sizing_value(self) -> str:
        return str(self.sizing.currentData() or "manual")

    def share_percent(self) -> int:
        return int(self.share.value())

    # -- the proposal ----------------------------------------------------------------------

    def show_measurement(self, measurement: RecoveryUsageMeasurement | None) -> None:
        """Propose from a background measurement (no I/O); None: none yet."""

        self._measurement = measurement
        self._reshow()

    def show_unavailable(self, reason: str) -> None:
        self._measurement = None
        self.proposal = None
        self.proposal_changed.emit()
        self.proposal_label.setText(f"No proposed limit: {reason}")
        self.proposal_label.setToolTip("")
        self.use_proposed_button.setEnabled(False)

    def _on_changed(self) -> None:
        self._reshow()
        self.changed.emit()

    def _reshow(self) -> None:
        measurement = self._measurement
        if measurement is None:
            self.proposal = None
            self.proposal_changed.emit()
            self.proposal_label.setText(
                "Proposed: measuring the recovery volume in the background…"
            )
            self.proposal_label.setToolTip(
                "The proposal is computed from Current backup usage's background measurement."
            )
            self.use_proposed_button.setEnabled(False)
            return
        proposal = propose_recovery_limit(
            current_bytes=measurement.total_bytes,
            current_file_count=measurement.file_count,
            disk_total_bytes=measurement.disk_total_bytes,
            disk_free_bytes=measurement.disk_free_bytes,
            minimum_free_percent=self._min_free.value(),
            share_percent=self.share.value(),
            volume=measurement.volume,
            volume_kind=measurement.volume_kind,
        )
        self.proposal = proposal
        self.proposal_changed.emit()
        text = proposal.summary
        if proposal.available and proposal.proposed_file_count is not None:
            text += f" · {proposal.proposed_file_count:,} files"
        if self.following() and proposal.available:
            text += " · enforced now (Follow the proposal)"
        self.proposal_label.setText(text)
        self.proposal_label.setToolTip(proposal.explanation + " " + proposal.file_count_explanation)
        self.proposal_label.setAccessibleDescription(proposal.explanation)
        self.use_proposed_button.setEnabled(self._settable(proposal) and not self.following())

    @staticmethod
    def _settable(proposal: RecoveryLimitProposal | None) -> bool:
        """The page edits whole GiB (at least 1): a proposal below 1 GiB cannot be set here."""

        return bool(
            proposal is not None
            and proposal.available
            and proposal.proposed_bytes is not None
            and proposal.proposed_bytes >= GIB
        )

    def use_proposed(self) -> None:
        proposal = self.proposal
        if not self._settable(proposal) or proposal is None or proposal.proposed_bytes is None:
            return
        self._max_gib.setValue(max(1, proposal.proposed_bytes // GIB))
        self._shown.forget("recovery_max_bytes")
        count = proposal.proposed_file_count
        if count is not None and self._mode.currentData() in {"file_count", "both"}:
            self._max_files.setValue(min(self._max_files.maximum(), max(1, count)))

    # -- saving ------------------------------------------------------------------------------

    def warnings_for(self, settings: UserSettings) -> tuple[RecoveryLimitWarning, ...]:
        return recovery_limit_warnings(
            self.proposal,
            mode=settings.recovery_limit_mode,
            sizing=settings.recovery_limit_sizing,
            maximum_bytes=settings.recovery_max_bytes,
            maximum_file_count=settings.recovery_max_file_count,
        )

    def confirm_limits(
        self, parent: QWidget | None, settings: UserSettings, saved: UserSettings
    ) -> Decision:
        """Before a save: ``keep`` (nothing to ask, or the user keeps the larger limit),
        ``use_proposed`` or ``cancel``. Asked only when a recovery-limit value changed."""

        if all(getattr(settings, name) == getattr(saved, name) for name in _LIMIT_FIELDS):
            return "keep"
        warnings = [
            warning
            for warning in self.warnings_for(settings)
            if warning.code in {"above_proposal", "beyond_volume"}
        ]
        if not warnings:
            return "keep"
        strong = any(warning.level == "strong" for warning in warnings)
        title = (
            "Recovery Limit Could Fill the Disk" if strong else "Recovery Limit Above the Proposal"
        )
        proposal = self.proposal
        use_text = (
            f"\n\nUse Proposed sets {format_limit(proposal.proposed_bytes)}."
            if proposal is not None and proposal.proposed_bytes is not None
            else ""
        )
        text = "\n\n".join(warning.message for warning in warnings) + use_text
        return self.ask(parent, title, text, strong=strong, can_use=self._settable(proposal))
