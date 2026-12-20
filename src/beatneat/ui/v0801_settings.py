"""Settings rows for RIFF-wrapped MP3s, Plex posters, the regroup's shared containers, Plex's
database backups from its logs and joint credits' tails.

* Settings > Library, below the damaged-source and replacement-copy rows: the RIFF-wrapped MP3
  repair offer.
* Settings > Integrations, below the credited-name and same-name split rows: unfetchable
  and much smaller posters in the Plex check, the copy a cover is uploaded as, the poster audit's
  fetches and misidentified albums, the poster repair's cover choice, the regroup's shared
  containers, Plex's database backups read from its log download, and joint credits' non-act
  tails and single-artist check.

Each row's tooltip, info button and search text come from its settings-reference summary and its
informational (``ui/setting_details/v0801.py``).
"""

from __future__ import annotations

from typing import Final

from PySide6.QtWidgets import QFormLayout

from beatneat.ui.album_choice_settings import _Row
from beatneat.ui.settings_editor_rows import ScalarSettingRow, ScalarSettingsEditors

LIBRARY_ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "riff_wrapped_mp3_repair",
        "Damaged sources: RIFF-wrapped MP3s",
        "riffWrappedMp3RepairComboBox",
        "Whether MPEG audio in a RIFF/WAVE container under an .mp3 name is offered the remux",
        (("Offer the lossless remux · Recommended", "offer"), ("Off", "off")),
        terms=("RIFF", "WAVE", "remux", "invalid start code", "source_recovery_required"),
    ),
)
PLEX_ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "plex_check_unfetchable_poster",
        "Plex check: unfetchable posters",
        "plexCheckUnfetchablePosterComboBox",
        "Whether a Plex poster that cannot be fetched is a difference",
        (
            ("Missing poster · Recommended", "poster_missing"),
            ("Presence only", "presence_only"),
        ),
        terms=("poster_missing", "404", "thumb", "presence_only", "lost poster"),
    ),
    _Row(
        "plex_check_poster_size",
        "Plex check: poster size",
        "plexCheckPosterSizeComboBox",
        "Whether a poster much smaller than the file's cover is a different image",
        (
            ("Smaller is different · Recommended", "smaller_is_different"),
            ("Ignore the size", "ignore"),
        ),
        terms=("small poster", "300 px", "different_image", "The Sign"),
    ),
    _Row(
        "plex_poster_upload_max_pixels",
        "Plex poster copy: longest side",
        "plexPosterUploadMaxPixelsSpinBox",
        "Longest side of the JPEG copy sent for a cover over Plex's 10 MB limit",
        minimum=600,
        maximum=8192,
        suffix=" px",
        terms=("10 MB", "upload limit", "re-encode", "poster upload"),
    ),
    _Row(
        "plex_poster_upload_jpeg_quality",
        "Plex poster copy: JPEG quality",
        "plexPosterUploadJpegQualitySpinBox",
        "JPEG quality of the copy sent for a cover over Plex's 10 MB limit",
        minimum=50,
        maximum=100,
        terms=("JPEG", "quality", "10 MB", "poster upload"),
    ),
    _Row(
        "plex_poster_audit_workers",
        "Plex poster audit: fetches at once",
        "plexPosterAuditWorkersSpinBox",
        "How many album posters the poster audit fetches at once",
        minimum=1,
        maximum=16,
        terms=("plex.posters.audit", "poster audit", "workers", "parallel"),
    ),
    _Row(
        "plex_poster_misidentified_check",
        "Plex poster audit: misidentified albums",
        "plexPosterMisidentifiedCheckComboBox",
        "When an album without a poster or any embedded cover is called misidentified",
        (
            ("Folder and placeholder tags · Recommended", "folder_and_placeholders"),
            ("Placeholder tags only", "placeholders_only"),
            ("Off", "off"),
        ),
        terms=("misidentified", "[Unknown Album]", "placeholder", "deep research"),
    ),
    _Row(
        "plex_poster_repair_cover_choice",
        "Plex poster repair: cover choice",
        "plexPosterRepairCoverChoiceComboBox",
        "Which embedded cover the poster repair uploads for an album",
        (
            ("Strict majority · Recommended", "strict_majority"),
            ("The most common cover", "plurality"),
        ),
        terms=("covers_disagree", "majority", "plex.posters.repair", "plurality"),
    ),
    _Row(
        "plex_regroup_shared_containers",
        "Plex regroup: shared containers",
        "plexRegroupSharedContainersComboBox",
        "What the regroup does with a container that also holds other tracks",
        (
            ("Move the album's tracks · Recommended", "move_tracks"),
            ("Refuse", "refuse"),
        ),
        terms=("shared_container", "Wanted! The Outlaws", "album_split", "regroup"),
    ),
    _Row(
        "plex_database_backup_fallback",
        "Plex database backups: from Plex's logs",
        "plexDatabaseBackupFallbackComboBox",
        "Whether Plex's backups are read from its log download when the folder is unavailable",
        (("From Plex's logs · Recommended", "plex_logs"), ("Off", "off")),
        terms=("Download Logs", "diagnostics", "butler", "not_configured", "-tmp"),
    ),
    _Row(
        "plex_database_backup_log_hours",
        "Plex database backups: log reads",
        "plexDatabaseBackupLogHoursSpinBox",
        "How many hours the database-backup answer from Plex's logs is reused",
        minimum=1,
        maximum=168,
        suffix=" h",
        terms=("log download", "Plex backup", "cached"),
    ),
    _Row(
        "joint_credit_non_act_tails",
        "Joint credits: non-act tails",
        "jointCreditNonActTailsComboBox",
        "Whether 'and His Orchestra' or '& Family' counts as an act of its own",
        (("Not acts · Recommended", "not_acts"), ("Split them as acts", "split")),
        terms=("His Orchestra", "Family", "non_act_tail", "single_act"),
    ),
    _Row(
        "joint_credit_single_artist_check",
        "Joint credits: single-artist check",
        "jointCreditSingleArtistCheckComboBox",
        "Whether a MusicBrainz artist named as the whole credit makes it one act",
        (
            ("Search MusicBrainz artists · Recommended", "artist_search"),
            ("Off", "off"),
        ),
        terms=("Crazy Horse", "whole_credit_artist", "artist search", "alias", "single_act"),
    ),
)
# 0.8.59: the folder names that hold part of a library (never an artist or an album), below the
# misidentified-albums row they refine.
CONTAINER_ROW: Final = ScalarSettingRow(
    "library_container_folders",
    "Library container folders",
    "libraryContainerFoldersLineEdit",
    "Folder names that hold part of a library and never name an artist or an album",
    "text",
    text="Music, My Music, Unsorted, Downloads, Backups",
    text_limit=4000,
    terms=("container", "bucket", "folder artist", "misidentified", "live show", "folder names"),
)
_PLEX_FORM_ROWS: Final[tuple[_Row | ScalarSettingRow, ...]] = tuple(
    item
    for row in PLEX_ROWS
    for item in ((row, CONTAINER_ROW) if row.field == "plex_poster_misidentified_check" else (row,))
)
ROW_LABELS: Final[dict[str, str]] = {
    row.field: row.label for row in (*LIBRARY_ROWS, *_PLEX_FORM_ROWS)
}


class V0801SettingsGroup(ScalarSettingsEditors):
    """Build, load and read the RIFF-wrapped MP3, poster, regroup, backup and joint-credit rows
    of two Settings forms, and (0.8.59) the library container folders."""

    rows = (
        *(ScalarSettingRow.from_choice_or_number(row) for row in (*LIBRARY_ROWS, *PLEX_ROWS)),
        CONTAINER_ROW,
    )

    def add_library_rows(self, form: QFormLayout) -> None:
        self._add_ordered_rows(form, LIBRARY_ROWS)

    def add_plex_rows(self, form: QFormLayout) -> None:
        self._add_ordered_rows(form, _PLEX_FORM_ROWS)


__all__ = ["CONTAINER_ROW", "LIBRARY_ROWS", "PLEX_ROWS", "ROW_LABELS", "V0801SettingsGroup"]
