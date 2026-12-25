"""Settings rows for Review in a browser (0.8.62, T0913).

Settings > Automation > Automation access > Review in a browser: whether the automation API
server also serves Review to a browser on this computer, and what that page may do; its port,
how long a browser session lasts and its idle limit, whether jobs can be paused, stopped and
continued from it, its single-key shortcuts, cover thumbnails and full paths. Every row is this
computer's own (settings profiles never carry them). Browser Apply is a separate opt-in.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QWidget,
)

from beatneat.config import UserSettings
from beatneat.ui.wrapping_check_box import WrappingCheckBox

MODES = (
    ("Off", "off"),
    ("View only", "view_only"),
    ("Allow Review decisions", "decisions"),
)


APPLY_VERIFICATION = (
    ("Windows Hello", "hello"),
    ("Confirm in the desktop window", "desktop"),
    ("No Apply from the browser", "disabled"),
    ("No check", "no_check"),
)


class BrowserReviewSettingsGroup:
    """Build, load and read the Review in a browser rows of a Settings form."""

    def __init__(
        self,
        settings: UserSettings,
        *,
        open_review: Callable[[], None] | None = None,
        sign_out_all: Callable[[], None] | None = None,
    ) -> None:
        self.mode = QComboBox()
        self.mode.setObjectName("browserReviewModeComboBox")
        self.mode.setAccessibleName("Review in a browser")
        for label, value in MODES:
            self.mode.addItem(label, value)
        self.mode.setToolTip(
            "Off by default. View only: a browser on this computer can read Review, its "
            "proposals, their evidence and the jobs. Allow Review decisions: it can also "
            "Approve, Keep as is, Skip and Undo decision. Apply is a separate choice. A change "
            "signs out every browser and takes effect when the background server restarts."
        )
        self.port = QSpinBox()
        self.port.setObjectName("browserReviewPortSpinBox")
        self.port.setAccessibleName("Review in a browser port")
        self.port.setRange(1024, 65535)
        self.port.setToolTip(
            "8767 by default: the local port Review listens on, on this computer only. Restart "
            "the background server after changing it."
        )
        self.session_hours = QSpinBox()
        self.session_hours.setObjectName("browserReviewSessionHoursSpinBox")
        self.session_hours.setAccessibleName("Browser session length")
        self.session_hours.setRange(1, 12)
        self.session_hours.setSuffix(" h")
        self.session_hours.setToolTip("12 hours by default: a browser signs in again after it.")
        self.idle_minutes = QSpinBox()
        self.idle_minutes.setObjectName("browserReviewIdleMinutesSpinBox")
        self.idle_minutes.setAccessibleName("Browser idle limit")
        self.idle_minutes.setRange(5, 720)
        self.idle_minutes.setSuffix(" min")
        self.idle_minutes.setToolTip(
            "2 hours by default: a browser left without use signs out. An open job list alone "
            "does not keep it signed in."
        )
        self.job_controls = WrappingCheckBox("Control jobs from browser Review")
        self.job_controls.setObjectName("browserReviewJobControlsCheckBox")
        self.job_controls.setAccessibleName("Control jobs from browser Review")
        self.job_controls.setToolTip(
            "Off by default. With decisions allowed, a browser can Pause, Continue and Cancel "
            "the jobs that offer them, including jobs that change files. Pause keeps the "
            "progress; Cancel asks first; Continue never renews a confirmation, so a job that "
            "needs a new one continues here."
        )
        self.shortcuts = WrappingCheckBox("Single-key shortcuts in browser Review")
        self.shortcuts.setObjectName("browserReviewShortcutsCheckBox")
        self.shortcuts.setAccessibleName("Single-key shortcuts in browser Review")
        self.shortcuts.setToolTip(
            "On by default: A, K, S, P, J and U work while Review has the focus, never while "
            "you type. Off leaves the same buttons."
        )
        self.thumbnails = WrappingCheckBox("Show cover thumbnails")
        self.thumbnails.setObjectName("browserReviewCoverThumbnailsCheckBox")
        self.thumbnails.setAccessibleName("Show cover thumbnails in browser Review")
        self.thumbnails.setToolTip(
            "On by default: small covers read from the file's own embedded cover, on this "
            "computer only; nothing is fetched from the internet."
        )
        self.apply_enabled = WrappingCheckBox("Apply files from browser Review")
        self.apply_enabled.setObjectName("browserReviewApplyEnabledCheckBox")
        self.apply_enabled.setAccessibleName("Apply files from browser Review")
        self.apply_verification = QComboBox()
        self.apply_verification.setObjectName("browserReviewApplyVerificationComboBox")
        self.apply_verification.setAccessibleName("Browser Apply verification")
        for label, value in APPLY_VERIFICATION:
            self.apply_verification.addItem(label, value)
        self.apply_preview_minutes = self._apply_duration(
            "browserReviewApplyPreviewMinutesSpinBox", "Browser Apply preview length"
        )
        self.apply_verified_minutes = self._apply_duration(
            "browserReviewApplyVerifiedMinutesSpinBox", "Browser Apply verification length"
        )
        self.full_paths = WrappingCheckBox("Show full paths")
        self.full_paths.setObjectName("browserReviewFullPathsCheckBox")
        self.full_paths.setAccessibleName("Show full paths in browser Review")
        self.full_paths.setToolTip(
            "Off by default: files are named below their Library folder. On shows each file's "
            "whole path."
        )
        self.note = QLabel(
            "Open Review in a browser from the Review menu, or with beatneat automation "
            "review-browser open. The browser never receives the API token."
        )
        self.note.setObjectName("browserReviewNote")
        self.note.setWordWrap(True)
        self.actions = QWidget()
        self.actions.setObjectName("browserReviewActions")
        row = QHBoxLayout(self.actions)
        row.setContentsMargins(0, 0, 0, 0)
        self.open_button = QPushButton("Open Review in a browser")
        self.open_button.setObjectName("openReviewInBrowserButton")
        self.sign_out_button = QPushButton("Sign out all browser sessions")
        self.sign_out_button.setObjectName("signOutBrowserReviewButton")
        if open_review is not None:
            self.open_button.clicked.connect(open_review)
        if sign_out_all is not None:
            self.sign_out_button.clicked.connect(sign_out_all)
        row.addWidget(self.open_button)
        row.addWidget(self.sign_out_button)
        row.addStretch(1)
        self.mode.currentIndexChanged.connect(self._follow_mode)
        self.apply_enabled.toggled.connect(self._follow_mode)
        self.apply_verification.currentIndexChanged.connect(self._follow_mode)
        self.set_values(settings)

    @staticmethod
    def _apply_duration(name: str, label: str) -> QSpinBox:
        control = QSpinBox()
        control.setObjectName(name)
        control.setAccessibleName(label)
        control.setRange(1, 720)
        control.setSuffix(" min")
        return control

    def _follow_mode(self, *_args: object) -> None:
        on = self.mode.currentData() != "off"
        for control in (
            self.port,
            self.session_hours,
            self.idle_minutes,
            self.shortcuts,
            self.thumbnails,
            self.full_paths,
        ):
            control.setEnabled(on)
        decisions = self.mode.currentData() == "decisions"
        self.job_controls.setEnabled(decisions)
        self.apply_enabled.setEnabled(decisions)
        apply_enabled = decisions and self.apply_enabled.isChecked()
        self.apply_verification.setEnabled(apply_enabled)
        can_apply = apply_enabled and self.apply_verification.currentData() != "disabled"
        self.apply_preview_minutes.setEnabled(can_apply)
        self.apply_verified_minutes.setEnabled(can_apply)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow("Review in a browser", self.mode)
        form.addRow("Review in a browser port", self.port)
        form.addRow("Browser session length", self.session_hours)
        form.addRow("Browser idle limit", self.idle_minutes)
        form.addRow("Control jobs from browser Review", self.job_controls)
        form.addRow("Single-key shortcuts in browser Review", self.shortcuts)
        form.addRow("Show cover thumbnails", self.thumbnails)
        form.addRow("Show full paths", self.full_paths)
        form.addRow("Apply files from browser Review", self.apply_enabled)
        form.addRow("Browser Apply verification", self.apply_verification)
        form.addRow("Browser Apply preview length", self.apply_preview_minutes)
        form.addRow("Browser Apply verification length", self.apply_verified_minutes)
        form.addRow("Browser Review", self.note)
        form.addRow("Browser sessions", self.actions)

    def set_values(self, settings: UserSettings) -> None:
        index = self.mode.findData(settings.browser_review_mode)
        self.mode.setCurrentIndex(max(0, index))
        self.port.setValue(settings.browser_review_port)
        self.session_hours.setValue(settings.browser_review_session_hours)
        self.idle_minutes.setValue(settings.browser_review_idle_minutes)
        self.job_controls.setChecked(settings.browser_review_job_controls)
        self.shortcuts.setChecked(settings.browser_review_single_key_shortcuts)
        self.thumbnails.setChecked(settings.browser_review_cover_thumbnails)
        self.full_paths.setChecked(settings.browser_review_full_paths)
        self.apply_enabled.setChecked(settings.browser_review_apply_enabled)
        self.apply_verification.setCurrentIndex(
            max(0, self.apply_verification.findData(settings.browser_review_apply_verification))
        )
        self.apply_preview_minutes.setValue(settings.browser_review_apply_preview_minutes)
        self.apply_verified_minutes.setValue(settings.browser_review_apply_verified_minutes)
        self._follow_mode()

    def values(self) -> dict[str, Any]:
        """The UserSettings fields these controls own."""

        return {
            "browser_review_mode": str(self.mode.currentData()),
            "browser_review_port": self.port.value(),
            "browser_review_session_hours": self.session_hours.value(),
            "browser_review_idle_minutes": self.idle_minutes.value(),
            "browser_review_job_controls": self.job_controls.isChecked(),
            "browser_review_single_key_shortcuts": self.shortcuts.isChecked(),
            "browser_review_cover_thumbnails": self.thumbnails.isChecked(),
            "browser_review_full_paths": self.full_paths.isChecked(),
            "browser_review_apply_enabled": self.apply_enabled.isChecked(),
            "browser_review_apply_verification": str(self.apply_verification.currentData()),
            "browser_review_apply_preview_minutes": self.apply_preview_minutes.value(),
            "browser_review_apply_verified_minutes": self.apply_verified_minutes.value(),
        }


__all__ = ["MODES", "BrowserReviewSettingsGroup"]
