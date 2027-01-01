"""Read-only protections, links to the live preferences and a safety-only profile preview."""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from beatneat.application.recovery_limit import effective_recovery_limits
from beatneat.application.settings_presets import SETTINGS_PRESETS, write_safety_changes
from beatneat.config import UserSettings
from beatneat.messages import Message, display_number
from beatneat.ui import messages_full_auto as auto
from beatneat.ui import messages_write_safety as text
from beatneat.ui import review_messages as words
from beatneat.ui.help_widgets import ElidedLabel
from beatneat.ui.settings_workspace import read_only_status, set_search_terms

if TYPE_CHECKING:
    from beatneat.ui.main_window import MainWindow

_LABELS = {
    "backup_strategy": words.SETTINGS_FIELD_BACKUP_STRATEGY,
    "backup_directory": auto.RECOVERY,
    "backup_retention_days": words.SETTINGS_FIELD_BACKUP_RETENTION_DAYS,
    "recovery_limit_mode": words.SETTINGS_FIELD_RECOVERY_LIMIT_MODE,
    "full_auto_recovery_response": text.RESPONSE,
    "secondary_recovery_directory": text.SECOND_FOLDER,
    "recovery_max_file_count": words.SETTINGS_FIELD_RECOVERY_MAX_FILE_COUNT,
    "recovery_max_bytes": words.SETTINGS_FIELD_RECOVERY_MAX_BYTES,
    "recovery_min_free_percent": words.SETTINGS_FIELD_RECOVERY_MIN_FREE_PERCENT,
    "recovery_limit_sizing": text.SIZING,
    "full_auto_album_move_undo": text.WRITES_ALBUM,
    "recovery_restore_whole_albums": text.WRITES_RESTORE,
    "path_update_mode": text.WRITES_PATH,
    "naming_template": text.PATTERN,
    "tranche_filename_collisions": text.COLLISIONS,
    "external_edit_response": text.EDIT_LABEL,
    "batch_failure_policy": text.WRITES_BATCH,
    "batch_failure_limit": text.FILE_LIMIT,
    "tranche_gate_max_failures": text.PILOT,
    "isolate_failure_class": text.ISOLATE,
    "rehearse_tag_writes": text.REHEARSE,
    "write_confirmation_policy": text.QUESTIONS,
    "apply_changes_immediately": text.IMMEDIATE,
    "confirm_full_auto_processing": text.WRITES_RESUME,
    "confirm_artwork_replacement": text.WRITES_COVER,
}
_CHOICES = {
    "write_confirmation_policy": text.QUESTION_CHOICES,
    "backup_strategy": {
        "full_file": words.SETTINGS_CHOICE_BACKUP_STRATEGY_FULL_FILE,
        "database_history": words.SETTINGS_CHOICE_BACKUP_STRATEGY_DATABASE_HISTORY,
    },
    "recovery_limit_mode": {
        "disabled": words.SETTINGS_CHOICE_RECOVERY_LIMIT_MODE_DISABLED,
        "file_count": words.SETTINGS_CHOICE_RECOVERY_LIMIT_MODE_FILE_COUNT,
        "disk_space": words.SETTINGS_CHOICE_RECOVERY_LIMIT_MODE_DISK_SPACE,
        "both": words.SETTINGS_CHOICE_RECOVERY_LIMIT_MODE_BOTH,
    },
    "recovery_limit_sizing": {"manual": text.WRITES_MANUAL, "follow_proposal": text.WRITES_FOLLOW},
    "full_auto_recovery_response": text.RECOVERY_RESPONSES,
    "path_update_mode": {"keep_current": text.KEEP, "standardized": text.STANDARD},
    "tranche_filename_collisions": text.NAME_CHOICES,
    "batch_failure_policy": text.BATCH_CHOICES,
    "external_edit_response": text.EDIT_CHOICES,
}
_PROFILES = {
    "careful": text.CAREFUL,
    "recommended": text.RECOMMENDED,
    "hands_off": text.HANDS_OFF,
    "tags_only": text.TAGS_ONLY,
}


def _value(field: str, value: object) -> str:
    if isinstance(value, bool):
        return text.WRITES_ON() if value else text.WRITES_OFF()
    if isinstance(value, int):
        if field == "recovery_max_bytes":
            return f"{display_number(value / 1024**3)} GiB"
        return display_number(value) + (" %" if field == "recovery_min_free_percent" else "")
    if field in _CHOICES:
        return _CHOICES[field][str(value)]()
    return str(value) if value else text.WRITES_EMPTY()


def _label(message: Message, name: str = "safetyPolicyDetail") -> QLabel:
    label = QLabel(message())
    label.setObjectName(name)
    label.setWordWrap(True)
    label.setTextFormat(Qt.TextFormat.PlainText)
    return label


def _button(message: Message, name: str) -> QPushButton:
    button = QPushButton(message())
    button.setObjectName(name)
    button.setAccessibleName(message())
    button.setMinimumSize(24, 24)
    button.setProperty("actionIcon", "none")
    return button


def _fold(layout: QVBoxLayout, show: Message, hide: Message, name: str) -> QVBoxLayout:
    button = _button(show, name)
    button.setCheckable(True)
    body = QWidget()
    content = QVBoxLayout(body)
    content.setContentsMargins(0, 0, 0, 0)
    body.hide()

    def toggle(opened: bool) -> None:
        label = hide() if opened else show()
        button.setText(label)
        button.setAccessibleName(label)
        body.setVisible(opened)

    button.toggled.connect(toggle)
    layout.addWidget(button, 0, Qt.AlignmentFlag.AlignLeft)
    layout.addWidget(body)
    return content


class WriteSafetyPanel(QFrame):
    """The links hold no editable copy of a setting and never load a destination to read it."""

    def __init__(self, window: MainWindow, content: QWidget) -> None:
        super().__init__()
        self._window = window
        self._draft: UserSettings | None = None
        self._values: dict[str, ElidedLabel] = {}
        window.settings_controls.recovery_limit_settings.proposal_changed.connect(self._show_limits)
        self.setObjectName("requiredSafetyPolicies")
        self.setAccessibleName(text.WRITES_HEADING())
        set_search_terms(self, text.WRITES_HEADING.text, text.WRITES_PROFILE(), text.CLEANUP())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 14)
        layout.setSpacing(8)
        self._protections(layout)
        layout.addWidget(_label(words.SETTINGS_UNDO_CHOICE))
        self._links(layout, "backup_strategy", "backup_directory", "backup_retention_days")
        layout.addWidget(_label(text.RETENTION))
        cleanup = _button(text.CLEANUP, "safetyCleanupButton")
        cleanup.clicked.connect(
            lambda: window.settings_workspace.reveal(
                window.settings_controls.review_backup_retention_button
            )
        )
        layout.addWidget(cleanup, 0, Qt.AlignmentFlag.AlignLeft)
        self._links(layout, "recovery_limit_mode", "full_auto_recovery_response")
        layout.addWidget(_label(text.SPACE_HELP))
        self._links(layout, "external_edit_response")
        layout.addWidget(_label(text.EDIT_SUMMARY))
        layout.addWidget(content)
        self._profiles(layout)
        advanced = _fold(layout, text.MORE, text.LESS, "safetyAdvancedButton")
        self._links(
            advanced,
            "recovery_max_file_count",
            "recovery_max_bytes",
            "recovery_min_free_percent",
            "recovery_limit_sizing",
            "secondary_recovery_directory",
        )
        advanced.addWidget(_label(text.FOLDER_HELP))
        advanced.addWidget(_label(text.GROUPING))
        self._links(
            advanced,
            "full_auto_album_move_undo",
            "recovery_restore_whole_albums",
            "path_update_mode",
            "naming_template",
            "tranche_filename_collisions",
            "batch_failure_policy",
            "batch_failure_limit",
        )
        advanced.addWidget(_label(text.FILE_RULE))
        advanced.addWidget(_label(text.FILE_SAFETY))
        self._links(
            advanced,
            "tranche_gate_max_failures",
            "isolate_failure_class",
            "rehearse_tag_writes",
        )
        advanced.addWidget(_label(text.PROMPTS))
        self._links(advanced, "write_confirmation_policy")
        advanced.addWidget(_label(text.QUESTIONS_RULE))
        self._links(
            advanced,
            "apply_changes_immediately",
            "confirm_full_auto_processing",
            "confirm_artwork_replacement",
        )

    @staticmethod
    def _protections(layout: QVBoxLayout) -> None:
        header = QHBoxLayout()
        header.addWidget(_label(text.WRITES_HEADING, "safetyPolicyHeading"), 1)
        header.addWidget(read_only_status(text.ALWAYS(), "safetyPolicyStateBadge", tone="ok"))
        layout.addLayout(header)
        layout.addWidget(_label(text.WRITES_SUMMARY, "safetyPolicySummary"))
        details = _fold(layout, text.WRITES_SHOW, text.HIDE, "safetyDetailsButton")
        for title, detail, name, state in (
            (text.BACKUP, text.COPY, "backupAvailabilityLabel", text.STATUS),
            (text.WRITES_UNDO, text.WRITES_VERIFY, "mutationStatusLabel", text.STATUS),
            (text.ART, text.IMAGE, "requiredApicConfirmation", text.WRITES_REQUIRED),
            (
                text.TAKEN,
                text.DESTINATION,
                "requiredOccupiedDestinationRefusal",
                text.WRITES_REQUIRED,
            ),
            (
                text.WRITES_SCOPE,
                text.FILES,
                "requiredSourceRemovalAuthorization",
                text.WRITES_REQUIRED,
            ),
        ):
            row = QFrame()
            row.setObjectName("safetyPolicyRow")
            row.setAccessibleName(f"{title()} · {detail()}")
            body = QVBoxLayout(row)
            body.setContentsMargins(0, 6, 0, 6)
            line = QHBoxLayout()
            line.addWidget(_label(title, "safetyPolicyTitle"), 1)
            line.addWidget(read_only_status(state(), name, tone="ok"))
            body.addLayout(line)
            body.addWidget(_label(detail))
            details.addWidget(row)

    def _links(self, layout: QVBoxLayout, *fields: str) -> None:
        for field in fields:
            line = QHBoxLayout()
            link = _button(_LABELS[field], f"safetyLink_{field}")
            link.clicked.connect(partial(self._open, field))
            line.addWidget(link)
            value = ElidedLabel(object_name=f"safetyValue_{field}")
            value.setBuddy(link)
            line.addWidget(value, 1)
            self._values[field] = value
            layout.addLayout(line)

    def _open(self, field: str) -> None:
        self._window.settings_workspace.open_field(field)

    def _profiles(self, layout: QVBoxLayout) -> None:
        title = _label(text.WRITES_PROFILE, "safetyProfileHeading")
        layout.addWidget(title)
        layout.addWidget(_label(text.GUIDANCE))
        self._profile = QComboBox()
        self._profile.setObjectName("safetyProfile")
        self._profile.setAccessibleName(text.WRITES_PROFILE())
        title.setBuddy(self._profile)
        for item in SETTINGS_PRESETS:
            self._profile.addItem(_PROFILES[item.key](), item.key)
        self._profile.setCurrentIndex(
            self._profile.findData(self._window._user_settings.settings_starting_profile)
        )
        self._preview = _label(text.NO_CHANGES, "safetyPreview")
        self._stage = _button(text.WRITES_STAGE, "safetyUseButton")
        self._stage.setEnabled(False)
        self._stage.clicked.connect(self._use_preview)
        self._profile.currentIndexChanged.connect(self._preview_changes)
        layout.addWidget(self._profile)
        layout.addWidget(self._preview)
        layout.addWidget(self._stage, 0, Qt.AlignmentFlag.AlignLeft)

    def show_draft(self, draft: UserSettings | None) -> None:
        self._draft = draft
        for field, label in self._values.items():
            if draft is not None and field in {"recovery_max_bytes", "recovery_max_file_count"}:
                continue
            value = _value(field, getattr(draft, field)) if draft is not None else "—"
            label.setText(value)
        self._show_limits()
        self._preview_changes()

    def _show_limits(self) -> None:
        draft = self._draft
        if draft is None:
            return
        limits = effective_recovery_limits(
            self._window.settings_controls.recovery_limit_settings.proposal,
            sizing=draft.recovery_limit_sizing,
            maximum_bytes=draft.recovery_max_bytes,
            maximum_file_count=draft.recovery_max_file_count,
        )
        for field, mode, maximum in (
            ("recovery_max_bytes", "disk_space", limits.maximum_bytes),
            ("recovery_max_file_count", "file_count", limits.maximum_file_count),
        ):
            self._values[field].setText(
                _value(field, maximum)
                if draft.recovery_limit_mode in (mode, "both")
                else words.SETTINGS_CHOICE_RECOVERY_LIMIT_MODE_DISABLED()
            )

    def _preview_changes(self) -> None:
        draft = self._draft
        if draft is None:
            self._preview.setText(text.WRITES_INVALID())
            self._stage.setEnabled(False)
            return
        changes = write_safety_changes(draft, self._profile.currentData())
        lines = [
            f"{_LABELS[field]()} · {_value(field, getattr(draft, field))} → {_value(field, value)}"
            for field, value in changes.items()
        ]
        self._preview.setText("\n".join(lines) or text.NO_CHANGES())
        self._stage.setEnabled(
            bool(lines) and self._window.settings_workspace.save_button.isEnabled()
        )

    def _use_preview(self) -> None:
        # An edit could still be waiting for the change tracker's timer.
        previous = self._draft
        self._window.settings_change_tracker.refresh()
        if previous is None or previous != self._draft or not self._stage.isEnabled():
            return
        self._window.settings_form.stage_write_safety(previous, self._profile.currentData())
