"""Settings > Providers: the research completion pass and the provider outage handling, after
the provider rate rows.

Research can leave rows without a candidate for transient reasons: MusicBrainz HTTP 503 answers
open the shared circuit breaker, one track's research waits out an outage only so long, and
without a completion pass nothing comes back to the deferred rows. The rows:

* Complete deferred research (``deep_research_complete_deferred``): research the deferred rows
  of a call once more after the provider recovers, or leave them;
* Deferred research wait (``deep_research_completion_wait_seconds``, 0-1,800 s);
* Research outage wait (``deep_research_outage_wait_seconds``, 0-1,800 s);
* MusicBrainz HTTP 503 (``musicbrainz_503_backoff``): slow down and recover, or count toward the
  circuit breaker;
* Provider breaker threshold (``breaker_failure_threshold``, 1-10);
* Provider breaker cooldown limit (``breaker_max_cooldown_seconds``, 60-1,800 s).

Each row's info button and search text come from its settings-reference row and its informational
(``ui/setting_details/research_0794b.py``).
"""

from __future__ import annotations

from typing import Any, Final

from PySide6.QtWidgets import QComboBox, QFormLayout, QSpinBox

from beatneat.config import UserSettings
from beatneat.ui.settings_workspace import set_search_terms

COMPLETE_CHOICES: Final[tuple[tuple[str, str], ...]] = (
    ("Research them once more · Recommended", "retry_once"),
    ("Leave them for a later pass", "off"),
)
BACKOFF_CHOICES: Final[tuple[tuple[str, str], ...]] = (
    ("Slow down, then recover · Recommended", "slow_down"),
    ("Count toward the circuit breaker", "breaker"),
)
ROW_LABELS: Final[dict[str, str]] = {
    "deep_research_complete_deferred": "Complete deferred research",
    "deep_research_completion_wait_seconds": "Deferred research wait",
    "deep_research_outage_wait_seconds": "Research outage wait",
    "musicbrainz_503_backoff": "MusicBrainz HTTP 503",
    "breaker_failure_threshold": "Provider breaker threshold",
    "breaker_max_cooldown_seconds": "Provider breaker cooldown limit",
}


def _spin(
    object_name: str, accessible: str, minimum: int, maximum: int, suffix: str = ""
) -> QSpinBox:
    spin = QSpinBox()
    spin.setObjectName(object_name)
    spin.setAccessibleName(accessible)
    spin.setRange(minimum, maximum)
    if suffix:
        spin.setSuffix(suffix)
    return spin


class ResearchCompletionSettingsGroup:
    """Build, load and read the research completion and provider outage rows."""

    def __init__(self, settings: UserSettings) -> None:
        self.complete = QComboBox()
        self.complete.setObjectName("deepResearchCompleteDeferredComboBox")
        self.complete.setAccessibleName(
            "Whether a Deep Research call researches its deferred rows once more after the "
            "provider recovers"
        )
        for label, value in COMPLETE_CHOICES:
            self.complete.addItem(label, value)
        set_search_terms(
            self.complete, "deferred", "provider unavailable", "research", "retry", "outage"
        )
        self.completion_wait = _spin(
            "deepResearchCompletionWaitSecondsSpinBox",
            "Seconds the completion pass waits for the provider's circuit breaker to close",
            0,
            1800,
            " s",
        )
        set_search_terms(self.completion_wait, "deferred", "wait", "circuit breaker", "outage")
        self.outage_wait = _spin(
            "deepResearchOutageWaitSecondsSpinBox",
            "Seconds one track's research waits out provider outages before it defers",
            0,
            1800,
            " s",
        )
        set_search_terms(self.outage_wait, "outage", "cooldown", "wait", "MusicBrainz")
        self.backoff = QComboBox()
        self.backoff.setObjectName("musicbrainz503BackoffComboBox")
        self.backoff.setAccessibleName(
            "What an HTTP 503 answer from MusicBrainz does to the request rate and the breaker"
        )
        for label, value in BACKOFF_CHOICES:
            self.backoff.addItem(label, value)
        set_search_terms(self.backoff, "503", "MusicBrainz", "rate limit", "slow down", "AIMD")
        self.threshold = _spin(
            "breakerFailureThresholdSpinBox",
            "Consecutive retryable failures that open a provider's shared circuit breaker",
            1,
            10,
        )
        set_search_terms(self.threshold, "circuit breaker", "failures", "outage", "provider")
        self.max_cooldown = _spin(
            "breakerMaxCooldownSecondsSpinBox",
            "The longest cooldown of a provider's shared circuit breaker, in seconds",
            60,
            1800,
            " s",
        )
        set_search_terms(self.max_cooldown, "circuit breaker", "cooldown", "outage", "provider")
        self.set_values(settings)

    def add_rows(self, form: QFormLayout) -> None:
        form.addRow(ROW_LABELS["deep_research_complete_deferred"], self.complete)
        form.addRow(ROW_LABELS["deep_research_completion_wait_seconds"], self.completion_wait)
        form.addRow(ROW_LABELS["deep_research_outage_wait_seconds"], self.outage_wait)
        form.addRow(ROW_LABELS["musicbrainz_503_backoff"], self.backoff)
        form.addRow(ROW_LABELS["breaker_failure_threshold"], self.threshold)
        form.addRow(ROW_LABELS["breaker_max_cooldown_seconds"], self.max_cooldown)

    def set_values(self, settings: UserSettings) -> None:
        self.complete.setCurrentIndex(
            max(self.complete.findData(settings.deep_research_complete_deferred), 0)
        )
        self.completion_wait.setValue(settings.deep_research_completion_wait_seconds)
        self.outage_wait.setValue(settings.deep_research_outage_wait_seconds)
        self.backoff.setCurrentIndex(
            max(self.backoff.findData(settings.musicbrainz_503_backoff), 0)
        )
        self.threshold.setValue(settings.breaker_failure_threshold)
        self.max_cooldown.setValue(settings.breaker_max_cooldown_seconds)

    def values(self) -> dict[str, Any]:
        """The UserSettings fields these controls own."""

        return {
            "deep_research_complete_deferred": str(self.complete.currentData()),
            "deep_research_completion_wait_seconds": self.completion_wait.value(),
            "deep_research_outage_wait_seconds": self.outage_wait.value(),
            "musicbrainz_503_backoff": str(self.backoff.currentData()),
            "breaker_failure_threshold": self.threshold.value(),
            "breaker_max_cooldown_seconds": self.max_cooldown.value(),
        }


__all__ = ["ROW_LABELS", "ResearchCompletionSettingsGroup"]
