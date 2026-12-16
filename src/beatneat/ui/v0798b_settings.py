"""Settings rows for unsupported and damaged audio, the Library manifest, duplicates during a Plex
outage, replacement copies, Plex agent matches and Plex health.

* Settings > Library, below the MPEG Layer II rows: unsupported and zero-length audio, damaged
  sources' containers, the Library manifest, the duplicates pass during a Plex outage, numbered
  titles (the repeated-titles rule, ``title_repeat_suffix``) and replacement copies outside the
  Library.
* Settings > Integrations, below the Plex agent-match rows: a reviewer's agent-match override,
  the candidates' identity check, the files' contradicting MusicBrainz artist ids, and Plex health
  (the database folder, machine-local; its backup check; long outages; the background check).

Each row's tooltip, info button and search text come from its settings-reference summary and its
informational (``ui/setting_details/v0798b.py``).
"""

from __future__ import annotations

from typing import Any, Final, cast

from PySide6.QtWidgets import QFormLayout, QLineEdit

from beatneat.ui.album_choice_settings import _Row
from beatneat.ui.settings_editor_rows import ScalarSettingRow, ScalarSettingsEditors

LIBRARY_ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "scan_unsupported_audio",
        "Unsupported audio files",
        "scanUnsupportedAudioComboBox",
        "Whether a scan lists the audio files BeatNeat does not read",
        (("List them · Recommended", "list"), ("Skip them", "skip")),
        terms=("shn", "Shorten", "tta", "mka", "iso", "unsupported", "lost audio"),
    ),
    _Row(
        "zero_length_audio_report",
        "Zero-length audio",
        "zeroLengthAudioReportComboBox",
        "When a 0-byte Library file is recorded as lost audio",
        (
            ("When a scan sees it · Recommended", "at_scan"),
            ("When the integrity audit runs", "on_audit"),
        ),
        terms=("empty", "0 bytes", "zero length", "lost audio", "damaged"),
    ),
    _Row(
        "damaged_source_container",
        "Damaged sources: real container",
        "damagedSourceContainerComboBox",
        "Whether the damaged sources list names what each file's bytes are",
        (("Read the container · Recommended", "read_container"), ("Off", "off")),
        terms=("RIFF", "WAVE", "container", "A Whiter Shade of Pale"),
    ),
    _Row(
        "library_manifest_decoded_md5",
        "Library manifest: decoded audio",
        "libraryManifestDecodedMd5ComboBox",
        "Whether the Library manifest records the decoded-audio MD5 of lossless files",
        (("Lossless files · Recommended", "lossless"), ("Off", "off")),
        terms=("manifest", "md5", "ffp", "backup", "verify", "sha256"),
    ),
    _Row(
        "library_manifest_scope",
        "Library manifest: files",
        "libraryManifestScopeComboBox",
        "Which files the Library manifest lists",
        (("Every file · Recommended", "all_files"), ("Audio files only", "audio_only")),
        terms=("manifest", "backup", "copy integrity"),
    ),
    _Row(
        "duplicates_plex_outage",
        "Duplicates while Plex is unavailable",
        "duplicatesPlexOutageComboBox",
        "What the duplicates pass does while Plex does not answer",
        (
            ("Say so and pause · Recommended", "pause_and_resume"),
            ("Refuse the groups", "refuse"),
        ),
        terms=("Plex unavailable", "503", "outage", "playlists unreadable", "duplicates"),
    ),
    _Row(
        "duplicate_copies_numbered_titles",
        "Duplicates: numbered titles",
        "duplicateCopiesNumberedTitlesComboBox",
        "Whether titles numbered by the repeated-titles rule are distinct performances",
        (
            ("Distinct performances · Recommended", "distinct_performances"),
            ("Copy markers", "copy_marker"),
        ),
        terms=("Saint Stephen", "(2)", "copy marker", "bootleg"),
    ),
    _Row(
        "replacement_copy_search",
        "Replacement copies: where to look",
        "replacementCopySearchComboBox",
        "Where a damaged source's replacement is looked for",
        (
            ("Library, recovery and recycle bins · Recommended", "library_recovery_and_recycle"),
            ("Library and recovery", "library_and_recovery"),
            ("Library only", "library_only"),
        ),
        terms=("needs good copy", "recycle bin", "@Recycle", "Disco Lady", "recovery"),
    ),
)
PLEX_ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "plex_agent_match_reviewer_override",
        "Plex agent match: reviewer's choice",
        "plexAgentMatchReviewerOverrideComboBox",
        "Whether a reviewer's choice of agent entry overrides a confirmed verdict",
        (
            ("Override with the confirmation · Recommended", "with_confirmation"),
            ("Mismatches only", "mismatch_only"),
        ),
        terms=("guids", "fix match", "override", "match confirmed", "The Other Ones"),
    ),
    _Row(
        "plex_agent_match_identity_check",
        "Plex agent match: identity check",
        "plexAgentMatchIdentityCheckComboBox",
        "Whether same-named candidates are weighed against the files",
        (("Weigh names, descriptions and years · Recommended", "weigh"), ("Off", "off")),
        terms=("disambiguation", "Grateful Dead", "same name", "identity doubt"),
    ),
    _Row(
        "plex_agent_match_file_ids",
        "Plex agent match: files' MusicBrainz ids",
        "plexAgentMatchFileIdsComboBox",
        "What a plan does with files whose MusicBrainz artist id names the wrong act",
        (
            ("List and offer the rewrite · Recommended", "offer_rewrite"),
            ("List only", "flag_only"),
            ("Off", "off"),
        ),
        terms=("MusicBrainz artist id", "rewrite", "wrong id"),
    ),
    _Row(
        "plex_database_backup_check",
        "Plex database backups",
        "plexDatabaseBackupCheckComboBox",
        "Whether Plex's scheduled database backups are checked",
        (("When the folder is reachable · Recommended", "when_reachable"), ("Off", "off")),
        terms=("Plex backup", "-tmp", "database backup", "Butler"),
    ),
    _Row(
        "plex_database_backup_max_age_days",
        "Plex database backups: maximum age",
        "plexDatabaseBackupMaxAgeDaysSpinBox",
        "How old Plex's newest good database backup may be",
        minimum=1,
        maximum=90,
        suffix=" days",
        terms=("Plex backup", "stale backup"),
    ),
    _Row(
        "plex_outage_alert_minutes",
        "Plex outage alert",
        "plexOutageAlertMinutesSpinBox",
        "How long Plex must not answer before a long outage is reported",
        minimum=1,
        maximum=1440,
        suffix=" min",
        terms=("503", "Service Unavailable", "outage", "Plex down"),
    ),
    _Row(
        "plex_health_check_minutes",
        "Plex health check",
        "plexHealthCheckMinutesSpinBox",
        "How often system status asks Plex whether it answers (0: never)",
        minimum=0,
        maximum=120,
        suffix=" min",
        terms=("health", "probe", "Plex status"),
    ),
)
FOLDER_FIELD: Final = "plex_database_folder"
FOLDER_LABEL: Final = "Plex database folder"
FOLDER_OBJECT: Final = "plexDatabaseFolderLineEdit"
ROW_LABELS: Final[dict[str, str]] = {
    **{row.field: row.label for row in (*LIBRARY_ROWS, *PLEX_ROWS)},
    FOLDER_FIELD: FOLDER_LABEL,
}


_FOLDER_ROW = ScalarSettingRow(
    FOLDER_FIELD,
    FOLDER_LABEL,
    FOLDER_OBJECT,
    "Plex's database folder as this computer reaches it",
    "text",
    text="Not set: Plex's database backups are not checked",
    terms=("Plug-in Support", "Databases", "Plex backup", "folder"),
)


class PartB0798SettingsGroup(ScalarSettingsEditors):
    """Damaged-audio, manifest and Plex-health preferences."""

    rows = (
        *(ScalarSettingRow.from_choice_or_number(row) for row in (*LIBRARY_ROWS, *PLEX_ROWS[:3])),
        _FOLDER_ROW,
        *(ScalarSettingRow.from_choice_or_number(row) for row in PLEX_ROWS[3:]),
    )

    @property
    def folder(self) -> QLineEdit:
        return cast(QLineEdit, self.controls[FOLDER_FIELD])

    def add_library_rows(self, form: QFormLayout) -> None:
        self._add_ordered_rows(form, LIBRARY_ROWS)

    def add_plex_rows(self, form: QFormLayout) -> None:
        self._add_ordered_rows(form, (*PLEX_ROWS[:3], _FOLDER_ROW, *PLEX_ROWS[3:]))

    def values(self) -> dict[str, Any]:
        values = super().values()
        if FOLDER_FIELD in values:
            values[FOLDER_FIELD] = values[FOLDER_FIELD] or None
        return values


__all__ = [
    "FOLDER_FIELD",
    "FOLDER_LABEL",
    "FOLDER_OBJECT",
    "LIBRARY_ROWS",
    "PLEX_ROWS",
    "ROW_LABELS",
    "PartB0798SettingsGroup",
]
