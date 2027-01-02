"""Preferences for the desktop's layout, startup and accessibility."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtWidgets import QFormLayout, QPushButton

from beatneat.config import UserSettings
from beatneat.ui import messages_settings as batches
from beatneat.ui.appearance import ROW_HEIGHT_CHOICES, TEXT_SIZE_CHOICES
from beatneat.ui.documentation_workspace import DOCUMENTATION_WIDTH_CHOICES
from beatneat.ui.motion import motion_status_text
from beatneat.ui.settings_deferred import DeferredDisplayRow
from beatneat.ui.settings_editor_rows import ScalarSettingRow, ScalarSettingsEditors
from beatneat.ui.settings_workspace import read_only_status

_MOTION_STATUS = DeferredDisplayRow(
    "reducedMotionAvailabilityLabel",
    "Motion status",
    "Busy indicators, sliding and fading effects.",
    advanced=False,
)


class ApplicationAppearanceSettingsGroup(ScalarSettingsEditors):
    displays = (_MOTION_STATUS,)
    rows = (
        ScalarSettingRow(
            "duration_display",
            "Duration display",
            "durationDisplayComboBox",
            "",
            "choice",
            (
                ("Seconds (for example 185.2 s)", "seconds"),
                ("Minutes:seconds (for example 3:05)", "minutes_seconds"),
            ),
            tooltip=(
                "Controls duration formatting throughout Library, Review evidence, Duplicates, "
                "integrity results, and status details."
            ),
        ),
        ScalarSettingRow(
            "startup_screen",
            "Startup screen",
            "startupScreenComboBox",
            "Startup screen",
            "choice",
            (
                ("Always", "always"),
                ("Only when startup is slow", "slow"),
                ("Never", "never"),
            ),
        ),
        ScalarSettingRow(
            "library_checkup",
            "Library check-up",
            "libraryCheckupComboBox",
            "Library check-up",
            "choice",
            (
                ("When idle, after library changes", "idle_changes"),
                ("Never automatically", "never"),
            ),
        ),
        ScalarSettingRow(
            "library_checkup_deep_schedule",
            "Scheduled deep check-up",
            "libraryCheckupDeepScheduleComboBox",
            "Scheduled deep check-up",
            "choice",
            (
                ("Off", "off"),
                *tuple((f"Sunday at {hour:02d}:00", f"{hour:02d}:00") for hour in range(24)),
            ),
        ),
        ScalarSettingRow(
            "main_menu_form",
            "Main menu",
            "mainMenuFormComboBox",
            "Main menu",
            "choice",
            (
                ("Fit the window", "fit_window"),
                ("Always wide", "wide"),
                ("Always narrow", "narrow"),
            ),
            tooltip=(
                "Fit the window: names beside the pictures, and the narrow menu in a small window. "
                "The button at the bottom of the menu changes the same choice."
            ),
        ),
        ScalarSettingRow(
            "duplicates_menu_visibility",
            "Show Duplicates in the menu",
            "duplicatesMenuVisibilityComboBox",
            "Show Duplicates in the menu",
            "choice",
            (("Only when there's something to decide", "when_needed"), ("Always", "always")),
        ),
        # 0.8.61: what the top bar's Back and Forward step through.
        ScalarSettingRow(
            "navigation_history_scope",
            "Back and Forward go through",
            "navigationHistoryScopeComboBox",
            "Back and Forward go through",
            "choice",
            (
                ("Every place you open", "places"),
                ("Workspaces only", "workspaces"),
            ),
            tooltip=(
                "Every place you open: a Settings group, a part of the guide or a tool page is a "
                "step of its own, as in a web browser. Workspaces only: one step per workspace."
            ),
        ),
        ScalarSettingRow(
            "font_size",
            "Text size",
            "fontSizeComboBox",
            "Application text size",
            "choice",
            TEXT_SIZE_CHOICES,
            tooltip=(
                "Choose one of five text sizes. Every text style, every table row and every "
                "control grows or shrinks with it."
            ),
        ),
        ScalarSettingRow(
            "documentation_width",
            "Documentation width",
            "documentationWidthComboBox",
            "Documentation width",
            "choice",
            DOCUMENTATION_WIDTH_CHOICES,
            tooltip="Choose how wide paragraphs can be in the full documentation.",
        ),
        ScalarSettingRow(
            "table_row_height_mode",
            "Row height",
            "rowHeightComboBox",
            "Table row height",
            "choice",
            ROW_HEIGHT_CHOICES,
            tooltip=(
                "Choose how tall table and list rows are. The Text size scales the chosen height, "
                "so text never clips."
            ),
        ),
        ScalarSettingRow(
            "reduced_motion",
            "Accessibility",
            "reducedMotionCheckBox",
            "",
            "switch",
            text="Reduce non-essential motion",
            tooltip=(
                "Busy indicators stand still, and menus, lists and tooltips open without sliding "
                "or fading. Takes effect when Settings are saved."
            ),
        ),
    )

    def __init__(self, settings: UserSettings, saved_reduced: bool) -> None:
        super().__init__(settings)
        self.motion_status = read_only_status(
            motion_status_text(saved_reduced), _MOTION_STATUS.control
        )

    def add_rows(self, form: QFormLayout) -> None:
        super().add_rows(form)
        form.addRow(_MOTION_STATUS.topic, self.motion_status)

    def show_motion_status(self, reduced: bool) -> None:
        self.motion_status.setText(motion_status_text(reduced))


class BatchPreviewSettingsGroup(ScalarSettingsEditors):
    """The initial preview belongs with the batch choices in Automation."""

    rows = (
        ScalarSettingRow(
            "tools_write_pilot_first",
            "Preview the first 50",
            "toolsWritePilotFirstCheckBox",
            "Preview the first 50",
            "checkbox",
        ),
    )

    def __init__(self, settings: UserSettings, preview: Callable[[], None] | None = None) -> None:
        super().__init__(settings)
        self.preview = QPushButton(batches.BATCH_TITLE())
        self.preview.setAccessibleName(self.preview.text())
        self.preview.setObjectName("batchPreview")
        self.preview.setMinimumHeight(28)
        if preview is not None:
            self.preview.clicked.connect(preview)

    def add_rows(self, form: QFormLayout) -> None:
        super().add_rows(form)
        form.addRow(self.preview)
