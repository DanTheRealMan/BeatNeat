"""Settings rows for user-data restores, MusicBrainz mirror outages, a dateless album write's
compilation frames, same-name acts and joint credits' ids.

* Settings > Library, below the duplicates' user-data rows: the user-data audit's and restore's
  backup cache, plan reuse, live Plex lookup and parallel reads.
* Settings > Providers, below the per-provider rates (the MusicBrainz mirror's rows): what a
  lookup does while the mirror does not answer, how long it waits, the health check and the
  outage alert.
* Settings > Naming, below the compilation-frames rows: a dateless album write's compilation
  frames.
* Settings > Integrations, below the Plex agent-match and health rows: same-name acts and their
  catalog titles; joint credits whose MusicBrainz ids name one member and where the members' ids
  come from.

Each row's tooltip, info button and search text come from its settings-reference summary and its
informational (``ui/setting_details/v0799.py``).
"""

from __future__ import annotations

from typing import Final

from PySide6.QtWidgets import QFormLayout

from beatneat.ui.album_choice_settings import _Row
from beatneat.ui.settings_editor_rows import ScalarSettingRow, ScalarSettingsEditors

LIBRARY_ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "duplicate_user_data_backup_cache",
        "User-data restore: backup reads",
        "duplicateUserDataBackupCacheComboBox",
        "Whether a Plex database backup is read once and kept while the server runs",
        (
            ("Keep each backup's read · Recommended", "server_lifetime"),
            ("Read it every time", "off"),
        ),
        terms=("Plex backup", "user data", "restore", "cache", "library.db"),
    ),
    _Row(
        "duplicate_user_data_restore_plan",
        "User-data restore: execute",
        "duplicateUserDataRestorePlanComboBox",
        "Whether the restore's execute reuses the preview's plan",
        (
            ("Reuse the preview's plan · Recommended", "reuse_preview"),
            ("Plan again", "replan"),
        ),
        terms=("user data", "restore", "plan", "re-plan", "preview"),
    ),
    _Row(
        "duplicate_user_data_live_lookup",
        "User-data restore: Plex lookup",
        "duplicateUserDataLiveLookupComboBox",
        "How the retained copies' current Plex data is read",
        (
            ("By the backup's rating keys · Recommended", "backup_keys_first"),
            ("One path lookup per copy", "paths"),
        ),
        terms=("rating key", "Plex", "user data", "path lookup"),
    ),
    _Row(
        "duplicate_user_data_read_workers",
        "User-data restore: parallel reads",
        "duplicateUserDataReadWorkersSpinBox",
        "How many files on the share are checked or read at once",
        minimum=1,
        maximum=32,
        terms=("parallel", "NAS", "recovery", "frames", "user data"),
    ),
)
PROVIDER_ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "musicbrainz_mirror_fallback",
        "MusicBrainz mirror: when it is down",
        "musicbrainzMirrorFallbackComboBox",
        "What a lookup does while the MusicBrainz mirror does not answer",
        (
            ("Ask musicbrainz.org at 1 request/s · Recommended", "public_rate_limited"),
            ("Wait for the mirror", "wait"),
            ("Fail", "fail"),
        ),
        terms=("mirror", "WSL", "transport failed", "cooldown", "fallback", "musicbrainz.org"),
    ),
    _Row(
        "musicbrainz_mirror_wait_seconds",
        "MusicBrainz mirror: longest wait",
        "musicbrainzMirrorWaitSecondsSpinBox",
        "How long a lookup waits for the mirror under 'Wait for the mirror'",
        minimum=10,
        maximum=3600,
        suffix=" s",
        terms=("mirror", "wait", "Solr", "503"),
    ),
    _Row(
        "musicbrainz_mirror_health_check_minutes",
        "MusicBrainz mirror: health check",
        "musicbrainzMirrorHealthCheckMinutesSpinBox",
        "How often system status asks the mirror whether it answers (0: never)",
        minimum=0,
        maximum=120,
        suffix=" min",
        terms=("mirror", "health", "probe", "system status"),
    ),
    _Row(
        "musicbrainz_mirror_alert_minutes",
        "MusicBrainz mirror: outage alert",
        "musicbrainzMirrorAlertMinutesSpinBox",
        "How long the mirror must not answer before a long outage is reported",
        minimum=1,
        maximum=1440,
        suffix=" min",
        terms=("mirror", "outage", "down", "alert"),
    ),
)
NAMING_ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "album_frames_without_date",
        "Compilation frames without a date",
        "albumFramesWithoutDateComboBox",
        "What an album write does to a dateless file's compilation frames",
        (
            ("Clear the compilation frames · Recommended", "clear_compilation_frames"),
            ("Leave them", "skip"),
        ),
        terms=("TCMP", "compilation flag", "TSO2", "no date", "no_album_frame_plan"),
    ),
)
PLEX_ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "plex_agent_match_same_name_acts",
        "Plex agent match: same-name acts",
        "plexAgentMatchSameNameActsComboBox",
        "Whether a file whose own id names another act of the same name is kept apart",
        (
            ("Keep same-name acts apart · Recommended", "keep_apart"),
            ("Offer every contradicting file", "rewrite_all"),
        ),
        terms=("same name", "The Other Ones", "Holiday", "distinct act", "minority"),
    ),
    _Row(
        "plex_agent_match_catalog_titles",
        "Plex agent match: catalog titles",
        "plexAgentMatchCatalogTitlesComboBox",
        "Whether each act's release-group and recording titles are compared with the file",
        (("Compare catalog titles · Recommended", "compare"), ("Profiles only", "off")),
        terms=("release group", "recording", "catalog", "title"),
    ),
    _Row(
        "plex_check_joint_credit_ids",
        "Plex check: joint credits' ids",
        "plexCheckJointCreditIdsComboBox",
        "Whether a joint credit whose MusicBrainz ids name one member is diagnosed",
        (
            ("Diagnose and offer the id rewrite · Recommended", "diagnose_and_offer"),
            ("Diagnose only", "diagnose_only"),
            ("Off", "off"),
        ),
        terms=("joint credit", "Eric Burdon & War", "member", "MusicBrainz id", "resync"),
    ),
    _Row(
        "joint_credit_ids_lookups",
        "Joint credits: members' ids",
        "jointCreditIdsLookupsComboBox",
        "Where the joint-credit rewrite finds the members' MusicBrainz ids",
        (
            ("Cached, then a lookup · Recommended", "cached_then_lookup"),
            ("Cached answers only", "cached_only"),
        ),
        terms=("artist credit", "member ids", "release", "recording"),
    ),
)
ROW_LABELS: Final[dict[str, str]] = {
    row.field: row.label for row in (*LIBRARY_ROWS, *PROVIDER_ROWS, *NAMING_ROWS, *PLEX_ROWS)
}


class V0799SettingsGroup(ScalarSettingsEditors):
    """Build, load and read the user-data, mirror, compilation-frame and agent-match rows of
    four Settings forms."""

    rows = tuple(
        ScalarSettingRow.from_choice_or_number(row)
        for row in (*LIBRARY_ROWS, *PROVIDER_ROWS, *NAMING_ROWS, *PLEX_ROWS)
    )

    def add_library_rows(self, form: QFormLayout) -> None:
        self._add_ordered_rows(form, LIBRARY_ROWS)

    def add_provider_rows(self, form: QFormLayout) -> None:
        self._add_ordered_rows(form, PROVIDER_ROWS)

    def add_naming_rows(self, form: QFormLayout) -> None:
        self._add_ordered_rows(form, NAMING_ROWS)

    def add_plex_rows(self, form: QFormLayout) -> None:
        self._add_ordered_rows(form, PLEX_ROWS)


__all__ = [
    "LIBRARY_ROWS",
    "NAMING_ROWS",
    "PLEX_ROWS",
    "PROVIDER_ROWS",
    "ROW_LABELS",
    "V0799SettingsGroup",
]
