"""Stylesheet rules of the Settings workspace: profile card, group index, groups, save bar.

``theme.stylesheet_for_theme`` appends these rules to the theme it generates and passes the same
token dictionary, so nothing here names a colour or a size: colours are theme tokens (``surface``
and ``line`` for the group card, ``accent_bg`` and ``accent`` for the chosen group and the
"Changed from profile" chip, a profile change being a chip of the accent family, never amber),
type comes from the type scale (``family_text`` and ``font_label`` / ``font_caption``), so the
workspace follows the Text size.

0.8.60: the group title is Barlow at ``font_group_title`` (the type scale's group title: 26 px at
Medium text, scaled with the Text size), each sub-group's panel and its tint are painted by its form
(``ui/settings_subgroups.py``) from the chart tokens, and the chips are painted from the same
tokens, amber for the write chip alone. A row that waits for another setting dims its words
(``settingsGateUnmet``) and its control's text (``settingsGreyed``); it stays editable.
"""

from __future__ import annotations

from collections.abc import Mapping
from string import Template
from typing import Final

_SETTINGS: Final = Template(
    """
    QWidget#settingsSideColumn, QWidget#settingsProfileRow, QWidget#settingsShowAdvancedRow {
        background: transparent;
    }
    QFrame#maintenanceTask {
        background: transparent;
        border: none;
    }
    QFrame#maintenanceTask[divided="true"] {
        border-top: 1px solid $line;
    }
    QLabel#maintenanceTaskName {
        font-weight: 600;
        background: transparent;
    }
    QLabel[taskNote="true"], QLabel#safeModeStatus {
        color: $muted;
        font-size: $font_label;
        background: transparent;
    }
    QFrame#databaseBackupFailure {
        background: $danger_bg;
        border: 1px solid $danger;
        border-radius: $control_radius;
    }
    QFrame#databaseBackupFailure QLabel {
        background: transparent;
    }
    QFrame#databaseBackupFailure QLabel#backupFailureMark {
        background: $danger;
        color: $surface;
        border-radius: 5px;
        font-weight: 700;
    }
    QLabel[categoryLink="true"] {
        color: $accent;
        background: transparent;
    }
    QLabel#lastVerifiedDatabaseBackup {
        font-weight: 600;
        padding: 6px 0;
    }
    QWidget#capacityDivider {
        background: $line;
    }
    QLabel[capacityLeft="true"] {
        color: $text2;
    }
    QProgressBar#capacityBar {
        border: 1px solid $line;
        border-radius: 4px;
        background: $surface;
    }
    QProgressBar#capacityBar::chunk {
        background: $accent;
        border-radius: 3px;
    }
    QFrame#settingsProfileCard {
        background: transparent;
        border: none;
    }
    QComboBox#settingsStartingProfileComboBox {
        background: $surface;
    }
    QMenu#settingsProfileMenu {
        background: $surface;
        border-radius: $panel_radius;
        padding: 6px;
    }
    QMenu#settingsProfileMenu::item:checked, QMenu#settingsProfileMenu::item:selected {
        background: $accent_bg;
        color: $text;
    }
    QLabel#activityStripJobs[failed="true"] {
        color: $danger;
        font-weight: 600;
    }
    QFrame#settingsProfileCard QLabel {
        background: transparent;
    }
    QLabel#settingsProfileCaption {
        color: $text2;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
        letter-spacing: 1px;
    }
    QPushButton#settingsProfileChangeCount {
        color: $muted;
        font-size: $font_caption;
    }
    QListWidget#settingsGroupIndex {
        background: transparent;
        border: none;
        outline: 0;
        padding: 0;
    }
    QListWidget#settingsGroupIndex::item {
        color: $text;
        border: 1px solid transparent;
        border-radius: $control_radius;
        min-height: $pointer_min;
        padding: 7px 10px;
        margin: 1px 0;
    }
    QListWidget#settingsGroupIndex::item:hover {
        background: $raised2;
    }
    QListWidget#settingsGroupIndex::item:selected {
        color: $text;
        background: $surface;
        border-color: $line_strong;
        font-weight: 600;
    }
    QListWidget#settingsGroupIndex:focus {
        border: 2px solid $focus;
        border-radius: $control_radius;
    }
    QScrollArea[settingsGroupScroll="true"], QStackedWidget#settingsGroupStack {
        background: transparent;
    }
    QWidget[settingsGroupPage="true"] {
        background: transparent;
    }
    QFrame[settingsSectionCard="true"] {
        background: $surface;
        border: 1px solid $line;
        border-radius: $panel_radius;
    }
    QWidget[settingsGroupPage="true"] QLabel, QWidget[settingsGroupPage="true"] QCheckBox,
    QWidget[settingsGroupPage="true"] QRadioButton, QWidget[settingsTransparent="true"] {
        background: transparent;
        border: none;
    }
    QLabel#settingsGroupHeading {
        color: $text;
        font-family: $family_display;
        font-size: $font_group_title;
        font-weight: 600;
    }
    QLabel#settingsGroupDescription {
        color: $text2;
    }
    QLabel#settingsInfoHint, QLabel#settingsGroupMeta {
        color: $muted;
    }
    QLabel#settingsGroupMeta {
        font-size: $font_label;
    }
    QLabel#settingsGroupTile {
        background: $accent_bg;
        border-radius: 12px;
    }
    QLabel#settingsSubgroupTitle {
        color: $text;
        font-weight: 600;
    }
    QLabel#settingsSubgroupLine, QLabel#settingsGateHint {
        color: $muted;
        font-size: $font_label;
    }
    QLabel#settingsSubgroupLegend, QLabel#settingsChoiceBullets {
        color: $text2;
        font-size: $font_label;
    }
    QLabel#settingsNoteBullets {
        color: $text;
        font-size: $font_body;
    }
    QFrame#settingsNoteBox {
        background: $surface;
        border: 1px solid $line;
        border-radius: $control_radius;
    }
    QFrame#settingsNoteBox QLabel {
        background: transparent;
        border: none;
    }
    QWidget#settingsChip, QWidget#settingsRowChips, QWidget#settingsSubgroupUses {
        font-family: $family_text;
        font-size: $font_caption;
        font-weight: 600;
    }
    QWidget#settingsStatusTile {
        font-family: $family_text;
        font-size: $font_body;
    }
    QLabel[settingsGateUnmet="true"] {
        color: $muted;
    }
    QCheckBox[settingsGreyed="true"], QRadioButton[settingsGreyed="true"],
    QComboBox[settingsGreyed="true"], QLineEdit[settingsGreyed="true"],
    QAbstractSpinBox[settingsGreyed="true"], QPushButton[settingsGreyed="true"] {
        color: $muted;
    }
    QLabel#settingsRowSummary {
        color: $text2;
        font-size: $font_caption;
    }
    QLabel[settingsInert="true"] {
        color: $muted;
    }
    QLabel#settingsSectionHeading {
        color: $text;
        padding-bottom: 2px;
    }
    QToolButton[settingsAdvancedToggle="true"] {
        color: $text;
        background: transparent;
        border: 1px solid transparent;
        border-radius: $control_radius;
        font-family: $family_text;
        font-weight: 600;
        min-height: $pointer_min;
        padding: 4px 8px;
    }
    QToolButton[settingsAdvancedToggle="true"]:hover {
        background: $raised2;
    }
    QToolButton[settingsAdvancedToggle="true"]:focus {
        border: 2px solid $focus;
        padding: 3px 7px;
    }
    /* 0.8.58: the divider between a form's names and its controls, 10 px wide: a 1 px line,
       3 px under the pointer, the accent while dragged, the focus colour with the focus. */
    QWidget#settingsColumnDivider {
        background: $line;
        border: none;
        margin: 0 5px 0 4px;
    }
    QWidget#settingsColumnDivider:hover {
        background: $line_strong;
        margin: 0 4px 0 3px;
    }
    QWidget#settingsColumnDivider[dragging="true"] {
        background: $accent;
        margin: 0 4px 0 3px;
    }
    QWidget#settingsColumnDivider:focus {
        background: $focus;
        border: 2px solid $focus;
        margin: 0 2px 0 1px;
    }
    QLabel#settingsProfileChip {
        color: $accent;
        background: $accent_bg;
        border: 1px solid $accent_bg;
        border-radius: $badge_radius;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
        padding: 1px 7px;
    }
    QPushButton#settingsProfileResetRowButton {
        min-height: $pointer_min;
        padding: 0 6px;
        font-size: $font_label;
    }
    QFrame#settingsInspector {
        background: $surface;
        border: 1px solid $line_strong;
        border-radius: $panel_radius;
    }
    QFrame#settingsInspector QLabel, QTextBrowser#settingsInspectorExplanation {
        background: transparent;
    }
    QTextBrowser#settingsInspectorExplanation {
        border: none;
    }
    QLabel#settingsInspectorBadges {
        color: $text2;
        font-size: $font_caption;
    }
    QLabel[settingsValidation="true"] {
        color: $danger;
        font-size: $font_caption;
    }
    QLabel#settingsInspectorLiveExample {
        background: $raised2;
        color: $text;
        padding: 8px;
        border-radius: $control_radius;
    }
    QFrame#settingsSaveBar, QFrame#settingsSaveBarSample {
        background: $surface;
        border: none;
        border-top: 1px solid $line;
    }
    QFrame#settingsSaveBar QLabel, QFrame#settingsSaveBarSample QLabel {
        background: transparent;
    }
    QLabel#settingsUnsavedSummary {
        color: $muted;
    }
    QFrame#settingsSaveBar[pending="true"] QLabel#settingsUnsavedSummary {
        color: $text;
    }
    QLabel#settingsUnsavedPreview {
        color: $text2;
    }
    QToolButton#settingsUnsavedReviewButton {
        color: $accent;
        background: transparent;
        border: 1px solid transparent;
        border-radius: $control_radius;
        min-height: $pointer_min;
        padding: 2px 8px;
    }
    QToolButton#settingsUnsavedReviewButton:hover {
        background: $accent_bg;
    }
    QToolButton#settingsUnsavedReviewButton:focus {
        border: 2px solid $focus;
        padding: 1px 7px;
    }
    QListWidget#settingsUnsavedChangesList {
        color: $text2;
        background: $raised;
        border: 1px solid $line;
        border-radius: $control_radius;
        padding: 4px;
    }
    /* 0.8.x (unreleased; part H): Settings > Backups and recovery > Backups and Undo > Free
       recovery space…. Removing backups is the red-outline remove button; the loss of Undo is a
       red-outlined line. */
    QScrollArea#freeRecoverySpaceScroll, QWidget#freeRecoverySpaceContent {
        background: $surface;
        border: 0;
    }
    QFrame#freeRecoverySpaceButtons {
        background: $surface;
        border: 0;
        border-top: 1px solid $line;
    }
    QLabel#freeRecoverySpaceHeading {
        color: $text;
        font-family: $family_display;
        font-size: $font_title;
        font-weight: 600;
    }
    QLabel#freeRecoverySpaceIntro, QLabel#freeRecoverySpaceStatus {
        color: $text2;
    }
    QLabel#freeRecoverySpaceFolder {
        color: $muted;
        font-family: $family_mono;
        font-size: $font_caption;
    }
    QLabel#freeRecoverySpaceCaption {
        color: $muted;
        font-family: $family_text;
        font-size: $font_label;
        font-weight: 600;
        letter-spacing: 1px;
    }
    QRadioButton[freeSpaceScope="true"] {
        color: $text;
        background: transparent;
        spacing: 10px;
        min-height: $pointer_min;
    }
    QRadioButton[freeSpaceScope="true"]::indicator {
        width: 18px;
        height: 18px;
        border: 1px solid $line_strong;
        border-radius: 9px;
        background: $raised;
    }
    QRadioButton[freeSpaceScope="true"]::indicator:checked {
        background: $accent;
        border: 1px solid $accent2;
    }
    QLabel#freeRecoverySpaceScopeNote {
        color: $text2;
        font-size: $font_caption;
    }
    QFrame#freeRecoverySpacePreview {
        background: $raised;
        border: 1px solid $line;
        border-radius: $control_radius;
    }
    QLabel#freeRecoverySpacePreviewLine {
        color: $text2;
        background: transparent;
    }
    QLabel#freeRecoverySpacePreviewLine[lead="true"] {
        color: $text;
        font-weight: 600;
    }
    QLabel#freeRecoverySpacePreviewLine[tone="danger"] {
        color: $text;
        background: $danger_bg;
        border: 1px solid $danger;
        border-radius: $control_radius;
        padding: 6px 8px;
    }
    /* 0.8.x (unreleased; part Z): Settings > Backups and recovery > Database size > Make the
       database smaller…. It changes no media file, so its action is the primary button, never
       amber. */
    QScrollArea#makeDatabaseSmallerScroll, QWidget#makeDatabaseSmallerContent {
        background: $surface;
        border: 0;
    }
    QFrame#makeDatabaseSmallerButtons {
        background: $surface;
        border: 0;
        border-top: 1px solid $line;
    }
    QLabel#makeDatabaseSmallerHeading {
        color: $text;
        font-family: $family_display;
        font-size: $font_title;
        font-weight: 600;
    }
    QLabel#makeDatabaseSmallerIntro, QLabel#makeDatabaseSmallerStatus,
    QLabel#makeDatabaseSmallerStep, QLabel#makeDatabaseSmallerBackupHint {
        color: $text2;
    }
    QLabel#makeDatabaseSmallerProgressText {
        color: $muted;
        font-size: $font_caption;
    }
    QFrame#makeDatabaseSmallerPreview {
        background: $raised;
        border: 1px solid $line;
        border-radius: $control_radius;
    }
    QLabel#makeDatabaseSmallerPreviewLine {
        color: $text2;
        background: transparent;
    }
    QLabel#makeDatabaseSmallerPreviewLine[lead="true"] {
        color: $text;
        font-weight: 600;
    }
    """
)


def settings_stylesheet(tokens: Mapping[str, str]) -> str:
    """The Settings workspace's rules for one theme's token dictionary."""

    return _SETTINGS.substitute(tokens).strip() + "\n"


__all__ = ["settings_stylesheet"]
