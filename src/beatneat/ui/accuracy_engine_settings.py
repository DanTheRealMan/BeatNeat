"""Settings > Naming: the accuracy engine, below the release-rule rows.

Each row is a default with a selectable alternative: the earliest release that qualifies under
the album-choice rules across every recording of the file's own version, how many recordings the
resolver may read from MusicBrainz, whether a release it moves up waits for Review, whether
proposals carrying a release flag can lead Review, the file's own recording deciding its version,
the length within which two recordings are one performance, the fingerprint and tags overruling a
conflicting file name, and proposals that only repeat a tagger's identity the file's own names
contradict (``application/accuracy_engine.py``; docs/album-choice-rules.md). Each row's tooltip,
info button and search text come from its settings-reference summary and its informational
(``ui/setting_info.py``, ``ui/setting_details/accuracy_engine.py``).
"""

from __future__ import annotations

from typing import Any, Final

from PySide6.QtWidgets import QComboBox, QFormLayout, QSpinBox, QWidget

from beatneat.config import UserSettings
from beatneat.ui.album_choice_settings import _Row
from beatneat.ui.settings_workspace import set_search_terms

ROWS: Final[tuple[_Row, ...]] = (
    _Row(
        "album_choice_earliest_release",
        "Earliest qualifying release",
        "albumChoiceEarliestReleaseComboBox",
        "Which release leads: the earliest qualifying one across the song's matching recordings",
        (
            ("The earliest qualifying release · Recommended", "earliest_qualifying"),
            ("Research's first proposal", "research_order"),
        ),
        terms=("earliest release", "first release", "original release", "resolver"),
    ),
    _Row(
        "album_choice_earliest_release_lookups",
        "Recordings the resolver may read",
        "albumChoiceEarliestReleaseLookupsSpinBox",
        "MusicBrainz recordings the earliest-release resolver may read per track beyond research",
        minimum=0,
        maximum=12,
        suffix=" recordings",
        terms=("MusicBrainz", "lookups", "requests", "resolver"),
    ),
    _Row(
        "album_choice_earliest_release_lead",
        "Release the resolver moved up",
        "albumChoiceEarliestReleaseLeadComboBox",
        "Whether a release the accuracy engine moved up waits for Review",
        (
            ("Waits for Review · Recommended", "review"),
            ("Full Auto's usual proof decides", "normal_gates"),
        ),
        terms=("Full Auto", "Review", "resolver"),
    ),
    _Row(
        "album_choice_negative_marker_routing",
        "Flagged proposals",
        "albumChoiceNegativeMarkerRoutingComboBox",
        "Whether a proposal with a release flag can lead Review while a clean release is known",
        (
            ("Never lead while a clean release is known · Recommended", "earliest_clean"),
            ("Also when only the date is reduced", "including_date_marks"),
            ("Only the flagged-release order", "flagged_only"),
        ),
        terms=("postdates", "catalog only", "bonus", "hits collection", "remake"),
    ),
    _Row(
        "album_choice_version_identity",
        "Version identity",
        "albumChoiceVersionIdentityComboBox",
        "Whether the file's own recording (fingerprint and length) decides its version",
        (
            ("The file's own recording · Recommended", "own_recording"),
            ("Research's order", "research_order"),
        ),
        terms=("live", "remix", "re-recording", "version", "fingerprint"),
    ),
    _Row(
        "album_choice_version_tolerance_seconds",
        "Same performance within",
        "albumChoiceVersionToleranceSecondsSpinBox",
        "Length difference within which two recordings count as one performance",
        minimum=1,
        maximum=60,
        suffix=" s",
        terms=("length", "duration", "version", "tolerance"),
    ),
    _Row(
        "album_choice_fingerprint_identity",
        "Fingerprint against the file name",
        "albumChoiceFingerprintIdentityComboBox",
        "Whether the fingerprint and tags agreeing overrule a file name that names another song",
        (
            ("The fingerprint and tags, for Review · Recommended", "over_file_name"),
            ("The file name vetoes them", "file_name_vetoes"),
        ),
        terms=("file name", "identity", "fingerprint", "AcoustID"),
    ),
    # 0.7.90: a tagger's identity the file's own names contradict.
    _Row(
        "research_embedded_identity_conflict",
        "Tagger's identity against the file name",
        "researchEmbeddedIdentityConflictComboBox",
        "Whether proposals that only repeat a tagger's tags the file and folder names "
        "contradict wait for Review",
        (
            ("Hold them for Review · Recommended", "review"),
            ("Trust the tags", "off"),
        ),
        terms=("tagger", "Media Center", "AcoustID id", "MusicBrainz id", "file name", "folder"),
    ),
)
ROW_LABELS: Final[dict[str, str]] = {row.field: row.label for row in ROWS}


class AccuracyEngineSettingsGroup:
    """Settings > Naming: the accuracy engine, below the release-rule rows."""

    search_prefix = ("accuracy engine",)

    def __init__(self, settings: UserSettings, fields: tuple[str, ...] | None = None) -> None:
        self._rows = tuple(row for row in ROWS if fields is None or row.field in fields)
        self.controls: dict[str, QWidget] = {}
        for row in self._rows:
            control: QWidget
            if row.choices:
                combo = QComboBox()
                for label, value in row.choices:
                    combo.addItem(label, value)
                control = combo
            else:
                spin = QSpinBox()
                spin.setRange(row.minimum, row.maximum)
                if row.suffix:
                    spin.setSuffix(row.suffix)
                control = spin
            control.setObjectName(row.object_name)
            control.setAccessibleName(row.accessible)
            if row.terms:
                set_search_terms(control, *self.search_prefix, *row.terms)
            self.controls[row.field] = control
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        for row in self._rows:
            form.addRow(row.label, self.controls[row.field])

    def set_values(self, settings: UserSettings) -> None:
        for row in self._rows:
            control = self.controls[row.field]
            value = getattr(settings, row.field)
            if isinstance(control, QComboBox):
                control.setCurrentIndex(max(control.findData(value), 0))
            elif isinstance(control, QSpinBox):
                control.setValue(int(value))

    def values(self) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for row in self._rows:
            control = self.controls[row.field]
            if isinstance(control, QComboBox):
                result[row.field] = str(control.currentData())
            elif isinstance(control, QSpinBox):
                result[row.field] = control.value()
        return result


__all__ = ["ROWS", "ROW_LABELS", "AccuracyEngineSettingsGroup"]
