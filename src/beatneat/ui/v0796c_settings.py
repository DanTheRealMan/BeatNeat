"""Settings rows for the Plex tail of a batch, reviewed covers from the store, and research's
known holds, cover searches during a cooldown and Deep Research lanes.

* Settings > Integrations, below Tranche retry round: Tranche Plex re-checks
  (``tranche_plex_rechecks``), Plex re-check delay (``plex_recheck_delay_seconds``), Plex Artist
  wait (``plex_artist_wait``), Plex differences kept after a repair
  (``plex_retry_kept_differences``), Plex poster uploads (``plex_poster_upload``) and Research
  beside writes: held files (``research_lane_conflict``);
* Settings > Library, below the reviewed-cover rows: Reviewed covers: resolution
  (``full_auto_reviewed_cover_resolution``);
* Settings > Providers, below the research completion rows: Known holds
  (``research_skip_known_holds``), Artwork discovery during a cooldown
  (``artwork_discover_cooldown``) and Deep Research lanes (``processing_lanes_deep_research``).

Each row's info button and search text come from its settings-reference row and its
informational (``ui/setting_details/v0796c.py``).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

from PySide6.QtWidgets import QComboBox, QFormLayout, QSpinBox

from beatneat.config import UserSettings
from beatneat.ui.settings_workspace import set_search_terms

CHOICES: Final[dict[str, tuple[tuple[str, str], ...]]] = {
    "tranche_plex_rechecks": (
        ("In the job's Plex step · Recommended", "plex_step"),
        ("Once after the last batch", "per_run"),
        ("After every batch", "per_batch"),
    ),
    "plex_artist_wait": (
        ("Until Plex's activity ends · Recommended", "follow_activity"),
        ("Until the library's busy flag clears", "flag"),
    ),
    "plex_retry_kept_differences": (
        ("Once per batch · Recommended", "once_per_batch"),
        ("Every pass", "every_pass"),
    ),
    "plex_poster_upload": (
        ("Once per album · Recommended", "once_per_album"),
        ("Once per track", "per_track"),
    ),
    "research_lane_conflict": (
        ("Research the others · Recommended", "skip_conflicting"),
        ("Refuse the call", "refuse"),
    ),
    "full_auto_reviewed_cover_resolution": (
        ("From the stored copy · Recommended", "store_first"),
        ("Search the providers again", "discover_first"),
    ),
    "research_skip_known_holds": (
        ("Skip unless something changed · Recommended", "skip_unless_new_evidence"),
        ("Research it again", "research_again"),
    ),
    "artwork_discover_cooldown": (
        ("Report it · Recommended", "report"),
        ("Wait for the cooldown and search again", "wait"),
    ),
}
# Number fields: (minimum, maximum, suffix).
NUMBERS: Final[dict[str, tuple[int, int, str]]] = {
    "plex_recheck_delay_seconds": (15, 120, " s"),
    "processing_lanes_deep_research": (1, 16, " tracks"),
}
ROW_LABELS: Final[dict[str, str]] = {
    "tranche_plex_rechecks": "Tranche Plex re-checks",
    "plex_recheck_delay_seconds": "Plex re-check delay",
    "plex_artist_wait": "Plex Artist wait",
    "plex_retry_kept_differences": "Plex differences kept after a repair",
    "plex_poster_upload": "Plex poster uploads",
    "research_lane_conflict": "Research beside writes: held files",
    "full_auto_reviewed_cover_resolution": "Reviewed covers: resolution",
    "research_skip_known_holds": "Known holds",
    "artwork_discover_cooldown": "Artwork discovery during a cooldown",
    "processing_lanes_deep_research": "Deep Research lanes",
}
_CONTROLS: Final[dict[str, tuple[str, str, tuple[str, ...]]]] = {
    "tranche_plex_rechecks": (
        "tranchePlexRechecksComboBox",
        "Where a tranche job's delayed Plex re-checks run",
        ("plex step", "delayed re-check", "settle", "poster", "tranche"),
    ),
    "plex_recheck_delay_seconds": (
        "plexRecheckDelaySecondsSpinBox",
        "How long Plex is given before a delayed re-check",
        ("45 seconds", "revert", "poster", "settle delay"),
    ),
    "plex_artist_wait": (
        "plexArtistWaitComboBox",
        "How long a Plex sync waits after refreshing Artist entries",
        ("artist refresh", "enrichment", "activities", "busy flag"),
    ),
    "plex_retry_kept_differences": (
        "plexRetryKeptDifferencesComboBox",
        "Whether a batch synchronizes again a Plex difference Plex kept",
        ("agent", "Harry Nilsson", "regroup", "kept difference"),
    ),
    "plex_poster_upload": (
        "plexPosterUploadComboBox",
        "Whether an album's poster is uploaded once or once per track",
        ("poster", "upload", "album", "canonical cover"),
    ),
    "research_lane_conflict": (
        "researchLaneConflictComboBox",
        "What a research call does with files a running write holds",
        ("lane_conflict", "skipped_lane_conflict", "research lane", "409"),
    ),
    "full_auto_reviewed_cover_resolution": (
        "fullAutoReviewedCoverResolutionComboBox",
        "Whether a pinned reviewed cover is written from its stored copy",
        ("pin", "reviewed-cover store", "discovery", "larger rendition"),
    ),
    "research_skip_known_holds": (
        "researchSkipKnownHoldsComboBox",
        "Whether forced research skips a copy another copy's hold already holds",
        ("hold", "held for", "repeat", "fingerprint", "AcoustID"),
    ),
    "artwork_discover_cooldown": (
        "artworkDiscoverCooldownComboBox",
        "What a cover search does when a provider is cooling down",
        ("incomplete", "sources_not_searched", "cooldown", "circuit breaker"),
    ),
    "processing_lanes_deep_research": (
        "processingLanesDeepResearchSpinBox",
        "How many tracks Deep Research works on at once",
        ("lanes", "mirror", "musicbrainz", "parallel"),
    ),
}
INTEGRATION_FIELDS: Final = (
    "tranche_plex_rechecks",
    "plex_recheck_delay_seconds",
    "plex_artist_wait",
    "plex_retry_kept_differences",
    "plex_poster_upload",
    "research_lane_conflict",
)
COVER_FIELDS: Final = ("full_auto_reviewed_cover_resolution",)
RESEARCH_FIELDS: Final = (
    "research_skip_known_holds",
    "artwork_discover_cooldown",
    "processing_lanes_deep_research",
)


@dataclass(frozen=True, slots=True)
class _EditorRow:
    field: str
    object_name: str
    accessible: str
    terms: tuple[str, ...]


class GroupProcessingSettingsGroup:
    """Build, load and read the Plex-tail, reviewed-cover and research rows of the Settings
    forms."""

    rows = tuple(_EditorRow(field, *specification) for field, specification in _CONTROLS.items())

    def __init__(self, settings: UserSettings, fields: tuple[str, ...] | None = None) -> None:
        self._rows = tuple(row for row in self.rows if fields is None or row.field in fields)
        self.choices: dict[str, QComboBox] = {}
        self.numbers: dict[str, QSpinBox] = {}
        for row in self._rows:
            field = row.field
            control: QComboBox | QSpinBox
            if field in NUMBERS:
                minimum, maximum, suffix = NUMBERS[field]
                spin = QSpinBox()
                spin.setRange(minimum, maximum)
                spin.setSuffix(suffix)
                self.numbers[field] = spin
                control = spin
            else:
                combo = QComboBox()
                for label, value in CHOICES[field]:
                    combo.addItem(label, value)
                self.choices[field] = combo
                control = combo
            control.setObjectName(row.object_name)
            control.setAccessibleName(row.accessible)
            set_search_terms(control, *row.terms)
        self.set_values(settings)

    def control(self, field: str) -> QComboBox | QSpinBox:
        return self.numbers[field] if field in self.numbers else self.choices[field]

    def _add(self, form: QFormLayout, fields: tuple[str, ...]) -> None:
        for field in fields:
            form.addRow(ROW_LABELS[field], self.control(field))

    def add_rows(self, form: QFormLayout) -> None:
        self._add(form, tuple(row.field for row in self._rows))

    def add_integration_rows(self, form: QFormLayout) -> None:
        self._add(form, INTEGRATION_FIELDS)

    def add_cover_rows(self, form: QFormLayout) -> None:
        self._add(form, COVER_FIELDS)

    def add_research_rows(self, form: QFormLayout) -> None:
        self._add(form, RESEARCH_FIELDS)

    def set_values(self, settings: UserSettings) -> None:
        for field, combo in self.choices.items():
            combo.setCurrentIndex(max(combo.findData(getattr(settings, field)), 0))
        for field, spin in self.numbers.items():
            spin.setValue(int(getattr(settings, field)))

    def values(self) -> dict[str, Any]:
        """The UserSettings fields these controls own."""

        return {
            **{field: str(combo.currentData()) for field, combo in self.choices.items()},
            **{field: int(spin.value()) for field, spin in self.numbers.items()},
        }


__all__ = ["CHOICES", "NUMBERS", "ROW_LABELS", "GroupProcessingSettingsGroup"]
