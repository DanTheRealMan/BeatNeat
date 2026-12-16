"""Settings rows for the throughput and robustness of tranche jobs, Full Auto and cover retries.

* Settings > Integrations, below Tranche gate failures: Tranche gate counts
  (``tranche_gate_counts``), Tranche pilot after the gate (``tranche_pilot_auto_continue``),
  Tranche Plex outage (``tranche_plex_outage``), Tranche post-write audits
  (``tranche_post_write_audits``) and Tranche retry round (``tranche_retry_round``);
* Settings > Library, below Full Auto batch: Full Auto Plex tail (``full_auto_plex_tail``) and
  Full Auto preview reads (``full_auto_preview_identity_reuse``);
* Settings > Library, below Reviewed covers: Cover Art Archive rendition: Reviewed covers: large
  Cover Art Archive originals (``reviewed_cover_caa_large_original``) and Reviewed covers: verify
  each retry (``cover_retry_verification``).

Each row's info button and search text come from its settings-reference row and its
informational (``ui/setting_details/throughput_0794a.py``).
"""

from __future__ import annotations

from typing import Final

from PySide6.QtWidgets import QComboBox, QFormLayout

from beatneat.ui.album_choice_settings import _Row
from beatneat.ui.v0795_settings import _ComboRows

CHOICES: Final[dict[str, tuple[tuple[str, str], ...]]] = {
    "tranche_gate_counts": (
        ("Only write failures · Recommended", "write_failures"),
        ("Every problem", "all_problems"),
    ),
    "tranche_pilot_auto_continue": (
        ("Always pause for the visual check · Recommended", "never"),
        ("Go on when the pilot is clean", "when_clean"),
    ),
    "tranche_plex_outage": (
        ("Pause and resume when Plex answers · Recommended", "pause_and_resume"),
        ("Fail the step", "fail"),
    ),
    "tranche_post_write_audits": (
        ("Report them in the receipt · Recommended", "report"),
        ("Off", "off"),
    ),
    "tranche_retry_round": (
        ("Retry them once · Recommended", "once"),
        ("Off", "off"),
    ),
    "full_auto_plex_tail": (
        ("Write the next batch meanwhile · Recommended", "overlap_next_batch"),
        ("One batch after the other", "blocking"),
    ),
    "full_auto_preview_identity_reuse": (
        ("Reuse the plan's hashes · Recommended", "size_mtime_memo"),
        ("Read every file again", "rehash"),
    ),
    "reviewed_cover_caa_large_original": (
        ("Use the pinned rendition · Recommended", "pinned_rendition"),
        ("The preview or nothing", "drop"),
    ),
    "cover_retry_verification": (
        ("Check each retried cover · Recommended", "perceptual_check"),
        ("Off", "off"),
    ),
}
ROW_LABELS: Final[dict[str, str]] = {
    "tranche_gate_counts": "Tranche gate counts",
    "tranche_pilot_auto_continue": "Tranche pilot after the gate",
    "tranche_plex_outage": "Tranche Plex outage",
    "tranche_post_write_audits": "Tranche post-write audits",
    "tranche_retry_round": "Tranche retry round",
    "full_auto_plex_tail": "Full Auto Plex tail",
    "full_auto_preview_identity_reuse": "Full Auto preview reads",
    "reviewed_cover_caa_large_original": "Reviewed covers: large Cover Art Archive originals",
    "cover_retry_verification": "Reviewed covers: verify each retry",
}
_CONTROLS: Final[dict[str, tuple[str, str, tuple[str, ...]]]] = {
    "tranche_gate_counts": (
        "trancheGateCountsComboBox",
        "Which pilot problems count toward a tranche job's gate failures",
        ("pilot gate", "gate_failed", "provider_error", "attention", "tranche"),
    ),
    "tranche_pilot_auto_continue": (
        "tranchePilotAutoContinueComboBox",
        "Whether a tranche job goes on after a clean pilot instead of pausing for a look",
        ("pilot_review", "stop_after_pilot", "visual check", "tranche"),
    ),
    "tranche_plex_outage": (
        "tranchePlexOutageComboBox",
        "What a tranche job does when Plex does not answer at its Plex step",
        ("plex outage", "plex_unreachable", "HTTP 503", "tranche"),
    ),
    "tranche_post_write_audits": (
        "tranchePostWriteAuditsComboBox",
        "Whether a tranche job reports the audits of what it wrote",
        ("spelling splits", "contradictions", "placeholders", "audit", "tranche"),
    ),
    "tranche_retry_round": (
        "trancheRetryRoundComboBox",
        "Whether a tranche job retries its transient failures once before it finishes",
        ("retry", "not_planned", "standing refusal", "outage", "tranche"),
    ),
    "full_auto_plex_tail": (
        "fullAutoPlexTailComboBox",
        "Whether a planned Full Auto run writes the next batch while Plex finishes the earlier one",
        ("plex tail", "regroup", "settle", "overlap", "batch"),
    ),
    "full_auto_preview_identity_reuse": (
        "fullAutoPreviewIdentityReuseComboBox",
        "Whether a Full Auto preview reads unchanged files again",
        ("hash", "sha256", "preview", "rehearsal", "NAS"),
    ),
    "reviewed_cover_caa_large_original": (
        "reviewedCoverCaaLargeOriginalComboBox",
        "How a reviewed Cover Art Archive cover with a very large original is fetched",
        ("cover art archive", "original", "rendition", "decode", "escape"),
    ),
    "cover_retry_verification": (
        "coverRetryVerificationComboBox",
        "Whether the written front cover of each retried file is checked against its pin",
        ("retried cover", "wrong sleeve", "perceptual", "pin", "verification"),
    ),
}
TRANCHE_FIELDS: Final = (
    "tranche_gate_counts",
    "tranche_pilot_auto_continue",
    "tranche_plex_outage",
    "tranche_post_write_audits",
    "tranche_retry_round",
)
FULL_AUTO_FIELDS: Final = ("full_auto_plex_tail", "full_auto_preview_identity_reuse")
COVER_FIELDS: Final = ("reviewed_cover_caa_large_original", "cover_retry_verification")


class ThroughputSettingsGroup(_ComboRows):
    """Build, load and read the tranche, Full Auto and cover-retry rows of the Settings forms."""

    rows = tuple(
        _Row(field, ROW_LABELS[field], object_name, accessible, CHOICES[field], terms=terms)
        for field, (object_name, accessible, terms) in _CONTROLS.items()
    )

    @property
    def choices(self) -> dict[str, QComboBox]:
        return self.controls

    def _add(self, form: QFormLayout, fields: tuple[str, ...]) -> None:
        for field in fields:
            form.addRow(ROW_LABELS[field], self.choices[field])

    def add_tranche_rows(self, form: QFormLayout) -> None:
        self._add(form, TRANCHE_FIELDS)

    def add_full_auto_rows(self, form: QFormLayout) -> None:
        self._add(form, FULL_AUTO_FIELDS)

    def add_cover_rows(self, form: QFormLayout) -> None:
        self._add(form, COVER_FIELDS)


__all__ = ["CHOICES", "ROW_LABELS", "ThroughputSettingsGroup"]
