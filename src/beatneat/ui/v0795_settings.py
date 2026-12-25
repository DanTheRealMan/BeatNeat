"""Settings rows for the edition-recording, billing, radio-edit, joint-album and
compilation-frame rules, the rule-conflict detector and the SQLite library.

* Settings > Naming, below the rows of ``ui/curation_rule_0794_settings.py``
  (:class:`CurationRule0795SettingsGroup`): the recording's own first release over an edition a
  rule names (``album_choice_edition_recording``), the act's own billing name
  (``artist_name_release_billing``), a radio edit as a recording of its own
  (``album_choice_radio_edit_recording``), a joint album's album artist as the whole joint credit
  (``album_artist_joint_album``) and an album write that aligns the compilation frames
  (``album_write_original_frames``). The tie-in rule of representative covers
  (``representative_cover_tie_in``) is a row of the representative covers
  (``ui/representative_cover_settings.py``).
* Settings > Naming, below them (:class:`RuleConflictSettingsGroup`): the rule-conflict
  detector's update policy and decision evidence, and the *Rule conflicts* row that shows what
  the current settings allow (``application/rule_conflicts.py``), so the rules cannot be
  configured to conflict. An unresolvable conflict is shown as a warning and refused on Save.
* Settings > Appearance & diagnostics, below the update checks (:class:`SqliteSettingsGroup`):
  which SQLite library BeatNeat runs on and whether it keeps it current.

Each row's tooltip, info button and search text come from its settings-reference summary and its
informational (``ui/setting_info.py``, ``ui/setting_details/v0795.py``).
"""

from __future__ import annotations

from typing import Any, Final

from PySide6.QtWidgets import QComboBox, QFormLayout, QLabel, QWidget

from beatneat.application import rule_conflicts
from beatneat.config import UserSettings
from beatneat.ui.album_choice_settings import _Row
from beatneat.ui.rule_names import conflict_lines, conflict_status
from beatneat.ui.settings_captions import choice_caption, field_caption
from beatneat.ui.settings_deferred import DeferredDisplayRow
from beatneat.ui.settings_workspace import read_only_status, set_search_terms

NAMING_ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "album_choice_edition_recording",
        "Ruled edition with another recording",
        "albumChoiceEditionRecordingComboBox",
        "Whether an edition a rule names that carries another recording than the file is taken",
        (
            ("The recording's own first release · Recommended", "recording_first_release"),
            ("The ruled edition whatever it carries", "ruled_edition"),
        ),
        terms=("ruled edition", "re-recording", "recording rule", "Hey Kids"),
    ),
    _Row(
        "artist_name_release_billing",
        "Act billed shorter than Plex",
        "artistNameReleaseBillingComboBox",
        "Whether an act a release bills by a shorter name than its Plex artist keeps that billing",
        (
            ("The release's own billing · Recommended", "release_credit"),
            ("The Plex artist's name", "plex_name"),
        ),
        terms=("billing name", "Nilsson", "Harry Nilsson", "Plex name"),
    ),
    _Row(
        "album_choice_radio_edit_recording",
        "Radio edit on a collection",
        "albumChoiceRadioEditRecordingComboBox",
        "Whether a collection is taken for a radio edit only when it carries the same edit",
        (
            ("The edit's own first release · Recommended", "edit_first_release"),
            ("A collection with any take of the song", "collection_any_take"),
        ),
        terms=("radio edit", "single edit", "edit", "collection"),
    ),
    _Row(
        "album_artist_joint_album",
        "Joint album's album artist",
        "albumArtistJointAlbumComboBox",
        "Whether a joint album's album artist is the whole joint credit or the track's own act",
        (
            ("The whole joint credit · Recommended", "joint_credit"),
            ("The track's own act", "track_act"),
        ),
        terms=("joint album", "collaboration", "duet album", "album artist"),
    ),
    _Row(
        "album_write_original_frames",
        "Compilation frames on an album write",
        "albumWriteOriginalFramesComboBox",
        "Whether an album write aligns the original date and clears the compilation flag and "
        "Various Artists sort",
        (
            ("Align with the album · Recommended", "align"),
            ("Preserve them byte for byte", "preserve"),
        ),
        terms=(
            "original date",
            "original year",
            "TDOR",
            "compilation flag",
            "TCMP",
            "album artist sort",
            "Plex split album",
        ),
    ),
)
RULE_CONFLICT_ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "rule_conflict_updates",
        "Rules without a winner",
        "ruleConflictUpdatesComboBox",
        "Whether a settings change that leaves rules without a winner is saved",
        (
            ("Refuse rules without a winner · Recommended", "refuse_unresolvable"),
            ("Save and list them", "warn_only"),
        ),
        terms=("rule conflict", "conflicting rules", "precedence", "unresolvable"),
    ),
    _Row(
        "rule_conflict_evidence",
        "Rule conflict evidence",
        "ruleConflictEvidenceComboBox",
        "Whether a decision two rules disagreed on records both rules and the winner",
        (
            ("Record the conflict · Recommended", "record"),
            ("Follow the precedence silently", "off"),
        ),
        terms=("rule conflict", "rule_conflict", "precedence evidence"),
    ),
)
SQLITE_ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "sqlite_library",
        "SQLite library",
        "sqliteLibraryComboBox",
        "Which SQLite library BeatNeat runs on (applies after a restart)",
        (
            ("Bundled current SQLite · Recommended", "bundled"),
            ("Python's own SQLite", "python"),
        ),
        terms=("sqlite", "database engine", "pysqlite3", "sqlite version"),
    ),
    _Row(
        "sqlite_auto_update",
        "SQLite updates",
        "sqliteAutoUpdateComboBox",
        "Whether BeatNeat checks SQLite's releases and updates the bundled SQLite",
        (
            ("Check and update automatically · Recommended", "automatic"),
            ("Check and notify only", "notify"),
            ("Never check", "off"),
        ),
        terms=("sqlite update", "update sqlite", "new sqlite version", "sqlite release"),
    ),
)
RULE_CONFLICT_STATUS_ROW: Final = "Rule conflicts"
ROW_LABELS: Final[dict[str, str]] = {
    row.field: row.label for row in (*NAMING_ROWS, *RULE_CONFLICT_ROWS, *SQLITE_ROWS)
}


class _ComboRows:
    rows: tuple[_Row, ...] = ()
    search_prefix: tuple[str, ...] = ()

    def __init__(self, settings: UserSettings, fields: tuple[str, ...] | None = None) -> None:
        self._rows = tuple(row for row in self.rows if fields is None or row.field in fields)
        self.controls: dict[str, QComboBox] = {}
        for row in self._rows:
            combo = QComboBox()
            for label, value in row.choices:
                combo.addItem(choice_caption(row.field, value, label), value)
            combo.setObjectName(row.object_name)
            combo.setAccessibleName(row.accessible)
            if row.terms:
                set_search_terms(combo, *self.search_prefix, *row.terms)
            self.controls[row.field] = combo
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        self._add_ordered_rows(form, self._rows)

    def _add_ordered_rows(self, form: QFormLayout, rows: tuple[_Row, ...]) -> None:
        for row in rows:
            form.addRow(field_caption(row.field, row.label), self.controls[row.field])

    def set_values(self, settings: UserSettings) -> None:
        for row in self._rows:
            control = self.controls[row.field]
            control.setCurrentIndex(max(control.findData(getattr(settings, row.field)), 0))

    def values(self) -> dict[str, Any]:
        """The UserSettings fields these controls own."""

        return {row.field: str(self.controls[row.field].currentData()) for row in self._rows}

    def field_widgets(self) -> dict[str, QWidget]:
        return dict(self.controls)


class CurationRule0795SettingsGroup(_ComboRows):
    """Settings > Naming: the edition-recording, billing, radio-edit, joint-album and
    compilation-frame rules."""

    rows = NAMING_ROWS
    search_prefix = ("album choice", "curation rule")


class RuleConflictSettingsGroup(_ComboRows):
    """Settings > Naming: the rule-conflict detector's rows and its status."""

    rows = RULE_CONFLICT_ROWS
    search_prefix = ("rule conflicts",)
    search_terms: Final[dict[str, tuple[str, ...]]] = {
        row.field: ("rule conflicts", *row.terms) for row in RULE_CONFLICT_ROWS
    }
    displays: Final = (
        DeferredDisplayRow(
            "ruleConflictStatusLabel",
            RULE_CONFLICT_STATUS_ROW,
            "Rule conflicts, conflicting rules and which rule takes precedence.",
        ),
    )

    def __init__(self, settings: UserSettings, latest: UserSettings | None = None) -> None:
        self.status: QLabel = read_only_status("", self.displays[0].control)
        self.status.setAccessibleName("Rule conflicts the current settings allow")
        self.status.setWordWrap(True)
        set_search_terms(self.status, "rule conflicts", "conflicting rules", "precedence")
        super().__init__(settings)
        self.show_conflicts(latest or settings)

    def add_rows(self, form: QFormLayout) -> None:
        super().add_rows(form)
        form.addRow(RULE_CONFLICT_STATUS_ROW, self.status)

    def show_conflicts(self, settings: UserSettings) -> list[rule_conflicts.RuleConflict]:
        """The status row for ``settings`` (saved or about to be): the danger tone when a
        conflict has no winner; the full list in the tooltip. Rules are named by their setting
        label (``settings.conflicts`` gives the same names without quotation marks)."""

        conflicts = rule_conflicts.detect(settings)
        self.status.setText(conflict_status(conflicts))
        self.status.setToolTip("\n".join(conflict_lines(conflicts)))
        bad = rule_conflicts.unresolvable(conflicts)
        self.status.setProperty("tone", "danger" if bad else "neutral")
        style = self.status.style()
        if style is not None:
            style.unpolish(self.status)
            style.polish(self.status)
        return conflicts


class SqliteSettingsGroup(_ComboRows):
    """Settings > Appearance & diagnostics: the SQLite library and its updates."""

    rows = SQLITE_ROWS
    search_prefix = ("sqlite",)


__all__ = [
    "NAMING_ROWS",
    "ROW_LABELS",
    "RULE_CONFLICT_ROWS",
    "RULE_CONFLICT_STATUS_ROW",
    "SQLITE_ROWS",
    "CurationRule0795SettingsGroup",
    "RuleConflictSettingsGroup",
    "SqliteSettingsGroup",
]
