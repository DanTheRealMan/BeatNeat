"""Settings rows for the library integrity checks (0.8.37 part QX).

Settings > Library, below the Library manifest rows: the scheduled Library manifest check (its
schedule, day, time, missed checks and what it reads) and Compare with backup copies (how a file
is matched and its mirror folders, machine-local). ``ui/settings_layout.py`` places them (section
Damaged and lost audio). Each row's tooltip, info button and search text come from its
settings-reference summary and its informational (``ui/setting_details/integrity.py``).
"""

from __future__ import annotations

from typing import Any, Final

from PySide6.QtCore import QRegularExpression
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtWidgets import QComboBox, QFormLayout, QLineEdit, QPlainTextEdit, QWidget

from beatneat.config import UserSettings
from beatneat.ui import messages_folder_trust as trust
from beatneat.ui.genre_settings import _Row
from beatneat.ui.inbox_settings import INBOX_ROWS
from beatneat.ui.settings_captions import choice_caption
from beatneat.ui.settings_workspace import set_search_terms

ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "trusted_tag_folders",
        trust.FOLDER_TRUST_LABEL.text,
        "trustedTagFoldersEdit",
        trust.FOLDER_TRUST_LABEL.text,
        terms=("trust", "tags", "covers", "Plex", "research", "curated", "Full Auto"),
    ),
    *INBOX_ROWS,
    _Row(
        "library_manifest_check_schedule",
        "Library manifest check: schedule",
        "libraryManifestCheckScheduleComboBox",
        "How often the background server checks the Library against its previous manifest",
        (("Weekly · Recommended", "weekly"), ("Daily", "daily"), ("Off", "off")),
        terms=("manifest", "schedule", "0 bytes", "empty files", "backup", "weekly"),
    ),
    _Row(
        "library_manifest_check_day",
        "Library manifest check: day",
        "libraryManifestCheckDayComboBox",
        "The day of a weekly Library manifest check",
        (
            ("Monday", "monday"),
            ("Tuesday", "tuesday"),
            ("Wednesday", "wednesday"),
            ("Thursday", "thursday"),
            ("Friday", "friday"),
            ("Saturday", "saturday"),
            ("Sunday · Recommended", "sunday"),
        ),
        terms=("manifest", "schedule", "day"),
    ),
    _Row(
        "library_manifest_check_time",
        "Library manifest check: time",
        "libraryManifestCheckTimeEdit",
        "The local time a scheduled Library manifest check starts, 24-hour HH:MM",
        terms=("manifest", "schedule", "time", "night"),
    ),
    _Row(
        "library_manifest_check_missed",
        "Library manifest check: missed checks",
        "libraryManifestCheckMissedComboBox",
        "What happens to a scheduled check the computer missed",
        (
            ("First scheduled time of day after startup · Recommended", "next_clock"),
            ("Wait for the next regular check", "next_time"),
            ("Run soon after the server starts", "after_start"),
        ),
        terms=("manifest", "schedule", "missed", "catch up"),
    ),
    _Row(
        "library_manifest_check_depth",
        "Library manifest check: what it reads",
        "libraryManifestCheckDepthComboBox",
        "What the Library manifest check reads of each new or changed file",
        (("Hashes of new and changed files · Recommended", "hashes"), ("Sizes only", "sizes")),
        terms=("manifest", "sha256", "hash", "incremental"),
    ),
    _Row(
        "backup_compare_mirror_roots",
        "Compare with backup copies: mirror folders",
        "backupCompareMirrorRootsEdit",
        "Folders that mirror each Library root, one <library root>=<mirror folder> per line",
        terms=("mirror", "backup copy", "music loss", "compare"),
    ),
    _Row(
        "backup_compare_depth",
        "Compare with backup copies: matching",
        "backupCompareDepthComboBox",
        "How a Library file is matched with its mirror copy",
        (("By size · Recommended", "sizes"), ("By size and SHA-256", "hashes")),
        terms=("mirror", "backup copy", "music loss", "compare", "sha256"),
    ),
)
ROW_LABELS: Final[dict[str, str]] = {row.field: row.label for row in ROWS}
TIME_FIELD: Final = "library_manifest_check_time"
LIST_FIELD: Final = "backup_compare_mirror_roots"
_TIME_FIELDS: Final = {TIME_FIELD, "intake_check_time"}
_LIST_PLACEHOLDERS: Final = {
    "trusted_tag_folders": trust.FOLDER_TRUST_HINT.text,
    LIST_FIELD: "Empty: the genre repair's mirror folders are compared",
    "intake_folders": "One absolute folder per line",
    "intake_playlist_programs": "",
}


class IntegritySettingsGroup:
    """Build, load and read the library integrity rows."""

    rows = ROWS

    def __init__(self, settings: UserSettings, fields: tuple[str, ...] | None = None) -> None:
        self._rows = tuple(row for row in self.rows if fields is None or row.field in fields)
        self.controls: dict[str, QComboBox | QLineEdit | QPlainTextEdit] = {}
        self._times: dict[str, str] = {}
        for row in self._rows:
            control: QComboBox | QLineEdit | QPlainTextEdit
            if row.field in {"intake_playlist", "intake_playlist_folder"}:
                control = QLineEdit()
            elif row.field in _TIME_FIELDS:
                line = QLineEdit()
                line.setMaxLength(5)
                line.setPlaceholderText("03:00")
                line.setValidator(
                    QRegularExpressionValidator(
                        QRegularExpression(r"^([01][0-9]|2[0-3]):[0-5][0-9]$"), line
                    )
                )
                control = line
            elif row.field in _LIST_PLACEHOLDERS:
                edit = QPlainTextEdit()
                edit.setMaximumHeight(96)
                edit.setPlaceholderText(
                    trust.FOLDER_TRUST_HINT()
                    if row.field == "trusted_tag_folders"
                    else _LIST_PLACEHOLDERS[row.field]
                )
                control = edit
            else:
                combo = QComboBox()
                for label, value in row.choices:
                    combo.addItem(choice_caption(row.field, value, label), value)
                control = combo
            control.setObjectName(row.object_name)
            if row.field == "trusted_tag_folders":
                control.setAccessibleName(trust.FOLDER_TRUST_LABEL())
                control.setAccessibleDescription(trust.FOLDER_TRUST_HINT())
            else:
                control.setAccessibleName(row.accessible)
            set_search_terms(control, *row.terms)
            self.controls[row.field] = control
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        for row in self._rows:
            label = trust.FOLDER_TRUST_LABEL() if row.field == "trusted_tag_folders" else row.label
            form.addRow(label, self.controls[row.field])

    def set_values(self, settings: UserSettings) -> None:
        for field, control in self.controls.items():
            value = getattr(settings, field)
            if isinstance(control, QPlainTextEdit):
                control.setPlainText("\n".join(str(item) for item in value))
            elif isinstance(control, QLineEdit):
                self._times[field] = str(value)
                control.setText(str(value))
            else:
                if field in {"intake_full_auto", "intake_pause_full_screen", "intake_remove_empty"}:
                    value = "on" if value else "off"
                control.setCurrentIndex(max(control.findData(str(value)), 0))

    def values(self) -> dict[str, Any]:
        """The UserSettings fields these controls own (an unfinished time keeps the saved one)."""

        found: dict[str, Any] = {}
        for field, control in self.controls.items():
            if isinstance(control, QPlainTextEdit):
                found[field] = [
                    line.strip() for line in control.toPlainText().splitlines() if line.strip()
                ]
            elif isinstance(control, QLineEdit):
                text = control.text().strip()
                found[field] = text if control.hasAcceptableInput() else self._times[field]
            elif field in {"intake_full_auto", "intake_pause_full_screen", "intake_remove_empty"}:
                found[field] = control.currentData() == "on"
            elif field in [
                "intake_run_songs",
                "intake_daily_limit",
                "intake_settle_minutes",
                "intake_source_retry_days",
                "intake_playlist_wait_hours",
            ]:
                found[field] = int(control.currentData())
            else:
                found[field] = str(control.currentData())
        return found

    def field_widgets(self) -> dict[str, QWidget]:
        return dict(self.controls)


__all__ = ["LIST_FIELD", "ROWS", "ROW_LABELS", "TIME_FIELD", "IntegritySettingsGroup"]
