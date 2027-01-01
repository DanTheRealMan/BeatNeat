"""Settings rows for the write path and accuracy.

* Settings > Naming, below the non-music content and speech rows: Reviewer values
  (``manual_value_convergence``), Album artist convergence: scope and spelling
  (``album_artist_convergence_scope``, ``album_artist_convergence_spelling``), Repeated titles
  (``title_repeat_suffix``), Display-only spellings (``write_display_only_spelling``), Film
  premiere dates (``album_date_film_premiere``), Stereo re-recordings and the first stereo year
  (``stereo_rerecording_signal``, ``stereo_era_first_year``);
* Settings > Fingerprinting, below the short-clip rows: Fingerprint decode fallback
  (``fingerprint_decode_fallback``) and Windowed fingerprint comparison
  (``fingerprint_window_compare``);
* Settings > Integrations, below the tranche rows: Tranche source checks
  (``tranche_source_checks``), Damaged sources in the receipt
  (``tranche_damaged_source_report``), Taken file names (``tranche_filename_collisions``) and Two
  approvals seconds apart (``approval_conflict_seconds``);
* Settings > Safety, below Backup strategy: Frames-only write backups (``frames_only_backup``).

Each row's info button and search text come from its settings-reference row and its
informational (``ui/setting_details/v0797a.py``).
"""

from __future__ import annotations

from typing import Final

from PySide6.QtWidgets import QFormLayout

from beatneat.ui import messages_write_safety as safety
from beatneat.ui.settings_captions import field_caption
from beatneat.ui.settings_editor_rows import ScalarSettingRow, ScalarSettingsEditors

CHOICES: Final[dict[str, tuple[tuple[str, str], ...]]] = {
    "manual_value_convergence": (
        ("Write them as given · Recommended", "write_as_given"),
        ("Converge them and record the substitution", "record_substitution"),
    ),
    "album_artist_convergence_scope": (
        ("Only the same act · Recommended", "same_act"),
        ("Any related name on the album", "album_title"),
    ),
    "album_artist_convergence_spelling": (
        ("The preferred spelling order · Recommended", "owner_order"),
        ("The spelling most copies use", "library_majority"),
    ),
    "title_repeat_suffix": (
        ("Number the later copies · Recommended", "numbered"),
        ("Leave them as they are", "off"),
    ),
    "write_display_only_spelling": (
        ("Write them when decided · Recommended", "when_decided"),
        ("Never", "never"),
    ),
    "album_date_film_premiere": (
        ("Ignore a premiere · Recommended", "ignore"),
        ("Accept it", "allow"),
    ),
    "stereo_rerecording_signal": (
        ("Hold for Review · Recommended", "hold"),
        ("Note it only", "report"),
        ("Do not check", "off"),
    ),
    "fingerprint_decode_fallback": (
        ("Decode and fingerprint again · Recommended", "decode_on_failure"),
        ("Keep fpcalc's own result", "raw_only"),
    ),
    "fingerprint_window_compare": (
        ("On · Recommended", "on"),
        ("Off", "off"),
    ),
    "tranche_source_checks": (
        ("Check them during the freeze · Recommended", "run_missing"),
        ("Refuse them at the write", "refuse"),
    ),
    "tranche_damaged_source_report": (
        ("With replacement copies · Recommended", "with_candidates"),
        ("The damaged files only", "list_only"),
    ),
    "tranche_filename_collisions": tuple(
        (msg.text, value) for value, msg in safety.NAME_CHOICES.items()
    ),
    "frames_only_backup": (
        ("Keep the backup for Undo · Recommended", "retain"),
        ("Follow the backup strategy", "backup_strategy"),
    ),
}
# Number fields: (minimum, maximum, suffix).
NUMBERS: Final[dict[str, tuple[int, int, str]]] = {
    "approval_conflict_seconds": (1, 60, " s"),
    "stereo_era_first_year": (1955, 1970, ""),
}
ROW_LABELS: Final[dict[str, str]] = {
    "manual_value_convergence": "Reviewer values",
    "album_artist_convergence_scope": "Album artist convergence: scope",
    "album_artist_convergence_spelling": "Album artist convergence: spelling",
    "title_repeat_suffix": "Repeated titles",
    "write_display_only_spelling": "Display-only spellings",
    "album_date_film_premiere": "Film premiere dates",
    "stereo_rerecording_signal": "Stereo re-recordings",
    "stereo_era_first_year": "First stereo year",
    "fingerprint_decode_fallback": "Fingerprint decode fallback",
    "fingerprint_window_compare": "Windowed fingerprint comparison",
    "tranche_source_checks": "Tranche source checks",
    "tranche_damaged_source_report": "Damaged sources in the receipt",
    "tranche_filename_collisions": "Taken file names",
    "approval_conflict_seconds": "Two approvals seconds apart",
    "frames_only_backup": "Frames-only write backups",
}
_CONTROLS: Final[dict[str, tuple[str, str, tuple[str, ...]]]] = {
    "manual_value_convergence": (
        "manualValueConvergenceComboBox",
        "Whether a reviewer's own values are written as given",
        ("reviewer", "as given", "value_substituted", "Go-Go's", "Chicago"),
    ),
    "album_artist_convergence_scope": (
        "albumArtistConvergenceScopeComboBox",
        "Which copies of an album an album artist converges to",
        ("same act", "release group", "MusicBrainz artist", "MC Hammer", "Brandy"),
    ),
    "album_artist_convergence_spelling": (
        "albumArtistConvergenceSpellingComboBox",
        "Which spelling of one act an album artist converges to",
        ("Plex name", "preferred spelling", "billing", "Library majority"),
    ),
    "title_repeat_suffix": (
        "titleRepeatSuffixComboBox",
        "Whether a title repeated inside one album or show is numbered",
        ("(2)", "Saint Stephen", "Jam", "bootleg"),
    ),
    "write_display_only_spelling": (
        "writeDisplayOnlySpellingComboBox",
        "Whether a decided spelling that differs only in display is written",
        ("case", "apostrophe", "ellipsis", "display_equal_written"),
    ),
    "album_date_film_premiere": (
        "albumDateFilmPremiereComboBox",
        "Whether a film's premiere date may date its soundtrack",
        ("premiere", "Wikidata", "Pretty in Pink", "soundtrack"),
    ),
    "stereo_rerecording_signal": (
        "stereoRerecordingSignalComboBox",
        "What a stereo copy of a song first released before stereo does",
        ("mono", "stereo", "re-recording", "Four Aces"),
    ),
    "stereo_era_first_year": (
        "stereoEraFirstYearSpinBox",
        "The first year a release can be in stereo",
        ("1958", "stereo era", "mono"),
    ),
    "fingerprint_decode_fallback": (
        "fingerprintDecodeFallbackComboBox",
        "Whether a fingerprint fpcalc cannot finish is taken from the decoded audio",
        ("ffmpeg", "corrupt frame", "fpcalc", "decode"),
    ),
    "fingerprint_window_compare": (
        "fingerprintWindowCompareComboBox",
        "Whether two fingerprints are compared in 15-second windows",
        ("windows", "mix", "edit", "other recording", "15 seconds"),
    ),
    "tranche_source_checks": (
        "trancheSourceChecksComboBox",
        "Whether a tranche audits and fingerprints its unchecked files during the freeze",
        ("integrity check", "integrity audit", "source_recovery_required", "freeze", "fingerprint"),
    ),
    "tranche_damaged_source_report": (
        "trancheDamagedSourceReportComboBox",
        "Whether a tranche receipt lists replacement copies for damaged sources",
        ("needs_good_copy", "damaged", "replacement", "fingerprint twin"),
    ),
    "tranche_filename_collisions": (
        "trancheFilenameCollisionsComboBox",
        "What a write does when its standardized file name is taken",
        (
            "collision",
            "duplicate",
            "numbered name",
            "same audio",
            "attention only",
            "duplicates lane",
            "skip",
            "ask",
        ),
    ),
    "approval_conflict_seconds": (
        "approvalConflictSecondsSpinBox",
        "Seconds within which a second approval of one file is flagged",
        ("approval_conflict", "superseded", "same second"),
    ),
    "frames_only_backup": (
        "framesOnlyBackupComboBox",
        "Whether a frames-only write keeps its backup for Undo",
        ("Undo", "backup", "frames_only", "review.undo"),
    ),
}
NAMING_FIELDS: Final = (
    "manual_value_convergence",
    "album_artist_convergence_scope",
    "album_artist_convergence_spelling",
    "title_repeat_suffix",
    "write_display_only_spelling",
    "album_date_film_premiere",
    "stereo_rerecording_signal",
    "stereo_era_first_year",
)
FINGERPRINT_FIELDS: Final = ("fingerprint_decode_fallback", "fingerprint_window_compare")
INTEGRATION_FIELDS: Final = (
    "tranche_source_checks",
    "tranche_damaged_source_report",
    "tranche_filename_collisions",
    "approval_conflict_seconds",
)
SAFETY_FIELDS: Final = ("frames_only_backup",)


def _editor_rows() -> tuple[ScalarSettingRow, ...]:
    rows = []
    for field, (object_name, accessible, terms) in _CONTROLS.items():
        minimum, maximum, suffix = NUMBERS.get(field, (0, 0, ""))
        rows.append(
            ScalarSettingRow(
                field,
                ROW_LABELS[field],
                object_name,
                accessible,
                "number" if field in NUMBERS else "choice",
                CHOICES.get(field, ()),
                minimum=minimum,
                maximum=maximum,
                suffix=suffix,
                terms=terms,
            )
        )
    return tuple(rows)


class WritePath0797aSettingsGroup(ScalarSettingsEditors):
    """Build, load and read the write-path and accuracy rows of the Settings forms."""

    rows = _editor_rows()

    def _add(self, form: QFormLayout, fields: tuple[str, ...]) -> None:
        for field in fields:
            form.addRow(field_caption(field, ROW_LABELS[field]), self.controls[field])

    def add_naming_rows(self, form: QFormLayout) -> None:
        self._add(form, NAMING_FIELDS)

    def add_fingerprint_rows(self, form: QFormLayout) -> None:
        self._add(form, FINGERPRINT_FIELDS)

    def add_integration_rows(self, form: QFormLayout) -> None:
        self._add(form, INTEGRATION_FIELDS)

    def add_safety_rows(self, form: QFormLayout) -> None:
        self._add(form, SAFETY_FIELDS)


__all__ = ["CHOICES", "NUMBERS", "ROW_LABELS", "WritePath0797aSettingsGroup"]
